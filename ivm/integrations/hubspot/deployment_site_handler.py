"""Fetch and map HubSpot deployment site data for syncing into Frappe.

Provides individual webhook handlers for generic webhook subscriptions on
deployment sites and machines. Machine counts drive placeholder row
generation (see _apply_placeholder_machine_counts); per-machine detail
fetching is not performed here.
"""

from contextlib import contextmanager
from typing import Any

import frappe

from ivm.deals.constants import TABLE_LABELS
from ivm.integrations.hubspot import api
from ivm.integrations.hubspot.constants import (
	DEPLOYMENT_SITE_TYPE_ID,
	HUBSPOT_DEAL_ID_FIELD,
	SITE_COUNT_FIELD_MAP,
	SITE_FIELD_MAP,
)
from ivm.integrations.hubspot.sync_utils import (
	ConcurrentCreateConflict,
	coerce_value,
	enqueue_sync,
	retry_via_reenqueue,
	save_doc,
	set_acting_user,
)

_LOG = "hubspot"


@contextmanager
def _log_error(title: str):
	"""Catch any exception, log it with a traceback, then suppress it.

	HubSpotRateLimitExhausted and ConcurrentCreateConflict are re-raised so
	callers can handle re-enqueueing.
	"""
	try:
		yield
	except (api.HubSpotRateLimitExhausted, ConcurrentCreateConflict):
		raise
	except Exception:
		frappe.log_error(
			title=f"HubSpot: {title}",
			message=frappe.get_traceback(with_context=True),
		)


def _map_properties(
	properties: dict[str, Any],
	field_map: dict[str, str],
	meta: Any | None = None,
) -> dict[str, Any]:
	"""Map HubSpot properties to Frappe field values using *field_map*.

	Skips ``None``/empty values and coerces via ``coerce_value`` when a
	matching field definition is available in *meta*.
	"""
	row: dict[str, Any] = {}
	for hs_key, frappe_key in field_map.items():
		value = properties.get(hs_key)
		if value is None or value == "":
			continue
		df = meta.get_field(frappe_key) if meta else None
		row[frappe_key] = coerce_value(value, df)
	return row


@retry_via_reenqueue(object_type_id=DEPLOYMENT_SITE_TYPE_ID, id_kwarg="hubspot_site_id")
def sync_site(
	hubspot_site_id: int | str,
	attempt: int = 0,
) -> None:
	"""Re-sync a deployment site (properties + equipment-count-driven placeholder rows) into its Deployment Location."""
	set_acting_user()
	site_id_str = str(hubspot_site_id)

	crm_deal_name = _resolve_deal_for_site(site_id_str)
	if not crm_deal_name:
		return

	_sync_site_core(site_id_str, crm_deal_name, trigger_deal_sync=True)


def _sync_site_core(
	hubspot_site_id: str,
	crm_deal_name: str,
	*,
	trigger_deal_sync: bool,
) -> None:
	"""Fetch and upsert a single deployment site into its Deployment Location.

	No blanket exception handling here (per R2) — callers (sync_site, or the
	inline Won-ordering step in deal_handler._sync_deal_core) are responsible
	for what happens on failure.

	If this creates a brand-new Deployment Location and trigger_deal_sync is
	True, enqueues a follow-up sync of the owning deal (e.g. a newly-arrived
	location should trigger the deal to re-evaluate Won status). Pass
	trigger_deal_sync=False when calling this from inside a deal sync that's
	already in progress, to avoid enqueueing a redundant self-resync.
	"""
	site_data = api.get_custom_object(
		DEPLOYMENT_SITE_TYPE_ID,
		hubspot_site_id,
		properties=list(SITE_FIELD_MAP.keys()) + list(SITE_COUNT_FIELD_MAP.keys()),
	)
	properties = site_data.get("properties", {})

	is_new = _upsert_location_from_webhook(
		crm_deal_name,
		hubspot_site_id,
		properties,
	)
	frappe.logger(_LOG).info(f"Synced deployment site {hubspot_site_id} to CRM Deal {crm_deal_name}")

	if is_new and trigger_deal_sync:
		hubspot_deal_id = frappe.db.get_value("CRM Deal", crm_deal_name, HUBSPOT_DEAL_ID_FIELD)
		if hubspot_deal_id:
			from ivm.integrations.hubspot.constants import DEAL_TYPE_ID
			from ivm.integrations.hubspot.deal_handler import sync_deal

			enqueue_sync(
				f"{sync_deal.__module__}.{sync_deal.__name__}",
				DEAL_TYPE_ID,
				str(hubspot_deal_id),
				hubspot_deal_id=str(hubspot_deal_id),
			)


@retry_via_reenqueue(
	type_kwarg="machine_type_id",
	id_kwarg="hubspot_machine_id",
)
def sync_machine(
	machine_type_id: str,
	hubspot_machine_id: int | str,
	attempt: int = 0,
) -> None:
	"""Walk machine → site and enqueue a sync of each associated site."""
	set_acting_user()
	machine_id_str = str(hubspot_machine_id)

	site_ids = api.get_machine_site_ids(machine_type_id, machine_id_str)

	if not site_ids:
		frappe.logger(_LOG).warning(
			f"No deployment site associated with machine {machine_id_str} (type {machine_type_id}) — skipping"
		)
		return

	for site_id in site_ids:
		enqueue_sync(
			f"{sync_site.__module__}.{sync_site.__name__}",
			DEPLOYMENT_SITE_TYPE_ID,
			str(site_id),
			hubspot_site_id=str(site_id),
		)


def _resolve_deal_for_site(site_id: str) -> str | None:
	"""Find the CRM Deal for a site via HubSpot associations, falling back to local lookup.

	Self-heals by creating the CRM Deal if HubSpot has at least one deal
	association for this site but no local CRM Deal record matches yet
	(e.g. the deal's own object.creation event hasn't been processed yet).

	May raise ConcurrentCreateConflict or api.HubSpotRateLimitExhausted —
	the caller (sync_site) handles re-enqueueing.
	"""
	from ivm.integrations.hubspot.deal_handler import ensure_deal_exists

	deal_ids: list = []
	with _log_error(f"failed to fetch deal associations for site {site_id}"):
		deal_ids = api.get_site_deal_ids(site_id)

	for deal_id in deal_ids:
		crm_deal_name = frappe.db.get_value(
			"CRM Deal",
			{HUBSPOT_DEAL_ID_FIELD: str(deal_id)},
			"name",
		)
		if crm_deal_name:
			return crm_deal_name

	crm_deal = frappe.db.get_value(
		"Deployment Location",
		{"hubspot_site_id": site_id},
		"crm_deal",
	)
	if crm_deal:
		return crm_deal

	if deal_ids:
		return ensure_deal_exists(deal_ids[0])

	frappe.logger(_LOG).warning(f"No CRM Deal found for deployment site {site_id} — skipping")
	return None


def _apply_site_properties(loc: Any, site_properties: dict[str, Any]) -> None:
	"""Apply mapped HubSpot site properties to a Deployment Location."""
	meta = frappe.get_meta("Deployment Location")
	for key, value in _map_properties(site_properties, SITE_FIELD_MAP, meta).items():
		loc.set(key, value)


def _parse_count(raw_value: Any, hs_property: str) -> int:
	"""Parse a HubSpot count property defensively. Two of the five
	(smartlocker_count, smartsync_count) are HubSpot *string* properties, not
	number, so blank/non-numeric input is common and must never crash the
	sync. Returns 0 on anything unparseable, logging a warning when the raw
	value was non-empty but not a clean non-negative integer.
	"""
	if raw_value is None:
		return 0
	text = str(raw_value).strip()
	if not text:
		return 0
	if not text.isdigit():
		frappe.logger(_LOG).warning(
			f"HubSpot property '{hs_property}' has non-numeric value '{raw_value}' — treating as 0"
		)
		return 0
	return int(text)


def _apply_placeholder_machine_counts(loc: Any, site_properties: dict[str, Any]) -> None:
	"""Ensure each machine child table has at least as many rows as HubSpot's
	per-type count property says it should, appending placeholder rows (never
	removing existing ones) with sequential names continuing from the current
	row count. Deployers rename placeholders to real machine details later.
	"""
	for hs_property, child_table in SITE_COUNT_FIELD_MAP.items():
		target_count = _parse_count(site_properties.get(hs_property), hs_property)
		existing_rows = loc.get(child_table) or []
		current_count = len(existing_rows)

		if target_count < current_count:
			frappe.logger(_LOG).info(
				f"Deployment Location {getattr(loc, 'name', None) or '(new)'}: "
				f"{hs_property}={target_count} is less than the {current_count} existing "
				f"row(s) already in {child_table} — leaving existing rows untouched"
			)
			continue
		if target_count == current_count:
			continue

		label = TABLE_LABELS.get(child_table, child_table)
		for i in range(current_count + 1, target_count + 1):
			loc.append(child_table, {"machine_name": f"{label} {i}"})


def _upsert_location_from_webhook(
	crm_deal_name: str,
	hubspot_site_id: str,
	site_properties: dict[str, Any],
) -> bool:
	"""Create or update a Deployment Location from HubSpot site data.

	Applies mapped site properties, then ensures each machine child table has
	placeholder rows matching HubSpot's per-type equipment count properties.

	Returns True if a new Deployment Location was created, False if updated.
	"""
	existing_name = frappe.db.get_value(
		"Deployment Location",
		{"hubspot_site_id": hubspot_site_id},
		"name",
	)

	is_new = existing_name is None

	if existing_name:
		loc = frappe.get_doc("Deployment Location", existing_name)
	else:
		loc = frappe.new_doc("Deployment Location")
		loc.crm_deal = crm_deal_name
		loc.hubspot_site_id = hubspot_site_id

	_apply_site_properties(loc, site_properties)

	if not loc.location_name:
		loc.location_name = f"Site {hubspot_site_id}"

	_apply_placeholder_machine_counts(loc, site_properties)

	if existing_name:
		save_doc(loc, "site")
	else:
		loc.insert(ignore_permissions=True)

	action = "Updated" if existing_name else "Created"
	frappe.logger(_LOG).info(f"{action} Deployment Location {loc.name} (HubSpot site {hubspot_site_id})")

	return is_new
