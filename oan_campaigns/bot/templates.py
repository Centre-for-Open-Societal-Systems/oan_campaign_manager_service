"""Bot wording stored in the database, the same way Grievance notifications are.

Each text key has a core Notification record (the English, editable in Desk) whose message marks the
wording with ``_()`` under a per-key context; the Amharic is a core Translation record with that context.
The English is the translation key, so change the Translation's source text along with it.

``texts.TEXTS`` seeds the records and is the fallback when one is missing, disabled or broken.
"""

from typing import Any

import frappe
from frappe.translate import print_language

from oan_campaigns.bot import texts

PREFIX = "Campaigns Bot: "
# Draft marker of an Amharic text nobody has written yet; never stored or sent.
PENDING = "[am] "


def context_of(key: str) -> str:
	return f"campaigns.bot.{key}"


def default(key: str, language: str) -> str:
	text = texts.TEXTS[key][language]
	return texts.TEXTS[key][texts.DEFAULT_LANGUAGE] if text.startswith(PENDING) else text


def stored(key: str, language: str, params: dict[str, Any] | None = None) -> str:
	"""The wording of ``key`` from its records, with ``params`` filled in."""
	message = frappe.db.get_value("Notification", {"name": PREFIX + key, "enabled": 1}, "message")
	if message:
		# print_language does not restore the language on an exception, so catch inside it.
		with print_language(language):
			try:
				# nosemgrep: frappe-semgrep-rules.rules.security.frappe-ssti -- System Manager wording
				text = frappe.render_template(message, {}).strip()
				if text:
					return text.format(**params) if params else text
			except Exception:
				frappe.log_error(f"Bot template not rendered: {key}")
	text = default(key, language)
	return text.format(**params) if params else text


def ensure_templates() -> None:
	"""Create the records that are missing. Never overwrites edited wording."""
	for key, wording in texts.TEXTS.items():
		name = PREFIX + key
		if frappe.db.exists("Notification", name):
			continue
		english, amharic = wording["en"], wording["am"]
		context = context_of(key)
		frappe.get_doc(
			{
				"doctype": "Notification",
				"name": name,
				"subject": name,
				"document_type": "OAN Bot Contact",
				"event": "Method",
				"method": key,
				"channel": "SMS" if key == texts.LINK_SMS_OTP else "System Notification",
				"enabled": 1,
				"message": f"{{{{ _({english!r}, context={context!r}) }}}}",
			}
		).insert(ignore_permissions=True)
		if amharic.startswith(PENDING) or amharic == english:
			continue
		if not frappe.db.exists("Translation", {"language": "am", "context": context}):
			frappe.get_doc(
				{
					"doctype": "Translation",
					"language": "am",
					"source_text": english,
					"context": context,
					"translated_text": amharic,
				}
			).insert(ignore_permissions=True)
