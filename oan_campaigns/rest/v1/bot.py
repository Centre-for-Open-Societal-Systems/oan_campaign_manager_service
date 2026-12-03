"""Telegram bot webhook and broadcast endpoints (/api/v1/telegram/webhook, /api/v1/bot/broadcasts)."""

from __future__ import annotations

import json

import frappe
from oan_auth_service.api.responses import error_response
from werkzeug.wrappers import Response

from oan_campaigns.bot import broadcasts, conversation, crypto
from oan_campaigns.clients import SETTINGS
from oan_campaigns.rest.v1._common import TIER_PUBLIC, route

TAGS = ["Bot"]
MAX_BODY_BYTES = 256 * 1024


def _json_response(payload: dict, status: int = 200) -> Response:
	return Response(json.dumps(payload), status=status, mimetype="application/json")


def _require_broadcast_bearer() -> Response | None:
	if not broadcasts.bearer_authorized(frappe.get_request_header("Authorization")):
		return error_response(message="Unauthenticated", code="AUTHENTICATION_ERROR", status=401)
	return None


@route(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	"/telegram/webhook",
	methods=("POST",),
	allow_guest=True,
	summary="Telegram Bot API webhook",
	tier=TIER_PUBLIC,
)
def telegram_webhook():
	"""Receive one Telegram Bot API update (verified by X-Telegram-Bot-Api-Secret-Token)."""
	expected = frappe.get_cached_doc(SETTINGS).get_password("telegram_webhook_secret", raise_exception=False)
	given = frappe.get_request_header("X-Telegram-Bot-Api-Secret-Token")
	if not crypto.same_secret(given, expected):
		return _json_response({"ok": False}, status=401)

	raw = frappe.request.get_data() or b""
	if len(raw) > MAX_BODY_BYTES:
		return _json_response({"ok": False}, status=413)
	try:
		update = json.loads(raw)
	except ValueError:
		return _json_response({"ok": False}, status=400)

	try:
		outcome = conversation.receive_webhook(update)
		frappe.db.commit()  # nosemgrep -- persist update before returning 200 to Telegram
	except Exception:
		frappe.db.rollback()
		return _json_response({"ok": False}, status=503)

	if outcome == "invalid":
		return _json_response({"ok": False}, status=400)
	return _json_response({"ok": True}, status=200)


@route(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	"/bot/broadcasts",
	methods=("POST",),
	allow_guest=True,
	summary="Create a Telegram broadcast to linked subscribers",
	tier=TIER_PUBLIC,
)
def create_broadcast():
	if err := _require_broadcast_bearer():
		return err
	key = (frappe.get_request_header("Idempotency-Key") or "").strip()
	if not key or len(key) > 128:
		return error_response(message="Idempotency-Key header is required", code="VALIDATION_ERROR", status=422)
	raw = frappe.request.get_data() or b""
	if len(raw) > MAX_BODY_BYTES:
		return error_response(message="Payload too large", code="VALIDATION_ERROR", status=413)
	try:
		body = json.loads(raw)
		if not isinstance(body, dict):
			raise ValueError
	except ValueError:
		return error_response(message="Invalid JSON body", code="VALIDATION_ERROR", status=422)
	try:
		status, out = broadcasts.create_broadcast(key, body)
		frappe.db.commit()  # nosemgrep -- commit broadcast before returning 202
	except broadcasts.BroadcastError as exc:
		return error_response(message=exc.message, code=exc.code.upper(), status=exc.status)
	return _json_response(out, status=status)


@route(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	"/bot/broadcasts/<broadcast_id>",
	methods=("GET",),
	allow_guest=True,
	summary="Get Telegram broadcast progress",
	tier=TIER_PUBLIC,
)
def get_broadcast(broadcast_id: str):
	if err := _require_broadcast_bearer():
		return err
	try:
		return _json_response(broadcasts.get_progress(broadcast_id), status=200)
	except broadcasts.BroadcastError as exc:
		return error_response(message=exc.message, code=exc.code.upper(), status=exc.status)


@route(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	"/bot/broadcasts/<broadcast_id>/telegram-recipients",
	methods=("GET",),
	allow_guest=True,
	summary="List Telegram broadcast recipients",
	tier=TIER_PUBLIC,
)
def get_broadcast_recipients(broadcast_id: str):
	if err := _require_broadcast_bearer():
		return err
	cursor = frappe.request.args.get("cursor")
	try:
		return _json_response(broadcasts.telegram_recipients(broadcast_id, cursor=cursor), status=200)
	except broadcasts.BroadcastError as exc:
		return error_response(message=exc.message, code=exc.code.upper(), status=exc.status)
