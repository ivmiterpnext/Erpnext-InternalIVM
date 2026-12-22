/**
 * Bins editor for the Locker Bin Template standalone form (not a grid child row) --
 * kept separate from injectBinsEditor (machine_detail_grids.js's grid-row version) to
 * avoid risking that path, but reuses its write/render pipeline (saveBinsFromContainer,
 * addBinRow, targetValue/getTarget, etc.) directly: classic <script> tags
 * (frappe.utils.jinja_globals.include_script) share one global scope, so no import is needed.
 * The toolbar/table markup below mirrors injectBinsEditor -- keep in sync.
 */
function injectStandaloneBinsEditor(frm) {
	const field = frm.fields_dict.bins_data;
	if (!field || !field.$wrapper) return;
	const $oldInjected = field.$wrapper.next(".ivm-bins-injected");
	if ($oldInjected.length && $oldInjected[0]._ivmResizeObserver)
		$oldInjected[0]._ivmResizeObserver.disconnect();
	$oldInjected.remove();

	// field.$wrapper IS the .frappe-control[data-fieldname] element itself here (base_control.js),
	// not a container to search -- hide it directly, insert the editor as its sibling.
	// "Deployment <EquipmentType> Details" naming -- same construction equipmentTypeForDoctype reverses.
	const columnDoctype = frm.doc.equipment_type
		? `Deployment ${frm.doc.equipment_type} Details`
		: null;
	// getColumnProfile supplies adaMax/panelSize that binsPlacementWarnings needs.
	const profile = columnDoctype
		? getColumnProfile(
				columnDoctype,
				frm.doc.smartscreen,
				frm.doc.is_3d,
				frm.doc.column_count,
				frm.doc.outer_pair_merged,
				frm.doc.inner_pair_merged
		  )
		: null;
	if (!profile) {
		// No equipment type yet: the "Bins" Section Break's own depends_on already hides
		// this field and section natively.
		return;
	}

	field.$wrapper.hide();
	// Column count is now driven by the diagram's own +/- controls below, not this raw field.
	if (frm.fields_dict.column_count) frm.fields_dict.column_count.$wrapper.hide();
	const $container = $('<div class="ivm-bins-injected" style="padding: 10px 0;"></div>');
	field.$wrapper.after($container);

	const bins = parseBinsJson(frm.doc.bins_data);

	getBinSizeOptions().then((binSizeOptions) => {
		frm.__defaultBinSize = binSizeOptions[0] || "4";
		$container.html(`
			<div class="ivm-bins-toolbar mb-2 d-flex flex-wrap align-items-center" style="gap:8px;">
				<select class="form-control form-control-sm ivm-target-column" style="width:auto; min-width: 85px; display:none; padding: 5px 10px; font-size: 13px;"></select>
				${
					profile.sides
						? `<button class="btn btn-xs btn-secondary ivm-tower-merge" style="white-space:nowrap;"></button>`
						: ""
				}
				<span class="mx-2">|</span>
				<input type="number" min="1" class="form-control form-control-sm ivm-quickadd-n" style="width:60px;" value="1" />
				<span>x</span>
				<select class="form-control form-control-sm ivm-quickadd-size" style="width:auto;"></select>
				<button class="btn btn-xs btn-secondary ivm-quickadd">${__("Add")}</button>
				<button class="btn btn-xs btn-secondary ivm-fill-remaining" style="white-space:nowrap;">${__(
					"Fill Remaining"
				)}</button>
				<span class="mx-2">|</span>
				<button class="btn btn-xs btn-secondary ivm-clear-all" style="white-space:nowrap;">${__(
					"Clear All Bins"
				)}</button>
			</div>
			<div class="ivm-bins-meter small mt-1"></div>
			<div class="d-flex" style="gap:16px; align-items:flex-start;">
				<div class="ivm-bins-list-col" style="flex: 0 0 40%; max-width: 40%;">
					<table class="table table-bordered table-sm mb-2">
					<thead><tr>
						<th style="width:110px">${__("Type")}</th>
						<th style="width:70px">${__("#")}</th>
						<th style="width:60px">${__("Size (Inches)")}</th>
							<th style="width:40px"></th>
					</tr></thead>
					<tbody class="ivm-bins-body"></tbody>
					</table>
					<button class="btn btn-xs btn-secondary ivm-add-bin">${__("+ Add Row")}</button>
				</div>
				<div class="ivm-bins-diagram-col" style="flex: 0 0 60%; max-width: 60%; min-width: 0;">
					<div class="ivm-column-diagram-preview" style="overflow: hidden; display: flex; justify-content: center;"></div>
					<div class="ivm-bins-placement-warnings small text-muted mt-1"></div>
				</div>
			</div>
		`);

		binSizeOptions.forEach((size) => {
			$container.find(".ivm-quickadd-size").append(`<option>${size}</option>`);
		});
		const $targetCol = $container.find(".ivm-target-column");
		const targetSides = profile.sides || [null];
		targetSides.forEach((side) => {
			const validColumns = side
				? towerValidColumns(side, profile.outerPairMerged, profile.innerPairMerged)
				: new Set(Array.from({ length: profile.columns }, (_, i) => i + 1));
			for (let c = 1; c <= profile.columns; c++) {
				if (!validColumns.has(c)) continue;
				const label = side ? `${side} · ${__("Column {0}", [c])}` : __("Column {0}", [c]);
				$targetCol.append(`<option value="${targetValue(side, c)}">${label}</option>`);
			}
		});
		// Single-column equipment (SmartLocker) shows the picker greyed out rather than
		// hiding it, keeping the toolbar layout consistent across equipment types.
		$targetCol.prop("disabled", profile.columns === 1).show();

		$container.find(".ivm-column-diagram-preview").on("click", "[data-column]", function (e) {
			if ($(e.target).closest("[data-add-column],[data-delete-column]").length) return;
			$container
				.find(".ivm-target-column")
				.val(targetValue($(this).attr("data-side"), $(this).attr("data-column")))
				.trigger("change");
		});

		$container.find(".ivm-column-diagram-preview").on("click", "[data-add-column]", () => {
			frm.set_value("column_count", String(profile.columns + 1));
		});

		$container
			.find(".ivm-column-diagram-preview")
			.on("click", "[data-delete-column]", function () {
				const delCol = parseInt($(this).attr("data-delete-column"), 10);
				frappe.confirm(
					__(
						"Delete Column {0}? Its bins will be removed and later columns will shift down.",
						[delCol]
					),
					() => {
						const rowBins = readRowBins($container)
							.filter((b) => (parseInt(b.column, 10) || 1) !== delCol)
							.map((b) => {
								const col = parseInt(b.column, 10) || 1;
								if (col > delCol) b.column = col - 1;
								return b;
							});
						frm.set_value("bins_data", JSON.stringify(rowBins));
						frm.set_value("column_count", String(profile.columns - 1));
					}
				);
			});

		const saveBins = (extraWarnings) =>
			saveBinsFromContainer(
				$container,
				profile,
				(rowBins) => frm.set_value("bins_data", JSON.stringify(rowBins)),
				undefined,
				extraWarnings
			);

		const addRow = (bin) =>
			addBinRow(
				$container,
				binSizeOptions,
				profile,
				bin,
				{ autoNumber: false, inheritLastSize: false },
				saveBins
			);

		bins.forEach((b) => addRow(b));
		if (!bins.length) addRow();

		$container.find(".ivm-add-bin").on("click", () => {
			addRow();
			saveBins();
		});

		// Quick Add / Fill Remaining create unnumbered rows on purpose -- numbers are assigned
		// at Load Template time from its "Start #" input, not while authoring.
		$container.find(".ivm-quickadd").on("click", () => {
			const n = parseInt($container.find(".ivm-quickadd-n").val(), 10) || 0;
			const size = parseInt($container.find(".ivm-quickadd-size").val(), 10) || 0;
			if (n <= 0 || size <= 0) return;
			const target = getTarget($container);
			const colTotal = targetColumnTotal($container, profile);
			const fits = Math.max(0, Math.floor((profile.columnHeight - colTotal) / size));
			const toAdd = Math.min(n, fits);
			for (let i = 0; i < toAdd; i++)
				addRow({
					bin_type: "Storage",
					bin_size: String(size),
					column: target.column,
					side: target.side,
				});
			saveBins(toAdd < n ? [__("Added {0} of {1} — column full", [toAdd, n])] : []);
		});

		ivm.arm_confirm_button($container.find(".ivm-fill-remaining"), __("Confirm?"), () => {
			const size = parseInt($container.find(".ivm-quickadd-size").val(), 10) || 0;
			if (size <= 0) return;
			const target = getTarget($container);
			const colTotal = targetColumnTotal($container, profile);
			const room = profile.columnHeight - colTotal;
			const count = Math.max(0, Math.floor(room / size));
			for (let i = 0; i < count; i++)
				addRow({
					bin_type: "Storage",
					bin_size: String(size),
					column: target.column,
					side: target.side,
				});
			saveBins();
		});

		ivm.arm_confirm_button($container.find(".ivm-clear-all"), __("Confirm?"), () => {
			$container.find(".ivm-bins-body").empty();
			saveBins();
		});

		function updateMergeButtonLabel() {
			if (!profile.sides) return;
			const target = getTarget($container);
			if (!target.side) return;
			const pair = TOWER_PAIR_COLUMNS.outer[target.side].includes(target.column)
				? "outer"
				: "inner";
			const isMerged = pair === "outer" ? profile.outerPairMerged : profile.innerPairMerged;
			$container
				.find(".ivm-tower-merge")
				.text(isMerged ? __("Double-Wide") : __("Single-Wide"))
				.data("pair", pair);
		}

		$container.find(".ivm-target-column").on("change", () => {
			filterTableByColumn($container);
			updateAddButtonState($container, profile);
			drawDiagramPreview($container, profile, readRowBins($container));
			updateMergeButtonLabel();
		});

		$container.find(".ivm-tower-merge").on("click", function () {
			const pair = $(this).data("pair");
			if (!pair) return;
			const fieldname = pair === "outer" ? "outer_pair_merged" : "inner_pair_merged";
			const isMerged = pair === "outer" ? profile.outerPairMerged : profile.innerPairMerged;
			if (isMerged) {
				frm.set_value(fieldname, 0);
				return;
			}
			const absorbedLeft = TOWER_PAIR_COLUMNS[pair].Left[1];
			const absorbedRight = TOWER_PAIR_COLUMNS[pair].Right[1];
			const bins = readRowBins($container);
			const blocked = bins.some(
				(b) =>
					(b.side === "Left" && (parseInt(b.column, 10) || 1) === absorbedLeft) ||
					(b.side === "Right" && (parseInt(b.column, 10) || 1) === absorbedRight)
			);
			if (blocked) {
				frappe.msgprint(
					__("Clear the bins in the column being absorbed before merging this pair.")
				);
				return;
			}
			frm.set_value(fieldname, 1);
		});

		updateMergeButtonLabel();
		saveBins();
	});
}

frappe.ui.form.on("Locker Bin Template", {
	refresh(frm) {
		frm.__prev_equipment_type = frm.doc.equipment_type;
		injectStandaloneBinsEditor(frm);
	},
	// 3D/SmartVault imply SmartScreen (rule: bins.implied_smartscreen, reached via
	// get_column_profile). read_only_depends_on only looks locked, doesn't set the value --
	// force it client-side instead of waiting on LockerBinTemplate.validate().
	is_3d(frm) {
		if (frm.doc.is_3d && !frm.doc.smartscreen) {
			frm.set_value("smartscreen", 1);
			return;
		}
		injectStandaloneBinsEditor(frm);
	},
	smartscreen(frm) {
		injectStandaloneBinsEditor(frm);
	},
	equipment_type(frm) {
		// A cancelled confirm (below) reverts via set_value, re-firing this handler -- this
		// flag makes that revert a no-op instead of re-running the whole switch/confirm flow.
		if (frm.__equipment_type_reverting) {
			frm.__equipment_type_reverting = false;
			frm.__prev_equipment_type = frm.doc.equipment_type;
			return;
		}

		const prevType = frm.__prev_equipment_type;

		const applyEquipmentTypeChange = () => {
			frm.__prev_equipment_type = frm.doc.equipment_type;
			if (frm.doc.equipment_type === "SmartVault") {
				if (frm.doc.is_3d) frm.set_value("is_3d", 0);
				if (!frm.doc.smartscreen) {
					frm.set_value("smartscreen", 1);
					return;
				}
			}
			injectStandaloneBinsEditor(frm);
		};

		const bins = parseBinsJson(frm.doc.bins_data);
		// Empty, or just the auto-inserted default Storage row (frm.__defaultBinSize) -- not
		// user-configured data, so switching equipment type shouldn't warn about losing it.
		const isOnlyDefaultBin =
			bins.length === 0 ||
			(bins.length === 1 &&
				bins[0].bin_type === "Storage" &&
				bins[0].bin_size === (frm.__defaultBinSize || "4"));

		if (isOnlyDefaultBin || !prevType || prevType === frm.doc.equipment_type) {
			applyEquipmentTypeChange();
			return;
		}

		frappe.confirm(
			__("Switching equipment type will clear the configured bins. Continue?"),
			() => {
				frm.set_value("bins_data", "[]");
				applyEquipmentTypeChange();
			},
			() => {
				frm.__equipment_type_reverting = true;
				frm.set_value("equipment_type", prevType);
			}
		);
	},
	column_count(frm) {
		injectStandaloneBinsEditor(frm);
	},
	outer_pair_merged(frm) {
		injectStandaloneBinsEditor(frm);
	},
	inner_pair_merged(frm) {
		injectStandaloneBinsEditor(frm);
	},
});
