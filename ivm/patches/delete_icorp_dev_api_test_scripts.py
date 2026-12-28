import frappe

LEAKED_CREDENTIAL_SERVER_SCRIPT = "icorp-dev-api-test"
LEAKED_CREDENTIAL_CLIENT_SCRIPT = "icorp-test-button"
DEV_ICORP_CONNECTED_APP_PROVIDER = "iCorpAPI-dev"


def execute():
	_delete_if_exists("Server Script", LEAKED_CREDENTIAL_SERVER_SCRIPT)
	_delete_if_exists("Client Script", LEAKED_CREDENTIAL_CLIENT_SCRIPT)

	for connected_app in frappe.get_all(
		"Connected App", filters={"provider_name": DEV_ICORP_CONNECTED_APP_PROVIDER}, pluck="name"
	):
		frappe.db.delete("Token Cache", {"connected_app": connected_app})
		_delete_if_exists("Connected App", connected_app)


def _delete_if_exists(doctype: str, name: str) -> None:
	if frappe.db.exists(doctype, name):
		frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)
