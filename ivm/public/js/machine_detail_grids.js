/**
 * Shared machine grid setup and bins editor.
 *
 * Used by both Project and CRM Deal forms for the deployment_smart*_details
 * child tables.
 */

const EQUIPMENT_DETAIL_CHILD_DOCTYPES = [
	"Deployment SmartStation Details",
	"Deployment SmartLocker Details",
	"Deployment SmartSync Details",
	"Deployment SmartVault Details",
	"Deployment SmartCenter Details",
	"Deployment SmartTower Details",
];

const EQUIPMENT_DETAIL_MIN_COLUMN_WIDTH = 20;

// Soft default (only applied when a user has no saved GridView config at all) for these
// equipment-detail tables' Configure Columns widths/sticky. See docs/agent/gotchas.md
// ("Child-table grid column width/visibility...") for why this hand-built pattern exists.
const EQUIPMENT_DETAIL_DEFAULT_COLUMNS = {
	"Deployment SmartStation Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
	"Deployment SmartLocker Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
	"Deployment SmartSync Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
	"Deployment SmartVault Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
	"Deployment SmartCenter Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
	"Deployment SmartTower Details": [
		{ fieldname: "machine_name", width: 120, sticky: 0 },
		{ fieldname: "notes", width: 200, sticky: 0 },
	],
};

/**
 * Disable inline grid editing and add CSS class for machine tables.
 * @param {object} frm - The form object
 * @param {string[]} tableFieldnames - The child table fieldnames to set up
 */
function setupMachineDetailGrids(frm, tableFieldnames) {
	// Batched as one save across every table that needs seeding -- see docs/agent/gotchas.md
	// ("Child-table grid column width/visibility...") for why a per-table save here races.
	seedDefaultGridColumns(frm, tableFieldnames);

	tableFieldnames.forEach((fieldname) => {
		const grid = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].grid;
		if (!grid) return;
		grid.allow_on_grid_editing = () => false;
		grid.wrapper.addClass("ivm-machine-detail-grid");

		// Grid is a bare ES module class with no shared prototype to patch -- override
		// clamp_column_width per instance. See docs/agent/gotchas.md ("Child-table grid
		// column width/visibility...") for why. Checked against EQUIPMENT_DETAIL_CHILD_DOCTYPES
		// so this stays correct even if a caller's tableFieldnames list is incomplete.
		if (EQUIPMENT_DETAIL_CHILD_DOCTYPES.includes(grid.doctype)) {
			grid.clamp_column_width = function (width) {
				return Math.max(EQUIPMENT_DETAIL_MIN_COLUMN_WIDTH, Math.min(600, cint(width)));
			};

			// Wrap refresh() once per grid instance so every future call (from anywhere,
			// not just this setup) re-syncs the fixups below -- make_head() rebuilds
			// header_row on every refresh, so scopeResetToDefaultButton() must re-run too.
			// See docs/agent/gotchas.md ("Child-table grid column width/visibility...").
			if (!grid._ivm_refresh_wrapped) {
				const original_refresh = grid.refresh.bind(grid);
				grid.refresh = function (...args) {
					original_refresh(...args);
					markLastColumnAsGrowing(grid);
					scopeResetToDefaultButton(frm, grid);
				};
				grid._ivm_refresh_wrapped = true;
			}

			// Grid caches visible_columns on its own first render, before clamp_column_width
			// above can apply -- invalidate and force a re-render now. See docs/agent/gotchas.md
			// ("Child-table grid column width/visibility...").
			if (grid.visible_columns && grid.visible_columns.length > 0) {
				grid.visible_columns = [];
				grid.refresh();
			} else {
				markLastColumnAsGrowing(grid);
				scopeResetToDefaultButton(frm, grid);
			}
		}
	});
}

/**
 * Soft-apply EQUIPMENT_DETAIL_DEFAULT_COLUMNS to grids with no saved GridView config at all;
 * never overwrites an existing customization. See docs/agent/gotchas.md ("Child-table grid
 * column width/visibility...") for why this exists and why it's batched as one save.
 * @param {object} frm - The form object
 * @param {string[]} tableFieldnames - The child table fieldnames to check
 */
function seedDefaultGridColumns(frm, tableFieldnames) {
	const gridsToSeed = {};
	const value = {};

	tableFieldnames.forEach((fieldname) => {
		const grid = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].grid;
		if (!grid) return;
		const defaults = EQUIPMENT_DETAIL_DEFAULT_COLUMNS[grid.doctype];
		if (!defaults) return;

		const existing = frappe.get_user_settings(frm.doctype, "GridView")[grid.doctype];
		if (existing && existing.length) return;

		gridsToSeed[grid.doctype] = grid;
		value[grid.doctype] = defaults;
	});

	if (!Object.keys(value).length) return;

	frappe.model.user_settings.save(frm.doctype, "GridView", value).then(() => {
		Object.values(gridsToSeed).forEach((grid) => {
			grid.visible_columns = [];
			grid.refresh();
		});
	});
}

/**
 * Scope the Configure Columns "Reset to default" button to just this one table instead of
 * Frappe core's default of nulling every equipment table's saved config at once. See
 * docs/agent/gotchas.md ("Child-table grid column width/visibility..." and "Frappe's
 * Configure Columns dialog has two more surprising...") for why.
 * @param {object} frm - The form object
 * @param {object} grid - The grid instance
 */
function scopeResetToDefaultButton(frm, grid) {
	if (!grid.header_row) return;
	grid.header_row.reset_user_settings_for_grid = function () {
		const value = {};
		value[grid.doctype] = EQUIPMENT_DETAIL_DEFAULT_COLUMNS[grid.doctype] || [];
		frappe.model.user_settings.save(frm.doctype, "GridView", value).then(() => {
			grid.visible_columns = [];
			grid.refresh();
		});
	};
}

/**
 * Let the currently-last visible field column keep growing to absorb whatever
 * row space the other (now-rigid) columns free up, and to close the gap
 * before the trailing configure-columns/open-row icons. Which field is
 * "last" depends entirely on each grid's own Configure Columns choice, so
 * this is computed dynamically rather than hardcoded to a specific fieldname
 * -- pure CSS has no selector for "last element matching X among mixed
 * siblings," so the rule is generated here and injected as a small per-grid
 * <style> block, re-synced on every call to setupMachineDetailGrids().
 * @param {object} grid - The grid instance (one of the 5 equipment-detail tables)
 */
function markLastColumnAsGrowing(grid) {
	if (!grid.visible_columns || !grid.visible_columns.length) return;
	const lastFieldname = grid.visible_columns[grid.visible_columns.length - 1][0].fieldname;

	grid.wrapper.attr("data-doctype", grid.doctype);

	const styleId = `ivm-grid-grow-col-${grid.doctype.replace(/[^a-zA-Z0-9]/g, "-")}`;
	let styleEl = document.getElementById(styleId);
	if (!styleEl) {
		styleEl = document.createElement("style");
		styleEl.id = styleId;
		document.head.appendChild(styleEl);
	}
	styleEl.textContent = `.ivm-machine-detail-grid[data-doctype="${grid.doctype}"] .grid-static-col[data-fieldname="${lastFieldname}"] { flex-grow: 1 !important; }`;
}

let _binSizeOptionsPromise = null;
const FALLBACK_BIN_SIZES = ["4", "8", "12", "16", "20", "24"];

const COLUMN_HEIGHT = { false: 68, true: 60 };
const VAULT_COLUMNS = 5;
const VAULT_COLUMN_HEIGHT = 48;
const VAULT_ALLOWED_SIZES = ["4", "8", "12"];
const SMARTSYNC_MIN_COLUMNS = 1;
const SMARTSYNC_MAX_COLUMNS = 3;
// Mirrors ivm.deployments.services.bins TOWER_* constants — keep in sync.
const TOWER_SIDES = ["Left", "Right"];
const TOWER_COLUMNS_PER_SIDE = 4;
const TOWER_COLUMN_HEIGHT = 64;
// Per side: [survivor, absorbed]. Mirrors ivm.deployments.services.bins.TOWER_PAIR_COLUMNS.
const TOWER_PAIR_COLUMNS = {
	outer: { Left: [1, 2], Right: [3, 4] },
	inner: { Left: [3, 4], Right: [1, 2] },
};
const EQUIPMENT_TYPES_WITH_COLUMNS = ["SmartLocker", "SmartSync", "SmartVault", "SmartTower"];

function toBool(value) {
	if (typeof value === "string") {
		return ["1", "true", "yes", "y"].includes(value.trim().toLowerCase());
	}
	return Boolean(value);
}

/**
 * Extract the equipment type from a column child doctype name, e.g.
 * "Deployment SmartLocker Details" -> "SmartLocker". Mirrors
 * ivm.deployments.services.bins.equipment_type_for_doctype — parsed
 * directly from the name rather than kept in a separate lookup table.
 */
function equipmentTypeForDoctype(cdt) {
	const prefix = "Deployment ";
	const suffix = " Details";
	if (!cdt.startsWith(prefix) || !cdt.endsWith(suffix)) return null;
	const equipmentType = cdt.slice(prefix.length, cdt.length - suffix.length);
	return EQUIPMENT_TYPES_WITH_COLUMNS.includes(equipmentType) ? equipmentType : null;
}

function toInt(value, fallback) {
	const n = parseInt(value, 10);
	return isNaN(n) ? fallback : n;
}

/** Mirrors ivm.deployments.services.bins._tower_merged_pairs. */
function towerMergedPairs(outerMerged, innerMerged) {
	const pairs = [];
	if (outerMerged) pairs.push("outer");
	if (innerMerged) pairs.push("inner");
	return pairs;
}

/** Mirrors ivm.deployments.services.bins._tower_valid_columns. */
function towerValidColumns(side, outerMerged, innerMerged) {
	const valid = new Set([1, 2, 3, 4]);
	towerMergedPairs(outerMerged, innerMerged).forEach((pair) =>
		valid.delete(TOWER_PAIR_COLUMNS[pair][side][1])
	);
	return valid;
}

/** Mirrors ivm.deployments.services.bins._tower_is_double_wide_column. */
function towerIsDoubleWideColumn(side, column, outerMerged, innerMerged) {
	return towerMergedPairs(outerMerged, innerMerged).some(
		(pair) => TOWER_PAIR_COLUMNS[pair][side][0] === column
	);
}

/** The pair-position ("outer" | "inner") that owns this side's column. Every column belongs to exactly one. */
function towerPairForColumn(side, column) {
	return ["outer", "inner"].find((pair) => TOWER_PAIR_COLUMNS[pair][side].includes(column));
}

/** Mirrors ivm.deployments.services.bins._tower_addressable_columns: [{side, column, bins}] for addressable columns only. */
function towerAddressableColumns(bins, profile) {
	const grouped = groupBySideAndColumn(bins, profile.columns);
	const addressable = [];
	profile.sides.forEach((side) => {
		const valid = towerValidColumns(side, profile.outerPairMerged, profile.innerPairMerged);
		grouped[side].forEach((colBins, i) => {
			const column = i + 1;
			if (valid.has(column)) addressable.push({ side, column, bins: colBins });
		});
	});
	return addressable;
}

function getColumnProfile(cdt, smartscreen, is3d, columnCount, outerPairMerged, innerPairMerged) {
	const equipmentType = equipmentTypeForDoctype(cdt);
	if (!equipmentType) return null;

	if (equipmentType === "SmartTower") {
		const outer = toBool(outerPairMerged);
		const inner = toBool(innerPairMerged);
		const addressableColumns = TOWER_SIDES.reduce(
			(sum, side) => sum + towerValidColumns(side, outer, inner).size,
			0
		);
		return {
			equipmentType,
			is3d: true,
			smartscreen: true,
			sides: TOWER_SIDES,
			columns: TOWER_COLUMNS_PER_SIDE,
			columnHeight: TOWER_COLUMN_HEIGHT,
			capacity: addressableColumns * TOWER_COLUMN_HEIGHT,
			allowedSizes: null,
			panelSize: null,
			adaMax: null,
			outerPairMerged: outer,
			innerPairMerged: inner,
		};
	}

	is3d = equipmentType === "SmartVault" ? false : toBool(is3d);
	smartscreen = toBool(smartscreen);
	const effectiveSmartscreen = smartscreen || is3d || equipmentType === "SmartVault";
	// Only SmartLocker ever has a Control Panel bin — SmartVault's panel is physically
	// separate from the bin stack, and SmartSync never expects one, standard or 3D,
	// SmartScreen on or off. Mirrors ivm.deployments.services.bins.profile_for_equipment.
	const hasPanel = equipmentType === "SmartLocker";

	let columns, columnHeight, allowedSizes;
	if (equipmentType === "SmartVault") {
		columns = VAULT_COLUMNS;
		columnHeight = VAULT_COLUMN_HEIGHT;
		allowedSizes = VAULT_ALLOWED_SIZES;
	} else {
		columnHeight = COLUMN_HEIGHT[is3d];
		allowedSizes = null;
		if (equipmentType === "SmartLocker") {
			columns = 1;
		} else {
			columns = Math.min(
				Math.max(toInt(columnCount, 1), SMARTSYNC_MIN_COLUMNS),
				SMARTSYNC_MAX_COLUMNS
			);
		}
	}

	const panelSize = hasPanel ? (effectiveSmartscreen ? 12 : 8) : null;
	const adaMax = hasPanel ? (is3d || !effectiveSmartscreen ? 24 : 20) : null;

	return {
		equipmentType,
		is3d,
		smartscreen: effectiveSmartscreen,
		sides: null,
		columns,
		columnHeight,
		capacity: columns * columnHeight,
		allowedSizes,
		panelSize,
		adaMax,
	};
}

/** Mirrors ivm.deployments.services.bins.group_by_column. */
function groupByColumn(bins, columns) {
	const grouped = Array.from({ length: columns }, () => []);
	bins.forEach((b) => {
		const col = toInt(b.column, 1);
		if (col >= 1 && col <= columns) grouped[col - 1].push(b);
	});
	return grouped;
}

/** Mirrors ivm.deployments.services.bins.group_by_side_and_column. */
function groupBySideAndColumn(bins, columnsPerSide) {
	const grouped = {};
	TOWER_SIDES.forEach((side) => {
		grouped[side] = groupByColumn(
			bins.filter((b) => b.side === side),
			columnsPerSide
		);
	});
	return grouped;
}

function binsTotalHeight(bins) {
	return bins.reduce((sum, b) => {
		const n = parseInt(b.bin_size, 10);
		return sum + (isNaN(n) ? 0 : n);
	}, 0);
}

/**
 * Parse a bins_data JSON string into an array, falling back to [] (and logging a
 * console warning) on anything malformed — the JS twin of ivm.deployments.services.bins.parse_bins.
 */
function parseBinsJson(value) {
	if (!value) return [];
	try {
		const parsed = JSON.parse(value);
		if (!Array.isArray(parsed)) {
			console.warn("bins_data JSON is not an array", value);
			return [];
		}
		return parsed;
	} catch (e) {
		console.warn("Failed to parse bins_data", value, e);
		return [];
	}
}

/**
 * Control Panel size locking is intentionally separate from profile.panelSize, which
 * drives the "is a Control Panel bin even expected here" warning instead (panelSize is
 * null for both SmartVault and SmartSync, but for very different reasons — vault's
 * panel is physically separate from the bin stack with no fixed size at all, while
 * SmartSync (standard or 3D, SmartScreen on or off) simply never expects one. SmartSync
 * still has a real fixed size to lock to if a Control Panel is added anyway (12" with
 * SmartScreen, else 8" — same as SmartLocker's own sizing), even though doing so keeps
 * warning as "not expected".
 */
function lockedPanelSize(p) {
	if (!p || p.equipmentType === "SmartVault") return null;
	if (p.equipmentType === "SmartLocker") return p.panelSize;
	return p.smartscreen ? 12 : 8;
}

/** Lock a Control Panel row's size select to lockedPanelSize(profile); leave it free otherwise. */
function setSizeStateForType($row, type, profile) {
	const $size = $row.find(".ivm-bin-size");
	const lockSize = lockedPanelSize(profile);
	if (type === "Control Panel" && lockSize !== null) {
		$size.val(String(lockSize)).prop("disabled", true);
	} else {
		$size.prop("disabled", false);
	}
}

/** Disable/grey/"N/A" a Control Panel row's bin-number input; restore its saved value for Storage rows. */
function setNumberState($row, isStorage) {
	const $input = $row.find(".ivm-bin-number");
	if (isStorage) {
		$input
			.prop("disabled", false)
			.val($input.data("saved") || "")
			.css("color", "");
	} else {
		$input
			.data("saved", $input.val())
			.prop("disabled", true)
			.val(__("N/A"))
			.css("color", "#aaa");
	}
}

/** Read the current bin type/size/number straight from the rendered bin rows, same shape saveBins() builds. */
function readRowBins($container) {
	const bins = [];
	$container.find(".ivm-bin-row").each(function () {
		const $r = $(this);
		const bin_type = $r.find(".ivm-bin-type").val();
		const entry = { bin_type, bin_size: $r.find(".ivm-bin-size").val() };
		if (bin_type === "Storage") {
			entry.bin_number = $r.find(".ivm-bin-number").val();
		}
		const colVal = parseInt($r.data("column"), 10);
		entry.column = isNaN(colVal) ? 1 : colVal;
		const side = $r.data("side");
		if (side) entry.side = side;
		bins.push(entry);
	});
	return bins;
}

/** Mirrors ivm.deployments.services.bins._tower_placement_warnings. */
function towerPlacementWarnings(profile, bins) {
	const warnings = [];
	towerAddressableColumns(bins, profile).forEach(({ side, column, bins: colBins }) => {
		if (!colBins.length) return;
		const prefix = `${side} column ${column}: `;
		if (colBins[0].bin_size === "4") {
			warnings.push(prefix + __('4" bin at top is not recommended.'));
		}
		if (colBins.length > 1 && colBins[colBins.length - 1].bin_size === "4") {
			warnings.push(prefix + __('4" bin at bottom is not recommended.'));
		}
		const colTotal = binsTotalHeight(colBins);
		if (colTotal < profile.columnHeight) {
			warnings.push(
				prefix +
					__('{0}" short of full ({1}"/{2}").', [
						profile.columnHeight - colTotal,
						colTotal,
						profile.columnHeight,
					])
			);
		}
	});
	if (bins.some((b) => b.bin_type === "Control Panel")) {
		warnings.push(__("SmartTower has a Control Panel bin — not expected."));
	}
	return warnings;
}

/** Mirrors ivm.deployments.services.bins.placement_warnings. */
function binsPlacementWarnings(profile, bins) {
	if (!profile || !bins.length) return [];
	if (profile.sides) {
		return towerPlacementWarnings(profile, bins);
	}

	const warnings = [];
	const grouped = groupByColumn(bins, profile.columns);
	const multi = profile.columns > 1;

	grouped.forEach((colBins, i) => {
		if (!colBins.length) return;
		const idx = i + 1;
		const prefix = multi ? __("Column {0}: ", [idx]) : "";
		if (colBins[0].bin_size === "4") {
			warnings.push(prefix + __('4" bin at top is not recommended.'));
		}
		if (colBins.length > 1 && colBins[colBins.length - 1].bin_size === "4") {
			warnings.push(prefix + __('4" bin at bottom is not recommended.'));
		}
		const colTotal = binsTotalHeight(colBins);
		if (colTotal < profile.columnHeight) {
			warnings.push(
				prefix +
					__('{0}" short of full ({1}"/{2}").', [
						profile.columnHeight - colTotal,
						colTotal,
						profile.columnHeight,
					])
			);
		}
	});

	const panelBins = [];
	grouped.forEach((colBins, i) => {
		colBins.forEach((b, pos) => {
			if (b.bin_type === "Control Panel") panelBins.push({ col: i + 1, pos, bin: b });
		});
	});

	if (profile.panelSize !== null) {
		if (panelBins.length === 0) {
			warnings.push(__("{0} has no Control Panel bin.", [profile.equipmentType]));
		} else if (panelBins.length > 1) {
			warnings.push(
				__("{0} has {1} Control Panel bins — expected exactly one.", [
					profile.equipmentType,
					panelBins.length,
				])
			);
		} else {
			const { col, pos, bin } = panelBins[0];
			if (bin.bin_size !== String(profile.panelSize)) {
				warnings.push(
					__('Control Panel bin is {0}" — expected {1}".', [
						bin.bin_size,
						profile.panelSize,
					])
				);
			}
			if (profile.adaMax !== null) {
				// Only SmartLocker ever has a non-null adaMax, and it's always a single
				// column, so there's never a "(column N)" to disambiguate here.
				const above = binsTotalHeight(grouped[col - 1].slice(0, pos));
				if (above > profile.adaMax) {
					warnings.push(
						__('Control panel is {0}" from top — exceeds {1}" ADA guideline.', [
							above,
							profile.adaMax,
						])
					);
				}
			}
		}
	} else if (panelBins.length) {
		warnings.push(__("{0} has a Control Panel bin — not expected.", [profile.equipmentType]));
	}

	return warnings;
}

/** Meter text, column-aware for multi-column equipment. Flat text for single-column. */
function meterText(profile, bins) {
	const total = binsTotalHeight(bins);
	const remaining = profile.capacity - total;
	if (profile.columns === 1) {
		const label = `${profile.is3d ? "3D " : ""}${profile.equipmentType}`;
		return __('Used {0}" / {1}" — {2}" remaining · {3}', [
			total,
			profile.capacity,
			remaining,
			label,
		]);
	}
	if (profile.sides) {
		const addressable = towerAddressableColumns(bins, profile);
		const sideParts = profile.sides.map(
			(side) =>
				`${side}: ` +
				addressable
					.filter((c) => c.side === side)
					.map((c) => `${binsTotalHeight(c.bins)}"`)
					.join(" / ")
		);
		return __('Used {0}" / {1}" · {2}', [total, profile.capacity, sideParts.join(" · ")]);
	}
	const grouped = groupByColumn(bins, profile.columns);
	const parts = grouped.map((colBins, i) => {
		const colTotal = binsTotalHeight(colBins);
		return __('Column {0}: {1}"/{2}"', [i + 1, colTotal, profile.columnHeight]);
	});
	return __('Used {0}" / {1}" · {2}', [total, profile.capacity, parts.join(" · ")]);
}

function getBinSizeOptions() {
	if (!_binSizeOptionsPromise) {
		_binSizeOptionsPromise = frappe
			.call({
				method: "frappe.client.get_list",
				args: {
					doctype: "Bin Size",
					filters: { enabled: 1 },
					fields: ["bin_size"],
					limit_page_length: 0,
				},
			})
			.then((r) => {
				const sizes = (r.message || []).map((d) => d.bin_size);
				sizes.sort((a, b) => Number(a) - Number(b));
				return sizes.length ? sizes : FALLBACK_BIN_SIZES;
			})
			.catch(() => FALLBACK_BIN_SIZES);
	}
	return _binSizeOptionsPromise;
}

const _lockerTemplateCache = {};
function getLockerBinTemplates(cdt, smartscreen, is3d, columnCount) {
	const cacheKey = `${cdt}|${smartscreen ? 1 : 0}|${is3d ? 1 : 0}|${toInt(columnCount, 1)}`;
	if (!_lockerTemplateCache[cacheKey]) {
		_lockerTemplateCache[cacheKey] = frappe
			.call({
				method: "ivm.deployments.services.bins.get_locker_bin_templates",
				args: {
					doctype: cdt,
					smartscreen: smartscreen ? 1 : 0,
					is_3d: is3d ? 1 : 0,
					column_count: toInt(columnCount, 1),
				},
			})
			.then((r) => r.message || [])
			.catch(() => []);
	}
	return _lockerTemplateCache[cacheKey];
}

/** Option value for the toolbar's target picker. Towers encode side too ("Left|2"). */
function targetValue(side, column) {
	return side ? `${side}|${column}` : String(column);
}

/** Current toolbar target as { side, column }; side is null for flat (non-tower) equipment. */
function getTarget($container) {
	const [first, second] = String($container.find(".ivm-target-column").val() || "").split("|");
	if (second === undefined) return { side: null, column: toInt(first, 1) };
	return { side: first, column: toInt(second, 1) };
}

function isInTarget(side, column, target) {
	return column === target.column && (!target.side || side === target.side);
}

function filterTableByColumn($container) {
	const target = getTarget($container);
	$container.find(".ivm-bin-row").each(function () {
		const col = toInt($(this).data("column"), 1);
		$(this).toggle(isInTarget($(this).data("side") || null, col, target));
	});
}

function targetColumnTotal($container, profile) {
	const target = getTarget($container);
	const targetBins = readRowBins($container).filter((b) =>
		isInTarget(b.side, toInt(b.column, 1), target)
	);
	return binsTotalHeight(targetBins);
}

/** Labels the tower toolbar's merge button for the targeted column's pair-position. */
function updatePairMergeButton($container, profile) {
	if (!profile.sides) return;
	const target = getTarget($container);
	const pair = towerPairForColumn(target.side, target.column);
	const merged = pair === "outer" ? profile.outerPairMerged : profile.innerPairMerged;
	$container.find(".ivm-pair-merge").text(merged ? __("Double-Wide") : __("Single-Wide"));
}

// Disables "+ Add Row" once the currently targeted column is already over its height
// capacity, so a user can't keep piling bins onto a column that's already overflowing.
function updateAddButtonState($container, profile) {
	const colTotal = targetColumnTotal($container, profile);
	$container.find(".ivm-add-bin").prop("disabled", colTotal > profile.columnHeight);
}

function nextBinNumber($container) {
	let last = null;
	$container.find(".ivm-bin-row").each(function () {
		if ($(this).find(".ivm-bin-type").val() === "Storage") {
			const n = parseInt($(this).find(".ivm-bin-number").val());
			if (!isNaN(n)) last = n;
		}
	});
	return last !== null ? String(last + 1) : "";
}

function lastRowSize($container, binSizeOptions) {
	const $rows = $container.find(".ivm-bin-row");
	return $rows.length ? $rows.last().find(".ivm-bin-size").val() : binSizeOptions[0] || "4";
}

/**
 * Append one bin row. options.autoNumber assigns the next Storage bin number automatically
 * (grid rows only -- Locker Bin Template authoring leaves numbers for Load Template's
 * "Start #" instead). options.inheritLastSize copies the previous row's size as the default
 * for a brand new row (grid rows only). onRowChanged is called on every subsequent edit to
 * this row (type/number/size change, remove) -- not on initial creation.
 */
function addBinRow($container, binSizeOptions, profile, bin, options, onRowChanged) {
	const { autoNumber = false, inheritLastSize = false } = options || {};
	const isNew = !bin;
	bin = bin || {};
	const type = bin.bin_type || "Storage";
	const $row = $(`
      <tr class="ivm-bin-row">
        <td><select class="form-control form-control-sm ivm-bin-type">
          <option value="Storage">Storage</option>
          <option value="Control Panel">Control Panel</option>
        </select></td>
        <td><input type="text" inputmode="numeric" class="form-control form-control-sm ivm-bin-number" /></td>
        <td><select class="form-control form-control-sm ivm-bin-size"></select></td>
        <td class="ivm-remove-bin-td"><button class="btn btn-xs btn-danger ivm-remove-bin">&times;</button></td>
      </tr>
    `);
	$row.find(".ivm-bin-type").val(type);
	binSizeOptions.forEach((size) => {
		$row.find(".ivm-bin-size").append(
			`<option>${frappe.utils.escape_html(String(size))}</option>`
		);
	});
	$row.find(".ivm-bin-size").val(
		isNew && inheritLastSize
			? lastRowSize($container, binSizeOptions)
			: bin.bin_size || binSizeOptions[0] || "4"
	);
	const binNum =
		isNew && autoNumber && type === "Storage"
			? nextBinNumber($container)
			: bin.bin_number || "";
	$row.find(".ivm-bin-number").val(binNum).data("saved", String(binNum));
	setNumberState($row, type === "Storage");
	setSizeStateForType($row, type, profile);

	// Column (and side, for towers) is tracked as hidden row state (no visible control — the diagram
	// already shows which slot a bin is in; the toolbar's target picker is what decides where NEW
	// rows land).
	const target = getTarget($container);
	const defaultCol = bin.column ? bin.column : isNew ? target.column : 1;
	$row.data("column", defaultCol);
	if (profile.sides) {
		$row.data("side", bin.side || (isNew ? target.side : profile.sides[0]));
	}

	$row.find(".ivm-bin-type").on("change", function () {
		const newType = $(this).val();
		setNumberState($row, newType === "Storage");
		setSizeStateForType($row, newType, profile);
		onRowChanged();
	});
	$row.find(".ivm-bin-number, .ivm-bin-size").on("change", () => onRowChanged());
	$row.find(".ivm-remove-bin").on("click", () => {
		$row.remove();
		onRowChanged();
	});
	$container.find(".ivm-bins-body").append($row);
}

// Grid rows render while the row-form's slide-open transition is still running, so the first
// containerWidth read can be stale (too small); redraw whenever the box's real width settles
// or later changes (e.g. sidebar collapse/expand). getArmedDeleteColumn is read fresh on every
// redraw (including from the ResizeObserver, much later) rather than passed as a plain value,
// since the grid row's arm/disarm state changes after this is first wired up.
function drawDiagramPreview($container, profile, bins, getArmedDeleteColumn = () => null) {
	const $diagramBox = $container.find(".ivm-column-diagram-preview");
	const target = getTarget($container);
	$diagramBox.html(
		renderColumnSvg(profile, bins, {
			containerWidth: $diagramBox.width(),
			selectedColumn: target.column,
			selectedSide: target.side,
			armedDeleteColumn: getArmedDeleteColumn(),
		})
	);
	if (window.ResizeObserver && !$container[0]._ivmResizeObserver) {
		const ro = new ResizeObserver(() =>
			drawDiagramPreview($container, profile, readRowBins($container), getArmedDeleteColumn)
		);
		ro.observe($diagramBox[0]);
		$container[0]._ivmResizeObserver = ro;
	}
}

function updateSizeOptionAvailability($container, profile) {
	// Each row carries its own column, so check against that row's OWN column total
	// rather than always column 1.
	const bins = readRowBins($container);
	const $rows = $container.find(".ivm-bin-row");
	$rows.each(function () {
		const rowCol = toInt($(this).data("column"), 1);
		const rowSide = $(this).data("side") || null;
		const colTotal = binsTotalHeight(
			bins.filter((b) =>
				isInTarget(b.side, toInt(b.column, 1), { side: rowSide, column: rowCol })
			)
		);
		const $select = $(this).find(".ivm-bin-size");
		const current = parseInt($select.val(), 10) || 0;
		$select.find("option").each(function () {
			const candidate = parseInt($(this).text(), 10) || 0;
			const isCurrent = candidate === current;
			const wouldExceed = colTotal - current + candidate > profile.columnHeight;
			$(this).prop("disabled", wouldExceed && !isCurrent);
		});
	});
}

function renderBinsMeterAndWarnings(
	$container,
	profile,
	bins,
	getArmedDeleteColumn = () => null,
	extraWarnings = []
) {
	if (!profile) return;
	drawDiagramPreview($container, profile, bins, getArmedDeleteColumn);
	const total = binsTotalHeight(bins);
	const remaining = profile.capacity - total;
	const $meter = $container.find(".ivm-bins-meter");
	let colorClass = "text-muted";
	if (remaining === 0) colorClass = "text-success";
	else if (remaining < 0) colorClass = "text-danger font-weight-bold";
	$meter.attr("class", `ivm-bins-meter small mt-1 ${colorClass}`);
	$meter.text(meterText(profile, bins));

	const warnings = [...extraWarnings, ...binsPlacementWarnings(profile, bins)];
	const $warn = $container.find(".ivm-bins-placement-warnings");
	if (warnings.length) {
		$warn.html(warnings.map((w) => `<div>⚠ ${frappe.utils.escape_html(w)}</div>`).join(""));
		$warn.removeClass("text-muted").addClass("text-warning");
	} else {
		$warn.empty();
	}

	updateSizeOptionAvailability($container, profile);
}

// Skips the write if two Storage bins share a bin number. The duplicate message renders in
// the same placement-warnings area as every other warning, not a separate element.
function saveBinsFromContainer(
	$container,
	profile,
	writeBinsData,
	getArmedDeleteColumn = () => null,
	extraWarnings = []
) {
	const bins = readRowBins($container);
	const seen = new Set();
	let duplicate = null;
	bins.forEach((entry) => {
		if (entry.bin_type === "Storage" && entry.bin_number) {
			if (seen.has(entry.bin_number)) duplicate = entry.bin_number;
			seen.add(entry.bin_number);
		}
	});
	if (!duplicate) {
		writeBinsData(bins);
	}
	filterTableByColumn($container);
	updateAddButtonState($container, profile);
	const warnings = duplicate
		? [__("Bin #{0} is duplicated.", [duplicate]), ...extraWarnings]
		: extraWarnings;
	renderBinsMeterAndWarnings($container, profile, bins, getArmedDeleteColumn, warnings);
}

/**
 * Inject the bins editor UI into a SmartLocker, SmartSync, SmartVault, or SmartTower child table row.
 */
async function injectBinsEditor(frm, cdt, cdn) {
	const $wrapper = cur_frm?.cur_grid?.grid_form?.wrapper;
	if (!$wrapper) return;
	const $old = $wrapper.find(".ivm-bins-injected");
	// Re-renders are triggered by target-affecting changes (merge/column count), so keep the user's target if it still exists.
	const previousTarget = $old.find(".ivm-target-column").val();
	if ($old.length && $old[0]._ivmResizeObserver) $old[0]._ivmResizeObserver.disconnect();
	$old.remove();

	const $container = $('<div class="ivm-bins-injected" style="padding: 10px 15px 5px;"></div>');
	$wrapper.find('[data-fieldname="bins_data"]').hide().after($container);
	// Column count is now driven by the diagram's own +/- controls below, not this raw field.
	$wrapper.find('[data-fieldname="column_count"]').hide();

	const row = frappe.get_doc(cdt, cdn);
	const existing = parseBinsJson(row.bins_data);

	const profile = getColumnProfile(
		cdt,
		row.smartscreen,
		row["3d_printed"],
		row.column_count,
		row.outer_pair_merged,
		row.inner_pair_merged
	);

	const binSizeOptions = await getBinSizeOptions();

	const toolbarHtml = profile
		? `
	<div class="ivm-bins-toolbar mb-2 d-flex flex-wrap align-items-center" style="gap:8px;">
		<button class="btn btn-xs btn-secondary ivm-load-template" style="white-space:nowrap;">${__(
			"Load Template"
		)}</button>
		<span class="mx-2">|</span>
		<select class="form-control form-control-sm ivm-target-column" style="width:auto; min-width: 85px; display:none; padding: 5px 10px; font-size: 13px;"></select>
		${
			profile && profile.sides
				? `<button class="btn btn-xs btn-secondary ivm-pair-merge" style="white-space:nowrap;"></button>`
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
	</div>`
		: "";

	const footerHtml = profile
		? `
	<div class="ivm-bins-meter small mt-1"></div>`
		: "";

	$container.html(`
		${toolbarHtml}
		${footerHtml}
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

	// Tracks a column trash icon mid-confirm (first click arms it; a second click within
	// ivm.ARM_CONFIRM_TIMEOUT_MS deletes it). Lives here rather than on the DOM element itself since the
	// whole diagram gets redrawn from scratch on every change.
	let armedDeleteColumn = null;
	let armedDeleteTimer = null;

	const saveBins = (extraWarnings) =>
		saveBinsFromContainer(
			$container,
			profile,
			(bins) => frappe.model.set_value(cdt, cdn, "bins_data", JSON.stringify(bins)),
			() => armedDeleteColumn,
			extraWarnings
		);

	if (profile) {
		binSizeOptions.forEach((size) => {
			$container.find(".ivm-quickadd-size").append(`<option>${size}</option>`);
		});
		const $targetCol = $container.find(".ivm-target-column");
		const targetSides = profile.sides || [null];
		targetSides.forEach((side) => {
			const validColumns = side
				? towerValidColumns(side, profile.outerPairMerged, profile.innerPairMerged)
				: null;
			for (let c = 1; c <= profile.columns; c++) {
				if (validColumns && !validColumns.has(c)) continue;
				const label = side ? `${side} · ${__("Column {0}", [c])}` : __("Column {0}", [c]);
				$targetCol.append(`<option value="${targetValue(side, c)}">${label}</option>`);
			}
		});
		if (previousTarget && $targetCol.find(`option[value="${previousTarget}"]`).length) {
			$targetCol.val(previousTarget);
		}

		// Single-column equipment (SmartLocker) still shows the picker, just greyed out,
		// rather than hiding it entirely — keeps the toolbar layout consistent across
		// equipment types instead of it appearing/disappearing.
		$targetCol.prop("disabled", profile.columns === 1).show();
		updatePairMergeButton($container, profile);
		const disarmDelete = () => {
			armedDeleteColumn = null;
			clearTimeout(armedDeleteTimer);
		};

		$container.find(".ivm-column-diagram-preview").on("click", "[data-column]", function (e) {
			if ($(e.target).closest("[data-add-column],[data-delete-column]").length) return;
			disarmDelete();
			$container
				.find(".ivm-target-column")
				.val(targetValue($(this).attr("data-side"), $(this).attr("data-column")))
				.trigger("change");
		});

		$container.find(".ivm-column-diagram-preview").on("click", "[data-add-column]", () => {
			disarmDelete();
			frappe.model.set_value(cdt, cdn, "column_count", String(profile.columns + 1));
		});

		// A modal (frappe.confirm) would collapse this grid row's own inline edit form
		// (see ivm.arm_confirm_button in arm_confirm_button.js), so confirmation has to stay inline
		// here too: a first click arms the trash icon (renderColumnSvg draws it as a
		// "confirm?" button), a second click within ivm.ARM_CONFIRM_TIMEOUT_MS deletes the column.
		$container
			.find(".ivm-column-diagram-preview")
			.on("click", "[data-delete-column]", function () {
				const delCol = parseInt($(this).attr("data-delete-column"), 10);
				if (armedDeleteColumn !== delCol) {
					armedDeleteColumn = delCol;
					clearTimeout(armedDeleteTimer);
					armedDeleteTimer = setTimeout(() => {
						armedDeleteColumn = null;
						drawDiagramPreview(
							$container,
							profile,
							readRowBins($container),
							() => armedDeleteColumn
						);
					}, ivm.ARM_CONFIRM_TIMEOUT_MS);
					drawDiagramPreview(
						$container,
						profile,
						readRowBins($container),
						() => armedDeleteColumn
					);
					return;
				}
				disarmDelete();
				const bins = readRowBins($container)
					.filter((b) => (parseInt(b.column, 10) || 1) !== delCol)
					.map((b) => {
						const col = parseInt(b.column, 10) || 1;
						if (col > delCol) b.column = col - 1;
						return b;
					});
				frappe.model.set_value(cdt, cdn, "bins_data", JSON.stringify(bins));
				frappe.model.set_value(cdt, cdn, "column_count", String(profile.columns - 1));
			});
	}

	const addRow = (bin) =>
		addBinRow(
			$container,
			binSizeOptions,
			profile,
			bin,
			{ autoNumber: true, inheritLastSize: true },
			saveBins
		);

	// Appends a Storage row exactly as "+ Add Row" would (auto bin # and size),
	// then overrides the size. addRow() with no argument is the only path that
	// auto-numbers, so this keeps Quick Add / Fill Remaining numbering consistent.
	function addSizedStorageRow(size) {
		addRow();
		$container.find(".ivm-bin-row").last().find(".ivm-bin-size").val(String(size));
	}

	existing.forEach((b) => addRow(b));
	if (!existing.length) addRow();
	$container.find(".ivm-add-bin").on("click", () => {
		addRow();
		saveBins();
	});

	if (profile) {
		const doLoad = (match, startNum) => {
			let templateBins;
			try {
				templateBins = JSON.parse(match.bins_data);
			} catch (e) {
				console.warn("Failed to parse Locker Bin Template bins_data", match.bins_data, e);
				return;
			}
			$container.find(".ivm-bins-body").empty();
			let nextNum = parseInt(startNum, 10);
			if (isNaN(nextNum)) nextNum = 100;
			templateBins.forEach((tb) => {
				const bin = { bin_type: tb.bin_type, bin_size: tb.bin_size, column: tb.column };
				if (profile.sides) {
					bin.side = tb.side;
				}
				if (tb.bin_type === "Storage") {
					bin.bin_number = String(nextNum);
					nextNum += 1;
				}
				addRow(bin);
			});
			saveBins();
			// Flags go after saveBins: the flag change re-renders from row.bins_data, which must already
			// hold the template's bins. Templates without merge flags load as unmerged.
			if (profile.sides) {
				frappe.model.set_value(
					cdt,
					cdn,
					"outer_pair_merged",
					match.outer_pair_merged ? 1 : 0
				);
				frappe.model.set_value(
					cdt,
					cdn,
					"inner_pair_merged",
					match.inner_pair_merged ? 1 : 0
				);
			}
		};

		$container.find(".ivm-load-template").on("click", () => {
			getLockerBinTemplates(cdt, row.smartscreen, row["3d_printed"], row.column_count).then(
				(templates) => {
					if (!templates.length) {
						frappe.msgprint(__("No templates available for this equipment type yet."));
						return;
					}

					// Dialogs close the open grid row form on hide unless told not to —
					// keep_grid_form_open keeps this row's inline edit form open.
					const d = new frappe.ui.Dialog({
						title: __("Load Template"),
						keep_grid_form_open: true,
						fields: [
							{
								fieldname: "template",
								fieldtype: "Select",
								label: __("Template"),
								options: templates.map((t) => t.name),
								reqd: 1,
							},
							{
								fieldname: "start_number",
								fieldtype: "Int",
								label: __("Start #"),
								default: 100,
							},
							{
								fieldname: "manage_link",
								fieldtype: "HTML",
								options: `<a href="/app/locker-bin-template" target="_blank">${__(
									"Manage Locker Bin Templates"
								)}</a>`,
							},
						],
						primary_action_label: __("Load"),
						primary_action: (values) => {
							const match = templates.find((t) => t.name === values.template);
							if (!match) return;
							doLoad(match, values.start_number);
							d.hide();
						},
						secondary_action_label: __("Cancel"),
						secondary_action: () => d.hide(),
					});
					d.show();
				}
			);
		});

		ivm.arm_confirm_button($container.find(".ivm-clear-all"), __("Confirm?"), () => {
			$container.find(".ivm-bins-body").empty();
			saveBins();
		});

		$container.find(".ivm-quickadd").on("click", () => {
			const n = parseInt($container.find(".ivm-quickadd-n").val(), 10) || 0;
			const size = parseInt($container.find(".ivm-quickadd-size").val(), 10) || 0;
			if (n <= 0 || size <= 0) return;

			const colTotal = targetColumnTotal($container, profile);
			const fits = Math.max(0, Math.floor((profile.columnHeight - colTotal) / size));
			const toAdd = Math.min(n, fits);
			for (let i = 0; i < toAdd; i++) {
				addSizedStorageRow(size);
			}
			saveBins(toAdd < n ? [__("Added {0} of {1} — column full", [toAdd, n])] : []);
		});

		ivm.arm_confirm_button($container.find(".ivm-fill-remaining"), __("Confirm?"), () => {
			const size = parseInt($container.find(".ivm-quickadd-size").val(), 10) || 0;
			if (size <= 0) return;
			const colTotal = targetColumnTotal($container, profile);
			const room = profile.columnHeight - colTotal;
			const count = Math.max(0, Math.floor(room / size));
			for (let i = 0; i < count; i++) {
				addSizedStorageRow(size);
			}
			saveBins();
		});

		$container.find(".ivm-target-column").on("change", () => {
			filterTableByColumn($container);
			updateAddButtonState($container, profile);
			updatePairMergeButton($container, profile);
			drawDiagramPreview(
				$container,
				profile,
				readRowBins($container),
				() => armedDeleteColumn
			);
		});

		// Merging is blocked while the absorbed column on either side still holds bins;
		// splitting is always allowed (the survivor's bins simply become single-wide).
		$container.find(".ivm-pair-merge").on("click", () => {
			if (!profile.sides) return;
			const target = getTarget($container);
			const pair = towerPairForColumn(target.side, target.column);
			const isMerged = pair === "outer" ? profile.outerPairMerged : profile.innerPairMerged;
			const flagField = `${pair}_pair_merged`;
			if (isMerged) {
				frappe.model.set_value(cdt, cdn, flagField, 0);
				return;
			}
			const bins = readRowBins($container);
			const blockingColumns = TOWER_SIDES.map((side) => ({
				side,
				column: TOWER_PAIR_COLUMNS[pair][side][1],
			}))
				.filter(({ side, column }) =>
					bins.some((b) => b.side === side && toInt(b.column, 1) === column)
				)
				.map(({ side, column }) => `${side} ${__("Column {0}", [column])}`);
			if (blockingColumns.length) {
				frappe.msgprint(
					__("Can't merge this pair while {0} still has bins. Clear those bins first.", [
						blockingColumns.join(" and "),
					])
				);
				return;
			}
			frappe.model.set_value(cdt, cdn, flagField, 1);
		});

		saveBins();
	}
}

// 3D always implies SmartScreen (see ivm.deployments.services.bins.get_column_profile).
// A depends_on/read_only_depends_on on the smartscreen field only makes it look locked —
// it does not set the value, so force it client-side for immediate feedback instead of
// waiting for the server-side auto-set on save.
function force3dImpliesSmartscreen(cdt, cdn) {
	const row = frappe.get_doc(cdt, cdn);
	if (row["3d_printed"] && !row.smartscreen) {
		frappe.model.set_value(cdt, cdn, "smartscreen", 1);
		return true;
	}
	return false;
}

// Registered once here rather than separately in Project.js and deployment_location.js —
// both load on every page via app_include_js, and frappe.ui.form.on appends to a global
// handler list, so registering the same handler in two files made every smartscreen/3D/
// column_count change on these rows fire twice (double re-render, double set_value).
frappe.ui.form.on("Deployment SmartLocker Details", {
	form_render: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	smartscreen: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	"3d_printed": (frm, cdt, cdn) => {
		if (!force3dImpliesSmartscreen(cdt, cdn)) injectBinsEditor(frm, cdt, cdn);
	},
});

frappe.ui.form.on("Deployment SmartSync Details", {
	form_render: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	smartscreen: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	"3d_printed": (frm, cdt, cdn) => {
		if (!force3dImpliesSmartscreen(cdt, cdn)) injectBinsEditor(frm, cdt, cdn);
	},
	column_count: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
});

frappe.ui.form.on("Deployment SmartVault Details", {
	form_render: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
});

frappe.ui.form.on("Deployment SmartTower Details", {
	form_render: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	outer_pair_merged: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
	inner_pair_merged: (frm, cdt, cdn) => injectBinsEditor(frm, cdt, cdn),
});

/**
 * Validate that machine_name is unique within each device child table.
 * Call from the parent doctype's validate event.
 * @param {object} frm - The form object
 * @param {string[]} tableFieldnames - The child table fieldnames to validate
 */
function validateUniqueMachineNames(frm, tableFieldnames) {
	for (const fieldname of tableFieldnames) {
		const rows = frm.doc[fieldname] || [];
		const seen = new Set();
		for (const row of rows) {
			if (!row.machine_name) continue;
			if (seen.has(row.machine_name)) {
				frappe.throw(
					__('Duplicate machine name "{0}" in {1} (row {2})', [
						row.machine_name,
						frm.fields_dict[fieldname].df.label,
						row.idx,
					])
				);
			}
			seen.add(row.machine_name);
		}
	}
}

/**
 * Build the Type/#/Size table and "Total height" line for an already-parsed bins array.
 * Shared by renderBinsReadOnly and renderBinsWithDiagram. Callers handle the empty-bins
 * case themselves before calling this.
 * @param {object[]} bins - Parsed bins array (bin_type, bin_size, bin_number)
 * @returns {string} HTML markup
 */
function _binsTableHtml(bins) {
	let html = '<table class="table table-bordered table-sm mb-0" style="table-layout:fixed;">';
	html += `<thead><tr><th style="width:33.33%;">${__("Type")}</th><th style="width:33.33%;">${__(
		"#"
	)}</th><th style="width:33.33%;">${__("Size (Inches)")}</th></tr></thead><tbody>`;
	bins.forEach(function (bin) {
		const num = bin.bin_type === "Storage" ? bin.bin_number || "" : __("N/A");
		html += `<tr><td>${frappe.utils.escape_html(bin.bin_type || "")}</td>`;
		html += `<td>${frappe.utils.escape_html(String(num))}</td>`;
		html += `<td>${frappe.utils.escape_html(bin.bin_size || "")}</td></tr>`;
	});
	html += "</tbody></table>";

	html += `<div class="small text-muted mt-1">${__('Total height: {0}"', [
		binsTotalHeight(bins),
	])}</div>`;
	return html;
}

/**
 * Render bins_data JSON as a read-only HTML table.
 * Intended for use as an EmbeddedForm custom_renderer.
 * @param {jQuery} $container - Wrapper element to render into
 * @param {string|null} value - The raw bins_data JSON string
 * @param {object} df - The field definition
 */
function renderBinsReadOnly($container, value, df) {
	const bins = parseBinsJson(value);

	if (!bins.length) {
		$container.html(
			`<div class="text-muted small" style="padding:4px 0;">${__(
				"No bins configured"
			)}</div>`
		);
		return;
	}

	$container.html(_binsTableHtml(bins));
}

/**
 * Render bins_data JSON as a read-only column diagram (when the row's doctype is a
 * column-bearing equipment type). Falls back to the Type/#/Size table (_binsTableHtml)
 * as the only content when there's no column profile (non-column equipment types).
 * Intended for use as an EmbeddedForm custom_renderer (e.g. on Warehouse Request).
 * @param {jQuery} $container - Wrapper element to render into
 * @param {string|null} value - The raw bins_data JSON string
 * @param {object} df - The field definition
 * @param {object} doc - The full embedded row dict, needed for smartscreen/3d_printed/column_count/doctype
 */
function renderBinsWithDiagram($container, value, df, doc) {
	const bins = parseBinsJson(value);

	if (!bins.length) {
		$container.html(
			`<div class="text-muted small" style="padding:4px 0;">${__(
				"No bins configured"
			)}</div>`
		);
		return;
	}

	const profile = getColumnProfile(
		doc.doctype,
		doc.smartscreen,
		doc["3d_printed"],
		doc.column_count,
		doc.outer_pair_merged,
		doc.inner_pair_merged
	);
	if (!profile) {
		$container.html(_binsTableHtml(bins));
		return;
	}

	const $diagram = $(
		'<div class="ivm-bins-diagram" style="margin-bottom:8px;overflow-x:auto;"></div>'
	);
	$container.html($diagram);
	$diagram.html(
		renderColumnSvg(profile, bins, { containerWidth: $container.width(), readOnly: true })
	);
}

// Expose globally for use in doctype JS files
Object.assign(window, {
	setupMachineDetailGrids,
	injectBinsEditor,
	validateUniqueMachineNames,
	renderBinsReadOnly,
	renderBinsWithDiagram,
});
