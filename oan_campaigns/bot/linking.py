"""Farmer and staff linking for Telegram bot users."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import frappe
from frappe.utils import get_datetime, now_datetime

from oan_campaigns.bot import clients, crypto, texts
from oan_campaigns.waves import clean_mobile

LOCK_AFTER = 5
LOCK_WINDOW = timedelta(hours=1)
DEFAULT_OTP_SECONDS = 600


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


def farmer_start(
	ref: str,
	now: datetime,
	*,
	sender_id: int,
	farmer_id: str,
	shared_user_id: int,
	shared_phone: str,
	link_request_id: str | None = None,
) -> dict[str, Any]:
	"""Validate own contact, look up Farmer in Beneficiary Registry, and issue OTP."""
	if is_locked("farmer", ref, now):
		return {"result": "locked", "text_key": texts.LINK_LOCKED}
	if int(shared_user_id) != int(sender_id):
		return {"result": "not_own_contact", "text_key": texts.LINK_NOT_OWN_CONTACT}

	farmer = clients.beneficiary_client().farmer(farmer_id)
	if farmer is None or farmer.record_status != "ACTIVE" or not farmer.primary_phone:
		return {"result": "not_found", "text_key": texts.LINK_NOT_FOUND}

	registered = clean_mobile(farmer.primary_phone) or farmer.primary_phone
	telegram_phone = clean_mobile(shared_phone)
	same = bool(telegram_phone and telegram_phone == registered)
	lr_id = link_request_id or str(uuid.uuid4())

	result, expires_in = clients.auth_otp_client().issue(lr_id, farmer.farmer_id, registered)
	if result == "rate_limited":
		return {"result": "rate_limited", "text_key": texts.LINK_RATE_LIMITED}

	if frappe.db.exists("OAN Bot Link Request", lr_id):
		req = frappe.get_doc("OAN Bot Link Request", lr_id)
	else:
		req = frappe.new_doc("OAN Bot Link Request")
		req.link_request_id = lr_id
	req.contact_ref = ref
	req.farmer_id = farmer.farmer_id
	req.registered_phone_fp = crypto.phone_fingerprint(registered)
	req.linked_phone = None if same or not telegram_phone else telegram_phone
	req.same_number = 1 if same else 0
	req.kebele_code = farmer.kebele_code
	req.woreda_code = farmer.woreda_code
	req.zone_code = farmer.zone_code
	req.region_code = farmer.region_code
	req.kebele_name_en = farmer.kebele_name
	req.expires_at = now + timedelta(seconds=expires_in or DEFAULT_OTP_SECONDS)
	req.save(ignore_permissions=True)

	return {
		"result": "code_sent",
		"link_request_id": lr_id,
		"text_key": texts.LINK_CODE_SENT,
		"params": {"masked_phone": crypto.masked_last_two(registered)},
	}


def farmer_verify(
	ref: str,
	now: datetime,
	*,
	chat_id: int,
	link_request_id: str,
	code: str,
	language: str = "en",
) -> dict[str, Any]:
	"""Verify OTP and persist OAN Bot Subscription."""
	if is_locked("farmer", ref, now):
		return {"result": "locked", "text_key": texts.LINK_LOCKED}
	if not frappe.db.exists("OAN Bot Link Request", link_request_id):
		return {"result": "expired", "text_key": texts.LINK_CODE_EXPIRED}
	req = frappe.get_doc("OAN Bot Link Request", link_request_id)
	if req.contact_ref != ref or get_datetime(req.expires_at) <= now:
		frappe.delete_doc("OAN Bot Link Request", link_request_id, ignore_permissions=True, force=True)
		return {"result": "expired", "text_key": texts.LINK_CODE_EXPIRED}

	outcome = clients.auth_otp_client().verify(link_request_id, code)
	if outcome == "invalid":
		if record_failure("farmer", ref, now):
			frappe.delete_doc("OAN Bot Link Request", link_request_id, ignore_permissions=True, force=True)
			return {"result": "locked", "text_key": texts.LINK_LOCKED}
		return {"result": "invalid", "text_key": texts.LINK_CODE_INVALID}
	if outcome == "expired":
		frappe.delete_doc("OAN Bot Link Request", link_request_id, ignore_permissions=True, force=True)
		return {"result": "expired", "text_key": texts.LINK_CODE_EXPIRED}

	clear_failures("farmer", ref)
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

	frappe.delete_doc("OAN Bot Link Request", link_request_id, ignore_permissions=True, force=True)
	return {"result": "linked", "text_key": texts.LINK_DONE}


def staff_link(ref: str, now: datetime, *, code: str, chat_id: int) -> dict[str, Any]:
	"""Link an OAN staff member via the 8-character DA app code."""
	if is_locked("staff", ref, now):
		return {"result": "locked", "text_key": texts.STAFF_LOCKED}

	res = clients.da_link_client().link_person(code, chat_id)
	result = res.get("result")
	if result == "invalid":
		if record_failure("staff", ref, now):
			return {"result": "locked", "text_key": texts.STAFF_LOCKED}
		return {"result": "invalid", "text_key": texts.STAFF_CODE_INVALID}
	if result == "expired":
		return {"result": "expired", "text_key": texts.STAFF_CODE_EXPIRED}

	clear_failures("staff", ref)
	if frappe.db.exists("OAN Bot Staff Link", ref):
		doc = frappe.get_doc("OAN Bot Staff Link", ref)
	else:
		doc = frappe.new_doc("OAN Bot Staff Link")
		doc.contact_ref = ref
	doc.da_ref = str(res.get("ref") or "")
	doc.role = str(res.get("role") or "")
	doc.linked_at = now
	doc.save(ignore_permissions=True)

	role_key = texts.ROLE_KEYS.get(doc.role)
	return {
		"result": "linked",
		"text_key": texts.STAFF_LINKED,
		"params": {"role_name": role_key or doc.role},
	}
