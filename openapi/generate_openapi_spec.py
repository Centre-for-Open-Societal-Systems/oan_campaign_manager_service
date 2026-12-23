#!/usr/bin/env python3
"""Writes openapi_v1.yaml (internal: Frappe paths), openapi_v1.public.yaml (the contract,
`/v1/...` behind the gateway) and the APISIX gateway config (apisix/) from the routes the app
declares.

Uses the generator shared by the OAN Frappe services (`oan_auth_service.openapi_generator`):
every route's path, methods, scheme and tier come from `@rest`, the request from
`@validate_request`, the summary and description from `@api_doc`. Do not edit the YAML by hand.

Run from the bench root, in a bench that has oan_auth_service and this app:

    env/bin/python apps/oan_campaigns/openapi/generate_openapi_spec.py

CI runs it and fails when the committed files differ from what the code declares.
"""

import os
from pathlib import Path

from oan_auth_service.gateway_apisix import cli
from oan_auth_service.openapi_generator import generate_spec_and_gateway

HERE = Path(__file__).resolve().parent

# oan_auth_service's admin routes are rate limited through Redis; deployments override these.
os.environ.setdefault("APISIX_REDIS_HOST", "redis")
os.environ.setdefault("APISIX_REDIS_PORT", "6379")

# Gateway throttling tiers, per route (`tier=` on `@rest`). Requests per minute and hour.
# Counted on each gateway node (`local`); switch to `redis` with APISIX_REDIS_HOST/PORT set when
# generating, to count across nodes.
TIERS = {
	"public-reference": {"minute": 60, "hour": 1000, "limit_by": "ip", "policy": "local"},
	"campaigns-read": {"minute": 300, "hour": 10000, "limit_by": "consumer", "policy": "local"},
	"campaigns-write": {"minute": 60, "hour": 1000, "limit_by": "consumer", "policy": "local"},
	"messages-sms": {"minute": 30, "hour": 300, "limit_by": "ip", "policy": "local"},
	"bot-links": {"minute": 60, "hour": 1200, "limit_by": "ip", "policy": "local"},
}

# Besides BearerAuth, which the generator always declares.
SECURITY_SCHEMES = {
	"FrappeTokenAuth": {
		"type": "apiKey",
		"in": "header",
		"name": "Authorization",
		"description": "Frappe API key and secret of a user whose role can create OAN SMS Request, sent as `token <api_key>:<api_secret>`. Generated on that user in the desk and checked by the app; the gateway passes the header through.",
	},
}

# The SMS endpoint answers in the OAN Messaging API contract, without the envelope, so its
# bodies are described here and not by a `response_model`.
SCHEMAS = {
	"SmsMessage": {
		"type": "object",
		"required": ["id", "idempotency_key", "channel", "status", "source_reference", "created_at"],
		"properties": {
			"id": {"type": "string", "format": "uuid"},
			"idempotency_key": {"type": "string"},
			"channel": {"type": "string", "enum": ["sms"]},
			"status": {
				"type": "string",
				"enum": ["sent"],
				"description": "8028 queued it; not handset delivery",
			},
			"source_reference": {"type": "string"},
			"created_at": {"type": "string", "format": "date-time"},
			"expires_at": {"type": "string", "format": "date-time", "nullable": True},
		},
	},
	"SmsError": {
		"type": "object",
		"required": ["status", "code", "message"],
		"properties": {
			"status": {"type": "string", "enum": ["error"]},
			"code": {
				"type": "string",
				"description": "validation_failed, idempotency_conflict or service_unavailable",
			},
			"message": {"type": "string"},
			"errors": {
				"type": "array",
				"items": {
					"type": "object",
					"properties": {"field": {"type": "string"}, "code": {"type": "string"}},
				},
			},
		},
	},
}


def customize_operation(op: dict, func_name: str, method: str) -> None:
	"""Describe the SMS endpoint's own answers (see SCHEMAS)."""
	if func_name != "send_sms":
		return

	def body(description: str, schema: str) -> dict:
		return {
			"description": description,
			"content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema}"}}},
		}

	op["responses"] = {
		"202": body("Sent to 8028 now", "SmsMessage"),
		"200": body(
			"The same Idempotency-Key and body were accepted before; nothing was sent again", "SmsMessage"
		),
		"401": op["responses"]["401"],
		"403": op["responses"]["403"],
		"409": body("The Idempotency-Key was used with a different request", "SmsError"),
		"422": body("The request, or the Idempotency-Key header, is invalid", "SmsError"),
		"503": body("8028 did not accept it, or the outcome is not known; ask for a new code", "SmsError"),
	}


DESCRIPTION = (
	"API of the OAN Campaigns app for the Campaign Manager portal: campaigns (draft, approval by "
	"a different person, waves, pause and cancel), saved texts, areas, statistics by area, usage "
	"per client and month, QR codes and settings. Sign-in is the shared OAN sign-in "
	"(oan_auth_service): send its access token as `Authorization: Bearer`. Every answer uses the "
	"shared envelope (`status`, `message`, `data`, `meta`; errors add `code` and `details`)."
)


def main() -> None:
	generate_spec_and_gateway(
		app_name="oan-campaigns",
		module="oan_campaigns",
		modules=[
			"oan_campaigns.rest.v1.campaigns",
			"oan_campaigns.rest.v1.overview",
			"oan_campaigns.rest.v1.templates",
			"oan_campaigns.rest.v1.reference",
			"oan_campaigns.rest.v1.usage",
			"oan_campaigns.rest.v1.settings",
			"oan_campaigns.rest.v1.bot",
			"oan_campaigns.rest.v1.messages",
		],
		security_schemes=SECURITY_SCHEMES,
		schemas=SCHEMAS,
		customize_operation=customize_operation,
		title="OAN Campaigns API",
		description=DESCRIPTION,
		upstream_host_env="OAN_CAMPAIGNS_UPSTREAM_HOST",
		tiers=TIERS,
		openapi_dir=HERE,
		gateway_dir=HERE.parent / "apisix",
		servers=[{"url": "https://campaigns.example.invalid", "description": "A bench site (Frappe paths)"}],
		public_servers=[{"url": "https://gateway.example.invalid", "description": "The OAN API gateway"}],
		# apisix/adc.yaml (adc sync) and apisix/k8s/templates (APISIX Ingress Controller chart).
		gateway=True,
		gateway_options={"with_auth_routes": True},
		tags=[
			{"name": "Campaigns", "description": "Home, editor, approval, life cycle, statistics, QR"},
			{"name": "Templates", "description": "Saved texts and their approval"},
			{"name": "Areas", "description": "Region, Zone and Woreda pickers; sync from Master Data"},
			{"name": "Usage", "description": "SMS parts per month, client and campaign"},
			{"name": "Settings", "description": "Sending defaults, people sources, service account"},
			{
				"name": "Messages",
				"description": "One-time codes sent for other OAN services, with a Frappe API key and secret",
			},
		],
	)


if __name__ == "__main__":
	cli(main)
