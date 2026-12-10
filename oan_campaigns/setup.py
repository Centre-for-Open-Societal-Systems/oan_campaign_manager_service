"""Roles and machine service users of the app. Created on install and on every migrate; safe to run again."""

import frappe

ROLES = ("Campaign Manager", "Campaign Approver", "Campaign Viewer")

# Synthetic domain so no mail is sent to the service account.
CONSENT_MANAGER_EMAIL = "consent-manager@oan.internal"
CONSENT_MANAGER_FIRST_NAME = "Consent Manager"
# POST /api/v1/messages/sms requires create permission on OAN SMS Request (held by System Manager).
CONSENT_MANAGER_ROLES = ("System Manager",)


def ensure_roles() -> None:
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)


def ensure_consent_manager_user() -> str:
	"""Create the Consent Manager API user, or bring an existing one back to the intended state.

	Idempotent: runs on install and on every migrate. The password is random and never stored,
	so the user only authenticates with its Frappe API key/secret.
	"""
	if frappe.db.exists("User", CONSENT_MANAGER_EMAIL):
		user = frappe.get_doc("User", CONSENT_MANAGER_EMAIL)
	else:
		user = frappe.new_doc("User")
		user.email = CONSENT_MANAGER_EMAIL
		user.first_name = CONSENT_MANAGER_FIRST_NAME
		user.user_type = "System User"
		user.send_welcome_email = 0
		user.new_password = frappe.generate_hash(length=40)

	user.enabled = 1
	present = {row.role for row in user.roles}
	for role in CONSENT_MANAGER_ROLES:
		if role not in present:
			user.append("roles", {"role": role})
	user.flags.ignore_permissions = True
	user.save()
	return user.name


def after_install() -> None:
	ensure_roles()
	ensure_consent_manager_user()


def after_migrate() -> None:
	ensure_roles()
	ensure_consent_manager_user()


def generate_consent_manager_keys() -> None:
	"""Print the Frappe token for the Consent Manager user. Only creates a key pair if there is none."""
	user = frappe.get_doc("User", CONSENT_MANAGER_EMAIL)
	if user.api_key:
		print(f"{CONSENT_MANAGER_EMAIL} already has an API key; not generating another.")
		print("To rotate it, call frappe.core.doctype.user.user.generate_keys deliberately.")
		return
	from frappe.core.doctype.user.user import generate_keys

	generate_keys(CONSENT_MANAGER_EMAIL)
	frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
	user.reload()
	secret = user.get_password("api_secret")
	print(f"token {user.api_key}:{secret}")
