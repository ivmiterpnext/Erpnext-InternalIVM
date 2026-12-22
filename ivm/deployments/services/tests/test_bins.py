"""Tests for ivm.deployments.services.bins"""

import json
from typing import ClassVar

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ivm.deployments.services.bins import (
	_tower_is_double_wide_column,
	apply_implied_flags,
	column_fill_issue,
	get_column_profile,
	group_by_column,
	implied_smartscreen,
	parse_bins,
	placement_warnings,
	profile_for_equipment,
	storage_bins_missing_numbers,
	total_height,
	validate_column_bins,
)

LOCKER = "Deployment SmartLocker Details"
SYNC = "Deployment SmartSync Details"
VAULT = "Deployment SmartVault Details"
TOWER = "Deployment SmartTower Details"
NON_COLUMN = "Deployment SmartStation Details"

BIN_SIZES = ("4", "8", "12", "16", "20", "24")


def _bin(size, bin_type="Storage", column=None):
	b = {"bin_size": size, "bin_type": bin_type}
	if column is not None:
		b["column"] = column
	return b


def _panel(size, column=None):
	return _bin(size, "Control Panel", column)


def _ensure_bin_sizes(*sizes):
	"""Make sure each Bin Size exists and is enabled (rolled back per test)."""
	for size in sizes:
		if frappe.db.exists("Bin Size", size):
			frappe.db.set_value("Bin Size", size, "enabled", 1)
		else:
			frappe.get_doc({"doctype": "Bin Size", "bin_size": size, "enabled": 1}).insert(
				ignore_permissions=True
			)


def _row(
	doctype,
	bins=None,
	bins_data=None,
	smartscreen=0,
	is_3d=0,
	idx=1,
	machine_name="Column 1",
	column_count=1,
	**extra,
):
	"""Build a frappe._dict standing in for a column child row: attribute access plus .get().

	Pass either ``bins`` (a list of bin dicts, JSON-encoded here) or a raw
	``bins_data`` string directly (e.g. to test malformed JSON). ``extra``
	carries doctype-specific fields such as SmartTower's pair-merge flags.
	"""
	if bins_data is None:
		bins_data = json.dumps(bins) if bins is not None else None
	return frappe._dict(
		doctype=doctype,
		bins_data=bins_data,
		smartscreen=smartscreen,
		idx=idx,
		machine_name=machine_name,
		column_count=column_count,
		**{"3d_printed": is_3d},
		**extra,
	)


class TestBins(ERPNextTestSuite):
	"""Column profile, bin height, bin validation, and placement warning rules"""

	def setUp(self):
		super().setUp()
		_ensure_bin_sizes(*BIN_SIZES)

	# ------------------------------------------------------------------
	# get_column_profile
	# ------------------------------------------------------------------

	# (doctype, smartscreen, is_3d, column_count) -> (equipment_type, is_3d,
	# smartscreen, columns, column_height, capacity, panel_size, ada_max)
	PROFILE_CASES: ClassVar[list] = [
		((LOCKER, 0, 0, 1), ("SmartLocker", False, False, 1, 68, 68, 8, 24)),
		((LOCKER, 1, 0, 1), ("SmartLocker", False, True, 1, 68, 68, 12, 20)),
		((LOCKER, 0, 1, 1), ("SmartLocker", True, True, 1, 60, 60, 12, 24)),
		((LOCKER, 1, 1, 1), ("SmartLocker", True, True, 1, 60, 60, 12, 24)),
		((LOCKER, "1", "0", 1), ("SmartLocker", False, True, 1, 68, 68, 12, 20)),
		# SmartSync never has a Control Panel — standard, SmartScreen, 3D, or both.
		((SYNC, 0, 0, 1), ("SmartSync", False, False, 1, 68, 68, None, None)),
		((SYNC, 1, 0, 1), ("SmartSync", False, True, 1, 68, 68, None, None)),
		((SYNC, 0, 1, 3), ("SmartSync", True, True, 3, 60, 180, None, None)),
		((SYNC, 1, 1, 3), ("SmartSync", True, True, 3, 60, 180, None, None)),
		((SYNC, 0, 0, 5), ("SmartSync", False, False, 3, 68, 204, None, None)),  # clamps to max 3
		((SYNC, 0, 0, 0), ("SmartSync", False, False, 1, 68, 68, None, None)),  # clamps to min 1
		((SYNC, 0, 0, "abc"), ("SmartSync", False, False, 1, 68, 68, None, None)),  # junk falls back to 1
		((VAULT, 0, 1, 1), ("SmartVault", False, True, 5, 48, 240, None, None)),  # is_3d forced off
		((TOWER, 0, 0, 1), ("SmartTower", True, True, 4, 64, 512, None, None)),  # per side; 2 sides x 4 x 64
		((NON_COLUMN, 0, 0, 1), None),
	]

	def test_profile_matrix(self):
		for args, expected in self.PROFILE_CASES:
			with self.subTest(args=args):
				profile = get_column_profile(*args)
				if expected is None:
					self.assertIsNone(profile)
					continue
				equipment_type, is_3d, smartscreen, columns, column_height, capacity, panel_size, ada_max = (
					expected
				)
				self.assertEqual(profile["equipment_type"], equipment_type)
				self.assertIs(profile["is_3d"], is_3d)
				self.assertIs(profile["smartscreen"], smartscreen)
				self.assertEqual(profile["columns"], columns)
				self.assertEqual(profile["column_height"], column_height)
				self.assertEqual(profile["capacity"], capacity)
				self.assertEqual(profile["panel_size"], panel_size)
				self.assertEqual(profile["ada_max"], ada_max)

	def test_profile_smartvault_allowed_sizes(self):
		profile = get_column_profile(VAULT, 0, 1)
		self.assertEqual(profile["allowed_sizes"], {"4", "8", "12"})

	def test_profile_smartlocker_smartsync_allowed_sizes_unrestricted(self):
		self.assertIsNone(get_column_profile(LOCKER, 0, 0)["allowed_sizes"])
		self.assertIsNone(get_column_profile(SYNC, 0, 0)["allowed_sizes"])

	# ------------------------------------------------------------------
	# group_by_column
	# ------------------------------------------------------------------

	def test_group_by_column_explicit_columns(self):
		bins = [_bin("8", column=1), _bin("8", column=2), _bin("4", column=2)]
		grouped = group_by_column(bins, 2)
		self.assertEqual(len(grouped), 2)
		self.assertEqual(len(grouped[0]), 1)
		self.assertEqual(len(grouped[1]), 2)

	def test_group_by_column_missing_column_lands_in_column_one(self):
		grouped = group_by_column([_bin("8")], 2)
		self.assertEqual(len(grouped[0]), 1)
		self.assertEqual(grouped[1], [])

	def test_group_by_column_out_of_range_is_dropped(self):
		grouped = group_by_column([_bin("8", column=3)], 2)
		self.assertEqual(grouped, [[], []])

	# ------------------------------------------------------------------
	# parse_bins / total_height
	# ------------------------------------------------------------------

	def test_parse_bins_empty_values_return_empty_list(self):
		for raw in (None, "", "[]"):
			with self.subTest(bins_data=raw):
				self.assertEqual(parse_bins(raw), [])

	def test_parse_bins_malformed_json_returns_empty_list(self):
		self.assertEqual(parse_bins("not json"), [])

	def test_parse_bins_non_list_json_returns_empty_list(self):
		self.assertEqual(parse_bins('{"bin_size": "8"}'), [])

	def test_parse_bins_valid_json_round_trips(self):
		bins = [_bin("8"), _panel("12")]
		self.assertEqual(parse_bins(json.dumps(bins)), bins)

	def test_total_height_sums_storage_and_panel(self):
		bins = [_bin("8"), _panel("12"), _bin("4")]
		self.assertEqual(total_height(bins), 24)

	def test_total_height_non_numeric_size_contributes_zero(self):
		bins = [_bin("N/A"), _bin("8")]
		self.assertEqual(total_height(bins), 8)

	def test_total_height_empty_list_is_zero(self):
		self.assertEqual(total_height([]), 0)

	# ------------------------------------------------------------------
	# storage_bins_missing_numbers
	# ------------------------------------------------------------------

	def test_storage_bins_missing_numbers_true_when_unnumbered(self):
		bins = [{"bin_type": "Storage", "bin_size": "8", "bin_number": ""}]
		self.assertTrue(storage_bins_missing_numbers(json.dumps(bins)))

	def test_storage_bins_missing_numbers_false_when_all_numbered(self):
		bins = [{"bin_type": "Storage", "bin_size": "8", "bin_number": "100"}]
		self.assertFalse(storage_bins_missing_numbers(json.dumps(bins)))

	def test_storage_bins_missing_numbers_ignores_control_panel(self):
		bins = [_panel("12")]
		self.assertFalse(storage_bins_missing_numbers(json.dumps(bins)))

	def test_storage_bins_missing_numbers_false_for_empty(self):
		self.assertFalse(storage_bins_missing_numbers(None))

	# ------------------------------------------------------------------
	# SmartVault validation
	# ------------------------------------------------------------------

	def test_validate_smartvault_240_passes(self):
		# five explicit 48" columns, each 6 x 8" bins
		bins = [_bin("8", column=c) for c in range(1, 6) for _ in range(6)]
		validate_column_bins(_row(VAULT, bins=bins, smartscreen=1), "Vault")

	def test_validate_smartvault_244_raises(self):
		bins = [_bin("8") for _ in range(30)] + [_bin("4")]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(VAULT, bins=bins, smartscreen=1), "Vault")
		self.assertIn("exceeds", str(ctx.exception))
		self.assertIn("48", str(ctx.exception))

	def test_validate_smartvault_16_inch_not_allowed(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(VAULT, bins=[_bin("16")], smartscreen=1), "Vault")
		self.assertIn("not allowed", str(ctx.exception))
		self.assertNotIn("invalid bin size", str(ctx.exception))

	def test_validate_smartvault_column_over_48_raises(self):
		# column 1: 12 + 12 + 12 + 8 + 8 = 52
		bins = [_bin("12", column=1)] * 3 + [_bin("8", column=1)] * 2
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(VAULT, bins=bins, smartscreen=1), "Vault")
		self.assertIn("exceeds", str(ctx.exception))

	# ------------------------------------------------------------------
	# validate_column_bins
	# ------------------------------------------------------------------

	def test_validate_smartlocker_exactly_68_passes(self):
		bins = [_bin("24"), _bin("24"), _bin("12"), _bin("8")]
		validate_column_bins(_row(LOCKER, bins=bins), "Locker")

	def test_validate_smartlocker_72_raises(self):
		bins = [_bin("24"), _bin("24"), _bin("12"), _bin("12")]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(LOCKER, bins=bins), "Locker")
		self.assertIn("exceeds", str(ctx.exception))
		self.assertIn("68", str(ctx.exception))

	def test_validate_smartlocker_3d_64_raises_over_60_cap(self):
		bins = [_bin("24"), _bin("24"), _bin("16")]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(LOCKER, bins=bins, is_3d=1), "Locker")
		self.assertIn("60", str(ctx.exception))

	def test_validate_invalid_bin_size_raises(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(LOCKER, bins=[_bin("99")]), "Locker")
		self.assertIn("invalid bin size", str(ctx.exception))

	def test_validate_invalid_column_number_raises(self):
		bins = [{"bin_size": "8", "bin_type": "Storage", "column": "x"}]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(SYNC, bins=bins, column_count=2), "Sync")
		self.assertIn("invalid column", str(ctx.exception))

	def test_validate_empty_bins_data_passes(self):
		for raw in (None, "", "[]"):
			with self.subTest(bins_data=raw):
				validate_column_bins(_row(LOCKER, bins_data=raw), "Locker")

	def test_validate_two_column_smartsync_both_within_height_passes(self):
		# column 1: 24 + 24 + 20 = 68 ; column 2: 24 + 24 + 12 = 60 (standard 68 cap, column 2 under)
		bins = [
			_bin("24", column=1),
			_bin("24", column=1),
			_bin("20", column=1),
			_bin("24", column=2),
			_bin("24", column=2),
			_bin("12", column=2),
		]
		validate_column_bins(_row(SYNC, bins=bins, column_count=2), "Sync")

	def test_validate_two_column_smartsync_column_one_over_raises(self):
		# column 1: 24 + 24 + 24 = 72 (over 68) ; column 2: 24 + 24 + 8 = 56 (under)
		bins = [
			_bin("24", column=1),
			_bin("24", column=1),
			_bin("24", column=1),
			_bin("24", column=2),
			_bin("24", column=2),
			_bin("8", column=2),
		]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(SYNC, bins=bins, column_count=2), "Sync")
		self.assertIn("Column 1", str(ctx.exception))

	def test_validate_smartsync_column_out_of_range_raises(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(SYNC, bins=[_bin("8", column=3)], column_count=2), "Sync")
		self.assertIn("out of range", str(ctx.exception))

	# ------------------------------------------------------------------
	# column_fill_issue
	# ------------------------------------------------------------------

	def test_column_fill_issue_full_single_column_is_none(self):
		bins = [_bin("24"), _bin("24"), _bin("12"), _bin("8")]
		self.assertIsNone(column_fill_issue(_row(LOCKER, bins=bins)))

	def test_column_fill_issue_short_single_column_reports_fill(self):
		bins = [_bin("24"), _bin("24"), _bin("12")]
		issue = column_fill_issue(_row(LOCKER, bins=bins))
		self.assertIsInstance(issue, str)
		self.assertIn("Column 1", issue)
		self.assertIn("60", issue)
		self.assertIn("68", issue)

	def test_column_fill_issue_empty_bins_reports_no_bins(self):
		self.assertEqual(column_fill_issue(_row(LOCKER, bins_data=None)), "no bins configured")

	def test_column_fill_issue_multi_column_lists_each_short_column(self):
		# column 1 full (68), column 2 short (60/68)
		bins = [
			_bin("24", column=1),
			_bin("24", column=1),
			_bin("20", column=1),
			_bin("24", column=2),
			_bin("24", column=2),
			_bin("12", column=2),
		]
		issue = column_fill_issue(_row(SYNC, bins=bins, column_count=2))
		self.assertIsInstance(issue, str)
		self.assertIn("Column 2", issue)
		self.assertNotIn("Column 1", issue)

	# ------------------------------------------------------------------
	# placement_warnings
	# ------------------------------------------------------------------

	def test_placement_panel_beyond_ada_max_warns(self):
		# 24 + 8 = 32" above the Control Panel, over the 24" ADA max on a standard SmartLocker
		bins = [_bin("24"), _bin("8"), _panel("8")]
		warnings = placement_warnings(_row(LOCKER, bins=bins))
		self.assertTrue(any("ADA" in w for w in warnings))

	def test_placement_4_inch_top_warns(self):
		bins = [_bin("4"), _bin("8"), _panel("8")]
		warnings = placement_warnings(_row(LOCKER, bins=bins))
		self.assertTrue(any("top" in w for w in warnings))

	def test_placement_4_inch_bottom_warns(self):
		bins = [_bin("8"), _panel("8"), _bin("4")]
		warnings = placement_warnings(_row(LOCKER, bins=bins))
		self.assertTrue(any("bottom" in w for w in warnings))

	def test_placement_single_4_inch_bin_only_warns_at_top(self):
		# A single 4" bin alone in a column is both the top and bottom bin — it
		# should only warn once (as "top"), not duplicate the same bin as "bottom" too.
		warnings = placement_warnings(_row(LOCKER, bins=[_bin("4")]))
		self.assertTrue(any("top" in w for w in warnings))
		self.assertFalse(any("bottom" in w for w in warnings))

	def test_placement_no_panel_warns(self):
		bins = [_bin("24"), _bin("24")]
		warnings = placement_warnings(_row(LOCKER, bins=bins))
		self.assertTrue(any("no Control Panel" in w for w in warnings))

	def test_placement_two_panels_warns(self):
		bins = [_panel("8"), _panel("8")]
		warnings = placement_warnings(_row(LOCKER, bins=bins))
		self.assertTrue(any("expected exactly one" in w for w in warnings))

	def test_placement_wrong_panel_size_warns(self):
		# SmartScreen SmartLocker expects a 12" Control Panel; an 8" one is wrong
		bins = [_bin("8"), _panel("8"), _bin("16")]
		warnings = placement_warnings(_row(LOCKER, bins=bins, smartscreen=1))
		self.assertTrue(any("expected 12" in w for w in warnings))

	def test_placement_clean_smartlocker_has_no_warnings(self):
		# 8 + 16 + 8 + 16 + 20 = 68 (full), single 8" Control Panel, panel 24" from top (within ADA max 24)
		bins = [_bin("8"), _bin("16"), _panel("8"), _bin("16"), _bin("20")]
		self.assertEqual(placement_warnings(_row(LOCKER, bins=bins)), [])

	def test_placement_smartsync_with_panel_warns_not_expected(self):
		bins = [_bin("8"), _panel("8")]
		warnings = placement_warnings(_row(SYNC, bins=bins))
		self.assertTrue(any("not expected" in w for w in warnings))

	def test_placement_smartsync_smartscreen_with_panel_still_not_expected(self):
		# SmartScreen being on doesn't change this — SmartSync never expects a panel.
		bins = [_bin("8"), _panel("12")]
		warnings = placement_warnings(_row(SYNC, bins=bins, smartscreen=1))
		self.assertTrue(any("not expected" in w for w in warnings))

	def test_placement_smartsync_3d_with_panel_still_not_expected(self):
		bins = [_bin("8"), _panel("12")]
		warnings = placement_warnings(_row(SYNC, bins=bins, is_3d=1))
		self.assertTrue(any("not expected" in w for w in warnings))

	def test_placement_smartsync_no_panel_has_no_panel_warning(self):
		# SmartSync shouldn't ever warn "no Control Panel bin" since it never expects one.
		bins = [_bin("24") for _ in range(2)] + [_bin("20")]
		warnings = placement_warnings(_row(SYNC, bins=bins))
		self.assertFalse(any("Control Panel" in w for w in warnings), warnings)

	def test_placement_smartvault_clean_has_no_warnings(self):
		bins = [_bin("8") for _ in range(6)]  # one full 48" column
		self.assertEqual(placement_warnings(_row(VAULT, bins=bins, smartscreen=1)), [])

	def test_placement_smartvault_control_panel_in_stack_warns(self):
		bins = [_bin("8") for _ in range(5)] + [_panel("12")]
		warnings = placement_warnings(_row(VAULT, bins=bins, smartscreen=1))
		self.assertTrue(any("not expected" in w for w in warnings))

	# ------------------------------------------------------------------
	# Fixture guard: shipped Locker Bin Template records must satisfy the
	# rules above (no placement warnings, columns exactly full) so
	# "Load Template" never hands a user a configuration that immediately
	# warns or would block Build Request generation.
	# ------------------------------------------------------------------

	def test_fixture_templates_have_no_placement_warnings_or_fill_issues(self):
		fixture_path = frappe.get_app_path("ivm", "fixtures", "locker_bin_template.json")
		with open(fixture_path) as f:
			templates = json.load(f)

		self.assertTrue(templates, "locker_bin_template.json fixture is empty")

		for t in templates:
			with self.subTest(template=t["name"]):
				row = _row(
					f"Deployment {t['equipment_type']} Details",
					bins_data=t["bins_data"],
					smartscreen=t["smartscreen"],
					is_3d=t["is_3d"],
					column_count=t.get("column_count", 1),
					machine_name=t["name"],
				)
				self.assertEqual(placement_warnings(row), [])
				self.assertIsNone(column_fill_issue(row))


class TestImpliedSmartscreen(ERPNextTestSuite):
	"""implied_smartscreen — the shared rule behind apply_implied_flags and
	LockerBinTemplate._auto_set_smartscreen_and_3d"""

	def test_smartvault_always_true(self):
		self.assertTrue(implied_smartscreen("SmartVault", is_3d=0))
		self.assertTrue(implied_smartscreen("SmartVault", is_3d=1))

	def test_non_vault_3d_is_true(self):
		self.assertTrue(implied_smartscreen("SmartLocker", is_3d=1))
		self.assertTrue(implied_smartscreen("SmartSync", is_3d=1))

	def test_non_vault_non_3d_is_false(self):
		self.assertFalse(implied_smartscreen("SmartLocker", is_3d=0))
		self.assertFalse(implied_smartscreen("SmartSync", is_3d=0))

	def test_smarttower_always_true(self):
		self.assertTrue(implied_smartscreen("SmartTower", is_3d=0))


class _MutableRow(frappe._dict):
	"""frappe._dict plus a Document-row-like .set(), for testing functions
	(apply_implied_flags) that mutate a row rather than only read it — _row()
	alone only promises .get()/attribute access, per its own docstring."""

	def set(self, key, value):
		self[key] = value


def _mutable_row(*args, **kwargs):
	return _MutableRow(_row(*args, **kwargs))


class TestApplyImpliedFlags(ERPNextTestSuite):
	"""apply_implied_flags — no prior coverage; added alongside the
	implied_smartscreen extraction refactor"""

	def test_smartvault_row_gets_smartscreen_set(self):
		row = _mutable_row(VAULT, bins=[], smartscreen=0, is_3d=0)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 1)

	def test_smartvault_row_already_on_stays_on(self):
		row = _mutable_row(VAULT, bins=[], smartscreen=1, is_3d=0)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 1)

	def test_3d_locker_row_gets_smartscreen_set(self):
		row = _mutable_row(LOCKER, bins=[], smartscreen=0, is_3d=1)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 1)

	def test_standard_row_leaves_smartscreen_untouched(self):
		row = _mutable_row(LOCKER, bins=[], smartscreen=0, is_3d=0)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 0)

	def test_non_column_doctype_is_a_no_op(self):
		row = _mutable_row(NON_COLUMN, bins=[], smartscreen=0, is_3d=1)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 0)

	def test_smarttower_row_has_no_smartscreen_field_to_set(self):
		row = _mutable_row(TOWER, bins=[], smartscreen=0, is_3d=0)
		apply_implied_flags(row)
		self.assertEqual(row.smartscreen, 0)


def _tower_bin(size, side, column=1):
	return {"bin_size": size, "bin_type": "Storage", "side": side, "column": column}


class TestSmartTowerBins(ERPNextTestSuite):
	"""SmartTower pair-position merge flags: absorbed columns, per-side heights, capacity"""

	def setUp(self):
		super().setUp()
		_ensure_bin_sizes(*BIN_SIZES)

	def test_single_wide_layout_passes(self):
		bins = [_tower_bin(size, side, 1) for side in ("Left", "Right") for size in ("24", "24", "16")]
		validate_column_bins(_row(TOWER, bins=bins), "Tower")

	def test_tower_unmerged_all_columns_pass(self):
		bins = [_tower_bin("8", side, col) for side in ("Left", "Right") for col in (1, 2, 3, 4)]
		validate_column_bins(_row(TOWER, bins=bins), "Tower")

	def test_tower_merged_valid_columns_pass(self):
		# outer merged: Left 2 and Right 4 are absorbed, so Left 1/3/4 and Right 1/2/3 are addressable
		bins = [
			_tower_bin("8", "Left", 1),
			_tower_bin("8", "Left", 3),
			_tower_bin("8", "Left", 4),
			_tower_bin("8", "Right", 1),
			_tower_bin("8", "Right", 2),
			_tower_bin("8", "Right", 3),
		]
		validate_column_bins(_row(TOWER, bins=bins, outer_pair_merged=1), "Tower")

	def test_tower_outer_merge_absorbed_left_column_raises(self):
		bins = [_tower_bin("8", "Left", 2)]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(TOWER, bins=bins, outer_pair_merged=1), "Tower")
		self.assertIn("absorbed", str(ctx.exception))

	def test_tower_inner_merge_absorbed_right_column_raises(self):
		bins = [_tower_bin("8", "Right", 2)]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(TOWER, bins=bins, inner_pair_merged=1), "Tower")
		self.assertIn("absorbed", str(ctx.exception))

	def test_tower_column_out_of_range_raises(self):
		bins = [_tower_bin("8", "Left", 5)]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(TOWER, bins=bins), "Tower")
		self.assertIn("out of range", str(ctx.exception))

	def test_tower_outer_merge_survivors_pass_without_mirroring_check(self):
		# Mirroring is no longer validated: one outer flag governs Left 1-2 and Right 3-4 together,
		# so the surviving addresses (Left 1, Right 3) always pair and a mismatch can't be stored.
		bins = [_tower_bin("24", "Left", 1), _tower_bin("24", "Right", 3)]
		validate_column_bins(_row(TOWER, bins=bins, outer_pair_merged=1), "Tower")

	def test_tower_double_wide_address_is_lower_survivor_only(self):
		self.assertTrue(_tower_is_double_wide_column("Left", 1, outer_pair_merged=True))
		self.assertFalse(_tower_is_double_wide_column("Left", 2, outer_pair_merged=True))
		self.assertTrue(_tower_is_double_wide_column("Right", 3, outer_pair_merged=True))
		self.assertFalse(_tower_is_double_wide_column("Right", 4, outer_pair_merged=True))
		self.assertTrue(_tower_is_double_wide_column("Left", 3, inner_pair_merged=True))
		self.assertFalse(_tower_is_double_wide_column("Left", 4, inner_pair_merged=True))
		self.assertTrue(_tower_is_double_wide_column("Right", 1, inner_pair_merged=True))
		self.assertFalse(_tower_is_double_wide_column("Right", 2, inner_pair_merged=True))
		self.assertFalse(_tower_is_double_wide_column("Left", 1))

	def test_tower_capacity_shrinks_with_merged_pairs(self):
		cases = [
			({}, 512),
			({"outer_pair_merged": True}, 384),
			({"outer_pair_merged": True, "inner_pair_merged": True}, 256),
		]
		for flags, expected in cases:
			with self.subTest(flags=flags):
				profile = profile_for_equipment("SmartTower", 0, 0, **flags)
				self.assertEqual(profile["capacity"], expected)

	def test_side_column_height_overflow_raises(self):
		# Left column 1: 24 + 24 + 24 + 8 = 80 (over 64); Right column 1 is fine
		bins = [_tower_bin(s, "Left", 1) for s in ("24", "24", "24", "8")] + [_tower_bin("24", "Right", 1)]
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(TOWER, bins=bins), "Tower")
		self.assertIn("Left column 1", str(ctx.exception))
		self.assertIn("exceeds", str(ctx.exception))

	def test_bin_size_outside_allowed_set_raises(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			validate_column_bins(_row(TOWER, bins=[_tower_bin("99", "Left", 1)]), "Tower")
		self.assertIn("invalid bin size", str(ctx.exception))
