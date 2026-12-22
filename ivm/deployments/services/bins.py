"""Bin stack rules for SmartLocker, SmartSync, and SmartVault column machines.

Each row carries a ``bins_data`` JSON list of bins (``bin_size``,
optional ``bin_type``, and optional ``column``). A "column" is a physical
column of bins:

- SmartLocker is always 1 column.
- SmartSync has 1-3 columns (``column_count``), each independently filled —
  columns are NOT required to hold the same bins, so which column a bin
  belongs to can't be inferred from bin order once a column is only
  partially filled. Each bin records its own ``column`` (1-based); a
  missing ``column`` counts as column 1, so pre-existing single-column
  rows need no migration.
- SmartVault is always 5 columns of 48" each. Pre-backfill records lacked a
  ``column`` per bin — see ``ivm.deployments.patches.backfill_vault_bin_columns``
  (migration details in ``docs/agent/changelog.md``).

Height/panel rules:

- SmartLocker/SmartSync, standard: 68" per column.
- SmartLocker/SmartSync, 3D: 60" per column. 3D always implies SmartScreen
  (enforced by auto-setting the flag before validation, not by blocking).
- Control Panel bin: only SmartLocker ever expects one — exactly one 12" bin
  whenever SmartScreen is on, one 8" bin when it's off. ADA top-distance is
  measured from the top of SmartLocker's single column.
- SmartSync never expects a Control Panel bin, standard or 3D, SmartScreen
  on or off — a Control Panel bin on SmartSync warns "not expected" the
  same way SmartVault's does, even though 3D SmartSync still forces
  SmartScreen on.
- SmartVault: metal only (no 3D variant), SmartScreen always on, 5 columns
  of 48" each (240" total). Only 4"/8"/12" bins are used. The 12"
  SmartScreen control panel is physically separate from the bin stack, so
  it is not counted against capacity and no Control Panel bin_type is
  expected in bins_data.
- SmartTower: two sides (Left/Right), 4 columns per side, 64" per column,
  always 3D with SmartScreen on. The Control Panel sits between the sides and
  is not in bins_data. Each row has two pair-positions, outer (Left 1-2,
  Right 3-4) and inner (Left 3-4, Right 1-2), each merged or not via
  ``outer_pair_merged``/``inner_pair_merged``. A merged pair makes the lower
  column of each side a double-wide address and the higher one invalid. Bins
  carry only ``side``/``column``. Columns are grouped per side
  (``group_by_side_and_column``). See ``docs/agent/smarttower-bins.md``.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils.caching import request_cache

COLUMN_HEIGHT = {False: 68, True: 60}  # keyed by is_3d, SmartLocker/SmartSync per-column height

VAULT_COLUMNS = 5
VAULT_COLUMN_HEIGHT = 48
VAULT_ALLOWED_SIZES = {"4", "8", "12"}

SMARTSYNC_MIN_COLUMNS = 1
SMARTSYNC_MAX_COLUMNS = 3

TOWER_SIDES = ("Left", "Right")
TOWER_COLUMNS_PER_SIDE = 4
TOWER_COLUMN_HEIGHT = 64
TOWER_PAIR_COLUMNS = {
	"outer": {"Left": (1, 2), "Right": (3, 4)},
	"inner": {"Left": (3, 4), "Right": (1, 2)},
}  # per side: (survivor, absorbed)

# Equipment types that have bin height rules today.
EQUIPMENT_TYPES_WITH_COLUMNS = ("SmartLocker", "SmartSync", "SmartVault", "SmartTower")


def _to_bool(value) -> bool:
	"""Coerce 0/1, "0"/"1", None, and booleans (and common string forms) to bool."""
	if isinstance(value, str):
		return value.strip().lower() in ("1", "true", "yes", "y")
	return bool(value)


def _to_int(value, default: int) -> int:
	"""Coerce a possibly-string/None value to int, falling back to default on failure."""
	try:
		return int(value)
	except (TypeError, ValueError):
		return default


def equipment_type_for_doctype(doctype: str) -> str | None:
	"""Extract the equipment type from a column child doctype name.

	These doctypes are named "Deployment <EquipmentType> Details" (e.g.
	"Deployment SmartLocker Details"), so the type is parsed directly from
	the name instead of being kept in a separate lookup table. Returns None
	for doctypes outside EQUIPMENT_TYPES_WITH_COLUMNS.
	"""
	prefix, suffix = "Deployment ", " Details"
	if not (doctype.startswith(prefix) and doctype.endswith(suffix)):
		return None
	equipment_type = doctype[len(prefix) : -len(suffix)]
	return equipment_type if equipment_type in EQUIPMENT_TYPES_WITH_COLUMNS else None


def profile_for_equipment(
	equipment_type: str, smartscreen, is_3d, column_count=1, outer_pair_merged=False, inner_pair_merged=False
) -> dict:
	"""Return the column variant profile for a known equipment type.

	``smartscreen``/``is_3d`` are read as given, but the *effective* SmartScreen
	state folds in the rule that 3D and SmartVault always have SmartScreen on
	(callers are expected to have already auto-set the stored flag to match;
	this is a safety net for profile math, not an enforcement point itself).

	Only SmartLocker ever has a Control Panel bin (``panel_size``/``ada_max``
	are None for SmartSync and SmartVault) — SmartVault's panel is physically
	separate from the bin stack, and SmartSync simply never expects one,
	standard or 3D, SmartScreen on or off.

	``column_count`` only applies to SmartSync (1-3, clamped); ignored for
	SmartLocker (always 1), SmartVault (always 5, fixed) and SmartTower.

	SmartTower is always 3D. ``sides`` is set only for SmartTower, and then
	``columns`` is the count per side (not total), so per-side callers must
	use group_by_side_and_column rather than group_by_column. The pair merge
	flags are read only for SmartTower and forced False elsewhere; ``capacity``
	counts only addressable (non-absorbed) SmartTower columns.
	"""
	if equipment_type == "SmartTower":
		is_3d = True
	else:
		is_3d = _to_bool(is_3d) if equipment_type != "SmartVault" else False
	smartscreen = _to_bool(smartscreen)
	effective_smartscreen = smartscreen or implied_smartscreen(equipment_type, is_3d)
	has_panel = equipment_type == "SmartLocker"
	sides = None

	if equipment_type == "SmartTower":
		sides = TOWER_SIDES
		columns = TOWER_COLUMNS_PER_SIDE
		column_height = TOWER_COLUMN_HEIGHT
		allowed_sizes = None
	elif equipment_type == "SmartVault":
		columns = VAULT_COLUMNS
		column_height = VAULT_COLUMN_HEIGHT
		allowed_sizes = VAULT_ALLOWED_SIZES
	else:
		column_height = COLUMN_HEIGHT[is_3d]
		allowed_sizes = None
		if equipment_type == "SmartLocker":
			columns = 1
		else:  # SmartSync
			columns = min(max(_to_int(column_count, 1), SMARTSYNC_MIN_COLUMNS), SMARTSYNC_MAX_COLUMNS)

	panel_size = (12 if effective_smartscreen else 8) if has_panel else None
	ada_max = (24 if (is_3d or not effective_smartscreen) else 20) if has_panel else None

	if equipment_type == "SmartTower":
		outer_pair_merged = _to_bool(outer_pair_merged)
		inner_pair_merged = _to_bool(inner_pair_merged)
	else:
		outer_pair_merged = inner_pair_merged = False

	if sides:
		addressable_columns = sum(
			len(_tower_valid_columns(side, outer_pair_merged, inner_pair_merged)) for side in sides
		)
	else:
		addressable_columns = columns

	return {
		"equipment_type": equipment_type,
		"is_3d": is_3d,
		"smartscreen": effective_smartscreen,
		"sides": sides,
		"columns": columns,
		"column_height": column_height,
		"capacity": addressable_columns * column_height,
		"allowed_sizes": allowed_sizes,
		"panel_size": panel_size,
		"ada_max": ada_max,
		"outer_pair_merged": outer_pair_merged,
		"inner_pair_merged": inner_pair_merged,
	}


def get_column_profile(
	doctype: str, smartscreen, is_3d, column_count=1, outer_pair_merged=False, inner_pair_merged=False
) -> dict | None:
	"""Return the column variant profile for a machine row's doctype, or None if it isn't one."""
	equipment_type = equipment_type_for_doctype(doctype)
	if equipment_type is None:
		return None
	return profile_for_equipment(
		equipment_type, smartscreen, is_3d, column_count, outer_pair_merged, inner_pair_merged
	)


def _profile_for_row(row) -> dict | None:
	return get_column_profile(
		row.doctype,
		row.get("smartscreen"),
		row.get("3d_printed"),
		row.get("column_count"),
		row.get("outer_pair_merged"),
		row.get("inner_pair_merged"),
	)


def parse_bins(value) -> list[dict]:
	"""Parse a ``bins_data`` JSON string into a list of bin dicts. Malformed values log and return []."""
	if value is None or value in ("", "[]"):
		return []

	try:
		parsed = json.loads(value)
	except (TypeError, ValueError):
		frappe.log_error(title="Invalid bins_data JSON", message=str(value))
		return []

	if not isinstance(parsed, list):
		frappe.log_error(title="Invalid bins_data JSON", message=str(value))
		return []

	return parsed


def total_height(bins: list[dict]) -> int:
	"""Sum the bin sizes. Non-numeric sizes contribute 0 instead of raising."""
	total = 0
	for b in bins:
		try:
			total += int(b.get("bin_size") or 0)
		except (TypeError, ValueError):
			continue
	return total


def group_by_column(bins: list[dict], columns: int) -> list[list[dict]]:
	"""Group bins into `columns` columns by each bin's explicit ``column`` (1-based).

	A missing/blank ``column`` counts as column 1 (pre-existing single-column
	rows have no ``column`` key at all). A ``column`` outside 1..columns is
	silently dropped from the grouping here — callers that need to reject
	out-of-range columns should call validate_column_numbers first.
	"""
	grouped: list[list[dict]] = [[] for _ in range(columns)]
	for b in bins:
		col = _to_int(b.get("column"), 1)
		if 1 <= col <= columns:
			grouped[col - 1].append(b)
	return grouped


def group_by_side_and_column(bins: list[dict], columns_per_side: int) -> dict[str, list[list[dict]]]:
	"""SmartTower grouping: ``{side: group_by_column(side's bins)}`` for each side.

	Groups by raw ``column`` 1..columns_per_side regardless of merge state;
	callers needing merge-aware addressing use ``_tower_addressable_columns``.
	"""
	return {
		side: group_by_column([b for b in bins if b.get("side") == side], columns_per_side)
		for side in TOWER_SIDES
	}


@request_cache
def _enabled_bin_sizes() -> frozenset[str]:
	"""Enabled Bin Size names, cached for the lifetime of the current request.

	Avoids re-querying once per machine row when a Project or Deployment
	Location with many column rows is saved.
	"""
	return frozenset(frappe.get_all("Bin Size", filters={"enabled": 1}, pluck="name"))


def validate_bin_sizes(bins: list[dict], label: str, allowed_sizes: set[str] | None = None) -> None:
	"""Throw if any bin's size is not an enabled Bin Size (and, if given, not in allowed_sizes)."""
	valid_sizes = _enabled_bin_sizes()
	for bin_row in bins:
		size = bin_row.get("bin_size")
		if size not in valid_sizes:
			frappe.throw(_("{0}: invalid bin size '{1}\"'").format(label, size))
		if allowed_sizes is not None and size not in allowed_sizes:
			allowed = ", ".join(f'{s}"' for s in sorted(allowed_sizes, key=int))
			frappe.throw(
				_("{0}: bin size '{1}\"' not allowed here — use one of {2}").format(label, size, allowed)
			)


def validate_column_numbers(bins: list[dict], columns: int, label: str) -> None:
	"""Throw if any bin's ``column`` is not a valid integer within 1..columns."""
	for b in bins:
		col = b.get("column")
		if col in (None, ""):
			continue
		try:
			col_int = int(col)
		except (TypeError, ValueError):
			frappe.throw(_("{0}: invalid column '{1}'").format(label, col))
		if col_int < 1 or col_int > columns:
			frappe.throw(_("{0}: column {1} is out of range (1-{2})").format(label, col_int, columns))


def validate_columns_against_height(bins: list[dict], profile: dict, label: str) -> None:
	"""Throw if any single column's bins exceed profile["column_height"].

	Checking every column individually (rather than only the machine total)
	also catches an individual overfull column that a total-only check would
	miss — e.g. 72" in column 1 + 60" in column 2 on a 2-column, 68"/column
	SmartSync: total 132" is under the 136" machine capacity, but column 1
	alone is over.
	"""
	grouped = group_by_column(bins, profile["columns"])
	variant = (
		"" if profile["equipment_type"] == "SmartVault" else ("3D " if profile["is_3d"] else "Standard ")
	)
	for idx, col_bins in enumerate(grouped, start=1):
		total = total_height(col_bins)
		if total > profile["column_height"]:
			prefix = f"Column {idx} " if profile["columns"] > 1 else ""
			frappe.throw(
				_('{0}: {1}bins total {2}" exceeds the {3}" {4}{5} column height.').format(
					label, prefix, total, profile["column_height"], variant, profile["equipment_type"]
				)
			)


def _is_tower(profile: dict) -> bool:
	return profile.get("sides") is not None


def _tower_merged_pairs(outer_pair_merged, inner_pair_merged) -> tuple[str, ...]:
	return tuple(
		name for name, merged in (("outer", outer_pair_merged), ("inner", inner_pair_merged)) if merged
	)


def _tower_valid_columns(side: str, outer_pair_merged=False, inner_pair_merged=False) -> frozenset[int]:
	"""Column numbers addressable on ``side``; each merged pair absorbs its higher column on that side."""
	valid = set(range(1, TOWER_COLUMNS_PER_SIDE + 1))
	for pair_name in _tower_merged_pairs(outer_pair_merged, inner_pair_merged):
		valid.discard(TOWER_PAIR_COLUMNS[pair_name][side][1])
	return frozenset(valid)


def _tower_is_double_wide_column(
	side: str, column: int, outer_pair_merged=False, inner_pair_merged=False
) -> bool:
	"""True only for the surviving (lower) column of a merged pair on ``side``."""
	return any(
		TOWER_PAIR_COLUMNS[pair_name][side][0] == column
		for pair_name in _tower_merged_pairs(outer_pair_merged, inner_pair_merged)
	)


def _tower_addressable_columns(bins: list[dict], profile: dict):
	"""Yield (side, column, bins) for each addressable SmartTower column; absorbed columns are skipped."""
	grouped = group_by_side_and_column(bins, profile["columns"])
	for side, side_columns in grouped.items():
		valid = _tower_valid_columns(side, profile["outer_pair_merged"], profile["inner_pair_merged"])
		for idx, col_bins in enumerate(side_columns, start=1):
			if idx in valid:
				yield side, idx, col_bins


def _validate_tower_sides(bins: list[dict], label: str) -> None:
	for b in bins:
		if b.get("side") not in TOWER_SIDES:
			frappe.throw(_("{0}: invalid side '{1}'").format(label, b.get("side")))


def _validate_tower_column_numbers(bins: list[dict], profile: dict, label: str) -> None:
	for b in bins:
		side = b.get("side")
		raw = b.get("column")
		if raw in (None, ""):
			col = 1
		else:
			try:
				col = int(raw)
			except (TypeError, ValueError):
				frappe.throw(_("{0}: invalid column '{1}'").format(label, raw))
		if not 1 <= col <= TOWER_COLUMNS_PER_SIDE:
			frappe.throw(
				_("{0}: column {1} is out of range (1-{2})").format(label, col, TOWER_COLUMNS_PER_SIDE)
			)
		valid = _tower_valid_columns(side, profile["outer_pair_merged"], profile["inner_pair_merged"])
		if col not in valid:
			frappe.throw(
				_(
					"{0}: {1} column {2} is unavailable — it is absorbed into a merged double-wide pair"
				).format(label, side, col)
			)


def _validate_tower_column_heights(bins: list[dict], profile: dict, label: str) -> None:
	for side, idx, col_bins in _tower_addressable_columns(bins, profile):
		total = total_height(col_bins)
		if total > profile["column_height"]:
			frappe.throw(
				_('{0}: {1} column {2} bins total {3}" exceeds the {4}" SmartTower column height.').format(
					label, side, idx, total, profile["column_height"]
				)
			)


def validate_tower_layout(bins: list[dict], profile: dict, label: str) -> None:
	"""SmartTower layout rules. Sizes are checked by validate_bin_sizes before this runs."""
	_validate_tower_sides(bins, label)
	_validate_tower_column_numbers(bins, profile, label)
	_validate_tower_column_heights(bins, profile, label)


def validate_bins(bins: list[dict], profile: dict, label: str) -> None:
	"""Run every bin-content check (sizes, column numbers, per-column height) against a profile."""
	validate_bin_sizes(bins, label, profile["allowed_sizes"])
	if _is_tower(profile):
		validate_tower_layout(bins, profile, label)
		return
	validate_column_numbers(bins, profile["columns"], label)
	validate_columns_against_height(bins, profile, label)


def validate_column_bins(row, table_label: str) -> None:
	"""Throw if a column row has invalid bin sizes, bad column numbers, or any column over height."""
	profile = _profile_for_row(row)
	if profile is None:
		return

	bins = parse_bins(row.bins_data)
	if not bins:
		return

	validate_bins(bins, profile, f"{table_label} row {row.idx} ({row.machine_name})")


def implied_smartscreen(equipment_type: str, is_3d) -> bool:
	"""SmartVault, SmartTower and 3D columns always have SmartScreen on. Shared by
	profile_for_equipment (effective-flag math), apply_implied_flags
	(child-table column rows), and LockerBinTemplate._auto_set_smartscreen_and_3d
	(its own standalone doctype, which can't reach apply_implied_flags's
	doctype-name dispatch) — keep this the single source of truth for the rule.
	"""
	return equipment_type in ("SmartVault", "SmartTower") or bool(is_3d)


def apply_implied_flags(row) -> None:
	"""3D and SmartVault always have SmartScreen on; set the stored flag to match if not already.

	This is the enforcement point (it mutates the row); profile_for_equipment's
	``effective_smartscreen`` is a read-only safety net for profile math on
	rows that haven't gone through this yet. See implied_smartscreen for the
	shared rule (also used by LockerBinTemplate).
	"""
	equipment_type = equipment_type_for_doctype(row.doctype)
	# SmartTower's child doctype has no smartscreen field; its always-on flag lives in profile_for_equipment.
	if equipment_type is None or equipment_type == "SmartTower":
		return
	if implied_smartscreen(equipment_type, row.get("3d_printed")) and not row.get("smartscreen"):
		row.set("smartscreen", 1)


def enforce_column_rows(doc, table_labels: dict[str, str]) -> None:
	"""Apply the implied-SmartScreen rule and validate bins on every column-machine row.

	``table_labels`` maps each child-table fieldname to the label used in
	error messages (e.g. ``{"smartlocker_details": "SmartLocker"}``).
	"""
	for table_field, label in table_labels.items():
		for row in doc.get(table_field) or []:
			apply_implied_flags(row)
			validate_column_bins(row, label)


def _tower_placement_warnings(bins: list[dict], profile: dict) -> list[str]:
	warnings: list[str] = []
	for side, idx, col_bins in _tower_addressable_columns(bins, profile):
		if not col_bins:
			continue
		prefix = f"{side} column {idx}: "
		if col_bins[0].get("bin_size") == "4":
			warnings.append(f'{prefix}4" bin at top is not recommended.')
		if len(col_bins) > 1 and col_bins[-1].get("bin_size") == "4":
			warnings.append(f'{prefix}4" bin at bottom is not recommended.')
		col_total = total_height(col_bins)
		if col_total < profile["column_height"]:
			warnings.append(
				f'{prefix}{profile["column_height"] - col_total}" short of full'
				f' ({col_total}"/{profile["column_height"]}").'
			)
	if any(b.get("bin_type") == "Control Panel" for b in bins):
		warnings.append("SmartTower has a Control Panel bin — not expected.")
	return warnings


def _tower_column_fill_issue(bins: list[dict], profile: dict) -> str | None:
	short = []
	for side, idx, col_bins in _tower_addressable_columns(bins, profile):
		height = total_height(col_bins)
		if height < profile["column_height"]:
			short.append(f'{side} column {idx}: {height}"/{profile["column_height"]}"')
	return "; ".join(short) if short else None


def placement_warnings(row) -> list[str]:
	"""Return placement warning strings for a column row (empty if none apply).

	This is the canonical, tested spec. ``binsPlacementWarnings`` in
	machine_detail_grids.js mirrors it for live in-editor feedback without a
	server round trip — 	keep both in sync when changing a rule here.
	"""
	profile = _profile_for_row(row)
	if profile is None:
		return []

	bins = parse_bins(row.bins_data)
	if not bins:
		return []

	if _is_tower(profile):
		return _tower_placement_warnings(bins, profile)

	warnings: list[str] = []
	grouped = group_by_column(bins, profile["columns"])
	multi = profile["columns"] > 1

	for idx, col_bins in enumerate(grouped, start=1):
		if not col_bins:
			continue
		prefix = f"Column {idx}: " if multi else ""
		if col_bins[0].get("bin_size") == "4":
			warnings.append(f'{prefix}4" bin at top is not recommended.')
		if len(col_bins) > 1 and col_bins[-1].get("bin_size") == "4":
			warnings.append(f'{prefix}4" bin at bottom is not recommended.')
		col_total = total_height(col_bins)
		if col_total < profile["column_height"]:
			warnings.append(
				f'{prefix}{profile["column_height"] - col_total}" short of full'
				f' ({col_total}"/{profile["column_height"]}").'
			)

	panel_bins = [
		(idx, pos, b)
		for idx, col_bins in enumerate(grouped, start=1)
		for pos, b in enumerate(col_bins)
		if b.get("bin_type") == "Control Panel"
	]

	if profile["panel_size"] is not None:
		if len(panel_bins) == 0:
			warnings.append(f"{profile['equipment_type']} has no Control Panel bin.")
		elif len(panel_bins) > 1:
			warnings.append(
				f"{profile['equipment_type']} has {len(panel_bins)} Control Panel bins — expected exactly one."
			)
		else:
			panel_col, panel_pos, panel_bin = panel_bins[0]
			if panel_bin.get("bin_size") != str(profile["panel_size"]):
				warnings.append(
					f'Control Panel bin is {panel_bin.get("bin_size")}" — expected {profile["panel_size"]}".'
				)
			if profile["ada_max"] is not None:
				above = total_height(grouped[panel_col - 1][:panel_pos])
				if above > profile["ada_max"]:
					warnings.append(
						f'Control panel is {above}" from top — exceeds {profile["ada_max"]}" ADA guideline.'
					)
	elif panel_bins:
		warnings.append(f"{profile['equipment_type']} has a Control Panel bin — not expected.")

	return warnings


def column_fill_issue(row) -> str | None:
	"""Return a short description of why this row's columns aren't completely full, or None.

	Used by create_build_requests_from_detail_rows to block Build Request
	generation for a machine that isn't completely filled — not used by
	normal save validation, since a configuration is allowed to be partially
	filled while it's still being drafted.
	"""
	profile = _profile_for_row(row)
	if profile is None:
		return None

	bins = parse_bins(row.bins_data)
	if not bins:
		return "no bins configured"

	if _is_tower(profile):
		return _tower_column_fill_issue(bins, profile)

	grouped = group_by_column(bins, profile["columns"])
	short = []
	for idx, col_bins in enumerate(grouped, start=1):
		height = total_height(col_bins)
		if height < profile["column_height"]:
			short.append(f'Column {idx}: {height}"/{profile["column_height"]}"')
	return "; ".join(short) if short else None


def storage_bins_missing_numbers(bins_json) -> bool:
	"""True if any Storage bin in this bins_data JSON blob has no bin_number.

	Bin numbers are optional while a configuration is still being drafted (and
	on Locker Bin Template, which is a reusable layout, not a specific
	machine) — they're only required at the point a Build Request is
	actually generated.
	"""
	return any(b.get("bin_type") == "Storage" and not b.get("bin_number") for b in parse_bins(bins_json))


@frappe.whitelist()
def get_locker_bin_templates(doctype: str, smartscreen=0, is_3d=0, column_count=1) -> list[dict]:
	"""Return enabled Locker Bin Template records matching a column's resolved profile.

	Filters directly on the effective (post-LockerBinTemplate.validate) stored
	flags — safe because that validate() always normalizes is_3d/smartscreen
	before a template can be saved (3D forces smartscreen on; SmartVault
	forces is_3d off and smartscreen on), so a saved template's flags always
	match what get_column_profile would recompute from them.
	"""
	profile = get_column_profile(doctype, smartscreen, is_3d, column_count)
	if profile is None:
		return []

	filters = {
		"enabled": 1,
		"equipment_type": profile["equipment_type"],
		"is_3d": int(profile["is_3d"]),
		"smartscreen": int(profile["smartscreen"]),
	}
	if profile["equipment_type"] == "SmartSync":
		filters["column_count"] = profile["columns"]

	return frappe.get_all(
		"Locker Bin Template",
		filters=filters,
		fields=["name", "bins_data", "outer_pair_merged", "inner_pair_merged"],
		order_by="template_name",
	)
