"""Telegram bot webhook and broadcast endpoints (/api/v1/telegram/webhook, /api/v1/bot/broadcasts)."""

from __future__ import annotations

import json

import frappe
from oan_auth_service.api.utils import (
	api_doc,
	handle_api_errors,
	require_permission,
	success_response,
	validate_request,
)
from pydantic import Field
from werkzeug.wrappers import Response

from oan_campaigns.bot import broadcasts, conversation, crypto, link_export
from oan_campaigns.clients import SETTINGS
from oan_campaigns.rest.v1._common import TIER_LINKS, TIER_PUBLIC, Body, route

TAGS = ["Bot"]
MAX_BODY_BYTES = 256 * 1024


def _json_response(payload: dict, status: int = 200) -> Response:
	return Response(json.dumps(payload), status=status, mimetype="application/json")


def _error_response(message: str, code: str, status: int) -> Response:
	return _json_response({"status": "error", "code": code, "message": message}, status=status)


def _require_broadcast_bearer() -> Response | None:
	if not broadcasts.bearer_authorized(frappe.get_request_header("Authorization")):
		return _error_response("Unauthenticated", "AUTHENTICATION_ERROR", 401)
	return None


@route(  # nosemgrep
	"/telegram/webhook",
	methods=("POST",),
	allow_guest=True,
	summary="Telegram Bot API webhook",
	tier=TIER_PUBLIC,
)
@api_doc(summary="Telegram Bot API webhook", tags=TAGS)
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


@route(  # nosemgrep
	"/bot/broadcasts",
	methods=("POST",),
	allow_guest=True,
	summary="Create a Telegram broadcast to linked subscribers",
	tier=TIER_PUBLIC,
)
@api_doc(summary="Create a Telegram broadcast", tags=TAGS)
def create_broadcast():
	if err := _require_broadcast_bearer():
		return err
	key = (frappe.get_request_header("Idempotency-Key") or "").strip()
	if not key or len(key) > 128:
		return _error_response("Idempotency-Key header is required", "VALIDATION_ERROR", 422)
	raw = frappe.request.get_data() or b""
	if len(raw) > MAX_BODY_BYTES:
		return _error_response("Payload too large", "VALIDATION_ERROR", 413)
	try:
		body = json.loads(raw)
		if not isinstance(body, dict):
			raise ValueError
	except ValueError:
		return _error_response("Invalid JSON body", "VALIDATION_ERROR", 422)
	try:
		status, out = broadcasts.create_broadcast(key, body)
		frappe.db.commit()  # nosemgrep -- commit broadcast before returning 202
	except broadcasts.BroadcastError as exc:
		return _error_response(exc.message, exc.code.upper(), exc.status)
	return _json_response(out, status=status)


@route(  # nosemgrep
	"/bot/broadcasts/<broadcast_id>",
	methods=("GET",),
	allow_guest=True,
	summary="Get Telegram broadcast progress",
	tier=TIER_PUBLIC,
)
@api_doc(summary="Get Telegram broadcast progress", tags=TAGS)
def get_broadcast(broadcast_id: str):
	if err := _require_broadcast_bearer():
		return err
	try:
		return _json_response(broadcasts.get_progress(broadcast_id), status=200)
	except broadcasts.BroadcastError as exc:
		return _error_response(exc.message, exc.code.upper(), exc.status)


@route(  # nosemgrep
	"/bot/broadcasts/<broadcast_id>/telegram-recipients",
	methods=("GET",),
	allow_guest=True,
	summary="List Telegram broadcast recipients",
	tier=TIER_PUBLIC,
)
@api_doc(summary="List Telegram broadcast recipients", tags=TAGS)
def get_broadcast_recipients(broadcast_id: str):
	if err := _require_broadcast_bearer():
		return err
	cursor = frappe.request.args.get("cursor")
	try:
		return _json_response(broadcasts.telegram_recipients(broadcast_id, cursor=cursor), status=200)
	except broadcasts.BroadcastError as exc:
		return _error_response(exc.message, exc.code.upper(), exc.status)


class ChatLinksQuery(Body):
	cursor: str | None = None
	limit: int = Field(link_export.DEFAULT_LIMIT, ge=1, le=link_export.MAX_LIMIT)


@route(
	"/bot/chat-links",
	methods=("GET",),
	summary="Page through the linked Telegram chats by phone fingerprint",
	tier=TIER_LINKS,
	auth="api_key",
	security="FrappeTokenAuth",
)
@handle_api_errors
@require_permission("OAN Bot Subscription", "read")
@validate_request(ChatLinksQuery)
@api_doc(
	summary="List Telegram chat links for the messaging app",
	description="Called by the messaging app of a sending site as a Frappe API user with the "
	+ "Chat Link Reader role. Oldest change first after `cursor`; walk from the start for the full set.",
	tags=TAGS,
)
def list_chat_links(**kwargs):
	query = ChatLinksQuery(**kwargs)
	frappe.local.response_headers.set("Cache-Control", "no-store")  # chat ids
	return success_response(data=link_export.page(query.cursor, query.limit))
