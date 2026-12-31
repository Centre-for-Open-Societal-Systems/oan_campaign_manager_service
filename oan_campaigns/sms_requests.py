"""SMS requests from other OAN services: POST /api/v1/messages/sms, in the OAN Messaging API contract.

The caller (the consent manager, sending a one-time code) names the SMS and a unique
Idempotency-Key. The text goes to 8028 at once through oan_messaging_service's send_sms hook and
is stored nowhere. OAN SMS Request keeps the key, a keyed hash of the body and the outcome, so a
retry with the same key and body gets the first answer and sends nothing, and the same key with
another body is refused. A send that failed is never repeated under its key, because 8028 may
already hold the message: the caller asks for a new code, which is a new key.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, now_datetime
from oan_auth_service.api.utils import to_tz_aware_iso
from oan_messaging_service.outbox import mask_recipient
from oan_messaging_service.sms import clean_mobile, fits_one_sms
from oan_messaging_service.sms_hook import SmsNotSent, send_sms

from oan_campaigns import sms_templates
from oan_campaigns.bot import crypto

DOCTYPE = "OAN SMS Request"
# How long a key is remembered (the contract's default guarantee window).
RETENTION_DAYS = 30
FIELDS = ["name", "request_hash", "message_id", "status", "source_reference", "expires_at", "creation"]


class SmsRequestError(Exception):
	"""An answer other than 202 or 200. `errors` is a list of {"field", "code"} items."""

	def __init__(self, status: int, code: str, message: str, errors: list[dict] | None = None):
		super().__init__(message)
		self.status = status
		self.code = code
		self.message = message
		self.errors = errors or []


def _item(code: str, field: str | None = None) -> dict:
	return {"field": field, "code": code} if field else {"code": code}


def _payload(row) -> dict:
	return {
		"id": row.message_id,
		"idempotency_key": row.name,
		"channel": "sms",
		"status": row.status,
		"source_reference": row.source_reference,
		"created_at": to_tz_aware_iso(row.creation),
		"expires_at": to_tz_aware_iso(row.expires_at),
	}


def _replay(row, fingerprint: str) -> tuple[int, dict]:
	if not crypto.same_secret(row.request_hash, fingerprint):
		raise SmsRequestError(
			409,
			"idempotency_conflict",
			"This Idempotency-Key was used with a different request",
			[_item("payload_mismatch", "header.Idempotency-Key")],
		)
	if row.status == "sent":
		return 200, _payload(row)
	if row.status == "failed":
		raise SmsRequestError(503, "service_unavailable", "The SMS was not accepted; ask for a new code")
	raise SmsRequestError(
		503,
		"service_unavailable",
		"The outcome of this request is not known; do not send it again",
		[_item("outcome_uncertain_retry_same_key")],
	)


def submit(
	key: str,
	recipient: str,
	source_reference: str,
	purpose: str,
	expires_at: datetime,
	text: str | None = None,
	template: str | None = None,
	params: dict[str, str | int] | None = None,
) -> tuple[int, dict]:
	"""Send one SMS once. Returns (202, body) for a new request and (200, body) for a replay.

	Accepts either raw ``text`` or a server-side ``template`` key with ``params``.
	"""
	phone = clean_mobile(recipient)
	if phone is None:
		raise SmsRequestError(
			422,
			"validation_failed",
			"Not an Ethiopian mobile number",
			[_item("invalid_et_mobile", "recipient")],
		)
	has_text = text is not None
	has_template = template is not None
	if has_text == has_template:
		raise SmsRequestError(
			422,
			"validation_failed",
			"Provide exactly one of 'text' or 'template'",
			[_item("invalid", "text" if has_text else "template")],
		)
	if template is not None:
		try:
			rendered_text = sms_templates.render(template, params)
		except sms_templates.TemplateError as exc:
			raise SmsRequestError(422, exc.code, exc.message, exc.errors) from None
		payload_content: dict = {"template": template, "params": params or {}}
	else:
		if not fits_one_sms(text):
			raise SmsRequestError(
				422,
				"validation_failed",
				"The text does not fit one SMS",
				[_item("too_long_for_single_sms", "text")],
			)
		rendered_text = text
		payload_content = {"text": text}
	expires_at = get_datetime(expires_at).astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	fingerprint = crypto.sms_request_fingerprint(
		json.dumps(
			{
				"recipient": phone,
				**payload_content,
				"source_reference": source_reference,
				"purpose": purpose,
				"expires_at": expires_at.isoformat(),
			},
			sort_keys=True,
			separators=(",", ":"),
		)
	)

	if row := frappe.db.get_value(DOCTYPE, key, FIELDS, as_dict=True):
		return _replay(row, fingerprint)
	if expires_at <= now_datetime():
		raise SmsRequestError(
			422, "validation_failed", "expires_at has passed", [_item("not_in_future", "expires_at")]
		)

	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"idempotency_key": key,
			"request_hash": fingerprint,
			"message_id": str(uuid.uuid4()),
			"source_reference": source_reference,
			"purpose": purpose,
			"recipient_masked": mask_recipient(phone),
			"expires_at": expires_at,
			"status": "sending",
		}
	)
	try:
		doc.insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		# A request with this key is being handled by another worker.
		frappe.db.rollback()
		return _replay(frappe.db.get_value(DOCTYPE, key, FIELDS, as_dict=True), fingerprint)
	frappe.db.commit()  # nosemgrep -- the key is stored before 8028 is called, so a retry cannot send twice

	try:
		send_sms(phone, rendered_text, success_msg=False)
	except SmsNotSent:
		frappe.db.set_value(DOCTYPE, key, "status", "failed")
		frappe.db.commit()  # nosemgrep -- the failure stays on record for replays of this key
		raise SmsRequestError(
			503, "service_unavailable", "The SMS was not accepted; ask for a new code"
		) from None
	frappe.db.set_value(DOCTYPE, key, "status", "sent")
	frappe.db.commit()  # nosemgrep -- 8028 has the message; the answer must survive a dropped response
	return 202, _payload(frappe.db.get_value(DOCTYPE, key, FIELDS, as_dict=True))


def purge() -> int:
	"""Hourly: forget keys older than RETENTION_DAYS. Returns how many were removed."""
	cutoff = now_datetime() - timedelta(days=RETENTION_DAYS)
	old = frappe.get_all(DOCTYPE, filters={"creation": ["<=", cutoff]}, pluck="name")
	for name in old:
		frappe.delete_doc(DOCTYPE, name, ignore_permissions=True, force=True)
	return len(old)
