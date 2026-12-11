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
from frappe import _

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

	def _post(self, payload: dict, pagination: dict | None = None, path: str | None = None) -> dict:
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
					self.base_url + (path or self.path),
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
		return self._json_body(response)

	def _get(self, params: dict, path: str | None = None) -> dict:
		for attempt in (1, 2):
			headers = {"Accept": "application/json", "Authorization": f"Bearer {self.tokens.token()}"}
			try:
				response = requests.get(
					self.base_url + (path or self.path), params=params, headers=headers, timeout=self.timeout
				)
			except requests.RequestException:
				raise UpstreamError("unreachable") from None
			if response.status_code == 401 and attempt == 1:
				self.tokens.drop()  # revoked or expired early: one fresh token, then give up
				continue
			break
		return self._json_body(response)

	@staticmethod
	def _json_body(response) -> dict:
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


AREA_LEVELS = ("region", "zone", "woreda", "kebele")


def _search_items(body: dict) -> tuple[list, int]:
	"""The rows and page count of one ``search_in_a_register`` answer, or ``UpstreamError``."""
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
	return items, total_pages


@dataclass(frozen=True)
class Record:
	"""One registered person found by ID: the registry's own ID, their phone and listed fields."""

	reference: str
	phone: str | None
	display: dict[str, str | None]
	areas: dict[str, str]  # {"region_code": "ET01", ..., "kebele_code": "ET01010805"}


class _RegisterSearchClient(_Client):
	path = "/register-data/search_in_a_register"
	register_id = ""
	area_filter_by = "area_code"
	phone_field = "primary_phone_number"
	language_field = "language_spoken"
	reference_prefix = ""

	def _filter_by(self, area_code: str, level: str) -> dict:
		lvl = (level or "Woreda").lower()
		if self.area_filter_by == "area_name":
			value = frappe.db.get_value("OAN Area", area_code, "area_name") or area_code
			return {f"{lvl}_name": {"eq": value}, "record_status": {"eq": "ACTIVE"}}
		return {f"{lvl}_code": {"eq": area_code}, "record_status": {"eq": "ACTIVE"}}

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
		items, total_pages = _search_items(body)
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

	def find(self, identifier: str) -> Record | None:
		"""The ACTIVE record whose own ID is ``identifier``, or None.

		The registry matches ``search_text`` against IDs, names and phones alike, so the rows come
		back loose and only the one whose ``functional_record_id`` is exactly this ID counts."""
		body = self._post(
			{"register_id": self.register_id},
			{
				"current_page": 1,
				"page_size": 20,
				"search_text": identifier,
				"sort_by": "",
				"filter_by": json.dumps({"record_status": {"eq": "ACTIVE"}}),
			},
		)
		items, _ = _search_items(body)
		for row in items:
			ref = row.get("functional_record_id") if isinstance(row, dict) else None
			if isinstance(ref, str) and ref.casefold() == identifier.casefold():
				display = _display_map(row)
				areas = self._areas(row.get("internal_record_id"))
				return Record(ref, display.get(self.phone_field) or None, display, areas)
		return None

	def _areas(self, record_id: str | None) -> dict[str, str]:
		"""The record's four area codes, read from its geo hierarchy (search rows carry only names).

		Both registers keep the hierarchy; only the DA register also flattens it into
		``*_code`` fields, so the hierarchy is the one source that works for both."""
		if not record_id:
			raise UpstreamError("malformed")
		body = self._post(
			{"subject_register_id": self.register_id, "subject_record_id": record_id},
			path="/register-data/get_subject_record",
		)
		header = body.get("response_header")
		record = (body.get("response_body") or {}).get("response_payload")
		if (
			not isinstance(header, dict)
			or header.get("response_status") != "SUCCESS"
			or not isinstance(record, dict)
		):
			raise UpstreamError("malformed")
		hierarchy = (record.get("geo_code_hierarchy_json") or {}).get("hierarchy") or []
		by_level = {
			h.get("level"): h.get("level_value_id")
			for h in hierarchy
			if isinstance(h, dict) and h.get("level_value_id")
		}
		missing = [level for level in AREA_LEVELS if not by_level.get(level)]
		if missing:
			raise UpstreamError(f"no_{missing[0]}_code")
		return {f"{level}_code": str(by_level[level]) for level in AREA_LEVELS}


class RegisterClient(_RegisterSearchClient):
	"""Configurable OpenG2P register search client driven by a ``Campaign Audience`` row."""

	def __init__(
		self,
		base_url: str,
		tokens: TokenSource,
		timeout: float,
		*,
		register_id: str,
		area_filter_by: str = "area_code",
		phone_field: str = "primary_phone_number",
		language_field: str = "language_spoken",
		reference_prefix: str = "",
	):
		super().__init__(base_url, tokens, timeout)
		self.register_id = register_id
		self.area_filter_by = area_filter_by
		self.phone_field = phone_field
		self.language_field = language_field
		self.reference_prefix = reference_prefix


class BeneficiaryClient(_RegisterSearchClient):
	register_id = "a1a4d25a-1cd4-4356-abac-985a0b3c6bcd"
	area_filter_by = "area_name"
	phone_field = "primary_phone_number"
	language_field = "language_spoken"
	code_format: str | None = None


class StaffClient(_RegisterSearchClient):
	register_id = "6f1c2d8e-4a7b-4c3e-9d2f-8b5a1e7c3f90"
	area_filter_by = "area_code"
	phone_field = "mobile_number"
	language_field = "preferred_language"
	reference_prefix = "DA:"


def _fallback_base_url(audience: str, settings) -> str:
	if audience == "Farmers":
		return (settings.beneficiary_base_url or "").strip()
	if audience == "Staff":
		return (settings.da_base_url or "").strip()
	return ""


def people_client(audience: str):
	"""The client for a campaign's audience, from ``Campaign Audience`` (with Settings fallback)."""
	settings = frappe.get_cached_doc(SETTINGS)
	timeout = float(settings.http_timeout_seconds or 20)
	tokens = TokenSource(
		settings.keycloak_token_url,
		settings.keycloak_client_id,
		settings.get_password("keycloak_client_secret", raise_exception=False),
		timeout,
	)
	if frappe.db.exists("Campaign Audience", audience):
		cfg = frappe.get_cached_doc("Campaign Audience", audience)
		if not cfg.enabled or not (cfg.register_id or "").strip():
			raise UpstreamError("no_source_for_audience")
		base_url = (cfg.base_url or "").strip() or _fallback_base_url(audience, settings)
		return RegisterClient(
			base_url,
			tokens,
			timeout,
			register_id=cfg.register_id.strip(),
			area_filter_by=cfg.area_filter_by or "area_code",
			phone_field=(cfg.phone_field or "primary_phone_number").strip(),
			language_field=(cfg.language_field or "language_spoken").strip(),
			reference_prefix=(cfg.reference_prefix or "").strip(),
		)
	if audience == "Farmers":
		return BeneficiaryClient(settings.beneficiary_base_url, tokens, timeout)
	if audience == "Staff":
		return StaffClient(settings.da_base_url, tokens, timeout)
	raise UpstreamError("no_source_for_audience")


def check_audience_ready(audience: str) -> None:
	"""Raise if a campaign with this audience could never fetch a single person: the
	service account is not configured, or the audience has no registry URL. Submission
	and approval call this, so a misconfigured campaign is rejected up front instead of
	sitting in Running and silently queuing nothing (or failing deep in the scheduler)."""
	settings = frappe.get_cached_doc(SETTINGS)
	if not (settings.keycloak_token_url and settings.keycloak_client_id):
		frappe.throw(_("Keycloak Token URL and Client ID are not set in OAN Campaigns Settings."))
	if not settings.get_password("keycloak_client_secret", raise_exception=False):
		frappe.throw(_("Keycloak Client Secret is not set in OAN Campaigns Settings."))
	if frappe.db.exists("Campaign Audience", audience):
		cfg = frappe.get_cached_doc("Campaign Audience", audience)
		if not cfg.enabled or not (cfg.register_id or "").strip():
			frappe.throw(_("The {0} audience has no source configured.").format(audience))
		base_url = (cfg.base_url or "").strip() or _fallback_base_url(audience, settings)
	elif audience in ("Farmers", "Staff"):
		base_url = _fallback_base_url(audience, settings)
	else:
		frappe.throw(_("Unknown audience: {0}").format(audience))
	if not base_url:
		frappe.throw(_("No registry URL is set for the {0} audience.").format(audience))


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
