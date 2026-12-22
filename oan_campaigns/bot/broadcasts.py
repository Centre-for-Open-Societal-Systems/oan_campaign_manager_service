"""Telegram broadcasts for linked subscribers (DA backend -> OAN Messaging)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from typing import Any

import frappe
from frappe.utils import now_datetime
from oan_messaging_service.api import queue_telegram

from oan_campaigns.bot import crypto
from oan_campaigns.clients import SETTINGS

AREA_FIELD = {
	"region": "region_code",
	"zone": "zone_code",
	"woreda": "woreda_code",
	"kebele": "kebele_code",
}


AUDIENCE_KIND = {"farmers": "farmer", "staff": "staff"}


class BroadcastError(Exception):
	def __init__(self, status: int, code: str, message: str = ""):
		super().__init__(message or code)
		self.status = status
		self.code = code
		self.message = message or code


def bearer_authorized(auth_header: str | None, field: str = "bot_broadcast_token") -> bool:
	"""Check Authorization: Bearer <token> against a token list in OAN Campaigns Settings."""
	if not auth_header:
		return False
	scheme, _, token = auth_header.partition(" ")
	if scheme.lower() != "bearer" or not token.strip():
		return False
	expected_raw = frappe.get_cached_doc(SETTINGS).get_password(field, raise_exception=False) or ""
	tokens = [t.strip() for t in expected_raw.split(",") if t.strip()]
	return any(crypto.same_secret(token.strip(), expected) for expected in tokens)


def create_broadcast(idempotency_key: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
	"""Create or replay a Telegram broadcast to active linked subscribers."""
	canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
	req_hash = hashlib.sha256(canonical.encode()).hexdigest()

	existing = frappe.db.get_value(
		"OAN Bot Broadcast",
		{"idempotency_key": idempotency_key},
		["name", "request_hash", "state", "total_recipients", "queued_count", "failed_count"],
		as_dict=True,
	)
	if existing:
		if existing.request_hash != req_hash:
			raise BroadcastError(
				409, "idempotency_conflict", "Idempotency-Key reused with a different payload"
			)
		return 200, {
			"broadcast_id": existing.name,
			"state": existing.state,
			"total_recipients": existing.total_recipients,
			"queued_count": existing.queued_count,
			"failed_count": existing.failed_count,
		}

	area_level = (payload.get("area_level") or "kebele").lower()
	if area_level not in AREA_FIELD:
		raise BroadcastError(422, "validation_failed", f"Unsupported area_level: {area_level}")
	area_codes = [str(c) for c in (payload.get("area_codes") or []) if c]
	text_en = (payload.get("text_en") or "").strip()
	text_am = (payload.get("text_am") or "").strip()
	if not text_en and not text_am:
		raise BroadcastError(422, "validation_failed", "At least one message text is required")

	now = now_datetime()
	hours = max(1, int(payload.get("expires_in_hours") or 24))
	bid = f"BC-{uuid.uuid4().hex[:12]}"

	audience = (payload.get("audience") or "farmers").lower()
	if audience not in AUDIENCE_KIND:
		raise BroadcastError(422, "validation_failed", f"Unsupported audience: {audience}")
	filters: dict[str, Any] = {"kind": AUDIENCE_KIND[audience], "state": "active", "updates_on": 1}
	subject_ids = [str(i) for i in (payload.get("subject_ids") or []) if i]
	if subject_ids:
		filters["subject_id"] = ["in", subject_ids]
	if area_codes:
		filters[AREA_FIELD[area_level]] = ["in", area_codes]
	subs = frappe.get_all(
		"OAN Bot Subscription",
		filters=filters,
		fields=["name", "language"],
		order_by="creation asc",
	)

	doc = frappe.get_doc(
		{
			"doctype": "OAN Bot Broadcast",
			"broadcast_id": bid,
			"idempotency_key": idempotency_key,
			"request_hash": req_hash,
			"area_level": area_level,
			"area_codes": json.dumps(area_codes),
			"text_en": text_en,
			"text_am": text_am,
			"state": "pending" if subs else "done",
			"total_recipients": len(subs),
			"queued_count": 0,
			"failed_count": 0,
			"expires_at": now + timedelta(hours=hours),
		}
	).insert(ignore_permissions=True)

	for sub in subs:
		frappe.get_doc(
			{
				"doctype": "OAN Bot Broadcast Recipient",
				"broadcast": doc.name,
				"contact_ref": sub.name,
				"language": sub.language or "en",
				"state": "pending",
			}
		).insert(ignore_permissions=True)

	return 202, {
		"broadcast_id": doc.name,
		"state": doc.state,
		"total_recipients": doc.total_recipients,
		"queued_count": 0,
		"failed_count": 0,
	}


def get_progress(broadcast_id: str) -> dict[str, Any]:
	if not frappe.db.exists("OAN Bot Broadcast", broadcast_id):
		raise BroadcastError(404, "not_found")
	doc = frappe.get_doc("OAN Bot Broadcast", broadcast_id)
	return {
		"broadcast_id": doc.name,
		"state": doc.state,
		"total_recipients": int(doc.total_recipients or 0),
		"queued_count": int(doc.queued_count or 0),
		"failed_count": int(doc.failed_count or 0),
	}


def telegram_recipients(broadcast_id: str, cursor: str | None = None, limit: int = 200) -> dict[str, Any]:
	if not frappe.db.exists("OAN Bot Broadcast", broadcast_id):
		raise BroadcastError(404, "not_found")
	filters: dict[str, Any] = {"broadcast": broadcast_id}
	if cursor:
		filters["name"] = [">", cursor]
	rows = frappe.get_all(
		"OAN Bot Broadcast Recipient",
		filters=filters,
		fields=["name", "contact_ref", "state", "failure_reason", "oan_message"],
		order_by="name asc",
		limit=limit + 1,
	)
	next_cursor = rows[limit]["name"] if len(rows) > limit else None
	items = [
		{
			"contact_ref": r.contact_ref,
			"state": r.state,
			"failure_reason": r.failure_reason,
			"message_id": r.oan_message,
		}
		for r in rows[:limit]
	]
	return {"items": items, "next_cursor": next_cursor}


def dispatch_pending(batch_size: int = 200) -> int:
	"""Queue pending broadcast recipients through oan_messaging_service.api.queue_telegram."""
	now = now_datetime()
	queued_total = 0
	broadcasts = frappe.get_all(
		"OAN Bot Broadcast",
		filters={"state": ["in", ["pending", "running"]]},
		pluck="name",
		order_by="creation asc",
	)
	for bid in broadcasts:
		bc = frappe.get_doc("OAN Bot Broadcast", bid)
		if bc.expires_at and bc.expires_at <= now:
			frappe.db.set_value(
				"OAN Bot Broadcast Recipient",
				{"broadcast": bid, "state": "pending"},
				{"state": "failed", "failure_reason": "expired"},
			)
			bc.state = "expired"
			bc.failed_count = frappe.db.count(
				"OAN Bot Broadcast Recipient", {"broadcast": bid, "state": "failed"}
			)
			bc.save(ignore_permissions=True)
			continue

		if bc.state == "pending":
			bc.state = "running"
			bc.save(ignore_permissions=True)

		rows = frappe.get_all(
			"OAN Bot Broadcast Recipient",
			filters={"broadcast": bid, "state": "pending"},
			fields=["name", "contact_ref", "language"],
			order_by="name asc",
			limit=batch_size,
		)
		for row in rows:
			sub = (
				frappe.get_doc("OAN Bot Subscription", row.contact_ref)
				if frappe.db.exists("OAN Bot Subscription", row.contact_ref)
				else None
			)
			if not sub or sub.state != "active" or not sub.updates_on:
				frappe.db.set_value(
					"OAN Bot Broadcast Recipient",
					row.name,
					{"state": "failed", "failure_reason": "not_eligible"},
				)
				continue
			chat_id = sub.get_password("chat_id", raise_exception=False)
			text = (bc.text_am if row.language == "am" else bc.text_en) or bc.text_en or bc.text_am
			msg_id = queue_telegram(
				chat_id=chat_id,
				text=text,
				purpose="broadcast",
				source_reference=f"bc:{bid}:{row.name}",
				reference_doctype="OAN Bot Broadcast Recipient",
				reference_name=row.name,
				event="bot_broadcast",
				language=row.language or "en",
				expires_at=bc.expires_at,
			)
			if msg_id:
				frappe.db.set_value(
					"OAN Bot Broadcast Recipient",
					row.name,
					{"state": "queued", "oan_message": msg_id},
				)
				queued_total += 1
			else:
				frappe.db.set_value(
					"OAN Bot Broadcast Recipient",
					row.name,
					{"state": "failed", "failure_reason": "queue_rejected"},
				)

		remaining = frappe.db.count("OAN Bot Broadcast Recipient", {"broadcast": bid, "state": "pending"})
		bc.queued_count = frappe.db.count(
			"OAN Bot Broadcast Recipient", {"broadcast": bid, "state": "queued"}
		)
		bc.failed_count = frappe.db.count(
			"OAN Bot Broadcast Recipient", {"broadcast": bid, "state": "failed"}
		)
		if remaining == 0:
			bc.state = "done"
		bc.save(ignore_permissions=True)
	return queued_total


def withdraw_copies(contact_ref: str) -> None:
	"""Cancel pending broadcast copies when a subscriber turns updates off or stops."""
	frappe.db.set_value(
		"OAN Bot Broadcast Recipient",
		{"contact_ref": contact_ref, "state": "pending"},
		{"state": "cancelled", "failure_reason": "withdrawn"},
	)
