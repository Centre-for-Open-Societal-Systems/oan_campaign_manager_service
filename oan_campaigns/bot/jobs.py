"""Scheduled background jobs and retention cleanup for the Telegram bot."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import cint, now_datetime

from oan_campaigns.bot import broadcasts, conversation
from oan_campaigns.clients import SETTINGS


def run_pending() -> dict[str, int]:
	"""Scheduler job (every minute): process pending Telegram updates and broadcasts."""
	updates = conversation.process_updates()
	queued = broadcasts.dispatch_pending()
	frappe.db.commit()  # nosemgrep -- scheduled job commits its own work
	return {"updates": updates, "broadcasts_queued": queued}


def purge() -> dict[str, int]:
	"""Hourly retention cleanup for expired steps, updates, link requests, and stopped data."""
	now = now_datetime()
	settings = frappe.get_cached_doc(SETTINGS)
	retention_days = max(1, cint(settings.get("bot_retention_days")) or 90)
	update_days = max(1, cint(settings.get("bot_update_id_days")) or 30)

	# 1. Clear expired conversation steps.
	frappe.db.sql(
		"""UPDATE "tabOAN Bot Contact"
		SET step = NULL, step_data = NULL, step_expires_at = NULL
		WHERE step IS NOT NULL AND step_expires_at <= %s""",
		(now,),
	)

	# 2. Delete processed update_ids past bot_update_id_days.
	update_cutoff = now - timedelta(days=update_days)
	expired_updates = frappe.get_all(
		"OAN Bot Update",
		filters={"processed": 1, "received_at": ["<=", update_cutoff]},
		pluck="name",
	)
	for name in expired_updates:
		frappe.delete_doc("OAN Bot Update", name, ignore_permissions=True, force=True)

	# 3. Delete expired link requests & lockouts.
	expired_reqs = frappe.get_all(
		"OAN Bot Link Request",
		filters={"expires_at": ["<=", now]},
		pluck="name",
	)
	for name in expired_reqs:
		frappe.delete_doc("OAN Bot Link Request", name, ignore_permissions=True, force=True)

	expired_locks = frappe.get_all(
		"OAN Bot Link Guard",
		filters={"locked_until": ["<=", now]},
		pluck="name",
	)
	for name in expired_locks:
		frappe.delete_doc("OAN Bot Link Guard", name, ignore_permissions=True, force=True)

	# 4. Delete stopped subscriptions & contacts past retention_days.
	stop_cutoff = now - timedelta(days=retention_days)
	stopped_subs = frappe.get_all(
		"OAN Bot Subscription",
		filters={"state": ["in", ["stopped", "unreachable"]], "stopped_at": ["<=", stop_cutoff]},
		pluck="name",
	)
	for ref in stopped_subs:
		frappe.delete_doc("OAN Bot Subscription", ref, ignore_permissions=True, force=True)

	stopped_contacts = frappe.get_all(
		"OAN Bot Contact",
		filters={"stopped_at": ["<=", stop_cutoff]},
		pluck="name",
	)
	for ref in stopped_contacts:
		if not frappe.db.exists("OAN Bot Staff Link", ref) and not frappe.db.exists(
			"OAN Bot Subscription", ref
		):
			frappe.delete_doc("OAN Bot Contact", ref, ignore_permissions=True, force=True)

	frappe.db.commit()  # nosemgrep -- scheduled job commits its own work
	return {
		"updates_purged": len(expired_updates),
		"requests_purged": len(expired_reqs),
		"subscriptions_purged": len(stopped_subs),
	}
