"""Read-only clients for the people a campaign reaches.

* Farmers: Farmer Registry staff API, ``POST /register-data/search_in_a_register``
  (register ``a1a4d25a-1cd4-4356-abac-985a0b3c6bcd``, filtered by area name).
* Staff: DA Registry staff API, ``POST /register-data/search_in_a_register``
  (register ``6f1c2d8e-4a7b-4c3e-9d2f-8b5a1e7c3f90``, filtered by area code).

Both answer the same ``Page`` of ``Person``: a reference, a phone (or None) and a
language, so the scheduler treats the two audiences the same way. Phone numbers stay in
memory: they are never logged and never stored by this app (the connector stores the
recipient of each SMS and masks it after its retention period). The one exception is a
registration event that waits for the sending hours (see api.py).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import frappe
import requests

SETTINGS = "OAN Campaigns Settings"
# A token is refreshed this many seconds before it expires.
TOKEN_SKEW_SECONDS = 30
ENGLISH, AMHARIC = "English", "Amharic"


class UpstreamError(Exception):
	"""A people source could not answer. ``code`` is short and safe to log (no personal data)."""

	def __init__(self, code: str):
		super().__init__(code)
		self.code = code


@dataclass(frozen=True)
class Person:
	reference: str  # Farmer ID, or "<register>:<ref>" for staff
	phone: str | None
	language: str  # English or Amharic: English only when the person's language is en


@dataclass(frozen=True)
class Page:
	people: list[Person]
	next_cursor: str | None  # None on the last page


def language_of(code: str | None, default: str | None = None) -> str | None:
	"""Map a language code or name (``en``/``English``, ``am``/``Amharic``); else ``default``."""
	normalized = (code or "").strip().lower()
	if normalized in ("en", "english"):
		return ENGLISH
	if normalized in ("am", "amharic"):
		return AMHARIC
	return default


class TokenSource:
	"""A Keycloak client-credentials token, fetched and refreshed by the app.

	The token is kept in the Frappe cache until shortly before it expires, so one token
	serves every run and worker. Neither the token nor the client secret is ever logged
	or put in an error.
	"""

	def __init__(self, token_url: str, client_id: str, client_secret: str | None, timeout: float):
		if not (token_url and client_id and client_secret):
			raise UpstreamError("token_not_configured")
		self.token_url, self.client_id, self.client_secret = token_url, client_id, client_secret
		self.timeout = timeout

	@property
	def cache_key(self) -> str:
		return f"oan_campaigns:token:{self.token_url}:{self.client_id}"

	def token(self) -> str:
		cached = frappe.cache.get_value(self.cache_key)
		if cached and cached.get("expires_at", 0) - TOKEN_SKEW_SECONDS > time.time():
			return cached["token"]
		return self._fetch()

	def drop(self) -> None:
		frappe.cache.delete_value(self.cache_key)

	def _fetch(self) -> str:
		try:
			response = requests.post(
				self.token_url,
				data={
					"grant_type": "client_credentials",
					"client_id": self.client_id,
					"client_secret": self.client_secret,
				},
				timeout=self.timeout,
			)
		except requests.RequestException:
			raise UpstreamError("token_unreachable") from None
		if response.status_code != 200:
			raise UpstreamError(f"token_http_{response.status_code}")
		try:
			body = response.json()
		except ValueError:
			raise UpstreamError("token_not_json") from None
		token = body.get("access_token") if isinstance(body, dict) else None
		if not isinstance(token, str) or not token:
			raise UpstreamError("token_malformed")
		try:
			lifetime = int(body.get("expires_in") or 60)
		except (TypeError, ValueError):
			lifetime = 60
		expires_at = time.time() + lifetime
		frappe.cache.set_value(
			self.cache_key,
			{"token": token, "expires_at": expires_at},
			expires_in_sec=max(1, lifetime - TOKEN_SKEW_SECONDS),
		)
		return token


class _Client:
	path = ""

	def __init__(self, base_url: str, tokens: TokenSource, timeout: float):
		if not base_url:
			raise UpstreamError("not_configured")
		self.base_url = base_url.rstrip("/")
		self.tokens = tokens
		self.timeout = timeout

	def _post(self, payload: dict, pagination: dict | None = None) -> dict:
		csrf = uuid.uuid4().hex
		body_out = {
			"request_header": {
				"request_id": uuid.uuid4().hex,
				"request_timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
				"sender_app_mnemonic": "oan-campaigns",
				"sender_app_url": self.base_url,
			},
			"request_body": {
				"request_payload": payload,
				**({"pagination_request": pagination} if pagination is not None else {}),
			},
		}
		for attempt in (1, 2):
			headers = {
				"Accept": "application/json",
				"Content-Type": "application/json",
				"Authorization": f"Bearer {self.tokens.token()}",
				"X-CSRF-Token": csrf,
			}
			try:
				response = requests.post(
					self.base_url + self.path,
					json=body_out,
					headers=headers,
					cookies={"X-CSRF-Token": csrf},
					timeout=self.timeout,
				)
			except requests.RequestException:
				raise UpstreamError("unreachable") from None
			if response.status_code == 401 and attempt == 1:
				self.tokens.drop()  # revoked or expired early: one fresh token, then give up
				continue
			break
		if response.status_code != 200:
			raise UpstreamError(f"http_{response.status_code}")
		try:
			body = response.json()
		except ValueError:
			raise UpstreamError("not_json") from None
		if not isinstance(body, dict):
			raise UpstreamError("malformed")
		return body


def _display_map(item: dict) -> dict[str, str | None]:
	fields = item.get("display_fields") or []
	if not isinstance(fields, list):
		return {}
	return {f["field_name"]: f.get("value") for f in fields if isinstance(f, dict) and f.get("field_name")}


class _RegisterSearchClient(_Client):
	path = "/register-data/search_in_a_register"
	register_id = ""
	phone_field = ""
	language_field = ""
	reference_prefix = ""

	def _filter_by(self, area_code: str, level: str) -> dict:
		raise NotImplementedError

	def page(self, area_code: str, cursor: str | None, page_size: int, level: str = "Woreda") -> Page:
		page = int(cursor or 1)
		body = self._post(
			{"register_id": self.register_id},
			{
				"current_page": page,
				"page_size": page_size,
				"search_text": "",
				"sort_by": "",
				"filter_by": json.dumps(self._filter_by(area_code, level)),
			},
		)
		header = body.get("response_header")
		if not isinstance(header, dict) or header.get("response_status") != "SUCCESS":
			raise UpstreamError("malformed")
		resp_body = body.get("response_body")
		if not isinstance(resp_body, dict):
			raise UpstreamError("malformed")
		items = resp_body.get("response_payload")
		if items is None:
			items = []
		if not isinstance(items, list):
			raise UpstreamError("malformed")
		pagination = resp_body.get("pagination_response") or {}
		try:
			total_pages = int(pagination.get("number_of_pages") or 0)
		except (TypeError, ValueError):
			raise UpstreamError("malformed") from None
		people = []
		for row in items:
			if not isinstance(row, dict):
				continue
			ref = row.get("functional_record_id") or row.get("internal_record_id")
			if not ref:
				continue
			display = _display_map(row)
			people.append(
				Person(
					reference=f"{self.reference_prefix}{ref}",
					phone=display.get(self.phone_field) or None,
					language=language_of(display.get(self.language_field)),
				)
			)
		next_cursor = str(page + 1) if page < total_pages else None
		return Page(people, next_cursor)


class BeneficiaryClient(_RegisterSearchClient):
	register_id = "a1a4d25a-1cd4-4356-abac-985a0b3c6bcd"
	phone_field = "primary_phone_number"
	language_field = "language_spoken"
	code_format: str | None = None

	def _filter_by(self, area_code: str, level: str) -> dict:
		lvl = (level or "Woreda").lower()
		area_name = frappe.db.get_value("OAN Area", area_code, "area_name") or area_code
		return {f"{lvl}_name": {"eq": area_name}, "record_status": {"eq": "ACTIVE"}}


class StaffClient(_RegisterSearchClient):
	register_id = "6f1c2d8e-4a7b-4c3e-9d2f-8b5a1e7c3f90"
	phone_field = "mobile_number"
	language_field = "preferred_language"
	reference_prefix = "DA:"

	def _filter_by(self, area_code: str, level: str) -> dict:
		lvl = (level or "Woreda").lower()
		return {f"{lvl}_code": {"eq": area_code}, "record_status": {"eq": "ACTIVE"}}


def people_client(audience: str):
	"""The client for a campaign's audience, from OAN Campaigns Settings."""
	settings = frappe.get_cached_doc(SETTINGS)
	timeout = float(settings.http_timeout_seconds or 20)
	if audience not in ("Farmers", "Staff"):
		# Participants come from the Participant Registry once its lookup is built.
		raise UpstreamError("no_source_for_audience")
	tokens = TokenSource(
		settings.keycloak_token_url,
		settings.keycloak_client_id,
		settings.get_password("keycloak_client_secret", raise_exception=False),
		timeout,
	)
	if audience == "Farmers":
		client = BeneficiaryClient(settings.beneficiary_base_url, tokens, timeout)
		client.code_format = settings.area_code_format
		return client
	return StaffClient(settings.da_base_url, tokens, timeout)


class BotServicesClient(_Client):
	"""Bot Services ``GET /links/counts?since=``: new links per woreda since a date (counts
	only: no names, phones, chat ids or refs)."""

	path = "/links/counts"

	def counts(self, since: str) -> dict[str, dict[str, int]]:
		"""{woreda_code: {"farmer_links": n, "staff_links": n}} for links on or after ``since``."""
		body = self._get({"since": since})
		rows = body.get("woredas")
		if not isinstance(rows, list):
			raise UpstreamError("malformed")
		out = {}
		for row in rows:
			if isinstance(row, dict) and row.get("woreda_code"):
				out[str(row["woreda_code"])] = {
					"farmer_links": int(row.get("farmer_links") or 0),
					"staff_links": int(row.get("staff_links") or 0),
				}
		return out


def bot_services_client() -> BotServicesClient:
	settings = frappe.get_cached_doc(SETTINGS)
	timeout = float(settings.http_timeout_seconds or 20)
	tokens = TokenSource(
		settings.keycloak_token_url,
		settings.keycloak_client_id,
		settings.get_password("keycloak_client_secret", raise_exception=False),
		timeout,
	)
	return BotServicesClient(settings.bot_services_url, tokens, timeout)
