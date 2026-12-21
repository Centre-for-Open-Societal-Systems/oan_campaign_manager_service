"""Telegram webhook of the bot: its secret, and registering it with Telegram.

The secret is generated on migrate when OAN Campaigns Settings has none. With "Register Telegram
Webhook" ticked, saving OAN Campaigns Settings, or changing the bot token in OAN Messaging Settings,
queues ``register``, which calls the Bot API's ``setWebhook``. A bot has one webhook, so this replaces
any other one: that is why it is opt-in. The token is part of the request URL, so it is never logged
and only the exception class is kept.
"""

from __future__ import annotations

import secrets

import frappe
import requests
from frappe.utils import get_url, now_datetime

from oan_campaigns.clients import SETTINGS

MESSAGING_SETTINGS = "OAN Messaging Settings"
WEBHOOK_PATH = "/v1/telegram/webhook"  # the gateway route; it reaches /api/v1/telegram/webhook
DEFAULT_API_URL = "https://api.telegram.org"


def ensure_secret() -> str:
	"""Return the webhook secret, generating and storing one while there is none."""
	settings = frappe.get_single(SETTINGS)
	value = settings.get_password("telegram_webhook_secret", raise_exception=False)
	if not value:
		value = secrets.token_urlsafe(32)  # letters, digits, `_` and `-`: what Telegram accepts
		settings.db_set("telegram_webhook_secret", value)
	return value


def webhook_url() -> str:
	settings = frappe.get_single(SETTINGS)
	return (settings.get("telegram_webhook_url") or "").strip() or get_url().rstrip("/") + WEBHOOK_PATH


def queue_registration() -> None:
	"""Queue ``register`` after the current save commits, when the setting asks for it."""
	if frappe.db.get_single_value(SETTINGS, "register_telegram_webhook"):
		frappe.enqueue(
			"oan_campaigns.bot.webhook.register",
			queue="short",
			job_id="oan_campaigns_telegram_webhook",
			deduplicate=True,
			enqueue_after_commit=True,
		)


def on_messaging_settings_update(doc, method=None) -> None:
	if doc.has_value_changed("telegram_bot_token"):
		queue_registration()


def register() -> str:
	"""Point the bot at this site, with the webhook secret. Returns and stores the outcome."""
	messaging = frappe.get_single(MESSAGING_SETTINGS)
	token = messaging.get_password("telegram_bot_token", raise_exception=False)
	if not token:
		return _record("Not registered: set the bot token in OAN Messaging Settings.")
	url = webhook_url()
	api = (messaging.get("telegram_api_url") or DEFAULT_API_URL).rstrip("/")
	try:
		with requests.Session() as session:
			session.trust_env = False
			response = session.post(
				f"{api}/bot{token}/setWebhook",
				json={"url": url, "secret_token": ensure_secret()},
				timeout=(5, 15),
				allow_redirects=False,
			)
		body = response.json() if response.content else {}
		if response.status_code == 200 and body.get("ok") is True:
			return _record(f"Registered {url}")
		return _record(f"Telegram refused it (HTTP {response.status_code}): {body.get('description', '')}")
	except Exception as exc:
		return _record(f"Telegram could not be reached ({type(exc).__name__}).")


def _record(message: str) -> str:
	message = f"{now_datetime():%Y-%m-%d %H:%M:%S} {message}"
	frappe.get_single(SETTINGS).db_set("telegram_webhook_status", message)
	frappe.db.commit()  # nosemgrep -- a background job commits its own work
	return message
