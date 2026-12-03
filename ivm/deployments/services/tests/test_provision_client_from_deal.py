"""Integration tests for ivm.deployments.services.provision_client_from_deal (contact helpers)"""

from unittest.mock import MagicMock, patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ivm.deployments.services.provision_client_from_deal import (
	_link_contact_to_customer,
	get_primary_contact,
	link_contact_to_customer_job,
)
from ivm.integrations.hubspot.constants import CONTACT_TYPE_ID, HUBSPOT_CONTACT_ID_FIELD
from ivm.integrations.hubspot.sync_utils import SyncLockBusy

_JOB = "ivm.deployments.services.provision_client_from_deal.link_contact_to_customer_job"
_SAVE_DOC = "ivm.deployments.services.provision_client_from_deal.save_doc"


def _ensure_deal_status(status):
	if not frappe.db.exists("CRM Deal Status", status):
		frappe.get_doc({"doctype": "CRM Deal Status", "status": status}).insert(
			ignore_permissions=True,
		)


def _make_contact(first_name, email=None):
	data = {"doctype": "Contact", "first_name": first_name}
	if email:
		data["email_ids"] = [{"email_id": email, "is_primary": 1}]
	doc = frappe.get_doc(data)
	doc.insert(ignore_permissions=True)
	return doc


def _make_deal(contacts=None):
	_ensure_deal_status("Qualification")
	return frappe.get_doc(
		{
			"doctype": "CRM Deal",
			"status": "Qualification",
			"contacts": contacts or [],
			"custom_hubspot_deal_name": f"Test Deal {frappe.generate_hash(length=8)}",
		}
	).insert(ignore_permissions=True)


def _make_customer(customer_name):
	customer_group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
	return frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_type": "Company",
			"customer_group": customer_group,
			"territory": "All Territories",
		}
	).insert(ignore_permissions=True)


def _customer_links(contact_name, customer_name):
	fresh = frappe.get_doc("Contact", contact_name)
	return [
		link for link in fresh.links if link.link_doctype == "Customer" and link.link_name == customer_name
	]


class TestGetPrimaryContact(ERPNextTestSuite):
	def test_returns_primary_row(self):
		contact = _make_contact("Primary GPC")
		deal = _make_deal(contacts=[{"contact": contact.name, "is_primary": 1}])
		result = get_primary_contact(deal)
		self.assertEqual(result.name, contact.name)

	def test_returns_none_when_no_contacts(self):
		deal = _make_deal(contacts=[])
		self.assertIsNone(get_primary_contact(deal))

	def test_falls_back_to_first_when_none_primary(self):
		contact = _make_contact("Only GPC")
		deal = _make_deal(contacts=[{"contact": contact.name, "is_primary": 0}])
		result = get_primary_contact(deal)
		self.assertEqual(result.name, contact.name)


class TestLinkContactToCustomerEnqueues(ERPNextTestSuite):
	"""_link_contact_to_customer only enqueues; it never writes the link synchronously."""

	def test_enqueues_link_job_with_expected_arguments(self):
		contact = _make_contact("Enq LCC")
		customer = _make_customer(f"Enq LCC Co {frappe.generate_hash(length=6)}").name

		with patch("frappe.enqueue") as mock_enqueue:
			_link_contact_to_customer(contact, customer)

		mock_enqueue.assert_called_once()
		args, kwargs = mock_enqueue.call_args
		self.assertEqual(args[0], _JOB)
		self.assertEqual(kwargs["queue"], "default")
		self.assertTrue(kwargs["enqueue_after_commit"])
		self.assertTrue(kwargs["deduplicate"])
		self.assertEqual(kwargs["job_id"], f"link_contact_customer_{contact.name}_{customer}")
		self.assertEqual(kwargs["contact_name"], contact.name)
		self.assertEqual(kwargs["customer_name"], customer)
		self.assertEqual(kwargs["attempt"], 0)

	def test_does_not_enqueue_when_link_already_present_on_doc(self):
		contact = _make_contact("Already LCC")
		customer = _make_customer(f"Already LCC Co {frappe.generate_hash(length=6)}").name
		contact.append("links", {"link_doctype": "Customer", "link_name": customer})

		with patch("frappe.enqueue") as mock_enqueue:
			_link_contact_to_customer(contact, customer)

		mock_enqueue.assert_not_called()

	def test_does_not_write_link_synchronously(self):
		contact = _make_contact("Async LCC")
		customer = _make_customer(f"Async LCC Co {frappe.generate_hash(length=6)}").name

		with patch("frappe.enqueue"):
			_link_contact_to_customer(contact, customer)

		self.assertEqual(_customer_links(contact.name, customer), [])


class TestLinkContactToCustomerJob(ERPNextTestSuite):
	"""link_contact_to_customer_job: the locked write with its own bounded retry."""

	def setUp(self):
		super().setUp()
		# The job commits; a real commit would escape FrappeTestCase's per-test rollback.
		commit_patcher = patch("frappe.db.commit")
		self.mock_commit = commit_patcher.start()
		self.addCleanup(commit_patcher.stop)

	def test_happy_path_adds_link_and_commits(self):
		contact = _make_contact("Job Happy LCC")
		customer = _make_customer(f"Job Happy Co {frappe.generate_hash(length=6)}").name

		link_contact_to_customer_job(contact.name, customer)

		self.assertEqual(len(_customer_links(contact.name, customer)), 1)
		self.assertGreaterEqual(self.mock_commit.call_count, 2)

	def test_noop_when_link_already_exists_after_fresh_fetch(self):
		contact = _make_contact("Job Noop LCC")
		customer = _make_customer(f"Job Noop Co {frappe.generate_hash(length=6)}").name
		contact.append("links", {"link_doctype": "Customer", "link_name": customer})
		contact.save(ignore_permissions=True)

		with patch(_SAVE_DOC) as mock_save:
			link_contact_to_customer_job(contact.name, customer)

		mock_save.assert_not_called()
		self.assertEqual(len(_customer_links(contact.name, customer)), 1)

	def test_timestamp_mismatch_reenqueues_with_next_attempt(self):
		contact = _make_contact("Job TS LCC")
		customer = _make_customer(f"Job TS Co {frappe.generate_hash(length=6)}").name

		with (
			patch(_SAVE_DOC, side_effect=frappe.exceptions.TimestampMismatchError()),
			patch("frappe.enqueue") as mock_enqueue,
			patch("frappe.db.rollback") as mock_rollback,
		):
			link_contact_to_customer_job(contact.name, customer, attempt=0)

		mock_rollback.assert_called_once()
		mock_enqueue.assert_called_once()
		args, kwargs = mock_enqueue.call_args
		self.assertEqual(args[0], _JOB)
		self.assertEqual(kwargs["attempt"], 1)
		self.assertEqual(kwargs["contact_name"], contact.name)
		self.assertEqual(kwargs["customer_name"], customer)
		self.assertEqual(kwargs["job_id"], f"link_contact_customer_{contact.name}_{customer}_retry1")
		self.assertNotIn("enqueue_after_commit", kwargs)

	def test_sync_lock_busy_reenqueues_with_next_attempt(self):
		contact = _make_contact("Job Busy LCC")
		contact.db_set(HUBSPOT_CONTACT_ID_FIELD, "900010")
		customer = _make_customer(f"Job Busy Co {frappe.generate_hash(length=6)}").name
		lock = MagicMock()
		lock.acquire.return_value = False

		with (
			patch.object(frappe.cache, "lock", return_value=lock),
			patch("frappe.enqueue") as mock_enqueue,
			patch("frappe.db.rollback"),
			patch(_SAVE_DOC) as mock_save,
		):
			link_contact_to_customer_job(contact.name, customer, attempt=2)

		mock_save.assert_not_called()
		lock.release.assert_not_called()
		mock_enqueue.assert_called_once()
		self.assertEqual(mock_enqueue.call_args[1]["attempt"], 3)

	def test_gives_up_at_final_attempt_and_logs(self):
		contact = _make_contact("Job GiveUp LCC")
		customer = _make_customer(f"Job GiveUp Co {frappe.generate_hash(length=6)}").name

		with (
			patch(_SAVE_DOC, side_effect=frappe.exceptions.TimestampMismatchError()),
			patch("frappe.enqueue") as mock_enqueue,
			patch("frappe.db.rollback"),
			patch("frappe.log_error") as mock_log_error,
		):
			link_contact_to_customer_job(contact.name, customer, attempt=4)

		mock_enqueue.assert_not_called()
		mock_log_error.assert_called_once()
		self.assertIn("Contact-Customer link gave up", mock_log_error.call_args.kwargs["title"])

	def test_no_lock_attempted_when_contact_has_no_hubspot_id(self):
		contact = _make_contact("Job NoHS LCC")
		customer = _make_customer(f"Job NoHS Co {frappe.generate_hash(length=6)}").name

		with patch.object(frappe.cache, "lock") as lock_factory:
			link_contact_to_customer_job(contact.name, customer)

		lock_factory.assert_not_called()
		self.assertEqual(len(_customer_links(contact.name, customer)), 1)

	def test_lock_acquired_before_commit_and_released_after_when_hubspot_id_set(self):
		contact = _make_contact("Job Lock LCC")
		contact.db_set(HUBSPOT_CONTACT_ID_FIELD, "900002")
		customer = _make_customer(f"Job Lock Co {frappe.generate_hash(length=6)}").name
		call_order: list[str] = []
		lock = MagicMock()
		lock.acquire.side_effect = lambda: call_order.append("acquire") or True
		lock.release.side_effect = lambda: call_order.append("release")
		self.mock_commit.side_effect = lambda: call_order.append("commit")

		with patch.object(frappe.cache, "lock", return_value=lock) as lock_factory:
			link_contact_to_customer_job(contact.name, customer)

		lock_key = lock_factory.call_args.args[0]
		if isinstance(lock_key, bytes):
			lock_key = lock_key.decode()
		self.assertIn(f"hubspot_sync_lock:{CONTACT_TYPE_ID}:900002", lock_key)
		self.assertEqual(call_order[0], "acquire")
		self.assertEqual(call_order[-1], "release")
		self.assertIn("commit", call_order)
		self.assertEqual(call_order.count("release"), 1)

	def test_returns_cleanly_when_contact_missing(self):
		customer = _make_customer(f"Job MissC Co {frappe.generate_hash(length=6)}").name

		with patch(_SAVE_DOC) as mock_save, patch("frappe.enqueue") as mock_enqueue:
			result = link_contact_to_customer_job("CONTACT-DOES-NOT-EXIST-XYZ", customer)

		self.assertIsNone(result)
		mock_save.assert_not_called()
		mock_enqueue.assert_not_called()

	def test_returns_cleanly_when_customer_missing(self):
		contact = _make_contact("Job MissCust LCC")

		with patch(_SAVE_DOC) as mock_save, patch("frappe.enqueue") as mock_enqueue:
			result = link_contact_to_customer_job(contact.name, "CUSTOMER-DOES-NOT-EXIST-XYZ")

		self.assertIsNone(result)
		mock_save.assert_not_called()
		mock_enqueue.assert_not_called()
