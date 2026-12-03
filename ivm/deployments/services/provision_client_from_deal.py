"""
Contact helpers for CRM Deals, shared by Customer resolution
(ivm.integrations.hubspot.customer_resolution) and the client portal.

Nothing here talks to iCorp. iCorp contacts and clients are created only on
explicit user action from the Customer form (see
ivm.machine_hardware_management.doctype.icorp_client_link.icorp_client_link
.create_icorp_client_for_customer, which uses ivm.integrations.icorp.provisioning).

Contact-to-Customer linking is asynchronous. ``_link_contact_to_customer`` only
enqueues ``link_contact_to_customer_job``, which does the locked write. Callers
must not assume the link exists right after calling ``_link_contact_to_customer``.
"""

from __future__ import annotations

from typing import Any

import frappe

from ivm.integrations.hubspot.constants import CONTACT_TYPE_ID, HUBSPOT_CONTACT_ID_FIELD
from ivm.integrations.hubspot.sync_utils import SyncLockBusy, save_doc

_LOG = "ivm.deployments.provision_client"
_LINK_JOB_METHOD = "ivm.deployments.services.provision_client_from_deal.link_contact_to_customer_job"
_MAX_LINK_ATTEMPTS = 5


def _link_contact_to_customer(contact_doc: Any, customer_name: str) -> None:
	"""Enqueue the Contact -> Customer link. Does NOT write the link synchronously.

	If the link already exists on ``contact_doc``, returns without enqueueing.
	Otherwise enqueues ``link_contact_to_customer_job`` (after the current
	transaction commits). The job acquires the per-contact HubSpot sync lock,
	commits to clear its snapshot, reads the fresh Contact, and writes the link.
	Callers (apply_deal_customer, _backfill_won_deal_customer) therefore must not
	assume the link is present right after this call returns.
	"""
	for link in contact_doc.get("links") or []:
		if link.link_doctype == "Customer" and link.link_name == customer_name:
			return

	frappe.enqueue(
		_LINK_JOB_METHOD,
		queue="default",
		enqueue_after_commit=True,
		job_id=f"link_contact_customer_{contact_doc.name}_{customer_name}",
		deduplicate=True,
		contact_name=contact_doc.name,
		customer_name=customer_name,
		attempt=0,
	)


def link_contact_to_customer_job(contact_name: str, customer_name: str, attempt: int = 0) -> None:
	"""RQ job: write the Contact -> Customer link under the per-contact HubSpot lock.

	Sequence: (lock if the Contact has a HubSpot ID) -> commit (clear stale snapshot)
	-> read fresh Contact -> no-op if linked, else append link + save_doc -> commit
	-> release lock. On TimestampMismatchError or SyncLockBusy it rolls back and
	re-enqueues itself with ``attempt + 1``, up to _MAX_LINK_ATTEMPTS attempts; after
	the last attempt it logs to the Error Log and stops.

	Not decorated with ``@retry_via_reenqueue`` on purpose: that decorator's
	lock-key and job-id scheme would collide with sync_contact's and could cause a
	queued contact sync to be silently dropped by dedup. This job manages its own
	lock and its own bounded retry instead.
	"""
	if not frappe.db.exists("Contact", contact_name) or not frappe.db.exists("Customer", customer_name):
		frappe.logger(_LOG).warning(
			f"Skipping Contact-Customer link: Contact '{contact_name}' or Customer '{customer_name}' no longer exists"
		)
		return

	hubspot_contact_id = frappe.db.get_value("Contact", contact_name, HUBSPOT_CONTACT_ID_FIELD)
	held_lock = None
	try:
		if hubspot_contact_id:
			lock_key = frappe.cache.make_key(f"hubspot_sync_lock:{CONTACT_TYPE_ID}:{hubspot_contact_id}")
			lock = frappe.cache.lock(lock_key, timeout=1500, blocking_timeout=30)
			if not lock.acquire():
				raise SyncLockBusy(CONTACT_TYPE_ID, hubspot_contact_id)
			held_lock = lock

		frappe.db.commit()  # clear stale snapshot so the read below sees latest committed data
		doc = frappe.get_doc("Contact", contact_name)

		for link in doc.get("links") or []:
			if link.link_doctype == "Customer" and link.link_name == customer_name:
				return

		doc.append("links", {"link_doctype": "Customer", "link_name": customer_name})
		save_doc(doc, "contact-customer-link")
		frappe.db.commit()

		frappe.logger(_LOG).info(f"Linked Contact '{contact_name}' to Customer '{customer_name}'")
	except (frappe.exceptions.TimestampMismatchError, SyncLockBusy):
		if attempt + 1 < _MAX_LINK_ATTEMPTS:
			frappe.db.rollback()
			frappe.enqueue(
				_LINK_JOB_METHOD,
				queue="default",
				job_id=f"link_contact_customer_{contact_name}_{customer_name}_retry{attempt + 1}",
				contact_name=contact_name,
				customer_name=customer_name,
				attempt=attempt + 1,
			)
		else:
			frappe.log_error(
				title=f"Contact-Customer link gave up: {contact_name} -> {customer_name}",
				message=frappe.get_traceback(with_context=True),
			)
	finally:
		if held_lock is not None:
			try:
				held_lock.release()
			except Exception:
				pass


def get_primary_contact(deal: Any) -> Any | None:
	"""Return the Frappe Contact doc for the deal's primary contact."""
	contacts = deal.get("contacts") or []

	primary_row = next((r for r in contacts if r.is_primary), None)
	if not primary_row and contacts:
		primary_row = contacts[0]

	if not primary_row:
		return None

	return frappe.get_doc("Contact", primary_row.contact)
