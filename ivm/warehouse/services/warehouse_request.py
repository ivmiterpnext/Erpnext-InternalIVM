from dataclasses import asdict, dataclass, field
from typing import Any, NamedTuple

import erpnext
import frappe
from frappe.model.document import Document
from frappe.utils import get_link_to_form

from ivm.deployments.services import bins
from ivm.warehouse.doctype.warehouse_request.warehouse_request import is_build_request
from ivm.warehouse.services.machine import apply_machine_data, fetch_machine
from ivm.warehouse.services.pick_list import create_pick_list, delete_draft_pick_list, serialize_pick_list

_COMMON_DETAIL_FIELDS = ["machine_name", "label_color", "offline_sales", "notes"]


class _TableConfig(NamedTuple):
	reason: str
	doctype: str
	extra_fields: list[str]


_TABLE_CONFIG: dict[str, _TableConfig] = {
	"custom_deployment_smartstation_details": _TableConfig(
		reason="Build Machine",
		doctype="Deployment SmartStation Details",
		extra_fields=["card_reader_type", "machine_key"],
	),
	"custom_deployment_smartlocker_details": _TableConfig(
		reason="Build Locker",
		doctype="Deployment SmartLocker Details",
		extra_fields=[],
	),
	"custom_deployment_smartsync_details": _TableConfig(
		reason="Build Locker",
		doctype="Deployment SmartSync Details",
		extra_fields=[],
	),
	"custom_deployment_smartvault_details": _TableConfig(
		reason="Build Vault",
		doctype="Deployment SmartVault Details",
		extra_fields=[],
	),
	"custom_deployment_smarttower_details": _TableConfig(
		reason="Build Tower",
		doctype="Deployment SmartTower Details",
		extra_fields=[],
	),
	"custom_deployment_smartcenter_details": _TableConfig(
		reason="Build Kiosk",
		doctype="Deployment SmartCenter Details",
		extra_fields=[
			"kiosk_options",
			"kvm_switch_options",
			"monitor_options",
			"network_options",
			"network_port_in_bins",
			"interior_kiosk_lighting",
			"locker_bin_door_type",
			"countertop_color",
			"ada_side_table",
			"kiosk_side_for_table",
			"monitor_mount",
		],
	),
}


_BUILD_TARGET_WAREHOUSE = "Build In Progress - I"
_TARGET_WAREHOUSE_BY_REASON: dict[str, str] = {
	**{config.reason: _BUILD_TARGET_WAREHOUSE for config in _TABLE_CONFIG.values()},
	"Shipping Request": "Ready to Ship - I",
	"Technician Supply": "Ready for Technician - I",
}


class _PendingRequest(NamedTuple):
	row: Document
	icorp_data: dict[str, Any]
	machine_name: str


@dataclass
class _BuildRequestResult:
	created: list[str] = field(default_factory=list)
	skipped: int = 0
	failed: list[str] = field(default_factory=list)
	missing_bin_numbers: list[str] = field(default_factory=list)
	not_full: list[str] = field(default_factory=list)

	@property
	def has_blocking_issues(self) -> bool:
		return bool(self.failed or self.missing_bin_numbers or self.not_full)


def _machine_name(row: Document) -> str:
	return row.get("machine_name") or row.name


def _rows_without_existing_requests(
	project_name: str, reason: str, rows: list[Document], result: _BuildRequestResult
) -> list[Document]:
	requested_machines = set(
		frappe.get_all(
			"Warehouse Request",
			filters={"related_project": project_name, "request_reason": reason},
			pluck="machine_name",
		)
	)
	new_rows = [row for row in rows if _machine_name(row) not in requested_machines]
	result.skipped = len(rows) - len(new_rows)
	return new_rows


def _check_bin_readiness(rows: list[Document], result: _BuildRequestResult) -> None:
	for row in rows:
		machine_name = _machine_name(row)
		if bins.storage_bins_missing_numbers(row.get("bins_data")):
			result.missing_bin_numbers.append(machine_name)
			continue
		fill_issue = bins.column_fill_issue(row)
		if fill_issue:
			result.not_full.append(f"{machine_name} ({fill_issue})")


def _lookup_machines(
	rows: list[Document], project_client_id: str, result: _BuildRequestResult
) -> list[_PendingRequest]:
	pending: list[_PendingRequest] = []
	for row in rows:
		machine_name = _machine_name(row)
		icorp_data = fetch_machine(machine_name, row.get("icorp_client_id") or project_client_id)
		if icorp_data is None:
			result.failed.append(machine_name)
			continue
		pending.append(_PendingRequest(row=row, icorp_data=icorp_data, machine_name=machine_name))
	return pending


def _insert_build_request(
	project: Document, config: _TableConfig, pending: _PendingRequest, location_name: str
) -> Document:
	row, icorp_data, machine_name = pending

	wr = frappe.new_doc("Warehouse Request")
	# fetch_from on insert fills shipping_address and other Project fields (warehouse_request.json).
	wr.related_project = project.name
	wr.request_reason = config.reason
	wr.schema_version = 2
	wr.source_detail_doctype = config.doctype
	wr.source_detail_row = row.name
	wr.customer = project.customer
	wr.locale = project.get("locale")
	wr.machine_ownership_status = project.get("machine_ownership_status")
	wr.contact = project.get("contact_name")
	wr.subject = f"{location_name} - {config.reason} [{machine_name}]"

	for fieldname in _COMMON_DETAIL_FIELDS + config.extra_fields:
		value = row.get(fieldname)
		if value not in (None, ""):
			wr.set(fieldname, value)

	apply_machine_data(wr, icorp_data)
	wr.insert(ignore_permissions=True)
	return wr


@frappe.whitelist()
def create_build_requests_from_detail_rows(project_name: str, detail_table: str) -> dict:
	"""All-or-nothing: if any row fails validation, no requests are created."""
	config = _TABLE_CONFIG.get(detail_table)
	if not config:
		frappe.throw(f"Unknown detail table: {detail_table}")

	project = frappe.get_doc("Project", project_name)
	rows = project.get(detail_table) or []

	if not rows:
		frappe.throw(f"No rows found in {detail_table} on project {project_name}.")

	if not project.get("customer"):
		frappe.throw("Customer is not set on this Project. Cannot look up machines in iCorp.")

	project_client_id = project.get("icorp_client_id")
	if not project_client_id:
		frappe.throw(
			"iCorp Client is not set on this deployment. "
			"Please set it on the Project before generating build requests."
		)
	if not project.get("custom_shipping_address"):
		frappe.throw(
			"Shipping Address is not set on this Project. Please set it before generating build requests."
		)

	result = _BuildRequestResult()
	new_rows = _rows_without_existing_requests(project_name, config.reason, rows, result)

	_check_bin_readiness(new_rows, result)
	if result.has_blocking_issues:
		return asdict(result)

	pending = _lookup_machines(new_rows, project_client_id, result)
	if result.has_blocking_issues:
		return asdict(result)

	location_name = (project.get("project_name") or project_name).split(" - ", 1)[0]
	result.created = [_insert_build_request(project, config, item, location_name).name for item in pending]
	return asdict(result)


def _target_warehouse_for_reason(request_reason: str | None) -> str | None:
	warehouse = _TARGET_WAREHOUSE_BY_REASON.get(request_reason)
	if not warehouse:
		return None
	return warehouse if frappe.db.exists("Warehouse", warehouse) else None


@frappe.whitelist()
def get_or_create_warehouse_request_pick_list(warehouse_request: str) -> dict:
	request = frappe.db.get_value(
		"Warehouse Request", warehouse_request, ["pick_list", "request_reason"], as_dict=True
	)
	if not request:
		frappe.throw(f"Warehouse Request {warehouse_request} not found.", frappe.DoesNotExistError)

	if request.pick_list:
		return serialize_pick_list(frappe.get_doc("Pick List", request.pick_list))

	pl_name = create_pick_list(erpnext.get_default_company())
	frappe.db.set_value("Warehouse Request", warehouse_request, "pick_list", pl_name)

	target_warehouse = _target_warehouse_for_reason(request.request_reason)
	if target_warehouse:
		frappe.db.set_value("Pick List", pl_name, "parent_warehouse", target_warehouse)

	return {
		"pick_list": pl_name,
		"submitted": False,
		"target_warehouse": target_warehouse,
		"items": [],
	}


@frappe.whitelist()
def get_warehouse_request_linked_docs(warehouse_request: str) -> dict:
	pick_list = frappe.db.get_value("Warehouse Request", warehouse_request, "pick_list")
	docstatus = frappe.db.get_value("Pick List", pick_list, "docstatus") if pick_list else None

	stock_entry = None
	if pick_list and docstatus == 1:
		stock_entry = frappe.db.get_value(
			"Stock Entry", {"pick_list": pick_list, "docstatus": ["!=", 2]}, "name"
		)

	delivery_note = frappe.db.get_value(
		"Delivery Note",
		{"custom_related_warehouse_request": warehouse_request, "docstatus": ["!=", 2]},
		"name",
	)

	return {
		"pick_list": pick_list,
		"pick_list_submitted": docstatus == 1,
		"stock_entry": stock_entry,
		"delivery_note": delivery_note,
	}


@frappe.whitelist()
def reset_warehouse_request_pick_list(warehouse_request: str) -> dict:
	pl_name = frappe.db.get_value("Warehouse Request", warehouse_request, "pick_list")

	if not pl_name:
		return {"success": False, "message": "No pick list linked"}

	frappe.db.set_value("Warehouse Request", warehouse_request, "pick_list", None)
	delete_draft_pick_list(pl_name)

	return {"success": True}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def warehouse_request_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link field search query that shows 'WR-XXXXX - Subject' in dropdowns."""
	return frappe.db.sql(
		"""
		SELECT
			name,
			CASE
				WHEN subject IS NOT NULL AND subject != ''
				THEN CONCAT(name, ' - ', subject)
				ELSE name
			END as description
		FROM `tabWarehouse Request`
		WHERE
			(name LIKE %(txt)s OR subject LIKE %(txt)s)
			AND docstatus < 2
		ORDER BY modified DESC
		LIMIT %(start)s, %(page_len)s
		""",
		{"txt": f"%{txt}%", "start": start, "page_len": page_len},
	)


@frappe.whitelist()
def create_shipping_request_from_build(build_warehouse_request: str) -> str:
	build_wr = frappe.get_doc("Warehouse Request", build_warehouse_request)

	if not is_build_request(build_wr.request_reason):
		frappe.throw(f"Warehouse Request {build_warehouse_request} is not a Build request.")

	if build_wr.status != "Crated - Ready to Ship":
		frappe.throw(
			f"Warehouse Request {build_warehouse_request} must be in "
			"'Crated - Ready to Ship' status to create a Shipping Request."
		)

	if not build_wr.pick_list:
		frappe.throw(f"Warehouse Request {build_warehouse_request} has no Pick List.")

	pl_docstatus = frappe.db.get_value("Pick List", build_wr.pick_list, "docstatus")
	if pl_docstatus != 1:
		frappe.throw(f"Pick List {build_wr.pick_list} must be submitted before creating a Shipping Request.")

	existing = frappe.db.get_value(
		"Warehouse Request",
		{"source_build_request": build_warehouse_request, "request_reason": "Shipping Request"},
		"name",
	)
	if existing:
		frappe.msgprint(
			f"Shipping Request {get_link_to_form('Warehouse Request', existing)} already exists for this Build.",
			title="Shipping Request Exists",
			indicator="blue",
		)
		return existing

	shipping_wr = frappe.new_doc("Warehouse Request")
	shipping_wr.request_reason = "Shipping Request"
	shipping_wr.source_build_request = build_warehouse_request
	shipping_wr.related_project = build_wr.related_project
	shipping_wr.customer = build_wr.customer
	shipping_wr.status = "New"
	shipping_wr.subject = f"Ship {build_wr.request_reason} - {build_wr.name}"
	shipping_wr.insert(ignore_permissions=True)

	return shipping_wr.name


def _build_equipment_info_description(wr) -> str:
	lines = [
		f"Equipment Information Has Been Added to {wr.name}",
		"",
		f"Project: {wr.subject or ''} {wr.machine_name or ''}",
		"",
		f"Machine Name: {wr.machine_name or ''}",
		f"PROSE Number: {wr.prose_number or ''}",
		f"Serial Number: {wr.serial_number or ''}",
		f"LAN MAC Address: {wr.lan_mac_address or ''}",
		f"WiFi MAC Address: {wr.wifi_mac_address or ''}",
	]

	rfid_rows = wr.get("rfid_settings") or []
	if rfid_rows:
		lines.append("")
		for idx, row in enumerate(rfid_rows, start=1):
			lines.append(
				f"RFID Setting {idx}: "
				f"Facility Code Start {row.facility_code_start_position}, "
				f"Facility Code Length {row.facility_code_length}, "
				f"Employee ID Start {row.employee_id_start_position}, "
				f"Employee ID Length {row.employee_id_length}, "
				f"Target Number Base {row.target_number_base}, "
				f"Bit Size {row.bit_size}, "
				f"Bit Reverse {'Yes' if row.bit_reverse_feature else 'No'}"
			)

	return "<br>".join(lines)


@frappe.whitelist()
def get_equipment_info_task(warehouse_request: str) -> str | None:
	return frappe.db.get_value(
		"Task",
		{"custom_warehouse_request": warehouse_request, "type": "add machine info"},
		"name",
	)


@frappe.whitelist()
def send_equipment_info_to_ics(warehouse_request: str) -> str:
	wr = frappe.get_doc("Warehouse Request", warehouse_request)

	if (wr.schema_version or 0) < 2:
		frappe.throw("This action is only available for the schema v2 Warehouse Request layout.")

	if not is_build_request(wr.request_reason):
		frappe.throw("This action is only available for Build requests.")

	existing = get_equipment_info_task(warehouse_request)
	if existing:
		return existing

	task = frappe.get_doc(
		{
			"doctype": "Task",
			"subject": f"Add Equipment Information into CSS for {wr.machine_name} and {wr.customer}",
			"status": "Open",
			"type": "add machine info",
			"custom_customer": wr.customer,
			"project": wr.related_project,
			"custom_warehouse_request": wr.name,
			"custom_assigned_to": wr.owner,
			"description": _build_equipment_info_description(wr),
		}
	)
	task.insert(ignore_permissions=True)

	return task.name
