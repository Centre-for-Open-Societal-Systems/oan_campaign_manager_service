"""One-time linking codes: made and checked here, delivered through oan_messaging_service."""

from __future__ import annotations

import secrets

from oan_campaigns.bot import crypto
from oan_campaigns.clients import UpstreamError

CODE_DIGITS = 6


def new_code() -> str:
	return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def code_hash(link_request_id: str, code: str) -> str:
	return crypto.code_fingerprint(link_request_id, code)


def matches(link_request_id: str, code: str, expected_hash: str) -> bool:
	return crypto.same_secret(code_hash(link_request_id, code), expected_hash)


def deliver(phone: str, text: str) -> None:
	"""Send at once and store nothing; the transport (direct or bucket) is the messaging app's choice."""
	from oan_messaging_service.sms_hook import SmsNotSent, send_sms

	try:
		send_sms(phone, text)
	except SmsNotSent as exc:
		raise UpstreamError("sms_not_sent") from exc
