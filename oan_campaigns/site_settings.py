"""Writes OAN Campaigns Settings and OAN Messaging Settings from the deploy environment.

Run by the Helm chart's site-settings Job on every install and upgrade:

    bench --site <site> execute oan_campaigns.site_settings.sync

* ``OAN_CAMPAIGNS_SETTINGS``: a JSON map of OAN Campaigns Settings field names to values
  (URLs, sending defaults, ...). Empty values are skipped, so the database keeps what it has.
* Secrets, each from its own variable, each optional (a missing one keeps the database value):
  ``OAN_CAMPAIGNS_KEYCLOAK_CLIENT_SECRET``, ``OAN_CAMPAIGNS_MASTER_DATA_TOKEN``,
  ``OAN_CAMPAIGNS_EVENT_TOKEN``. They are never logged.
* ``OAN_MESSAGING_SETTINGS`` and ``OAN_MESSAGING_CLIENT_SECRET`` / ``OAN_MESSAGING_CLIENT_KEY`` /
  ``OAN_MESSAGING_CALLBACK_SECRET`` / ``OAN_MESSAGING_TELEGRAM_BOT_TOKEN``: passed to
  ``oan_messaging_service.site_settings.sync_settings``.

An unknown field name, or a secret field named in the JSON, stops the sync with an error, so a
typo in the values file cannot pass silently.
"""

from __future__ import annotations

import json
import os

import frappe
from frappe import _

SETTINGS = "OAN Campaigns Settings"
SETTINGS_ENV = "OAN_CAMPAIGNS_SETTINGS"
IAM_SERVICE_DOCTYPE = "OAN IAM Service"
IAM_SERVICES_ENV = "OAN_IAM_SERVICES"
SECRET_ENVS = {
	"keycloak_client_secret": "OAN_CAMPAIGNS_KEYCLOAK_CLIENT_SECRET",
	"master_data_token": "OAN_CAMPAIGNS_MASTER_DATA_TOKEN",
	"event_token": "OAN_CAMPAIGNS_EVENT_TOKEN",
}


def campaign_values() -> dict:
	"""The OAN Campaigns Settings fields to write, from the environment."""
	values = {
		field: value
		for field, value in json.loads(os.environ.get(SETTINGS_ENV) or "{}").items()
		if value not in (None, "")
	}
	in_json = sorted(set(values) & set(SECRET_ENVS))
	if in_json:
		frappe.throw(
			_("Secrets go in their own variables, not in {0}: {1}.").format(SETTINGS_ENV, ", ".join(in_json))
		)
	for field, env in SECRET_ENVS.items():
		if os.environ.get(env):
			values[field] = os.environ[env]
	meta = frappe.get_meta(SETTINGS)
	unknown = sorted(field for field in values if not meta.has_field(field))
	if unknown:
		frappe.throw(_("{0} has no field {1}.").format(SETTINGS, ", ".join(unknown)))
	return values


def sync_iam_services() -> None:
	"""Create or update the `OAN IAM Service` rows given as a JSON list in $OAN_IAM_SERVICES."""
	entries = json.loads(os.environ.get(IAM_SERVICES_ENV) or "[]")
	if not entries:
		return
	meta = frappe.get_meta(IAM_SERVICE_DOCTYPE)
	for entry in entries:
		key = entry.get("key")
		if not key:
			frappe.throw(_("Every entry of {0} needs a `key`.").format(IAM_SERVICES_ENV))
		doc = (
			frappe.get_doc(IAM_SERVICE_DOCTYPE, key)
			if frappe.db.exists(IAM_SERVICE_DOCTYPE, key)
			else frappe.new_doc(IAM_SERVICE_DOCTYPE)
		)
		for fieldname, value in entry.items():
			if fieldname == "default_roles":
				doc.set("default_roles", [{"role": role} for role in value or []])
			elif meta.has_field(fieldname):
				doc.set(fieldname, value)
			else:
				frappe.throw(
					_("{0}[{1}]: {2} has no field `{3}`.").format(
						IAM_SERVICES_ENV, key, IAM_SERVICE_DOCTYPE, fieldname
					)
				)
		doc.save(ignore_permissions=True)
	frappe.logger("oan_campaigns").info(f"{IAM_SERVICE_DOCTYPE}: {len(entries)} row(s) written")


def sync() -> None:
	sync_iam_services()
	values = campaign_values()
	if values:
		doc = frappe.get_single(SETTINGS)
		doc.update(values)
		doc.save(ignore_permissions=True)
		frappe.logger("oan_campaigns").info(f"{SETTINGS}: {', '.join(sorted(values))} written")

	from oan_messaging_service.site_settings import sync_settings

	sync_settings()
	frappe.db.commit()  # nosemgrep -- a one-off deploy job, not a request
