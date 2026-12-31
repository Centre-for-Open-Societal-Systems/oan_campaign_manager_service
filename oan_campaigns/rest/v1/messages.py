"""SMS requests from other OAN services (/api/v1/messages/sms), in the OAN Messaging API contract.

Called by the consent manager to send a one-time code, as a Frappe API user whose role can create
OAN SMS Request (`Authorization: token <api_key>:<api_secret>`). The answers are the contract's own
(202 and 200 carry the message, errors carry `code` and `errors`), not the portal's envelope,
because the callers use the OAN Messaging client. Hence no `@handle_api_errors` here: the
handler returns plain dicts and sets the status itself.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

import frappe
from oan_auth_service.api.utils import api_doc, require_permission, validate_request
from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from oan_campaigns import sms_requests
from oan_campaigns.rest.v1._common import TIER_MESSAGES, Body, route

TAGS = ["Messages"]
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{7,127}$")


class SmsRequest(Body):
	recipient: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] = Field(
		description="Ethiopian mobile number, +2519..., 09... or 07..."
	)
	text: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = Field(
		default=None,
		description="The SMS text (mutually exclusive with template). Must fit one SMS part (160 GSM-7 characters, 70 otherwise)",
	)
	template: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.\-]{0,63}$")] | None = Field(
		default=None,
		description="Server-side SMS template key (e.g. consent_otp or consent_otp_short). Mutually exclusive with text",
	)
	params: dict[str, str | int] | None = Field(
		default=None,
		description="Template parameters (code is required; e.g. code, partner, minutes). Only valid with template",
	)
	source_reference: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$")] = (
		Field(description="The caller's own reference for the message, for support; never the text")
	)
	purpose: Literal["otp"] = Field(description="Only one-time codes are sent through this endpoint")
	expires_at: AwareDatetime = Field(description="When the code stops being valid; it is not sent after")

	@model_validator(mode="after")
	def _check_text_or_template(self):
		has_text = self.text is not None
		has_template = self.template is not None
		if has_text == has_template:
			raise ValueError("Provide exactly one of 'text' or 'template'")
		if has_text and self.params is not None:
			raise ValueError("'params' can only be used with 'template'")
		return self


def _error(status: int, code: str, message: str, errors: list[dict] | None = None) -> dict:
	frappe.response["http_status_code"] = status
	return {"status": "error", "code": code, "message": message, "errors": errors or []}


@route(  # nosemgrep
	"/messages/sms",
	methods=("POST",),
	status=202,
	summary="Send one SMS (a one-time code)",
	tier=TIER_MESSAGES,
	auth="api_key",
	security="FrappeTokenAuth",
)
@require_permission("OAN SMS Request", "create")
@validate_request(SmsRequest)
@api_doc(summary="Send one SMS (a one-time code)", tags=TAGS)
def send_sms(**kwargs):
	"""Send the SMS to 8028 at once and answer 202 with the message, or 200 when the same
	`Idempotency-Key` and body were already accepted (nothing is sent again). The same key with
	another body answers 409. A send 8028 did not accept answers 503 and is never repeated under
	that key: ask for a new code with a new key. The text is not stored.
	"""
	key = (frappe.get_request_header("Idempotency-Key") or "").strip()
	if not IDEMPOTENCY_KEY.fullmatch(key):
		return _error(
			422,
			"validation_failed",
			"Idempotency-Key must be 8-128 characters of letters, digits and . _ : -",
			[{"field": "header.Idempotency-Key", "code": "invalid_format" if key else "required"}],
		)
	try:
		status, payload = sms_requests.submit(key, **kwargs)
	except sms_requests.SmsRequestError as exc:
		return _error(exc.status, exc.code, exc.message, exc.errors)
	frappe.response["http_status_code"] = status
	return payload
