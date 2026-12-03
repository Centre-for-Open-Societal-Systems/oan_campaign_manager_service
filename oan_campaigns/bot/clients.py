"""Upstream HTTP clients for Telegram bot linking (Beneficiary, Auth OTP, DA)."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

import frappe
import requests

from oan_campaigns.clients import SETTINGS, TokenSource, UpstreamError


def _tokens_and_timeout(settings) -> tuple[TokenSource, float]:
	timeout = float(settings.http_timeout_seconds or 20)
	tokens = TokenSource(
		settings.keycloak_token_url,
		settings.keycloak_client_id,
		settings.get_password("keycloak_client_secret", raise_exception=False),
		timeout,
	)
	return tokens, timeout


def _request_json(method: str, url: str, tokens: TokenSource, timeout: float, **kwargs) -> tuple[int, dict]:
	headers = kwargs.pop("headers", {})
	tok = tokens.token()
	if tok:
		headers["Authorization"] = f"Bearer {tok}"
	try:
		res = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
	except requests.RequestException as exc:
		raise UpstreamError(type(exc).__name__) from exc
	if res.status_code == 401 and tok:
		tokens.drop()
		headers["Authorization"] = f"Bearer {tokens.token()}"
		try:
			res = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
		except requests.RequestException as exc:
			raise UpstreamError(type(exc).__name__) from exc
	try:
		body = res.json() if res.content else {}
	except ValueError:
		body = {}
	return res.status_code, body if isinstance(body, dict) else {}


@dataclass(frozen=True)
class Farmer:
	farmer_id: str
	primary_phone: str | None
	region_code: str
	zone_code: str
	woreda_code: str
	kebele_code: str
	kebele_name: str | None
	record_status: str


class BeneficiaryClient:
	def __init__(self, base_url: str, tokens: TokenSource, timeout: float):
		self.base_url = (base_url or "").rstrip("/")
		self.tokens = tokens
		self.timeout = timeout

	def farmer(self, farmer_id: str) -> Farmer | None:
		if not self.base_url:
			raise UpstreamError("not_configured")
		status, body = _request_json(
			"GET",
			f"{self.base_url}/api/v1/farmers/{quote(farmer_id, safe='')}",
			self.tokens,
			self.timeout,
		)
		if status == 404:
			return None
		if status != 200:
			raise UpstreamError(f"http_{status}")
		primary = body.get("primary_phone")
		if not primary:
			for p in body.get("phones") or []:
				if isinstance(p, dict) and p.get("is_primary"):
					primary = p.get("number")
					break
		return Farmer(
			farmer_id=str(body["farmer_id"]),
			primary_phone=str(primary) if primary else None,
			region_code=str(body.get("region_code") or ""),
			zone_code=str(body.get("zone_code") or ""),
			woreda_code=str(body.get("woreda_code") or ""),
			kebele_code=str(body.get("kebele_code") or ""),
			kebele_name=body.get("kebele_name"),
			record_status=str(body.get("record_status") or ""),
		)


class AuthOtpClient:
	def __init__(self, base_url: str, tokens: TokenSource, timeout: float):
		self.base_url = (base_url or "").rstrip("/")
		self.tokens = tokens
		self.timeout = timeout

	def issue(self, link_request_id: str, farmer_id: str, phone: str) -> tuple[str, int | None]:
		if not self.base_url:
			raise UpstreamError("not_configured")
		status, body = _request_json(
			"POST",
			f"{self.base_url}/link-otp",
			self.tokens,
			self.timeout,
			json={"link_request_id": link_request_id, "farmer_id": farmer_id, "phone": phone},
		)
		if status != 200:
			raise UpstreamError(f"http_{status}")
		result = body.get("result")
		if result not in ("sent", "rate_limited"):
			raise UpstreamError("malformed")
		expires = body.get("expires_in")
		return result, int(expires) if isinstance(expires, int) else None

	def verify(self, link_request_id: str, code: str) -> str:
		if not self.base_url:
			raise UpstreamError("not_configured")
		status, body = _request_json(
			"POST",
			f"{self.base_url}/link-otp/verify",
			self.tokens,
			self.timeout,
			json={"link_request_id": link_request_id, "code": code},
		)
		if status != 200:
			raise UpstreamError(f"http_{status}")
		result = body.get("result")
		if result not in ("valid", "invalid", "expired"):
			raise UpstreamError("malformed")
		return result


class DaLinkClient:
	def __init__(self, base_url: str, tokens: TokenSource, timeout: float):
		self.base_url = (base_url or "").rstrip("/")
		self.tokens = tokens
		self.timeout = timeout

	def link_person(self, code: str, telegram_id: int) -> dict:
		if not self.base_url:
			raise UpstreamError("not_configured")
		status, body = _request_json(
			"POST",
			f"{self.base_url}/staff-links",
			self.tokens,
			self.timeout,
			json={"code": code, "telegram_id": telegram_id},
		)
		if status != 200:
			raise UpstreamError(f"http_{status}")
		result = body.get("result")
		if result not in ("linked", "invalid", "expired"):
			raise UpstreamError("malformed")
		return body


def beneficiary_client() -> BeneficiaryClient:
	settings = frappe.get_cached_doc(SETTINGS)
	tokens, timeout = _tokens_and_timeout(settings)
	return BeneficiaryClient(settings.beneficiary_base_url, tokens, timeout)


def auth_otp_client() -> AuthOtpClient:
	settings = frappe.get_cached_doc(SETTINGS)
	tokens, timeout = _tokens_and_timeout(settings)
	return AuthOtpClient(settings.get("bot_auth_url") or "", tokens, timeout)


def da_link_client() -> DaLinkClient:
	settings = frappe.get_cached_doc(SETTINGS)
	tokens, timeout = _tokens_and_timeout(settings)
	return DaLinkClient(settings.da_base_url, tokens, timeout)
