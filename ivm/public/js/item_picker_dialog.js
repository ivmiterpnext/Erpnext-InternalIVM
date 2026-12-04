frappe.provide("ivm");

const ITEM_PICKER_ROOT_WAREHOUSE = "All Warehouses - I";

/**
 * ItemPickerDialog - Single persistent dialog for building a Warehouse Request Pick List.
 * Ported from the Item Scanner page; hosted inside a dialog instead of a page.
 *
 * @example
 * new ivm.ItemPickerDialog({
 *     warehouse_request: frm.doc.name,
 *     on_change: () => frm.reload_doc(),
 * }).show();
 */
ivm.ItemPickerDialog = class {
	constructor(config) {
		this.warehouse_request = config.warehouse_request;
		this.on_change = config.on_change || (() => {});

		this.dialog = null;
		this.$content = null;
		this.item_name_field = null;
		this.search_scope_field = null;

		this.pick_list = null;
		this.pick_list_submitted = false;
		this.stock_entry = null;
		this.scanned_items = []; // mirrors Pick List locations for rendering
		this.last_search_scope = ITEM_PICKER_ROOT_WAREHOUSE;
		this._recovering = false;
	}

	show() {
		if (!this.dialog) {
			this._build_dialog();
		}
		this.dialog.show();
		this.load_pick_list();
	}

	_build_dialog() {
		const me = this;

		this.dialog = new frappe.ui.Dialog({
			title: __("Pick Items"),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "content_html" }],
			primary_action_label: __("Submit Pick List"),
			primary_action: () => me.submit_pick_list(),
		});

		this.$content = this.dialog.fields_dict.content_html.$wrapper;
		this.$content.html(`
			<div class="picker-search-section">
				<div class="search-filter-row" style="display: flex; gap: 15px; margin-bottom: 15px; flex-wrap: wrap;">
					<div style="flex: 1 1 200px;" id="picker-item-name-field"></div>
					<div style="flex: 1 1 200px;" id="picker-search-scope-field"></div>
				</div>
				<div class="search-results-panel"></div>
				<div class="breakdown-panel" style="display: none;"></div>
			</div>
			<div class="picked-items-section" style="margin-top: 20px;">
				<div style="margin-bottom: 10px;">
					<h5 style="display: inline-block; margin: 0;">${__("Currently Picked Items")}</h5>
					<a class="pick-list-link" href="#" style="margin-left: 10px;"></a>
				</div>
				<table class="table table-bordered">
					<thead>
						<tr>
							<th>${__("Item Code")}</th>
							<th>${__("Item Name")}</th>
							<th>${__("Warehouse")}</th>
							<th class="text-center">${__("Available")}</th>
							<th>${__("Qty")}</th>
							<th>${__("UOM")}</th>
							<th></th>
						</tr>
					</thead>
					<tbody class="picked-items-tbody"></tbody>
				</table>
				<button class="btn btn-default btn-xs clear-all-btn">${__("Clear All")}</button>
			</div>
		`);

		this.item_name_field = frappe.ui.form.make_control({
			parent: this.$content.find("#picker-item-name-field"),
			df: {
				fieldtype: "Data",
				label: __("Item Name"),
				fieldname: "item_name_search",
				placeholder: __("Type at least 2 characters..."),
			},
			render_input: true,
		});

		this.search_scope_field = frappe.ui.form.make_control({
			parent: this.$content.find("#picker-search-scope-field"),
			df: {
				fieldtype: "Link",
				label: __("Search Under"),
				fieldname: "search_scope",
				options: "Warehouse",
				onchange: () => {
					const scope = me.search_scope_field.get_value();
					if (scope) me.last_search_scope = scope;
					me.run_item_search();
				},
				get_query: () => {
					return { filters: { disabled: 0 } };
				},
			},
			render_input: true,
		});
		this.search_scope_field.set_value(this.last_search_scope);

		const debounced_search = frappe.utils.debounce(() => me.run_item_search(), 300);
		this.item_name_field.$input.on("input", debounced_search);

		// Single delegated handler per dialog; tbody contents are re-rendered, the tbody itself is kept.
		this.$content
			.find(".picked-items-tbody")
			.on("change", "input.qty-input", function () {
				if (me.pick_list_submitted) return;
				const index = $(this).closest("tr").data("index");
				me.update_qty(index, this.value);
			})
			.on("click", "button.remove-item-btn", function () {
				if (me.pick_list_submitted) return;
				const index = $(this).closest("tr").data("index");
				me.remove_item(index);
			});

		this.$content.find(".clear-all-btn").on("click", () => {
			if (!me.scanned_items.length) return;
			frappe.confirm(__("Remove all scanned items from the pick list?"), () => {
				frappe.call({
					method: "ivm.warehouse.services.pick_list.clear_pick_list_items",
					args: { pick_list: me.pick_list },
					error_handlers: me._pick_list_error_handlers(),
					callback: (r) => {
						if (r.message && r.message.success) {
							me.scanned_items = [];
							me.render_picked_items();
							me.update_submit_button();
							me.on_change();
						}
					},
				});
			});
		});

		this._refresh_controls_state();
	}

	load_pick_list() {
		frappe.call({
			method: "ivm.warehouse.services.warehouse_request.get_or_create_warehouse_request_pick_list",
			args: { warehouse_request: this.warehouse_request },
			callback: (r) => {
				if (r.message) {
					this.pick_list = r.message.pick_list;
					this.pick_list_submitted = r.message.submitted || false;
					this.stock_entry = r.message.stock_entry || null;
					this.scanned_items = r.message.items || [];
					const label = this.pick_list_submitted
						? `${this.pick_list} (Submitted)`
						: this.pick_list;
					this.$content
						.find(".pick-list-link")
						.text(label)
						.attr("href", `/app/pick-list/${encodeURIComponent(this.pick_list)}`);
					this.render_picked_items();
					this.update_submit_button();
					this._refresh_controls_state();
					if (this.pick_list_submitted) {
						this._alert_already_submitted();
					}
				}
			},
		});
	}

	_refresh_controls_state() {
		if (!this.item_name_field) return;

		const is_locked = this.pick_list_submitted;

		this.item_name_field.$input.prop("disabled", is_locked);
		this.search_scope_field.$input.prop("disabled", is_locked);
		this.$content.find(".clear-all-btn").prop("disabled", is_locked);

		this.$content.find(".breakdown-panel").hide();
		this.$content.find(".search-results-panel").empty();
	}

	_alert_already_submitted() {
		const link = this.stock_entry
			? `<a href="/app/stock-entry/${this.stock_entry}">View Stock Entry</a>`
			: `<a href="/app/pick-list/${this.pick_list}">View Pick List</a>`;
		frappe.show_alert(
			{ message: `Pick List already submitted. ${link}`, indicator: "blue" },
			10
		);
	}

	_pick_list_error_handlers() {
		return { DoesNotExistError: () => this._recover_stale_pick_list() };
	}

	_recover_stale_pick_list() {
		if (this._recovering) return;
		this._recovering = true;
		frappe.show_alert(
			{
				message: __(
					"This pick list is no longer available (it may have been reset). Reloading..."
				),
				indicator: "orange",
			},
			5
		);
		this.load_pick_list();
		this._recovering = false;
	}

	run_item_search() {
		const txt = (this.item_name_field.get_value() || "").trim();
		const scope = this.search_scope_field.get_value() || this.last_search_scope;
		const $results = this.$content.find(".search-results-panel");

		if (this.pick_list_submitted) {
			return;
		}

		if (txt.length < 2) {
			$results.empty();
			return;
		}

		frappe.call({
			method: "ivm.warehouse.services.inventory.search_items_by_name",
			args: { txt: txt, parent_warehouse: scope },
			callback: (r) => {
				this.render_search_results(r.message || []);
			},
		});
	}

	render_search_results(results) {
		const $results = this.$content.find(".search-results-panel");

		if (!results.length) {
			$results.html(
				`<div class="text-muted">${__(
					"No items found with available stock in this scope"
				)}</div>`
			);
			return;
		}

		$results.html(`
			<table class="table table-bordered">
				<thead>
					<tr>
						<th>${__("Item Code")}</th>
						<th>${__("Item Name")}</th>
						<th style="width:15%">${__("Total Qty")}</th>
						<th style="width:15%">${__("UOM")}</th>
						<th style="width:10%"></th>
					</tr>
				</thead>
				<tbody>
				${results
					.map(
						(row, idx) => `
					<tr>
						<td>${row.item_code}</td>
						<td>${row.item_name}</td>
						<td class="text-center">${row.total_qty}</td>
						<td>${row.stock_uom}</td>
						<td class="text-center">
							<button class="btn btn-xs btn-primary search-result-select" data-idx="${idx}">${__(
							"Select"
						)}</button>
						</td>
					</tr>
				`
					)
					.join("")}
				</tbody>
			</table>
		`);

		$results.find(".search-result-select").on("click", (e) => {
			const idx = $(e.currentTarget).data("idx");
			const row = results[idx];
			const scope = this.search_scope_field.get_value() || this.last_search_scope;
			this.select_search_result(row.item_code, scope);
		});
	}

	select_search_result(item_code, scope) {
		frappe.call({
			method: "ivm.warehouse.services.inventory.get_item_with_warehouse",
			args: { item_code: item_code, parent_warehouse: scope },
			callback: (r) => {
				if (!r.message || !r.message.warehouses || r.message.warehouses.length === 0) {
					frappe.show_alert(
						{
							message: __("No stock found for this item in the selected scope"),
							indicator: "orange",
						},
						5
					);
					return;
				}
				this.show_breakdown_panel(r.message);
			},
		});
	}

	show_breakdown_panel(item_data) {
		const rows = this._build_bay_rows(item_data);

		this.$content.find(".search-filter-row").hide();

		const $searchPanel = this.$content.find(".search-results-panel");
		const $panel = this.$content.find(".breakdown-panel");

		$searchPanel.hide();
		$panel.show().html(`
			<div style="margin-bottom: 10px;">
				<a href="#" class="search-back-link">&larr; ${__("Back to search")}</a>
			</div>
			<h5>${item_data.item_name} (${item_data.item_code})</h5>
			<div class="breakdown-table-container"></div>
			<button class="btn btn-primary search-add-btn" style="margin-top: 15px;">${__(
				"Add to Pick List"
			)}</button>
		`);

		this._render_bay_table($panel.find(".breakdown-table-container"), rows);

		$panel.find(".search-back-link").on("click", (e) => {
			e.preventDefault();
			this.show_search_panel();
		});

		$panel.find(".search-add-btn").on("click", async () => {
			await this._save_bay_breakdown(item_data, rows);
			this.show_search_panel();
		});
	}

	show_search_panel() {
		this.$content.find(".breakdown-panel").hide();
		this.$content.find(".search-results-panel").show();
		this.$content.find(".search-filter-row").show();
	}

	_build_bay_rows(item_data) {
		const existing_for_item = this.scanned_items.filter(
			(i) => i.item_code === item_data.item_code
		);
		const bay_map = new Map(
			item_data.warehouses.map((w) => [
				w.warehouse,
				{ available_qty: w.available_qty, top_level_warehouse: w.top_level_warehouse },
			])
		);
		existing_for_item.forEach((r) => {
			if (!bay_map.has(r.warehouse)) {
				bay_map.set(r.warehouse, {
					available_qty: r.available_qty,
					top_level_warehouse: r.top_level_warehouse || r.warehouse,
				});
			}
		});

		const rows = [...bay_map.entries()].map(([warehouse, info]) => {
			const existing = existing_for_item.find((r) => r.warehouse === warehouse);
			return {
				warehouse,
				available_qty: info.available_qty,
				top_level_warehouse: info.top_level_warehouse,
				row_name: existing ? existing.row_name : null,
				qty: existing ? existing.qty : 0,
			};
		});
		rows.sort((a, b) =>
			a.warehouse.localeCompare(b.warehouse, undefined, {
				numeric: true,
				sensitivity: "base",
			})
		);
		return rows;
	}

	_render_bay_table($wrapper, rows) {
		const render = () => {
			const total = rows.reduce((s, r) => s + r.qty, 0);
			$wrapper.html(`
				<table class="table table-bordered">
					<thead>
						<tr>
							<th style="width:35%">${__("Warehouse")}</th>
							<th style="width:35%">${__("Bay")}</th>
							<th style="width:15%">${__("Available")}</th>
							<th style="width:15%">${__("Qty to Pick")}</th>
						</tr>
					</thead>
					<tbody>
					${rows
						.map(
							(r, idx) => `
						<tr>
							<td>${r.top_level_warehouse}</td>
							<td>${r.warehouse}</td>
							<td class="text-center">${r.available_qty}</td>
							<td>
								<input type="number"
									class="form-control input-sm bay-qty-input"
									data-idx="${idx}"
									min="0"
									max="${r.available_qty}"
									value="${r.qty}">
							</td>
						</tr>
					`
						)
						.join("")}
					</tbody>
				</table>
				<div class="text-muted">${__("Total")}: <span class="bay-breakdown-total">${total}</span></div>
			`);
			$wrapper.find(".bay-qty-input").on("change input", function () {
				const idx = $(this).data("idx");
				let val = parseInt($(this).val()) || 0;
				if (val > rows[idx].available_qty) {
					frappe.show_alert(
						{
							message: __("Only {0} available in {1}", [
								rows[idx].available_qty,
								rows[idx].warehouse,
							]),
							indicator: "red",
						},
						4
					);
					val = rows[idx].qty;
					$(this).val(val);
				}
				rows[idx].qty = val;
				$wrapper.find(".bay-breakdown-total").text(rows.reduce((s, r) => s + r.qty, 0));
			});
		};
		render();
	}

	async _save_bay_breakdown(item_data, rows) {
		for (const r of rows) {
			let result;
			if (r.qty > 0 && !r.row_name) {
				result = await this._add_new_row_async(
					item_data,
					r.warehouse,
					r.available_qty,
					r.qty,
					r.top_level_warehouse
				);
			} else if (r.qty > 0 && r.row_name) {
				result = await this._update_item_qty_async(r, r.qty);
			} else if (r.qty === 0 && r.row_name) {
				result = await this._remove_item_by_row_name_async(r.row_name);
			} else {
				continue;
			}
			if (result && result.ok === false) return;
		}
		this.render_picked_items();
		this.update_submit_button();
		this.play_success_sound();
		this.on_change();
	}

	_update_item_qty(item, new_qty) {
		frappe.call({
			method: "ivm.warehouse.services.pick_list.update_pick_list_item_qty",
			args: { pick_list: this.pick_list, row_name: item.row_name, qty: new_qty },
			error_handlers: this._pick_list_error_handlers(),
			callback: (r) => {
				if (r.message && r.message.success) {
					item.qty = new_qty;
					this.play_success_sound();
					this.render_picked_items();
					this.update_submit_button();
					this.on_change();
				}
			},
		});
	}

	_add_new_row_async(item_data, warehouse, available_qty, qty, top_level_warehouse) {
		const me = this;
		return new Promise((resolve) => {
			frappe.call({
				method: "ivm.warehouse.services.pick_list.add_item_to_pick_list",
				args: {
					pick_list: me.pick_list,
					item_code: item_data.item_code,
					warehouse: warehouse,
					qty: qty,
					item_name: item_data.item_name,
					uom: item_data.stock_uom,
				},
				error_handlers: {
					DoesNotExistError: () => {
						me._recover_stale_pick_list();
						resolve({ ok: false });
					},
				},
				callback: (r) => {
					if (r.message) {
						me.scanned_items.push({
							row_name: r.message.row_name,
							item_code: item_data.item_code,
							item_name: item_data.item_name,
							warehouse: warehouse,
							available_qty: available_qty,
							top_level_warehouse: top_level_warehouse,
							qty: r.message.qty,
							uom: item_data.stock_uom,
						});
					}
					resolve({ ok: true });
				},
			});
		});
	}

	_update_item_qty_async(item, new_qty) {
		const me = this;
		return new Promise((resolve) => {
			frappe.call({
				method: "ivm.warehouse.services.pick_list.update_pick_list_item_qty",
				args: { pick_list: me.pick_list, row_name: item.row_name, qty: new_qty },
				error_handlers: {
					DoesNotExistError: () => {
						me._recover_stale_pick_list();
						resolve({ ok: false });
					},
				},
				callback: (r) => {
					if (r.message && r.message.success) {
						const cached = me.scanned_items.find((i) => i.row_name === item.row_name);
						if (cached) cached.qty = new_qty;
					}
					resolve({ ok: true });
				},
			});
		});
	}

	_remove_item_by_row_name_async(row_name) {
		const me = this;
		return new Promise((resolve) => {
			frappe.call({
				method: "ivm.warehouse.services.pick_list.remove_pick_list_item",
				args: { pick_list: me.pick_list, row_name: row_name },
				error_handlers: {
					DoesNotExistError: () => {
						me._recover_stale_pick_list();
						resolve({ ok: false });
					},
				},
				callback: (r) => {
					if (r.message && r.message.success) {
						const idx = me.scanned_items.findIndex((i) => i.row_name === row_name);
						if (idx !== -1) me.scanned_items.splice(idx, 1);
					}
					resolve({ ok: true });
				},
			});
		});
	}

	render_picked_items() {
		const $tbody = this.$content.find(".picked-items-tbody");

		if (this.scanned_items.length === 0) {
			$tbody.html(`
				<tr class="text-muted">
					<td colspan="7" class="text-center">${__("No items picked yet")}</td>
				</tr>
			`);
			return;
		}

		$tbody.empty();
		[...this.scanned_items].reverse().forEach((item) => {
			const index = this.scanned_items.indexOf(item);
			const qty_class = item.qty > item.available_qty ? "text-danger" : "";
			const disabled_attr = this.pick_list_submitted ? "disabled" : "";
			$tbody.append(`
				<tr data-index="${index}">
					<td>${item.item_code}</td>
					<td>${item.item_name}</td>
					<td><span class="text-muted">${item.warehouse || "Not found"}</span></td>
					<td class="text-center">${item.available_qty || 0}</td>
					<td>
						<input type="number"
							class="form-control input-sm qty-input ${qty_class}"
							value="${item.qty}"
							min="1"
							max="${item.available_qty}"
							${disabled_attr}
							style="width: 80px;">
					</td>
					<td>${item.uom}</td>
					<td class="text-center">
						<button class="btn btn-xs btn-danger remove-item-btn" ${disabled_attr}>
							<i class="fa fa-trash"></i>
						</button>
					</td>
				</tr>
			`);
		});
	}

	update_qty(index, value) {
		const qty = parseInt(value);
		const item = this.scanned_items[index];

		if (qty <= 0) {
			frappe.msgprint("Quantity must be greater than 0");
			this.render_picked_items();
			return;
		}

		if (qty > item.available_qty) {
			frappe.confirm(
				`Only ${item.available_qty} available in ${item.warehouse}. Set quantity to ${item.available_qty}?`,
				() => this._update_item_qty(item, item.available_qty),
				() => this.render_picked_items()
			);
		} else {
			this._update_item_qty(item, qty);
		}
	}

	remove_item(index) {
		const item = this.scanned_items[index];
		frappe.call({
			method: "ivm.warehouse.services.pick_list.remove_pick_list_item",
			args: { pick_list: this.pick_list, row_name: item.row_name },
			error_handlers: this._pick_list_error_handlers(),
			callback: (r) => {
				if (r.message && r.message.success) {
					this.scanned_items.splice(index, 1);
					this.render_picked_items();
					this.update_submit_button();
					this.on_change();
				}
			},
		});
	}

	update_submit_button() {
		if (!this.dialog) return;
		const has_items = this.scanned_items.length > 0;
		const all_have_warehouses = this.scanned_items.every((item) => item.warehouse);
		const all_valid_qty = this.scanned_items.every(
			(item) => item.qty > 0 && item.qty <= item.available_qty
		);
		const can_submit =
			!this.pick_list_submitted && has_items && all_have_warehouses && all_valid_qty;
		this.dialog.get_primary_btn().prop("disabled", !can_submit);
	}

	submit_pick_list() {
		if (this.scanned_items.length === 0) {
			frappe.msgprint("Please pick at least one item");
			return;
		}

		const items_over_stock = this.scanned_items.filter((i) => i.qty > i.available_qty);
		if (items_over_stock.length > 0) {
			const item_names = items_over_stock
				.map((i) => `${i.item_name} (need ${i.qty}, have ${i.available_qty})`)
				.join(", ");
			frappe.msgprint(`Cannot proceed: ${item_names} exceed available stock`);
			return;
		}

		const total_items = this.scanned_items.reduce((sum, item) => sum + item.qty, 0);

		frappe.confirm(
			`Submit Pick List with ${total_items} total items across ${this.scanned_items.length} line(s)? Picked Items can be edited later via Stock Entry if necessary.`,
			() => {
				frappe.call({
					method: "ivm.warehouse.services.pick_list.submit_pick_list",
					args: { pick_list: this.pick_list, purpose: "Material Issue" },
					error_handlers: this._pick_list_error_handlers(),
					callback: (r) => {
						if (r.message) {
							this.dialog.hide();
							this.on_change();
						}
					},
				});
			}
		);
	}

	play_success_sound() {}
	play_error_sound() {}
};
