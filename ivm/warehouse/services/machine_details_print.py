from typing import NamedTuple

import frappe

from ivm.deployments.services import bins


class _PrintField(NamedTuple):
	label: str
	value_html: str
	full_width: bool


def render_machine_details_html(doc):
	"""Jinja method (registered in hooks.py). Renders the linked detail row using standard print-format grid markup."""
	doctype = doc.get("source_detail_doctype")
	name = doc.get("source_detail_row")
	if not doctype or not name or not frappe.db.exists(doctype, name):
		return ""

	meta = frappe.get_meta(doctype)
	row = frappe.get_doc(doctype, name)

	sections = _build_print_sections(meta, row)
	if not sections:
		return ""

	return "".join(_render_print_section(s) for s in sections)


def _depends_on_satisfied(depends_on, row) -> bool:
	"""Server mirror of ivm.EmbeddedForm._evaluate_depends_on; fails open."""
	if not depends_on:
		return True
	condition = depends_on[len("eval:") :] if depends_on.startswith("eval:") else depends_on
	# Tolerate JS-authored operators in case a future depends_on is copied verbatim.
	condition = (
		condition.replace("&&", " and ").replace("||", " or ").replace("===", "==").replace("!==", "!=")
	)
	try:
		return bool(eval(condition, {"__builtins__": {}}, {"doc": row}))
	except Exception:
		frappe.log_error(
			title="Machine details print depends_on eval failed", message=f"{depends_on!r} on {row.doctype}"
		)
		return True


def _build_print_sections(meta, row):
	sections = []
	current_section = {"label": "", "columns": [[]], "hidden": False}

	for df in meta.fields:
		if df.fieldtype in ("Tab Break", "Section Break"):
			if _section_has_data(current_section):
				sections.append(current_section)
			current_section = {
				"label": df.label or "",
				"columns": [[]],
				"hidden": bool(df.hidden) or not _depends_on_satisfied(df.depends_on, row),
			}
			continue

		if df.fieldtype == "Column Break":
			current_section["columns"].append([])
			continue

		if current_section["hidden"] or df.hidden:
			continue

		if not _depends_on_satisfied(df.depends_on, row):
			continue

		field_html = _render_field_for_print(df, row)
		if field_html is not None:
			current_section["columns"][-1].append(field_html)

	if _section_has_data(current_section):
		sections.append(current_section)

	return sections


def _section_has_data(section):
	if section["hidden"]:
		return False
	return any(col for col in section["columns"])


def _render_field_for_print(df, row) -> _PrintField | None:
	value = row.get(df.fieldname)

	if df.fieldname == "bins_data":
		bin_html = _render_bins_table(value, row)
		if not bin_html:
			return None
		return _PrintField(df.label or "Bins", bin_html, True)

	if df.fieldtype == "Check":
		if not value:
			return None
		display_value = (
			"<svg viewBox='0 0 16 16' fill='transparent' stroke='#1F272E' stroke-width='2' "
			"xmlns='http://www.w3.org/2000/svg' style='width: 12px; height: 12px; margin-top: 5px;'>"
			"<path d='M2 9.66667L5.33333 13L14 3' stroke-miterlimit='10' "
			"stroke-linecap='round' stroke-linejoin='round'></path></svg>"
		)
		return _PrintField(df.label or df.fieldname, display_value, False)

	if value in (None, ""):
		return None

	display_value = frappe.utils.escape_html(str(value))
	return _PrintField(df.label or df.fieldname, display_value, False)


def _render_print_section(section):
	non_empty_columns = [col for col in section["columns"] if col]
	if not non_empty_columns:
		return ""

	no_of_cols = len(non_empty_columns)
	col_width = 12 // no_of_cols

	columns_html = []
	for col_fields in non_empty_columns:
		fields_html = "".join(
			_render_field_row(label, value_html, full_width, no_of_cols)
			for label, value_html, full_width in col_fields
		)
		columns_html.append(f"<div class='col-xs-{col_width} column-break'>{fields_html}</div>")

	return f"<div class='row section-break'>{''.join(columns_html)}</div>"


def _render_field_row(label, value_html, full_width=False, no_of_cols=2):
	"""Mirrors standard_macros.html::render_field_with_label."""
	escaped_label = frappe.utils.escape_html(label)

	if full_width:
		return (
			"<div class='row data-field'>"
			f"<div class='col-xs-12'><label>{escaped_label}</label>{value_html}</div>"
			"</div>"
		)

	if no_of_cols >= 3:
		return (
			"<div class='row data-field'>"
			f"<div class='col-xs-12'><label>{escaped_label}: </label></div>"
			f"<div class='col-xs-12 value'>{value_html}</div>"
			"</div>"
		)

	return (
		"<div class='row data-field'>"
		f"<div class='col-xs-5'><label>{escaped_label}: </label></div>"
		f"<div class='col-xs-7 value'>{value_html}</div>"
		"</div>"
	)


def _render_bins_table(bins_json, row):
	bin_rows = bins.parse_bins(bins_json)
	if not bin_rows:
		return "<div class='text-muted'>No bins configured</div>"

	profile = bins.get_column_profile(
		row.doctype,
		row.smartscreen,
		row.get("3d_printed"),
		row.get("column_count"),
		row.get("outer_pair_merged"),
		row.get("inner_pair_merged"),
	)
	if not profile:
		return "<div class='text-muted'>No bins configured</div>"

	return _render_column_svg(profile, bin_rows)


# Static (non-interactive) port of ivm/public/js/column_diagram.js::renderColumnSvg, for print
# output only — no add/delete-column controls, no hover CSS, no hatch pattern (wkhtmltopdf has
# weak SVG pattern-fill support). Mirrors ivm/public/js/column_diagram.js::renderColumnSvg.
def _render_column_svg(profile, bin_rows):
	if profile.get("sides"):
		return _render_tower_svg(profile, bin_rows)

	scale = 6
	is_vault = profile["equipment_type"] == "SmartVault"
	has_ada = profile["ada_max"] is not None
	gap = 3
	column_width = 64 if is_vault else 120

	grouped = bins.group_by_column(bin_rows, profile["columns"])

	column_height_px = profile["column_height"] * scale
	label_height = 20
	column_bottom = label_height + column_height_px
	max_over_px = max(
		[0] + [max(0, bins.total_height(col_bins) - profile["column_height"]) * scale for col_bins in grouped]
	)

	total_width = profile["columns"] * column_width + (profile["columns"] - 1) * gap
	total_height = column_bottom + max_over_px + 14 + (12 if max_over_px > 0 else 0)

	svg = f'<svg class="ivm-column-svg" width="{total_width}" height="{total_height}" xmlns="http://www.w3.org/2000/svg">'

	for i, col_bins in enumerate(grouped):
		x = i * (column_width + gap)
		idx = i + 1
		svg += "<g>"
		svg += (
			f'<text x="{x + column_width / 2}" y="12" text-anchor="middle" font-size="11" '
			f'fill="#8d99a6">Column {idx}</text>'
		)

		y = label_height
		running_total = 0
		for bin_row in col_bins:
			size = int(bin_row.get("bin_size") or 0)
			h = size * scale
			running_total += size
			is_over = running_total > profile["column_height"]
			is_control_panel = bin_row.get("bin_type") == "Control Panel"
			fill = "#fff8db" if is_control_panel else ("#ffeded" if is_over else "#f4f5f6")
			stroke = "#d33" if is_over else "#d1d8dd"
			svg += (
				f'<rect x="{x}" y="{y}" width="{column_width}" height="{h}" fill="{fill}" '
				f'stroke="{stroke}" stroke-width="1" />'
			)
			if h >= 14:
				bin_number = bin_row.get("bin_number")
				if is_control_panel:
					label = f'Control Panel {size}"'
				elif bin_number:
					label = f'{bin_number} - {size}"'
				else:
					label = f'{size}"'
				svg += (
					f'<text x="{x + column_width / 2}" y="{y + h / 2 + 4}" text-anchor="middle" '
					f'font-size="10" fill="#333">{frappe.utils.escape_html(label)}</text>'
				)
			y += h

		free_space = max(0, profile["column_height"] - running_total)
		if free_space > 0:
			free_h = free_space * scale
			svg += f'<rect x="{x}" y="{y}" width="{column_width}" height="{free_h}" fill="#f4f5f6" stroke="#e3e8ea" />'
			if free_h >= 14:
				svg += (
					f'<text x="{x + column_width / 2}" y="{y + free_h / 2 + 4}" text-anchor="middle" '
					f'font-size="10" fill="#8d99a6">{free_space}" free</text>'
				)

		over_total = running_total - profile["column_height"]
		if over_total > 0:
			svg += (
				f'<text x="{x + column_width / 2}" y="{y + 12}" text-anchor="middle" font-size="10" '
				f'fill="#d33" font-weight="bold">+{over_total}" over</text>'
			)

		svg += (
			f'<rect x="{x}" y="{label_height}" width="{column_width}" height="{column_height_px}" '
			f'fill="none" stroke="#74808b" stroke-width="1.5" />'
		)

		if has_ada:
			panel_in_column = any(b.get("bin_type") == "Control Panel" for b in col_bins)
			if panel_in_column:
				ada_y = label_height + profile["ada_max"] * scale
				ada_label = f'ADA {profile["ada_max"]}"'
				ada_label_width = len(ada_label) * 5.5 + 6
				svg += (
					f'<line x1="{x}" y1="{ada_y}" x2="{x + column_width}" y2="{ada_y}" '
					f'stroke="#d33" stroke-width="1" stroke-dasharray="4,3" />'
				)
				svg += (
					f'<rect x="{x + column_width / 2 - ada_label_width / 2}" y="{ada_y - 7}" '
					f'width="{ada_label_width}" height="14" fill="#fff" opacity="0.85" />'
				)
				svg += (
					f'<text x="{x + column_width / 2}" y="{ada_y + 3}" text-anchor="middle" '
					f'font-size="9" fill="#d33">{ada_label}</text>'
				)

		svg += "</g>"

	svg += "</svg>"
	return svg


class _TowerSlot(NamedTuple):
	column: int
	col_bins: list
	units: int  # 2 for a merged pair's double-wide survivor, else 1


def _render_tower_svg(profile, bin_rows):
	"""Mirrors renderTowerSvg in ivm/public/js/column_diagram.js, keep in sync."""
	scale = 6
	gap = 3
	side_gap = 24
	label_height = 20
	column_width = 64  # JS fallback when no container width is known (print has none)
	sides = profile["sides"]
	columns_per_side = profile["columns"]
	column_height = profile["column_height"]
	outer_merged = profile["outer_pair_merged"]
	inner_merged = profile["inner_pair_merged"]

	def slot_width(units):
		return units * column_width + (units - 1) * gap

	grouped = bins.group_by_side_and_column(bin_rows, columns_per_side)
	slots_by_side = {}
	for side in sides:
		valid = bins._tower_valid_columns(side, outer_merged, inner_merged)
		slots_by_side[side] = [
			_TowerSlot(
				column,
				col_bins,
				2 if bins._tower_is_double_wide_column(side, column, outer_merged, inner_merged) else 1,
			)
			for column, col_bins in enumerate(grouped[side], start=1)
			if column in valid
		]

	side_widths = {
		side: sum(slot_width(slot.units) for slot in slots) + gap * max(0, len(slots) - 1)
		for side, slots in slots_by_side.items()
	}
	total_width = sum(side_widths.values()) + side_gap * (len(sides) - 1)
	column_height_px = column_height * scale

	all_slots = [slot for side in sides for slot in slots_by_side[side]]
	max_over_px = max(
		[0] + [max(0, bins.total_height(slot.col_bins) - column_height) * scale for slot in all_slots]
	)
	total_height = label_height + column_height_px + max_over_px + 14 + (12 if max_over_px > 0 else 0)

	svg = f'<svg class="ivm-column-svg" width="{total_width}" height="{total_height}" xmlns="http://www.w3.org/2000/svg">'

	side_x = 0
	for side in sides:
		svg += (
			f'<text x="{side_x + side_widths[side] / 2}" y="12" text-anchor="middle" font-size="12" '
			f'font-weight="bold" fill="#49545e">{side}</text>'
		)

		x = side_x
		for slot in slots_by_side[side]:
			w = slot_width(slot.units)
			svg += "<g>"
			svg += (
				f'<text x="{x + w / 2}" y="{label_height - 6}" text-anchor="middle" '
				f'font-size="10" fill="#8d99a6">Col {slot.column}</text>'
			)

			y = label_height
			running_total = 0
			for bin_row in slot.col_bins:
				size = int(bin_row.get("bin_size") or 0)
				h = size * scale
				running_total += size
				is_over = running_total > column_height
				fill = "#ffeded" if is_over else "#f4f5f6"
				stroke = "#d33" if is_over else "#d1d8dd"
				svg += (
					f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" '
					f'stroke="{stroke}" stroke-width="1" />'
				)
				if h >= 14:
					bin_number = bin_row.get("bin_number")
					label = f'{bin_number} - {size}"' if bin_number else f'{size}"'
					svg += (
						f'<text x="{x + w / 2}" y="{y + h / 2 + 4}" text-anchor="middle" '
						f'font-size="10" fill="#333">{frappe.utils.escape_html(label)}</text>'
					)
				y += h

			free_space = max(0, column_height - running_total)
			if free_space > 0:
				free_h = free_space * scale
				svg += (
					f'<rect x="{x}" y="{y}" width="{w}" height="{free_h}" fill="#f4f5f6" stroke="#e3e8ea" />'
				)
				if free_h >= 14:
					svg += (
						f'<text x="{x + w / 2}" y="{y + free_h / 2 + 4}" text-anchor="middle" '
						f'font-size="10" fill="#8d99a6">{free_space}" free</text>'
					)

			over_total = running_total - column_height
			if over_total > 0:
				svg += (
					f'<text x="{x + w / 2}" y="{y + 12}" text-anchor="middle" font-size="10" '
					f'fill="#d33" font-weight="bold">+{over_total}" over</text>'
				)

			svg += (
				f'<rect x="{x}" y="{label_height}" width="{w}" height="{column_height_px}" '
				f'fill="none" stroke="#74808b" stroke-width="1.5" />'
			)
			svg += "</g>"
			x += w + gap

		side_x += side_widths[side] + side_gap

	svg += "</svg>"
	return svg
