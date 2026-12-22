"""Tests for ivm.integrations.icorp.client_sync (auto-provisioning of post-cutoff iCorp clients).

All iCorp traffic is mocked at the client_sync module (icorp_api_get, fetch_icorp_clients,
_icorp_is_configured). frappe.db.commit is stubbed inside the sync path so ERPNextTestSuite's
per-test rollback still isolates each test's data.
"""

import random
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ivm.integrations.icorp.client_sync import (
	_auto_provision_unassigned_clients,
	sync_icorp_client_links,
)

_ICORP_GET = "ivm.integrations.icorp.client_sync.icorp_api_get"
_FETCH_CLIENTS = "ivm.integrations.icorp.client_sync.fetch_icorp_clients"
_IS_CONFIGURED = "ivm.integrations.icorp.client_sync._icorp_is_configured"


def _rand_new_client_id() -> str:
	"""Random id in the post-cutoff range (> 1700), not already present in the DB."""
	while True:
		client_id = str(random.randint(850_000, 899_999))
		if not frappe.db.exists("iCorp Client Link", client_id):
			return client_id


def _rand_old_client_id() -> str:
	"""Random id at/below the 1700 cutoff, not already present in the DB."""
	while True:
		client_id = str(random.randint(1, 1700))
		if not frappe.db.exists("iCorp Client Link", client_id):
			return client_id


def _make_customer(customer_name: str) -> str:
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_type": "Company",
			"customer_group": "Commercial",
			"territory": "All Territories",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _make_link(
	client_id: str, client_name: str, customer: str | None = None, parent: str | None = None
) -> str:
	doc = frappe.get_doc(
		{
			"doctype": "iCorp Client Link",
			"icorp_client_id": client_id,
			"client_name": client_name,
			"is_active": 1,
			"customer": customer,
			"parent_client": parent,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


class TestAutoProvisionUnassignedClients(ERPNextTestSuite):
	"""_auto_provision_unassigned_clients: creates Customers only for post-cutoff unassigned Links."""

	def setUp(self):
		super().setUp()
		self.mock_get = patch(_ICORP_GET).start()
		self.addCleanup(patch.stopall)

	def test_unassigned_new_client_gets_customer_provisioned(self):
		suffix = frappe.generate_hash(length=8)
		client_id = _rand_new_client_id()
		client_name = f"Test Provision {suffix}"
		_make_link(client_id, client_name)

		result = _auto_provision_unassigned_clients()

		self.assertGreaterEqual(result["created"], 1)
		link = frappe.db.get_value(
			"iCorp Client Link", client_id, ["customer", "assignment_source"], as_dict=True
		)
		self.assertTrue(link.customer)
		self.assertTrue(frappe.db.exists("Customer", link.customer))
		self.assertEqual(frappe.db.get_value("Customer", link.customer, "customer_name"), client_name)
		self.assertEqual(link.assignment_source, "Provisioning")
		self.assertIn(client_id, frappe.db.get_value("Customer", link.customer, "icorp_client_ids") or "")
		self.mock_get.assert_not_called()

	def test_child_with_parent_gets_its_own_customer_not_parents(self):
		suffix = frappe.generate_hash(length=8)
		parent_customer = _make_customer(f"Test Parent Customer {suffix}")
		parent_id = _rand_old_client_id()
		_make_link(parent_id, f"Test Parent {suffix}", customer=parent_customer)

		child_id = _rand_new_client_id()
		child_name = f"Test Breakthru {suffix}"
		_make_link(child_id, child_name, parent=parent_id)

		_auto_provision_unassigned_clients()

		child_customer = frappe.db.get_value("iCorp Client Link", child_id, "customer")
		self.assertTrue(child_customer)
		self.assertNotEqual(child_customer, parent_customer)
		self.assertEqual(frappe.db.get_value("Customer", child_customer, "customer_name"), child_name)
		self.assertEqual(
			frappe.db.get_value("iCorp Client Link", parent_id, "customer"),
			parent_customer,
		)
		self.assertEqual(frappe.db.get_value("iCorp Client Link", child_id, "parent_client"), parent_id)
		self.assertIn(child_id, frappe.db.get_value("Customer", child_customer, "icorp_client_ids") or "")

	def test_unassigned_old_client_left_untouched(self):
		suffix = frappe.generate_hash(length=8)
		client_id = _rand_old_client_id()
		_make_link(client_id, f"Test Old Client {suffix}")

		_auto_provision_unassigned_clients()

		self.assertFalse(frappe.db.get_value("iCorp Client Link", client_id, "customer"))
		self.assertFalse(frappe.db.get_value("iCorp Client Link", client_id, "assignment_source"))
		self.assertEqual(frappe.db.count("Customer", {"customer_name": ["like", f"%{suffix}%"]}), 0)

	def test_name_collision_left_unassigned_and_logged(self):
		suffix = frappe.generate_hash(length=8)
		collision_name = f"Test Collision {suffix}"
		existing_customer = _make_customer(collision_name)
		client_id = _rand_new_client_id()
		_make_link(client_id, collision_name)
		error_log_filter = {"method": ["like", f"%name collision for client {client_id}%"]}
		self.addCleanup(lambda: (frappe.db.delete("Error Log", error_log_filter), frappe.db.commit()))

		_auto_provision_unassigned_clients()

		self.assertFalse(frappe.db.get_value("iCorp Client Link", client_id, "customer"))
		self.assertEqual(frappe.db.count("Customer", {"customer_name": collision_name}), 1)
		self.assertEqual(
			frappe.db.get_value("Customer", {"customer_name": collision_name}), existing_customer
		)
		logs = frappe.get_all("Error Log", filters=error_log_filter, pluck="name")
		self.assertEqual(len(logs), 1)

	def test_already_assigned_new_client_is_idempotent(self):
		suffix = frappe.generate_hash(length=8)
		customer = _make_customer(f"Test Assigned {suffix}")
		client_id = _rand_new_client_id()
		_make_link(client_id, f"Test Assigned Client {suffix}", customer=customer)

		_auto_provision_unassigned_clients()
		_auto_provision_unassigned_clients()

		self.assertEqual(frappe.db.get_value("iCorp Client Link", client_id, "customer"), customer)
		self.assertFalse(frappe.db.get_value("iCorp Client Link", client_id, "assignment_source"))
		self.assertEqual(frappe.db.count("Customer", {"customer_name": ["like", f"%{suffix}%"]}), 1)


class TestSyncIcorpClientLinks(ERPNextTestSuite):
	"""sync_icorp_client_links end-to-end with iCorp mocked; commit stubbed to keep rollback isolation."""

	def setUp(self):
		super().setUp()
		patch(_IS_CONFIGURED, return_value=True).start()
		self.mock_fetch = patch(_FETCH_CLIENTS).start()
		self.mock_get = patch(_ICORP_GET).start()
		patch.object(frappe.db, "commit").start()
		self.addCleanup(patch.stopall)

	def test_new_icorp_client_synced_and_customer_provisioned(self):
		suffix = frappe.generate_hash(length=8)
		client_id = _rand_new_client_id()
		client_name = f"Test Sync Client {suffix}"
		self.mock_fetch.return_value = [
			{
				"id": int(client_id),
				"name": client_name,
				"is_active": True,
				"is_partner_client": False,
				"partner_client_id": None,
				"sv_location_count_active": 0,
				"sv_machine_count_active": 0,
			}
		]
		self.assertFalse(frappe.db.exists("iCorp Client Link", client_id))

		result = sync_icorp_client_links()

		self.assertTrue(frappe.db.exists("iCorp Client Link", client_id))
		customer = frappe.db.get_value("iCorp Client Link", client_id, "customer")
		self.assertTrue(customer)
		self.assertTrue(frappe.db.exists("Customer", customer))
		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_name"), client_name)
		self.assertEqual(result["created"], 1)
		# test.local has pre-existing unassigned post-cutoff Links, so the provisioned count is a floor, not exact.
		self.assertGreaterEqual(result["customers_created"], 1)
		self.mock_get.assert_not_called()
