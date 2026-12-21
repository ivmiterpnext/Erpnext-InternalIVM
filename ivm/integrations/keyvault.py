"""Azure Key Vault client and generic config helpers."""

import os

import frappe
from azure.identity import ClientSecretCredential
from azure.keyvault.secrets import SecretClient


def get_config_value(key, default=None):
	return frappe.conf.get(key.lower()) or os.environ.get(key.upper()) or default


def get_secret_client():
	vault_url = get_config_value("AZURE_KEYVAULT_URL")
	if not vault_url:
		frappe.throw("azure_keyvault_url is not set in site config or environment variables.")

	client_id = get_config_value("AZURE_CLIENT_ID")
	client_secret = get_config_value("AZURE_CLIENT_SECRET")
	tenant_id = get_config_value("AZURE_TENANT_ID")
	if not (client_id and client_secret and tenant_id):
		frappe.throw(
			"azure_client_id, azure_client_secret, and azure_tenant_id must all be set "
			"in site config or environment variables."
		)

	credential = ClientSecretCredential(tenant_id=tenant_id, client_id=client_id, client_secret=client_secret)
	return SecretClient(vault_url=vault_url, credential=credential)


def get_secret(name):
	"""Retrieve a single secret value from Azure Key Vault by name."""
	return get_secret_client().get_secret(name).value


def get_secrets(names):
	"""Retrieve multiple secret values from Azure Key Vault in one client session."""
	client = get_secret_client()
	return {name: client.get_secret(name).value for name in names}
