"""Cryptographic helpers for Telegram bot contact references and phone fingerprints."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

import frappe

from oan_campaigns.clients import SETTINGS


def _key_bytes() -> bytes:
	"""Return the HMAC key bytes from OAN Campaigns Settings, generating one if absent."""
	settings = frappe.get_cached_doc(SETTINGS)
	raw = settings.get_password("bot_contact_ref_key", raise_exception=False)
	if not raw:
		generated = base64.b64encode(os.urandom(32)).decode("ascii")
		settings.db_set("bot_contact_ref_key", generated)
		frappe.db.commit()  # nosemgrep -- persist auto-generated key once
		raw = generated
	try:
		decoded = base64.b64decode(raw, validate=True)
		if len(decoded) >= 16:
			return decoded
	except Exception:
		pass
	return raw.encode("utf-8")


def contact_ref(chat_id: int) -> str:
	"""Stable HMAC-SHA256 hex reference for a Telegram chat id (never logs raw chat_id)."""
	return hmac.new(_key_bytes(), f"chat:{int(chat_id)}".encode(), hashlib.sha256).hexdigest()


def phone_fingerprint(e164: str) -> str:
	"""HMAC-SHA256 hex fingerprint of a normalized phone number."""
	return hmac.new(_key_bytes(), f"phone:{e164}".encode(), hashlib.sha256).hexdigest()


def code_fingerprint(link_request_id: str, code: str) -> str:
	"""HMAC-SHA256 hex of a one-time linking code, bound to its link request."""
	return hmac.new(_key_bytes(), f"otp:{link_request_id}:{code}".encode(), hashlib.sha256).hexdigest()


def sms_request_fingerprint(canonical_body: str) -> str:
	"""HMAC-SHA256 hex of an SMS request body. Keyed, so a stored value cannot be matched to a
	phone number and a short code by trying them all."""
	return hmac.new(_key_bytes(), f"sms-request:{canonical_body}".encode(), hashlib.sha256).hexdigest()


def masked_last_two(phone: str) -> str:
	"""Return only the last two digits for user-facing SMS confirmation."""
	digits = "".join(ch for ch in str(phone) if ch.isdigit())
	return f"••{digits[-2:]}" if len(digits) >= 2 else "••"


def same_secret(given: str | None, expected: str | None) -> bool:
	"""Constant-time comparison for webhook secrets and bearer tokens."""
	if not given or not expected:
		return False
	return hmac.compare_digest(given, expected)
