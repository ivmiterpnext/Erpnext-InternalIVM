frappe.provide("ivm");

// IIFE: app_include_js scripts share one global lexical scope, so top-level consts would collide.
(() => {
	const PICK_LIST_API = "ivm.warehouse.services.pick_list";
	const INVENTORY_API = "ivm.warehouse.services.inventory";
	const ROOT_WAREHOUSE = "All Warehouses - I";
	const SEARCH_DEBOUNCE_MS = 300;
	// Dialogs are rebuilt on every open; remove the previous one's modal element here, never during its own close — Bootstrap's hide() is still running synchronously at that point.
	let last_wrapper = null;

	const escape_html = (value) => frappe.utils.escape_html(String(value ?? ""));

	// A function, not a const: __() needs translations loaded, which is not guaranteed at script load.
	const picked_columns = () => [
		{ label: __("Item Code") },
		{ label: __("Item Name") },
		{ label: __("Warehouse") },
		{ label: __("Available"), className: "text-center" },
		{ label: __("Qty") },
		{ label: __("UOM") },
		{ label: "" },
	];

	function build_bay_rows(item_data, picked_items) {
		const picked_by_warehouse = new Map(
			picked_items
				.filter((item) => item.item_code === item_data.item_code)
				.map((item) => [item.warehouse, item])
		);
		const rows = new Map();
		for (const bay of item_data.warehouses) {
			rows.set(bay.warehouse, {
				warehouse: bay.warehouse,
				available_qty: bay.available_qty,
				top_level_warehouse: bay.top_level_warehouse,
				qty: picked_by_warehouse.get(bay.warehouse)?.qty || 0,
			});
		}
		for (const [warehouse, picked] of picked_by_warehouse) {
			if (rows.has(warehouse)) continue;
			rows.set(warehouse, {
				warehouse,
				available_qty: picked.available_qty,
				top_level_warehouse: picked.top_level_warehouse,
				qty: picked.qty,
			});
		}
		return [...rows.values()].sort((a, b) =>
			a.warehouse.localeCompare(b.warehouse, undefined, {
				numeric: true,
				sensitivity: "base",
			})
		);
	}

	function render_bay_table($wrapper, rows, $total) {
		const total = () => rows.reduce((sum, row) => sum + row.qty, 0);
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
						(row, index) => `
					<tr>
						<td>${escape_html(row.top_level_warehouse)}</td>
						<td>${escape_html(row.warehouse)}</td>
						<td class="text-center">${row.available_qty}</td>
						<td>
							<input type="number"
								class="form-control input-sm bay-qty-input"
								data-index="${index}"
								min="0"
								step="1"
								max="${row.available_qty}"
								value="${row.qty}">
						</td>
					</tr>
				`
					)
					.join("")}
				</tbody>
			</table>
		`);
		$total.text(total());

		$wrapper.on("change input", ".bay-qty-input", (e) => {
			const row = rows[Number(e.currentTarget.dataset.index)];
			const qty = cint(e.currentTarget.value);
			if (qty > row.available_qty) {
				frappe.show_alert(
					{
						message: __("Only {0} available in {1}", [
							row.available_qty,
							escape_html(row.warehouse),
						]),
						indicator: "red",
					},
					4
				);
				e.currentTarget.value = row.qty;
				return;
			}
			row.qty = Math.max(qty, 0);
			e.currentTarget.value = row.qty;
			$total.text(total());
		});
	}

	class PickListSession {
		constructor({ warehouse_request, on_load, on_update }) {
			this.warehouse_request = warehouse_request;
			this.on_load = on_load;
			this.on_update = on_update;
			this.pick_list = null;
			this.submitted = false;
			this.stock_entry = null;
			this.target_warehouse = null;
			this.items = [];
			this.reload_in_flight = null;
		}

		get can_submit() {
			return (
				!this.submitted &&
				this.items.length > 0 &&
				this.items.every(
					(item) => item.warehouse && item.qty > 0 && item.qty <= item.available_qty
				)
			);
		}

		get total_qty() {
			return this.items.reduce((sum, item) => sum + item.qty, 0);
		}

		get label() {
			return this.submitted ? __("{0} (Submitted)", [this.pick_list]) : this.pick_list;
		}

		get url() {
			return `/app/pick-list/${encodeURIComponent(this.pick_list)}`;
		}

		find_item(row_name) {
			return this.items.find((item) => item.row_name === row_name);
		}

		async load() {
			const data = await frappe.xcall(
				"ivm.warehouse.services.warehouse_request.get_or_create_warehouse_request_pick_list",
				{ warehouse_request: this.warehouse_request }
			);
			this.pick_list = data.pick_list;
			this.submitted = Boolean(data.submitted);
			this.stock_entry = data.stock_entry || null;
			this.target_warehouse = data.target_warehouse || null;
			this.items = data.items || [];
			this.on_load();
			this.on_update();
		}

		reload_stale() {
			if (this.reload_in_flight) return this.reload_in_flight;
			frappe.show_alert(
				{
					message: __("Pick list is out of date. Reloading..."),
					indicator: "orange",
				},
				5
			);
			this.reload_in_flight = this.load().finally(() => {
				this.reload_in_flight = null;
			});
			return this.reload_in_flight;
		}

		async request(method, args, opts = {}) {
			try {
				const message = await frappe.xcall(method, args, "POST", {
					...opts,
					error_handlers: { DoesNotExistError: () => this.reload_stale() },
				});
				return { ok: true, message };
			} catch {
				return { ok: false };
			}
		}

		call(method, args = {}, opts = {}) {
			return this.request(
				`${PICK_LIST_API}.${method}`,
				{ pick_list: this.pick_list, ...args },
				opts
			);
		}

		async set_target_warehouse(warehouse) {
			if (!warehouse || !this.pick_list || warehouse === this.target_warehouse) return true;
			const previous = this.target_warehouse;
			this.target_warehouse = warehouse;
			const { ok } = await this.request("frappe.client.set_value", {
				doctype: "Pick List",
				name: this.pick_list,
				fieldname: "parent_warehouse",
				value: warehouse,
			});
			if (!ok) this.target_warehouse = previous;
			return ok;
		}

		async set_bay_quantities(item_code, rows) {
			if (!this.pick_list) {
				frappe.show_alert(
					{ message: __("Pick List not loaded yet, please wait"), indicator: "orange" },
					3
				);
				return false;
			}
			const { ok, message } = await this.call("set_item_bay_quantities", {
				item_code,
				bay_quantities: Object.fromEntries(rows.map((row) => [row.warehouse, row.qty])),
			});
			if (!ok) return false;

			this.items = [
				...this.items.filter((item) => item.item_code !== item_code),
				...message,
			];
			this.on_update();
			return true;
		}

		async set_qty(row_name, qty) {
			const { ok } = await this.call("update_pick_list_item_qty", { row_name, qty });
			const item = this.find_item(row_name);
			if (ok && item) item.qty = qty;
			this.on_update();
		}

		async remove(row_name) {
			const { ok } = await this.call("remove_pick_list_item", { row_name });
			if (!ok) return;
			this.items = this.items.filter((item) => item.row_name !== row_name);
			this.on_update();
		}

		async submit(args) {
			const { ok, message } = await this.call("submit_pick_list", args, {
				freeze: true,
				freeze_message: __("Submitting Pick List..."),
			});
			if (!ok) return null;
			this.submitted = true;
			return message;
		}

		discard() {
			return frappe
				.xcall(
					"ivm.warehouse.services.warehouse_request.reset_warehouse_request_pick_list",
					{ warehouse_request: this.warehouse_request }
				)
				.catch(() => null);
		}
	}

	class PickedItemsTable {
		constructor({ $container, session }) {
			this.$container = $container;
			this.session = session;
			$container.html(`
				<table class="table table-bordered">
					<thead>
						<tr>
							${picked_columns()
								.map(
									({ label, className }) =>
										`<th class="${className || ""}">${label}</th>`
								)
								.join("")}
						</tr>
					</thead>
					<tbody class="picked-items-tbody"></tbody>
				</table>
			`);
			this.$tbody = $container.find(".picked-items-tbody");
			this.$tbody
				.on("change", ".picked-qty-input", (e) =>
					this.change_qty(
						e.currentTarget.getAttribute("data-row-name"),
						e.currentTarget.value
					)
				)
				.on("click", ".picked-remove-btn", (e) =>
					this.session.remove(e.currentTarget.getAttribute("data-row-name"))
				);
		}

		render() {
			const { items, submitted } = this.session;
			if (!items.length) {
				this.$tbody.html(`
					<tr class="text-muted">
						<td colspan="${picked_columns().length}" class="text-center">${__("No items picked yet")}</td>
					</tr>
				`);
				return;
			}

			const disabled = submitted ? "disabled" : "";
			this.$tbody.html(
				[...items]
					.reverse()
					.map(
						(item) => `
					<tr>
						<td>${escape_html(item.item_code)}</td>
						<td>${escape_html(item.item_name)}</td>
						<td><span class="text-muted">${escape_html(item.warehouse || __("Not found"))}</span></td>
						<td class="text-center">${item.available_qty || 0}</td>
						<td>
							<input type="number"
								class="form-control input-sm picked-qty-input ${
									item.qty > item.available_qty ? "text-danger" : ""
								}"
								data-row-name="${escape_html(item.row_name)}"
								value="${item.qty}"
								min="1"
								step="1"
								max="${item.available_qty}"
								style="width: 80px;"
								${disabled}>
						</td>
						<td>${escape_html(item.uom)}</td>
						<td class="text-center">
							<button class="btn btn-xs btn-danger picked-remove-btn" data-row-name="${escape_html(
								item.row_name
							)}" ${disabled}>
								${frappe.utils.icon("trash", "sm")}
							</button>
						</td>
					</tr>
				`
					)
					.join("")
			);
		}

		change_qty(row_name, value) {
			const item = this.session.find_item(row_name);
			if (!item) return;

			const qty = cint(value);
			if (qty <= 0) {
				frappe.msgprint(__("Quantity must be greater than 0"));
				this.render();
				return;
			}
			if (qty > item.available_qty) {
				frappe.confirm(
					__("Only {0} available in {1}. Set quantity to {0}?", [
						item.available_qty,
						escape_html(item.warehouse),
					]),
					() => this.session.set_qty(row_name, item.available_qty),
					() => this.render()
				);
				return;
			}
			this.session.set_qty(row_name, qty);
		}
	}

	class ItemStockSearch {
		constructor({ $container, session }) {
			this.$container = $container;
			this.session = session;
			this.scope = ROOT_WAREHOUSE;
			this.request_id = 0;
			this.results = [];
			this.search_timer = null;

			$container.html(`
				<div class="search-filter-row" style="display: flex; gap: 15px; margin-bottom: 15px; flex-wrap: wrap;">
					<div style="flex: 1 1 200px;" class="search-item-code-field"></div>
					<div style="flex: 1 1 200px;" class="search-item-name-field"></div>
					<div style="flex: 1 1 200px;" class="search-scope-field"></div>
				</div>
				<div class="search-results-panel"></div>
				<div class="breakdown-panel" style="display: none;"></div>
			`);
			this.$filter_row = $container.find(".search-filter-row");
			this.$results = $container.find(".search-results-panel");
			this.$breakdown = $container.find(".breakdown-panel");
			this.$results.on("click", ".search-result-select", (e) =>
				this.select(this.results[Number(e.currentTarget.dataset.index)].item_code)
			);

			this.code_field = frappe.ui.form.make_control({
				parent: $container.find(".search-item-code-field"),
				df: {
					fieldtype: "Data",
					label: __("Item Code"),
					fieldname: "item_code_search",
					placeholder: __("Type at least 2 characters..."),
					description: __("Begin typing to filter, or scan a barcode to select an item"),
				},
				render_input: true,
			});
			this.name_field = frappe.ui.form.make_control({
				parent: $container.find(".search-item-name-field"),
				df: {
					fieldtype: "Data",
					label: __("Item Name"),
					fieldname: "item_name_search",
					placeholder: __("Type at least 2 characters..."),
					description: __("Begin typing to filter by item name"),
				},
				render_input: true,
			});
			this.scope_field = frappe.ui.form.make_control({
				parent: $container.find(".search-scope-field"),
				df: {
					fieldtype: "Link",
					label: __("Search Under"),
					fieldname: "search_scope",
					options: "Warehouse",
					description: __("Filter search by warehouse and its children"),
					onchange: () => {
						this.scope = this.scope_field.get_value() || this.scope;
						this.run();
					},
					get_query: () => ({ filters: { disabled: 0 } }),
				},
				render_input: true,
			});
			this.scope_field.set_value(this.scope);

			this.code_field.$input.on("input", () => this.schedule_run());
			this.name_field.$input.on("input", () => this.schedule_run());
			this.code_field.$input.on("keydown", (e) => {
				if (e.key !== "Enter") return;
				e.preventDefault();
				e.stopPropagation();
				const barcode = (this.code_field.get_value() || "").trim();
				clearTimeout(this.search_timer);
				if (barcode) this.lookup_barcode(barcode);
			});
			this.add_camera_button();
		}

		add_camera_button() {
			this.$camera_btn = $(`
				<button class="btn btn-xs btn-default" style="position: absolute; right: 5px; top: 50%; transform: translateY(-50%); padding: 2px 6px;" title="${__(
					"Scan with Camera"
				)}">
					<svg class="icon icon-sm" style="width: 14px; height: 14px;">
						<use href="#icon-camera"></use>
					</svg>
				</button>
			`);
			this.$camera_btn.on("click", (e) => {
				e.preventDefault();
				new frappe.ui.Scanner({
					dialog: true,
					multiple: false,
					on_scan: (data) => {
						const barcode = data?.result?.text?.trim();
						if (barcode) this.lookup_barcode(barcode);
					},
				});
			});
			this.code_field.$wrapper.find(".control-input-wrapper").css("position", "relative");
			this.code_field.$wrapper.find(".control-input").append(this.$camera_btn);
		}

		focus() {
			setTimeout(() => this.code_field.$input.trigger("focus"), 200);
		}

		set_disabled(disabled) {
			[
				this.code_field.$input,
				this.name_field.$input,
				this.scope_field.$input,
				this.$camera_btn,
			].forEach(($element) => $element.prop("disabled", disabled));
		}

		add_filter_slot() {
			return $('<div style="flex: 1 1 200px;"></div>').appendTo(this.$filter_row);
		}

		reset() {
			this.request_id++;
			this.$results.empty();
			this.show_results();
		}

		show_results() {
			this.$breakdown.hide();
			this.$filter_row.show();
			this.$results.show();
		}

		schedule_run() {
			clearTimeout(this.search_timer);
			this.search_timer = setTimeout(() => this.run(), SEARCH_DEBOUNCE_MS);
		}

		async run() {
			if (this.session.submitted) return;
			const item_code = (this.code_field.get_value() || "").trim();
			const item_name = (this.name_field.get_value() || "").trim();
			const request_id = ++this.request_id;
			if (item_code.length < 2 && item_name.length < 2) {
				this.$results.empty();
				return;
			}

			const results = await frappe
				.xcall(`${INVENTORY_API}.search_items_in_stock`, {
					item_code,
					item_name,
					parent_warehouse: this.scope,
				})
				.catch(() => null);
			if (request_id !== this.request_id || results === null) return;
			this.render_results(results || []);
		}

		async lookup_barcode(barcode) {
			const item_code = await frappe
				.xcall("ivm.warehouse.services.barcode_manager.lookup_item_by_barcode", {
					barcode,
				})
				.catch(() => null);
			if (!item_code) {
				frappe.show_alert(
					{
						message: __("Item {0} not found", [escape_html(barcode)]),
						indicator: "red",
					},
					5
				);
				return;
			}
			this.code_field.set_value("");
			this.reset();
			this.select(item_code);
		}

		render_results(results) {
			this.results = results;
			if (!results.length) {
				this.$results.html(
					`<div class="text-muted">${__(
						"No items found with available stock in this scope"
					)}</div>`
				);
				return;
			}

			this.$results.html(`
				<h5 style="margin: 0 0 10px;">${__("Results")}:</h5>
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
							(row, index) => `
						<tr>
							<td>${escape_html(row.item_code)}</td>
							<td>${escape_html(row.item_name)}</td>
							<td class="text-center">${row.total_qty}</td>
							<td>${escape_html(row.stock_uom)}</td>
							<td class="text-center">
								<button class="btn btn-xs btn-primary search-result-select" data-index="${index}">${__(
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
		}

		async select(item_code) {
			const item_data = await frappe
				.xcall(`${INVENTORY_API}.get_item_with_warehouse`, {
					item_code,
					parent_warehouse: this.scope,
				})
				.catch(() => null);
			if (!item_data?.warehouses?.length) {
				frappe.show_alert(
					{
						message: __("No stock found for this item in the selected scope"),
						indicator: "orange",
					},
					5
				);
				return;
			}
			this.show_breakdown(item_data);
		}

		show_breakdown(item_data) {
			const rows = build_bay_rows(item_data, this.session.items);
			this.$filter_row.hide();
			this.$results.hide();

			const $panel = this.$breakdown.show().html(`
				<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
					<h5 style="margin: 0;">${escape_html(item_data.item_name)} (${escape_html(
				item_data.item_code
			)})</h5>
					<a href="#" class="search-back-link">&larr; ${__("Back to search")}</a>
				</div>
				<div class="breakdown-table-container"></div>
				<div style="display: flex; justify-content: flex-end; align-items: center; gap: 15px; margin-top: 15px;">
					<span class="text-muted">${__("Total")}: <span class="bay-breakdown-total"></span></span>
					<button class="btn btn-primary search-add-btn">${__("Add to Pick List")}</button>
				</div>
			`);
			render_bay_table(
				$panel.find(".breakdown-table-container"),
				rows,
				$panel.find(".bay-breakdown-total")
			);

			$panel.find(".search-back-link").on("click", (e) => {
				e.preventDefault();
				this.show_results();
				this.focus();
			});
			$panel.find(".search-add-btn").on("click", async () => {
				if (await this.session.set_bay_quantities(item_data.item_code, rows)) {
					this.show_results();
					this.focus();
				}
			});
		}
	}

	ivm.ItemPickerDialog = class ItemPickerDialog {
		constructor({ warehouse_request, on_change }) {
			this.on_change = on_change || (() => {});
			this.session = new PickListSession({
				warehouse_request,
				on_load: () => this.sync_after_load(),
				on_update: () => this.refresh(),
			});
		}

		async show() {
			this.build_dialog();
			this.dialog.show();
			try {
				await this.session.load();
			} catch {
				return;
			}
			if (this.session.submitted) {
				this.show_submitted_alert();
				return;
			}
			this.search.focus();
		}

		sync_after_load() {
			this.search.reset();
			this.target_warehouse_field.set_value(this.session.target_warehouse || "");
		}

		show_submitted_alert() {
			const { session } = this;
			const link = session.stock_entry
				? `<a href="/app/stock-entry/${encodeURIComponent(session.stock_entry)}">${__(
						"View Stock Entry"
				  )}</a>`
				: `<a href="${session.url}">${__("View Pick List")}</a>`;
			frappe.show_alert(
				{ message: `${__("Pick List already submitted.")} ${link}`, indicator: "blue" },
				10
			);
		}

		build_dialog() {
			if (last_wrapper) {
				last_wrapper.remove();
				last_wrapper = null;
			}
			this.dialog = new frappe.ui.Dialog({
				title: __("Pick Items"),
				size: "extra-large",
				fields: [{ fieldtype: "HTML", fieldname: "content_html" }],
				primary_action_label: __("Submit Pick List"),
				primary_action: () => this.confirm_submit(),
				secondary_action_label: __("Reset Pick List"),
			});
			this.dialog.on_hide = () => this.close();
			last_wrapper = this.dialog.$wrapper;
			ivm.arm_confirm_button(this.dialog.get_secondary_btn(), __("Confirm?"), () =>
				this.reset()
			);

			this.$content = this.dialog.fields_dict.content_html.$wrapper;
			this.$content.html(`
				<div class="picker-search-section"></div>
				<div class="picked-items-section" style="margin-top: 20px;">
					<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
						<h5 style="margin: 0;">${__("Currently Picked Items")}:</h5>
						<div>${__("Pick List")}: <a class="pick-list-link" href="#"></a></div>
					</div>
					<div class="picked-items-table"></div>
				</div>
			`);

			this.search = new ItemStockSearch({
				$container: this.$content.find(".picker-search-section"),
				session: this.session,
			});
			this.target_warehouse_field = frappe.ui.form.make_control({
				parent: this.search.add_filter_slot(),
				df: {
					fieldtype: "Link",
					label: __("Target Warehouse"),
					fieldname: "target_warehouse",
					options: "Warehouse",
					placeholder: __("Select target warehouse..."),
					description: __(
						"Items will be moved to this warehouse once the Pick List is submitted"
					),
					onchange: async () => {
						const ok = await this.session.set_target_warehouse(
							this.target_warehouse_field.get_value()
						);
						if (!ok)
							this.target_warehouse_field.set_value(
								this.session.target_warehouse || ""
							);
					},
					get_query: () => ({ filters: { disabled: 0 } }),
				},
				render_input: true,
			});

			this.table = new PickedItemsTable({
				$container: this.$content.find(".picked-items-table"),
				session: this.session,
			});
			this.refresh();
		}

		async close() {
			const { session } = this;
			if (session.pick_list && !session.submitted) {
				if (session.items.length) {
					frappe.show_alert(
						{
							message: __("Pick List {0} saved as draft", [
								escape_html(session.pick_list),
							]),
							indicator: "green",
						},
						5
					);
				} else {
					await session.discard();
				}
			}
			this.on_change();
		}

		async reset() {
			await this.session.discard();
			try {
				await this.session.load();
			} catch {
				return;
			}
			this.search.focus();
		}

		refresh() {
			const { session } = this;
			this.table.render();
			this.search.set_disabled(session.submitted);
			this.target_warehouse_field.$input.prop("disabled", session.submitted);
			this.$content
				.find(".pick-list-link")
				.text(session.label || "")
				.attr("href", session.pick_list ? session.url : "#");
			this.dialog.get_primary_btn().prop("disabled", !session.can_submit);
			this.dialog.get_secondary_btn().prop("disabled", session.submitted);
		}

		confirm_submit() {
			const target_warehouse = this.target_warehouse_field.get_value();
			if (!target_warehouse) {
				frappe.msgprint(__("Please select a Target Warehouse"));
				return;
			}

			frappe.confirm(
				__(
					"Submit Pick List with {0} total items across {1} line(s)? You will be navigated to Stock Entry for review. Picked Items can be edited later via Stock Entry if necessary.",
					[this.session.total_qty, this.session.items.length]
				),
				async () => {
					const result = await this.session.submit({ target_warehouse });
					if (!result) return;
					this.dialog.hide();
					frappe.set_route("Form", "Stock Entry", result.stock_entry);
				}
			);
		}
	};
})();
