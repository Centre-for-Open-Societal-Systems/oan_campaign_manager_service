"""The Telegram chat links, for the messaging app on other sites to send by phone number.

Each row is the phone fingerprint (HMAC, never the number), the chat id and whether the person can be
messaged. Pages follow ``modified``, so a consumer pulls what changed since its last cursor; walking
the pages from the start gives the full set, which lets it drop links that no longer exist.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import frappe
from frappe.utils import get_datetime
from frappe.utils.password import get_decrypted_password

from oan_campaigns.bot import broadcasts

DOCTYPE = "OAN Bot Subscription"
TOKEN_FIELD = "bot_link_export_token"
DEFAULT_LIMIT = 500
MAX_LIMIT = 1000


class ExportError(Exception):
	def __init__(self, status: int, code: str, message: str):
		super().__init__(message)
		self.status = status
		self.code = code
		self.message = message


def authorized(auth_header: str | None) -> bool:
	return broadcasts.bearer_authorized(auth_header, TOKEN_FIELD)


def _parse_cursor(cursor: str | None) -> tuple[datetime, str] | None:
	if not cursor:
		return None
	moment, sep, name = cursor.partition("|")
	try:
		if not sep or not name:
			raise ValueError
		return get_datetime(moment), name
	except Exception:
		raise ExportError(422, "validation_error", "cursor is not valid") from None


def _limit(value: Any) -> int:
	try:
		limit = int(value) if value not in (None, "") else DEFAULT_LIMIT
	except (TypeError, ValueError):
		raise ExportError(422, "validation_error", "limit must be a number") from None
	return min(max(limit, 1), MAX_LIMIT)


def page(cursor: str | None = None, limit: Any = None) -> dict[str, Any]:
	"""Up to ``limit`` links changed after ``cursor``, oldest first."""
	after = _parse_cursor(cursor)
	limit = _limit(limit)
	sub = frappe.qb.DocType(DOCTYPE)
	query = (
		frappe.qb.from_(sub)
		.select(sub.name, sub.modified, sub.registered_phone_fp, sub.kind, sub.state, sub.updates_on)
		.where(sub.registered_phone_fp.isnotnull() & (sub.registered_phone_fp != ""))
		.orderby(sub.modified)
		.orderby(sub.name)
		.limit(limit)
	)
	if after:
		query = query.where((sub.modified > after[0]) | ((sub.modified == after[0]) & (sub.name > after[1])))
	rows = query.run(as_dict=True)
	items = []
	for row in rows:
		chat_id = get_decrypted_password(DOCTYPE, row.name, "chat_id", raise_exception=False)
		if not chat_id:
			continue
		items.append(
			{
				"phone_fp": row.registered_phone_fp,
				"chat_id": chat_id,
				"kind": row.kind,
				"deliverable": row.state == "active" and bool(row.updates_on),
				"updated_at": row.modified.isoformat(sep=" "),
			}
		)
	last = rows[-1] if rows else None
	return {
		"items": items,
		"next_cursor": f"{last.modified.isoformat(sep=' ')}|{last.name}" if last else cursor,
		"has_more": len(rows) == limit,
	}
