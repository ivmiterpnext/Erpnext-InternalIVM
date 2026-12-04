// Copyright (c) 2023, korecent and contributors
// For license information, please see license.txt

const MAX_RFID_SETTINGS_ROWS = 5;

frappe.ui.form.on("Warehouse Request", {
	setup: function (frm) {
		frm.set_query("source_build_request", function () {
			return {
				filters: {
					related_project: frm.doc.related_project,
					request_reason: ["like", "Build%"],
					status: "Crated - Ready to Ship",
				},
			};
		});
	},

	onload: function (frm) {
		if (!frm.is_new()) {
			frm._server_status = frm.doc.status;
		}
	},

	refresh: function (frm) {
		toggle_rfid_add_row(frm);
		if (!frm._machine_details) {
			frm._machine_details = new ivm.EmbeddedForm({
				parent_form: frm,
				html_field_name: "machine_details_html",
				embedded_doctype_field: "source_detail_doctype",
				dynamic_link_field: "source_detail_row",
				readOnly: true,
				extra_condition: () => frm.doc.schema_version >= 2,
				custom_renderers: {
					bins_data: renderBinsReadOnly,
				},
			});
		}
		// Rendering/clearing on every refresh is now handled automatically by
		// EmbeddedForm's internal frm.refresh hook.

		if (
			!frm.is_new() &&
			frm.doc.schema_version >= 2 &&
			(frm.doc.request_reason || "").includes("Build")
		) {
			frappe.call({
				method: "ivm.warehouse.services.warehouse_request.get_equipment_info_task",
				args: { warehouse_request: frm.doc.name },
				callback: function (r) {
					if (r.message) {
						frm.add_custom_button(
							__("View ICS Task"),
							function () {
								frappe.set_route("Form", "Task", r.message);
							},
							__("View")
						);
					} else {
						frm.add_custom_button(__("Send Equipment Info to ICS"), function () {
							frappe.call({
								method: "ivm.warehouse.services.warehouse_request.send_equipment_info_to_ics",
								args: { warehouse_request: frm.doc.name },
								callback: function (res) {
									if (res.message) {
										frappe.show_alert({
											message: __("Equipment info sent to ICS"),
											indicator: "green",
										});
										frm.reload_doc();
									}
								},
							});
						});
					}
				},
			});
		}

		if (frm.is_new() || !frm.doc.request_reason) return;

		// Update the cached server status on every refresh (which fires after save too)
		frm._server_status = frm.doc.status;

		var is_pick_request =
			frm.doc.request_reason.includes("Build") ||
			frm.doc.request_reason == "Shipping Request" ||
			frm.doc.request_reason == "Technician Supply";
		if (!is_pick_request) return;

		// Non-inventory shipments, and Shipping Requests linked to a Build, skip the
		// Item Scanner — just show a Delivery Note button if one exists.
		var skip_item_scanner =
			frm.doc.request_reason == "Shipping Request" &&
			(frm.doc.non_inventory_shipment || frm.doc.source_build_request);

		frappe.call({
			method: "ivm.warehouse.services.warehouse_request.get_warehouse_request_linked_docs",
			args: { warehouse_request: frm.doc.name },
			callback: function (r) {
				if (!r.message) return;
				var docs = r.message;

				if (skip_item_scanner) {
					if (docs.delivery_note) {
						frm.add_custom_button(
							__("Delivery Note"),
							function () {
								frappe.set_route("Form", "Delivery Note", docs.delivery_note);
							},
							__("View")
						);
					} else if (frm.doc.status === "Closed") {
						add_create_delivery_note_button(frm);
					}
					return;
				}

				if (!docs.pick_list) {
					frm.add_custom_button(
						__("Begin Picking"),
						function () {
							open_picking(frm);
						},
						__("Stock")
					);
					return;
				}

				if (!docs.pick_list_submitted) {
					frm.add_custom_button(
						__("Continue Picking"),
						function () {
							open_picking(frm);
						},
						__("Stock")
					);
					frm.add_custom_button(
						__("Reset Pick List"),
						function () {
							frappe.confirm(
								__("Delete the current draft Pick List and start fresh?"),
								function () {
									frappe.call({
										method: "ivm.warehouse.services.warehouse_request.reset_warehouse_request_pick_list",
										args: { warehouse_request: frm.doc.name },
										callback: function (res) {
											if (res.message && res.message.success) {
												frm.reload_doc();
											} else {
												frappe.msgprint(
													(res.message && res.message.message) ||
														__("Could not reset pick list")
												);
											}
										},
									});
								}
							);
						},
						__("Stock")
					);
					return;
				}

				frm.add_custom_button(
					__("Pick List"),
					function () {
						frappe.set_route("Form", "Pick List", docs.pick_list);
					},
					__("View")
				);

				if (docs.stock_entry) {
					frm.add_custom_button(
						__("Stock Entry"),
						function () {
							frappe.set_route("Form", "Stock Entry", docs.stock_entry);
						},
						__("View")
					);
				}

				if (frm.doc.request_reason === "Technician Supply") return;

				if (docs.delivery_note) {
					frm.add_custom_button(
						__("Delivery Note"),
						function () {
							frappe.set_route("Form", "Delivery Note", docs.delivery_note);
						},
						__("View")
					);
				} else if (frm.doc.status === "Closed") {
					add_create_delivery_note_button(frm);
				}
			},
		});
	},

	non_inventory_shipment: function (frm) {
		if (!frm.doc.non_inventory_shipment || !frm.doc.pick_list) return;

		frappe.db.get_value("Pick List", frm.doc.pick_list, "docstatus").then((r) => {
			frm.set_value("non_inventory_shipment", 0);
			if (r.message.docstatus === 1) {
				frappe.msgprint(
					__(
						"This Warehouse Request already has a submitted Pick List and cannot be marked as a Non-Inventory Shipment."
					)
				);
			} else {
				frappe.msgprint(
					__(
						'A Pick List already exists for this Warehouse Request. Use "Reset Pick List" to delete it before marking this as a Non-Inventory Shipment.'
					)
				);
			}
		});
	},

	after_save: function (frm) {
		if (!frm.doc.request_reason || !frm.doc.request_reason.includes("Build")) return;
		if (frm.doc.status !== "Crated - Ready to Ship") return;

		// Only prompt if status actually changed to "Crated - Ready to Ship" on this save
		if (frm._server_status === "Crated - Ready to Ship") return;

		frappe.confirm(__("Create a Shipping Request for this build?"), function () {
			frappe.call({
				method: "ivm.warehouse.services.warehouse_request.create_shipping_request_from_build",
				args: { build_warehouse_request: frm.doc.name },
				callback: function (r) {
					if (r.message) {
						frappe.set_route("Form", "Warehouse Request", r.message);
					}
				},
			});
		});
	},
});

function open_picking(frm) {
	if (frm.doc.request_reason == "Technician Supply") {
		new ivm.ItemPickerDialog({
			warehouse_request: frm.doc.name,
			on_change: function () {
				frm.reload_doc();
			},
		}).show();
		return;
	}

	frappe.set_route("item_scanner", { warehouse_request: frm.doc.name });
}

function add_create_delivery_note_button(frm) {
	if (!frappe.user.has_role("Warehouse Manager")) return;

	frm.add_custom_button(
		__("Create Delivery Note"),
		function () {
			frappe.call({
				method: "ivm.warehouse.services.delivery_note.create_delivery_note_from_warehouse_request",
				args: { warehouse_request_name: frm.doc.name },
				freeze: true,
				freeze_message: __("Creating Delivery Note..."),
				callback: function () {
					frm.reload_doc();
				},
			});
		},
		__("Stock")
	);
}

function toggle_rfid_add_row(frm) {
	var grid = frm.fields_dict.rfid_settings.grid;
	var at_limit = (frm.doc.rfid_settings || []).length >= MAX_RFID_SETTINGS_ROWS;
	grid.cannot_add_rows = at_limit;
	grid.refresh();
}

frappe.ui.form.on("Board RFID Settings", {
	rfid_settings_add: function (frm) {
		toggle_rfid_add_row(frm);
	},
	rfid_settings_remove: function (frm) {
		toggle_rfid_add_row(frm);
	},
});
