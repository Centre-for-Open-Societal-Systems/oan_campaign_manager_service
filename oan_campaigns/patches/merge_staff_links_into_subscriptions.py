import frappe


def execute():
	"""Farmers and staff share one OAN Bot Subscription keyed by ``subject_id``.

	The old staff links kept no chat id, so they cannot be carried over: those staff link once more.
	"""
	if frappe.db.has_column("OAN Bot Subscription", "farmer_id"):
		frappe.db.sql(
			"update `tabOAN Bot Subscription` set subject_id = farmer_id where ifnull(subject_id, '') = ''"
		)
	if frappe.db.has_column("OAN Bot Link Request", "farmer_id"):
		frappe.db.sql(
			"update `tabOAN Bot Link Request` set subject_id = farmer_id where ifnull(subject_id, '') = ''"
		)
	if frappe.db.has_column("OAN Bot Link Request", "da_ref"):
		frappe.db.sql(
			"update `tabOAN Bot Link Request` set subject_id = da_ref where ifnull(subject_id, '') = ''"
		)
	frappe.db.sql("update `tabOAN Bot Subscription` set kind = 'farmer' where ifnull(kind, '') = ''")
	if frappe.db.exists("DocType", "OAN Bot Staff Link"):
		frappe.delete_doc("DocType", "OAN Bot Staff Link", force=True, ignore_missing=True)
