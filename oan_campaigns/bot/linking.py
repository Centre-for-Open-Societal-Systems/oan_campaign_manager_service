"""Farmer and staff linking for Telegram bot users: registry lookup, SMS code, link."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import frappe
from frappe.utils import get_datetime, now_datetime

from oan_campaigns import clients
from oan_campaigns.bot import crypto, otp, texts
from oan_campaigns.waves import clean_mobile

LOCK_AFTER = 5
LOCK_WINDOW = timedelta(hours=1)
DEFAULT_OTP_SECONDS = 600
MAX_CODES_PER_PHONE = 3
CODE_WINDOW = timedelta(hours=1)


def _guard_key(scope: str, ref: str) -> str:
	return f"{scope}:{ref}"


def is_locked(scope: str, ref: str, now: datetime | None = None) -> bool:
	now = now or now_datetime()
	until = frappe.db.get_value("OAN Bot Link Guard", _guard_key(scope, ref), "locked_until")
	return bool(until and get_datetime(until) > now)


def record_failure(scope: str, ref: str, now: datetime | None = None) -> bool:
	"""Record one verification failure; returns True when the chat is locked (5 in 1h)."""
	now = now or now_datetime()
	key = _guard_key(scope, ref)
	if frappe.db.exists("OAN Bot Link Guard", key):
		doc = frappe.get_doc("OAN Bot Link Guard", key)
	else:
		doc = frappe.new_doc("OAN Bot Link Guard")
		doc.guard_key = key
		doc.scope = scope
		doc.contact_ref = ref
		doc.failure_count = 0

	if not doc.window_start or get_datetime(doc.window_start) <= now - LOCK_WINDOW:
		doc.window_start = now
		doc.failure_count = 1
	else:
		doc.failure_count = int(doc.failure_count or 0) + 1

	locked = False
	if doc.failure_count >= LOCK_AFTER:
		doc.locked_until = now + LOCK_WINDOW
		doc.failure_count = 0
		locked = True
	doc.save(ignore_permissions=True)
	return locked


def clear_failures(scope: str, ref: str) -> None:
	key = _guard_key(scope, ref)
	if frappe.db.exists("OAN Bot Link Guard", key):
		frappe.delete_doc("OAN Bot Link Guard", key, ignore_permissions=True, force=True)


@dataclass(frozen=True)
class Subject:
	"""Who the registry says this ID belongs to, and the fields the link will keep."""

	kind: str
	subject_id: str
	phone: str
	fields: dict[str, Any] = field(default_factory=dict)


def _find_farmer(farmer_id: str) -> Subject | None:
	record = clients.people_client("Farmers").find(farmer_id)
	if record is None or not record.phone:
		return None
	return Subject(
		"farmer",
		record.reference,
		record.phone,
		{
			"farmer_id": record.reference,
			"kebele_code": record.display.get("kebele_code") or "",
			"woreda_code": record.display.get("woreda_code") or "",
			"zone_code": record.display.get("zone_code") or "",
			"region_code": record.display.get("region_code") or "",
			"kebele_name_en": record.display.get("kebele_name"),
		},
	)


def _find_staff(da_id: str) -> Subject | None:
	record = clients.people_client("Staff").find(da_id)
	if record is None or not record.phone:
		return None
	role = (record.display.get("position") or "").strip().lower()
	return Subject("staff", record.reference, record.phone, {"da_ref": record.reference, "role": role})


LOOKUPS = {"farmer": _find_farmer, "staff": _find_staff}
NOT_FOUND = {"farmer": texts.LINK_NOT_FOUND, "staff": texts.STAFF_NOT_FOUND}


def start_link(
	kind: str,
	ref: str,
	now: datetime,
	*,
	subject_id: str,
	shared_phone: str | None = None,
	link_request_id: str | None = None,
	language: str = texts.DEFAULT_LANGUAGE,
) -> dict[str, Any]:
	"""Look the ID up in its registry, then text a one-time code to the phone it holds."""
	if is_locked(kind, ref, now):
		return {"result": "locked", "text_key": texts.LINK_LOCKED}

	subject = LOOKUPS[kind](subject_id)
	if subject is None:
		return {"result": "not_found", "text_key": NOT_FOUND[kind]}

	registered = clean_mobile(subject.phone) or subject.phone
	fingerprint = crypto.phone_fingerprint(registered)
	lr_id = link_request_id or str(uuid.uuid4())
	recent = frappe.db.count(
		"OAN Bot Link Request",
		{"registered_phone_fp": fingerprint, "creation": (">", now - CODE_WINDOW), "name": ("!=", lr_id)},
	)
	if recent >= MAX_CODES_PER_PHONE:
		return {"result": "rate_limited", "text_key": texts.LINK_RATE_LIMITED}

	telegram_phone = clean_mobile(shared_phone) if shared_phone else None
	same = bool(telegram_phone and telegram_phone == registered)
	code = otp.new_code()

	if frappe.db.exists("OAN Bot Link Request", lr_id):
		req = frappe.get_doc("OAN Bot Link Request", lr_id)
	else:
		req = frappe.new_doc("OAN Bot Link Request")
		req.link_request_id = lr_id
	req.update(subject.fields)
	req.kind = kind
	req.contact_ref = ref
	req.registered_phone_fp = fingerprint
	req.linked_phone = None if same or not telegram_phone else telegram_phone
	req.same_number = 1 if same else 0
	req.code_hash = otp.code_hash(lr_id, code)
	req.expires_at = now + timedelta(seconds=DEFAULT_OTP_SECONDS)
	req.save(ignore_permissions=True)

	try:
		otp.deliver(
			registered,
			texts.render(texts.LINK_SMS_OTP, language, {"code": code, "minutes": DEFAULT_OTP_SECONDS // 60}),
		)
	except clients.UpstreamError:
		frappe.delete_doc("OAN Bot Link Request", lr_id, ignore_permissions=True, force=True)
		raise

	return {
		"result": "code_sent",
		"link_request_id": lr_id,
		"text_key": texts.LINK_CODE_SENT,
		"params": {"masked_phone": crypto.masked_last_two(registered)},
	}


def farmer_start(
	ref: str,
	now: datetime,
	*,
	sender_id: int,
	farmer_id: str,
	shared_user_id: int,
	shared_phone: str,
	**kwargs: Any,
) -> dict[str, Any]:
	"""A farmer must share their own Telegram contact before the code is sent."""
	if int(shared_user_id) != int(sender_id):
		return {"result": "not_own_contact", "text_key": texts.LINK_NOT_OWN_CONTACT}
	return start_link("farmer", ref, now, subject_id=farmer_id, shared_phone=shared_phone, **kwargs)


def _finish_farmer(req, ref: str, chat_id: int, now: datetime, language: str) -> dict[str, Any]:
	if frappe.db.exists("OAN Bot Subscription", ref):
		sub = frappe.get_doc("OAN Bot Subscription", ref)
	else:
		sub = frappe.new_doc("OAN Bot Subscription")
		sub.contact_ref = ref
	sub.chat_id = str(chat_id)
	sub.farmer_id = req.farmer_id
	sub.registered_phone_fp = req.registered_phone_fp
	sub.linked_phone = (
		req.get_password("linked_phone", raise_exception=False) if not req.same_number else None
	)
	sub.same_number = req.same_number
	sub.language = language if language in texts.LANGUAGES else texts.DEFAULT_LANGUAGE
	sub.updates_on = 1
	sub.state = "active"
	sub.kebele_code = req.kebele_code
	sub.woreda_code = req.woreda_code
	sub.zone_code = req.zone_code
	sub.region_code = req.region_code
	sub.linked_at = now
	sub.stopped_at = None
	sub.last_activity_at = now
	sub.save(ignore_permissions=True)
	return {"result": "linked", "text_key": texts.LINK_DONE}


def _finish_staff(req, ref: str, chat_id: int, now: datetime, language: str) -> dict[str, Any]:
	if frappe.db.exists("OAN Bot Staff Link", ref):
		doc = frappe.get_doc("OAN Bot Staff Link", ref)
	else:
		doc = frappe.new_doc("OAN Bot Staff Link")
		doc.contact_ref = ref
	doc.da_ref = req.da_ref
	doc.role = req.role
	doc.linked_at = now
	doc.save(ignore_permissions=True)
	role_key = texts.ROLE_KEYS.get(doc.role)
	return {
		"result": "linked",
		"text_key": texts.STAFF_LINKED,
		"params": {"role_name": role_key or doc.role},
	}


FINALIZERS = {"farmer": _finish_farmer, "staff": _finish_staff}


def _drop(link_request_id: str) -> None:
	frappe.delete_doc("OAN Bot Link Request", link_request_id, ignore_permissions=True, force=True)


def verify_link(
	ref: str,
	now: datetime,
	*,
	chat_id: int,
	link_request_id: str,
	code: str,
	language: str = texts.DEFAULT_LANGUAGE,
) -> dict[str, Any]:
	"""Check the typed code against the request and make the link."""
	if not frappe.db.exists("OAN Bot Link Request", link_request_id):
		return {"result": "expired", "text_key": texts.LINK_CODE_EXPIRED}
	req = frappe.get_doc("OAN Bot Link Request", link_request_id)
	if req.contact_ref != ref or get_datetime(req.expires_at) <= now:
		_drop(link_request_id)
		return {"result": "expired", "text_key": texts.LINK_CODE_EXPIRED}
	if is_locked(req.kind, ref, now):
		return {"result": "locked", "text_key": texts.LINK_LOCKED}

	if not otp.matches(link_request_id, code, req.code_hash):
		if record_failure(req.kind, ref, now):
			_drop(link_request_id)
			return {"result": "locked", "text_key": texts.LINK_LOCKED}
		return {"result": "invalid", "text_key": texts.LINK_CODE_INVALID}

	clear_failures(req.kind, ref)
	out = FINALIZERS[req.kind](req, ref, chat_id, now, language)
	_drop(link_request_id)
	return out
