"""Telegram webhook receiver and conversation state machine."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

import frappe
from frappe.utils import cint, get_datetime, now_datetime
from oan_messaging_service.api import queue_telegram

from oan_campaigns.bot import broadcasts, crypto, linking, texts
from oan_campaigns.clients import SETTINGS, UpstreamError

MAX_TEXT = 4096
MAX_ATTEMPTS = 5
ID_RE = re.compile(r"^[A-Za-z0-9-]{4,32}$")
OTP_CODE_RE = re.compile(r"^[0-9]{4,8}$")
LINK_NS = uuid.UUID("6f1d8c3e-4b2a-4e0f-9c71-0a3b5d7e9f11")

STEP_LANGUAGE = "language"
STEP_FARMER_ID = "farmer_id"
STEP_CONTACT = "contact"
STEP_CODE = "code"
STEP_STAFF = "staff_code"


def minimal_update(update: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
	"""Extract minimal fields from a private-chat message update, else None."""
	if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
		return None
	message = update.get("message")
	if not isinstance(message, dict):
		return None
	chat = message.get("chat")
	sender = message.get("from")
	if not isinstance(chat, dict) or chat.get("type") != "private" or not isinstance(sender, dict):
		return None
	chat_id, from_id = chat.get("id"), sender.get("id")
	if not isinstance(chat_id, int) or not isinstance(from_id, int) or sender.get("is_bot"):
		return None
	out: dict[str, Any] = {"chat_id": chat_id, "from_id": from_id}
	text = message.get("text")
	if isinstance(text, str):
		out["text"] = text[:MAX_TEXT]
	contact = message.get("contact")
	if isinstance(contact, dict) and isinstance(contact.get("phone_number"), str):
		user_id = contact.get("user_id")
		out["contact"] = {
			"user_id": user_id if isinstance(user_id, int) else None,
			"phone_number": contact["phone_number"][:32],
		}
	return int(update["update_id"]), out


def receive_webhook(update: Any, enqueue: bool = True) -> str:
	"""Validate, deduplicate, and store an inbound Telegram update."""
	if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
		return "invalid"
	found = minimal_update(update)
	if found is None:
		return "ignored"
	update_id, fields = found
	uid_str = str(update_id)
	if frappe.db.exists("OAN Bot Update", uid_str):
		return "repeat"

	ref = crypto.contact_ref(fields["chat_id"])
	doc = frappe.get_doc(
		{
			"doctype": "OAN Bot Update",
			"update_id": uid_str,
			"contact_ref": ref,
			"body": json.dumps(fields, separators=(",", ":")),
			"attempts": 0,
			"processed": 0,
			"received_at": now_datetime(),
		}
	)
	try:
		doc.insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		return "repeat"

	frappe.logger("oan_campaigns").info("telegram update stored contact_ref=%s", ref)
	if enqueue:
		frappe.enqueue("oan_campaigns.bot.conversation.process_updates", queue="short")
	return "stored"


def process_updates(limit: int = 200) -> int:
	"""Process pending updates in update_id order per chat."""
	rows = frappe.get_all(
		"OAN Bot Update",
		filters={"processed": 0},
		fields=["name", "contact_ref", "attempts"],
		order_by="received_at asc, name asc",
		limit=limit,
	)
	waiting: set[str] = set()
	handled = 0
	for row in rows:
		ref = row.contact_ref
		if ref in waiting:
			continue
		doc = frappe.get_doc("OAN Bot Update", row.name)
		if doc.processed:
			continue
		try:
			raw = doc.get_password("body", raise_exception=False)
			msg = json.loads(raw) if raw else {}
			handle_update(ref, int(doc.update_id), msg)
			doc.processed = 1
			doc.body = None
			doc.save(ignore_permissions=True)
			frappe.db.commit()  # nosemgrep -- commit one handled update atomically
			handled += 1
		except Exception as exc:
			frappe.db.rollback()
			waiting.add(ref)
			attempts = cint(doc.attempts) + 1
			if attempts >= MAX_ATTEMPTS:
				doc.processed = 1
				doc.body = None
			doc.attempts = attempts
			doc.save(ignore_permissions=True)
			frappe.db.commit()  # nosemgrep -- record attempt count
			frappe.logger("oan_campaigns").error(
				"telegram update failed contact_ref=%s error_type=%s", ref, type(exc).__name__
			)
	return handled


class _Turn:
	def __init__(self, ref: str, chat_id: int, now: datetime, contact_doc):
		self.ref = ref
		self.chat_id = chat_id
		self.now = now
		self.contact = contact_doc
		lang = contact_doc.language if contact_doc else None
		self.language = lang if lang in texts.LANGUAGES else texts.DEFAULT_LANGUAGE
		self.settings = frappe.get_cached_doc(SETTINGS)

	def keyboard(self, *rows: list[str], contact_button: str | None = None) -> dict[str, Any]:
		out: list[list[dict[str, Any]]] = []
		for row in rows:
			buttons = []
			for key in row:
				btn: dict[str, Any] = {"text": texts.render(key, self.language)}
				if key == contact_button:
					btn["request_contact"] = True
				buttons.append(btn)
			out.append(buttons)
		return {"keyboard": out, "one_time": True, "resize": True}

	def main_menu(self) -> dict[str, Any]:
		return self.keyboard(
			[texts.BTN_LINK_FARMER_ID, texts.BTN_STAFF],
			[texts.BTN_UPDATES_TOGGLE, texts.BTN_STOP_UPDATES],
		)

	def share_contact(self) -> dict[str, Any]:
		return self.keyboard(
			[texts.BTN_SHARE_PHONE],
			[texts.BTN_MAIN_MENU],
			contact_button=texts.BTN_SHARE_PHONE,
		)

	def back(self) -> dict[str, Any]:
		return self.keyboard([texts.BTN_MAIN_MENU])

	def reply(
		self,
		key: str,
		params: dict[str, Any] | None = None,
		markup: dict[str, Any] | None = None,
	) -> None:
		body = texts.render(key, self.language, params)
		expires_at = self.now + timedelta(minutes=30)
		queue_telegram(
			chat_id=str(self.chat_id),
			text=body,
			purpose="transactional",
			source_reference=f"bot:{self.ref}:{uuid.uuid4().hex[:8]}",
			reference_doctype="OAN Bot Contact",
			reference_name=self.ref,
			event="bot_reply",
			language=self.language,
			expires_at=expires_at,
			reply_markup=markup,
		)

	def set_step(self, step: str, data: dict[str, Any] | None = None) -> None:
		mins = max(1, cint(self.settings.get("bot_conversation_minutes")) or 30)
		self.contact.step = step
		self.contact.step_data = json.dumps(data) if data is not None else None
		self.contact.step_expires_at = self.now + timedelta(minutes=mins)
		self.contact.save(ignore_permissions=True)

	def clear_step(self) -> None:
		if self.contact.step or self.contact.step_data or self.contact.step_expires_at:
			self.contact.step = None
			self.contact.step_data = None
			self.contact.step_expires_at = None
			self.contact.save(ignore_permissions=True)


def _get_or_create_contact(ref: str):
	if frappe.db.exists("OAN Bot Contact", ref):
		return frappe.get_doc("OAN Bot Contact", ref)
	doc = frappe.new_doc("OAN Bot Contact")
	doc.contact_ref = ref
	doc.language = texts.DEFAULT_LANGUAGE
	doc.insert(ignore_permissions=True)
	return doc


def _seen_alive(ref: str, now: datetime) -> None:
	if not frappe.db.exists("OAN Bot Subscription", ref):
		return
	sub = frappe.get_doc("OAN Bot Subscription", ref)
	if sub.state == "unreachable":
		sub.state = "active"
		sub.stopped_at = None
	sub.last_activity_at = now
	sub.save(ignore_permissions=True)


def handle_update(ref: str, update_id: int, msg: dict[str, Any], now: datetime | None = None) -> None:
	"""Run one turn of the Telegram conversation."""
	now = now or now_datetime()
	chat_id = int(msg["chat_id"])
	contact = _get_or_create_contact(ref)
	t = _Turn(ref, chat_id, now, contact)

	expired = bool(contact.step and contact.step_expires_at and get_datetime(contact.step_expires_at) <= now)
	if expired:
		t.clear_step()
	_seen_alive(ref, now)

	text = (msg.get("text") or "").strip()
	command = text.split()[0].lower().split("@")[0] if text.startswith("/") else None
	step = contact.step

	if command == "/start":
		contact.stopped_at = None
		t.set_step(STEP_LANGUAGE)
		t.reply(texts.ONBOARDING_CHOOSE_LANGUAGE, markup=t.keyboard([texts.BTN_LANG_EN, texts.BTN_LANG_AM]))
	elif command == "/stop" or text in texts.labels(texts.BTN_STOP_UPDATES):
		_stop(t)
	elif command == "/menu" or text in texts.labels(texts.BTN_MAIN_MENU):
		t.clear_step()
		t.reply(texts.MENU_MAIN, markup=t.main_menu())
	elif step == STEP_LANGUAGE and text in (
		texts.labels(texts.BTN_LANG_EN) | texts.labels(texts.BTN_LANG_AM)
	):
		_set_language(t, "en" if text in texts.labels(texts.BTN_LANG_EN) else "am")
	elif text in texts.labels(texts.BTN_LINK_FARMER_ID):
		t.set_step(STEP_FARMER_ID)
		t.reply(texts.LINK_ASK_FARMER_ID, markup=t.back())
	elif text in texts.labels(texts.BTN_STAFF):
		t.set_step(STEP_STAFF)
		t.reply(texts.STAFF_ASK_ID, markup=t.back())
	elif text in texts.labels(texts.BTN_UPDATES_TOGGLE):
		_toggle_updates(t)
	elif step == STEP_LANGUAGE:
		t.reply(texts.ONBOARDING_CHOOSE_LANGUAGE, markup=t.keyboard([texts.BTN_LANG_EN, texts.BTN_LANG_AM]))
	elif step in (STEP_FARMER_ID, STEP_CONTACT, STEP_CODE):
		raw_data = contact.get_password("step_data", raise_exception=False)
		data = json.loads(raw_data) if raw_data else {}
		_link_step(t, step, data, msg, text, update_id)
	elif step == STEP_STAFF:
		_staff_step(t, text, update_id)
	elif expired:
		t.reply(texts.COMMON_SESSION_EXPIRED, markup=t.main_menu())
	else:
		t.reply(texts.COMMON_NOT_READ, markup=t.main_menu())


def _set_language(t: _Turn, language: str) -> None:
	t.contact.language = language
	t.language = language
	t.clear_step()
	if frappe.db.exists("OAN Bot Subscription", t.ref):
		frappe.db.set_value("OAN Bot Subscription", t.ref, "language", language)
	retention_days = max(1, cint(t.settings.get("bot_retention_days")) or 90)
	log_days = max(1, cint(t.settings.get("bot_update_id_days")) or 30)
	t.reply(
		texts.ONBOARDING_PRIVACY_NOTICE,
		{"retention_days": retention_days, "log_days": log_days},
		markup=t.main_menu(),
	)


def _toggle_updates(t: _Turn) -> None:
	t.clear_step()
	if frappe.db.get_value("OAN Bot Subscription", t.ref, "kind") != "farmer":
		t.reply(texts.LINK_INVITE, markup=t.main_menu())
		return
	sub = frappe.get_doc("OAN Bot Subscription", t.ref)
	if sub.updates_on and sub.state == "active":
		sub.updates_on = 0
		sub.save(ignore_permissions=True)
		broadcasts.withdraw_copies(t.ref)
		t.reply(texts.UPDATES_OFF, markup=t.main_menu())
		return
	sub.updates_on = 1
	sub.state = "active"
	sub.stopped_at = None
	sub.last_activity_at = t.now
	sub.save(ignore_permissions=True)
	if t.contact.stopped_at:
		t.contact.stopped_at = None
		t.contact.save(ignore_permissions=True)
	t.reply(texts.UPDATES_ON, markup=t.main_menu())


def _stop(t: _Turn) -> None:
	t.clear_step()
	kind = frappe.db.get_value("OAN Bot Subscription", t.ref, "kind")
	has_sub = kind == "farmer"
	has_staff = kind == "staff"
	if has_sub:
		sub = frappe.get_doc("OAN Bot Subscription", t.ref)
		sub.updates_on = 0
		if sub.state != "stopped":
			sub.state = "stopped"
			sub.stopped_at = t.now
		sub.save(ignore_permissions=True)
		broadcasts.withdraw_copies(t.ref)
	if has_sub or not has_staff:
		if not has_sub and not t.contact.stopped_at:
			t.contact.stopped_at = t.now
			t.contact.save(ignore_permissions=True)
		retention_days = max(1, cint(t.settings.get("bot_retention_days")) or 90)
		t.reply(
			texts.STOP_UPDATES_STOPPED,
			{"retention_days": retention_days},
			markup={"remove_keyboard": True} if not has_staff else None,
		)
	if has_staff:
		t.reply(texts.STOP_STAFF, markup=t.main_menu())


def _log_unavailable(t: _Turn, exc: UpstreamError) -> None:
	"""Name the upstream reason (a code such as ``http_503`` or ``sms_not_sent``; never personal data)."""
	frappe.log_error(f"Bot link unavailable: {exc}", f"contact_ref={t.ref} reason={exc}")


def _link_step(
	t: _Turn, step: str, data: dict[str, Any], msg: dict[str, Any], text: str, update_id: int
) -> None:
	if step == STEP_FARMER_ID:
		if not ID_RE.match(text):
			t.clear_step()
			t.reply(texts.LINK_NOT_FOUND, markup=t.main_menu())
			return
		t.set_step(STEP_CONTACT, {"farmer_id": text})
		t.reply(texts.LINK_ASK_CONTACT, markup=t.share_contact())
		return

	if step == STEP_CONTACT:
		shared = msg.get("contact")
		if not isinstance(shared, dict):
			t.reply(texts.LINK_ASK_CONTACT, markup=t.share_contact())
			return
		try:
			out = linking.farmer_start(
				t.ref,
				t.now,
				sender_id=int(msg["from_id"]),
				farmer_id=str(data.get("farmer_id") or ""),
				shared_user_id=int(shared["user_id"]) if shared.get("user_id") is not None else -1,
				shared_phone=str(shared.get("phone_number") or ""),
				link_request_id=str(uuid.uuid5(LINK_NS, f"{t.ref}:{update_id}")),
				language=t.language,
			)
		except UpstreamError as exc:
			_log_unavailable(t, exc)
			key = texts.LINK_CODE_NOT_SENT if str(exc) == "sms_not_sent" else texts.COMMON_UNAVAILABLE
			t.reply(key, markup=t.share_contact())
			return
		if out["result"] == "code_sent":
			t.set_step(STEP_CODE, {"link_request_id": out["link_request_id"]})
			t.reply(out["text_key"], out["params"], markup=t.back())
		elif out["result"] == "not_own_contact":
			t.reply(out["text_key"], markup=t.share_contact())
		else:
			t.clear_step()
			t.reply(out["text_key"], markup=t.main_menu())
		return

	if not OTP_CODE_RE.match(text):
		t.reply(texts.LINK_CODE_INVALID, markup=t.back())
		return
	try:
		out = linking.verify_link(
			t.ref,
			t.now,
			chat_id=t.chat_id,
			link_request_id=str(data.get("link_request_id") or ""),
			code=text,
			language=t.language,
		)
	except UpstreamError as exc:
		_log_unavailable(t, exc)
		t.reply(texts.COMMON_UNAVAILABLE, markup=t.back())
		return
	if out["result"] == "invalid":
		t.reply(out["text_key"], markup=t.back())
		return
	t.clear_step()
	if out["result"] == "linked" and t.contact.stopped_at:
		t.contact.stopped_at = None
		t.contact.save(ignore_permissions=True)
	t.reply(out["text_key"], out.get("params"), markup=t.main_menu())


def _staff_step(t: _Turn, text: str, update_id: int) -> None:
	if not ID_RE.match(text):
		t.clear_step()
		t.reply(texts.STAFF_NOT_FOUND, markup=t.main_menu())
		return
	try:
		out = linking.start_link(
			"staff",
			t.ref,
			t.now,
			subject_id=text,
			link_request_id=str(uuid.uuid5(LINK_NS, f"{t.ref}:{update_id}")),
			language=t.language,
		)
	except UpstreamError as exc:
		_log_unavailable(t, exc)
		key = texts.STAFF_CODE_NOT_SENT if str(exc) == "sms_not_sent" else texts.COMMON_UNAVAILABLE
		t.reply(key, markup=t.back())
		return
	if out["result"] == "code_sent":
		t.set_step(STEP_CODE, {"link_request_id": out["link_request_id"]})
		t.reply(out["text_key"], out["params"], markup=t.back())
		return
	t.clear_step()
	t.reply(out["text_key"], markup=t.main_menu())
