"""iCorp client list sync: upserts identity fields (name, active, parent) for every iCorp client
into iCorp Client Link. Runs daily (scheduler_events in hooks.py). Never touches a Link's customer
assignment except via _auto_provision_unassigned_clients(), which only acts on clients newer than
the 2026 customer consolidation cutoff -- see its own docstring.
"""

import frappe

from ivm.integrations.icorp.api import icorp_api_get
from ivm.integrations.keyvault import get_config_value

_NEW_CLIENT_ID_FLOOR = 1700
"""iCorp client IDs at/below this predate the 2026 customer consolidation and were already
reviewed for merges/duplicates (docs/agent/customer-consolidation.md). Anything higher is new
and was never a dup candidate (confirmed by app owner, 2026-12-21) -- safe to auto-provision a
Customer for without the manual-review process that covered everything at or below this cutoff."""


def _icorp_is_configured() -> bool:
	"""True if this site has iCorp API credentials configured at all (site_config or
	environment variable). Used to let apply_on_migrate skip cleanly, rather than
	fail the migrate, on a site that was never set up to run this -- e.g. test.local,
	which shares ivm's codebase with dev.local but has no iCorp credentials of its
	own and isn't meant to run the consolidation."""
	return bool(get_config_value("AZURE_KEYVAULT_URL")) and bool(get_config_value("ICORP_API_BASE_URL"))


def fetch_icorp_clients() -> list[dict]:
	"""GET Client?page=1&pageSize=5000 via icorp_api_get, return response["data"]."""
	response = icorp_api_get("Client?page=1&pageSize=5000")
	return response.get("data", [])


def _auto_provision_unassigned_clients() -> dict:
	"""Create a Customer for every unassigned iCorp Client Link with icorp_client_id above
	_NEW_CLIENT_ID_FLOOR, and assign it. A client_name collision with an existing Customer is
	left unassigned and logged for manual review rather than guessed at -- assignment is always
	a Frappe-side decision (docs/agent/customer-consolidation.md). Does not consider or touch
	parent_client/partner relationships: "partners are not Customers of their end clients" is an
	existing decision from that same doc, so a client's own Customer is never inferred from its
	parent's."""
	candidates = frappe.get_all(
		"iCorp Client Link",
		filters={
			"customer": ["is", "not set"],
			"icorp_client_id": [">", _NEW_CLIENT_ID_FLOOR],
		},
		fields=["name", "client_name"],
	)
	created, skipped = 0, 0
	for row in candidates:
		client_name = (row.client_name or "").strip() or f"iCorp Client {row.name}"
		try:
			if frappe.db.exists("Customer", client_name):
				frappe.log_error(
					title=f"iCorp auto-provision: name collision for client {row.name}",
					message=(
						f"iCorp Client Link {row.name} ('{client_name}') matches an existing "
						"Customer name. Left unassigned for manual review rather than guessed at."
					),
				)
				skipped += 1
				continue

			customer = frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": client_name,
					"customer_type": "Company",
					"customer_group": "Commercial",
					"territory": "All Territories",
				}
			).insert(ignore_permissions=True)
			link = frappe.get_doc("iCorp Client Link", row.name)
			link.customer = customer.name
			link.assignment_source = "Provisioning"
			link.save(ignore_permissions=True)
			created += 1
		except Exception:
			frappe.log_error(
				title=f"iCorp auto-provision failed for client {row.name}",
				message=frappe.get_traceback(with_context=True),
			)
			skipped += 1
	return {"created": created, "skipped": skipped}


def sync_icorp_client_links() -> dict:
	"""Upsert identity fields (name, active, parent) for every iCorp client, then auto-provision
	Customers for newly-unassigned ones (see _auto_provision_unassigned_clients). Never infers
	customer / assignment_source for clients at or below _NEW_CLIENT_ID_FLOOR -- those went
	through the 2026 manual consolidation and stay a Frappe-side decision."""
	if not _icorp_is_configured():
		frappe.logger("icorp_client_sync").info(
			"sync_icorp_client_links skipped: iCorp API credentials are not configured on this site."
		)
		return

	clients = fetch_icorp_clients()
	created, updated = 0, 0

	for client in clients:
		client_id = str(client["id"])
		display_label = f"({client_id}) {client.get('name') or ''}".strip()
		values = {
			"client_name": client.get("name") or "",
			"display_label": display_label,
			"is_active": 1 if client.get("is_active") else 0,
			"is_partner_client": 1 if client.get("is_partner_client") else 0,
			"sv_location_count_active": client.get("sv_location_count_active") or 0,
			"sv_machine_count_active": client.get("sv_machine_count_active") or 0,
		}

		if frappe.db.exists("iCorp Client Link", client_id):
			frappe.db.set_value("iCorp Client Link", client_id, values)
			updated += 1
		else:
			doc = frappe.get_doc({"doctype": "iCorp Client Link", "icorp_client_id": client_id, **values})
			doc.insert(ignore_permissions=True)
			created += 1

	# second pass: parent links, once every client row exists
	for client in clients:
		parent_id = client.get("partner_client_id")
		client_id = str(client["id"])
		parent_value = str(parent_id) if parent_id else ""
		if parent_value and not frappe.db.exists("iCorp Client Link", parent_value):
			parent_value = ""  # defensive: shouldn't happen, but don't link to a non-existent row
		frappe.db.set_value("iCorp Client Link", client_id, "parent_client", parent_value)

	frappe.db.commit()

	provision_result = _auto_provision_unassigned_clients()
	frappe.db.commit()

	return {
		"total": len(clients),
		"created": created,
		"updated": updated,
		"customers_created": provision_result["created"],
		"customers_skipped": provision_result["skipped"],
	}
