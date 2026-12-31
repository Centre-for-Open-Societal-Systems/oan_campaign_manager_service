"""SMS templates stored in core Notification records and rendered for POST /api/v1/messages/sms.

Each template key has a core Notification record named ``OAN SMS: <key>`` (editable in Desk by
any role permitted by Notification's DocPerm). The message may be wrapped in ``{{ _('...', context=...) }}``
for translation support (matching ``oan_campaigns.bot.templates``) or written as plain text with
``{placeholder}`` markers.

``TEMPLATES`` seeds the default records on install and migrate without overwriting edits.
"""

from __future__ import annotations

import string
from typing import Any

import frappe
from frappe.translate import print_language
from oan_messaging_service.sms import fits_one_sms

PREFIX = "OAN SMS: "
DEFAULT_LANGUAGE = "en"

CONSENT_OTP = "consent_otp"
CONSENT_OTP_SHORT = "consent_otp_short"

TEMPLATES: dict[str, dict[str, Any]] = {
	CONSENT_OTP: {
		"text": (
			"OAN: {code} is your code to allow {partner} to use your registry data. "
			"It expires in {minutes} minutes. Never share this code."
		),
		"fallback": CONSENT_OTP_SHORT,
	},
	CONSENT_OTP_SHORT: {
		"text": ("OAN: {code} is your consent code. It expires in {minutes} minutes. Never share this code."),
		"fallback": None,
	},
}


class TemplateError(Exception):
	"""Raised when a template cannot be loaded, validated or rendered."""

	def __init__(self, code: str, message: str, errors: list[dict] | None = None):
		super().__init__(message)
		self.code = code
		self.message = message
		self.errors = errors or []


def context_of(key: str) -> str:
	return f"oan_sms.{key}"


def ensure_templates() -> None:
	"""Create missing Notification records for SMS templates. Never overwrites edits."""
	for key, spec in TEMPLATES.items():
		name = PREFIX + key
		if frappe.db.exists("Notification", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Notification",
				"name": name,
				"subject": name,
				"document_type": "OAN SMS Request",
				"event": "Method",
				"method": key,
				"channel": "SMS",
				"enabled": 1,
				"message": f"{{{{ _({spec['text']!r}, context={context_of(key)!r}) }}}}",
			}
		).insert(ignore_permissions=True)


def _load_raw(key: str, language: str = DEFAULT_LANGUAGE) -> str:
	name = PREFIX + key
	row = frappe.db.get_value("Notification", name, ["message", "enabled"], as_dict=True)
	if row is not None:
		if not row.enabled:
			raise TemplateError(
				"validation_failed",
				f"SMS template '{key}' is disabled",
				[{"field": "template", "code": "invalid"}],
			)
		message = (row.message or "").strip()
		if not message:
			raise TemplateError(
				"validation_failed",
				f"SMS template '{key}' is empty",
				[{"field": "template", "code": "invalid"}],
			)
		# print_language does not restore the language on an exception, so catch inside it.
		with print_language(language):
			try:
				# nosemgrep: frappe-semgrep-rules.rules.security.frappe-ssti -- System Manager wording
				rendered = frappe.render_template(message, {}).strip()
			except Exception:
				frappe.log_error(f"SMS template not rendered: {key}")
				raise TemplateError(
					"validation_failed",
					f"SMS template '{key}' could not be rendered",
					[{"field": "template", "code": "invalid"}],
				) from None
		if rendered:
			return rendered
		raise TemplateError(
			"validation_failed",
			f"SMS template '{key}' rendered to empty text",
			[{"field": "template", "code": "invalid"}],
		)
	if key in TEMPLATES:
		return TEMPLATES[key]["text"]
	raise TemplateError(
		"validation_failed",
		f"Unknown SMS template '{key}'",
		[{"field": "template", "code": "invalid"}],
	)


def _placeholders(template_text: str, key: str) -> set[str]:
	fields: set[str] = set()
	try:
		for _, field_name, _, _ in string.Formatter().parse(template_text):
			if field_name is None:
				continue
			if not field_name or not field_name.isidentifier():
				raise TemplateError(
					"validation_failed",
					f"SMS template '{key}' has an invalid placeholder",
					[{"field": "template", "code": "invalid"}],
				)
			fields.add(field_name)
	except ValueError:
		raise TemplateError(
			"validation_failed",
			f"SMS template '{key}' has malformed placeholders",
			[{"field": "template", "code": "invalid"}],
		) from None
	return fields


def _render_one(key: str, params: dict[str, Any], language: str = DEFAULT_LANGUAGE) -> str:
	raw = _load_raw(key, language=language)
	placeholders = _placeholders(raw, key)
	if "code" not in placeholders:
		raise TemplateError(
			"validation_failed",
			f"SMS template '{key}' must include the {{code}} placeholder",
			[{"field": "template", "code": "invalid"}],
		)
	missing = sorted(name for name in placeholders if name not in params or params[name] is None)
	if missing:
		raise TemplateError(
			"validation_failed",
			"Missing required template parameter(s): " + ", ".join(missing),
			[{"field": f"params.{name}", "code": "required"} for name in missing],
		)
	if str(params.get("code", "")).strip() == "":
		raise TemplateError(
			"validation_failed",
			"Template parameter 'code' must not be empty",
			[{"field": "params.code", "code": "required"}],
		)
	return raw.format(**params)


def render(key: str, params: dict[str, Any] | None = None, language: str = DEFAULT_LANGUAGE) -> str:
	"""Render ``key`` with ``params``, validating placeholders and single-SMS length.

	When a template has a configured ``fallback`` (e.g. ``consent_otp`` -> ``consent_otp_short``)
	and the rendered message exceeds one SMS part, the fallback template is rendered instead.
	"""
	values = params or {}
	text = _render_one(key, values, language=language)
	if fits_one_sms(text):
		return text
	fallback = (TEMPLATES.get(key) or {}).get("fallback")
	if fallback:
		short = _render_one(fallback, values, language=language)
		if fits_one_sms(short):
			return short
	raise TemplateError(
		"validation_failed",
		"The rendered SMS does not fit one SMS part",
		[{"field": "text", "code": "too_long_for_single_sms"}],
	)
