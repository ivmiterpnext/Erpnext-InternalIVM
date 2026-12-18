import re
from io import BytesIO
from urllib.parse import quote

import frappe
import xlsxwriter
from frappe.desk.utils import provide_binary_file
from frappe.utils.xlsxutils import ILLEGAL_CHARACTERS_RE, get_sanitized_sheet_name, make_xlsx
from xlsxwriter.url import Url
from xlsxwriter.utility import cell_autofit_width

_FILENAME_ILLEGAL_CHARS_RE = re.compile(r'[\\/:*?"<>|]')

_ACCOUNTING_NUMBER_FORMAT = '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'

_ALIGN_STYLE_ID = 0
_CURRENCY_STYLE_ID = 1
_BORDER_STYLE_ID = 2
_HYPERLINK_STYLE_ID = 3
_WARNING_STYLE_ID = 4

_STYLES = [
	{"align": "left", "valign": "vcenter"},
	{"num_format": _ACCOUNTING_NUMBER_FORMAT},
	{"bottom": 1},
	{"font_color": "blue", "underline": 1, "align": "left", "valign": "vcenter"},
	{"font_color": "red"},
]

_TOTAL_COLUMN = 6


def _valuation_rates(locations) -> dict[tuple[str, str], float]:
	"""Bin valuation_rate per (item_code, warehouse), falling back to the Item's own valuation_rate, then 0."""
	pairs = {(loc.item_code, loc.warehouse) for loc in locations}
	if not pairs:
		return {}

	item_codes = list({item_code for item_code, _ in pairs})
	warehouses = list({warehouse for _, warehouse in pairs})

	bin_rates = {
		(b.item_code, b.warehouse): b.valuation_rate
		for b in frappe.get_all(
			"Bin",
			filters={"item_code": ["in", item_codes], "warehouse": ["in", warehouses]},
			fields=["item_code", "warehouse", "valuation_rate"],
		)
	}
	item_rates = dict(
		frappe.get_all(
			"Item", filters={"name": ["in", item_codes]}, fields=["name", "valuation_rate"], as_list=True
		)
	)
	return {pair: bin_rates.get(pair) or item_rates.get(pair[0]) or 0 for pair in pairs}


def _cost_rows(pick_list: str) -> list[dict]:
	"""Build cost rows for a Pick List: one dict per location row plus rate/amount, for the cost Excel export."""
	pl_doc = frappe.get_doc("Pick List", pick_list)
	rates = _valuation_rates(pl_doc.locations)

	rows = []
	for loc in pl_doc.locations:
		rate = rates.get((loc.item_code, loc.warehouse), 0)
		qty = loc.qty or 0
		rows.append(
			{
				"item_code": loc.item_code,
				"item_name": loc.item_name,
				"warehouse": loc.warehouse,
				"qty": qty,
				"uom": loc.uom,
				"rate": rate,
				"amount": qty * rate,
			}
		)
	return rows


def _build_item_link(item_code: str, item_name: str) -> Url:
	"""Clickable link to an item's Desk page, displaying '{item_code}: {item_name}'."""
	display_text = ILLEGAL_CHARACTERS_RE.sub("", f"{item_code}: {item_name}")
	link = Url(f"{frappe.utils.get_url()}/desk/item/{quote(item_code)}")
	link.text = display_text
	return link


def _sanitize_filename_label(label: str) -> str:
	return _FILENAME_ILLEGAL_CHARS_RE.sub("", label).strip()


def _resolve_pick_list_label(pick_list: str) -> str:
	"""Machine names, then machine name, then related Project, then the Pick List name."""
	wr = frappe.db.get_value(
		"Warehouse Request",
		{"pick_list": pick_list},
		["machine_names", "machine_name", "related_project"],
		as_dict=True,
	)
	label = None
	if wr:
		label = wr.machine_names or wr.machine_name or wr.related_project
	return _sanitize_filename_label(label) if label else pick_list


def _pixels_to_character_width(pixels: float) -> float:
	"""Same formula xlsxwriter's own autofit() uses, which is a no-op in constant_memory mode."""
	max_digit_width = 7.0
	padding = 5.0
	if pixels <= 12:
		return pixels / (max_digit_width + padding)
	return (pixels - padding) / max_digit_width


def _autofit_column_width(values, minimum_width: float) -> float:
	max_pixels = max((cell_autofit_width(v) for v in values), default=0)
	return max(minimum_width, _pixels_to_character_width(max_pixels))


def _build_pick_list_excel_payload(pick_list: str) -> dict:
	"""Rows, styles, widths and filename for the company Pick List cost template."""
	rows = _cost_rows(pick_list)

	data = [["Inventory Part ", None, "Qty Picked", None, "Price", None, "Total"]]
	first_data_row = len(data) + 1  # 1-based Excel row number of first item row
	total_cells = []

	for i, row in enumerate(rows):
		excel_row = first_data_row + i
		formula = f"=C{excel_row}*E{excel_row}"
		data.append(
			[
				_build_item_link(row["item_code"], row["item_name"]),
				None,
				row["qty"],
				None,
				row["rate"],
				None,
				formula,
			]
		)
		total_cells.append((i + 1, formula, row["amount"]))

	last_data_row = first_data_row + len(rows) - 1

	data.append([None] * 7)  # blank spacer row before total

	has_missing_price = any(row["rate"] == 0 for row in rows)

	if rows:
		grand_total_row_idx = len(data)
		grand_total_formula = f"=SUM(G{first_data_row}:G{last_data_row})"
		warning_text = "* Missing Price data — Total may be understated" if has_missing_price else None
		data.append([warning_text, None, None, None, None, None, grand_total_formula])
		total_cells.append((grand_total_row_idx, grand_total_formula, sum(row["amount"] for row in rows)))
	else:
		data.append([None] * 7)
		grand_total_row_idx = None

	styles = {
		"styles": _STYLES,
		"column_styles": {
			0: [_ALIGN_STYLE_ID],
			4: [_CURRENCY_STYLE_ID],
			_TOTAL_COLUMN: [_CURRENCY_STYLE_ID],
		},
		"cell_styles": {},
	}

	for row_idx in range(1, len(rows) + 1):
		styles["cell_styles"][(row_idx, 0)] = [_HYPERLINK_STYLE_ID]

	last_item_row_idx = None
	if rows:
		# 0-based row index of the last item row (row 0 in `data` is the header)
		last_item_row_idx = len(rows)
		styles["cell_styles"][(last_item_row_idx, 0)] = [_HYPERLINK_STYLE_ID, _BORDER_STYLE_ID]
		for col_idx in range(1, 7):
			styles["cell_styles"][(last_item_row_idx, col_idx)] = [_BORDER_STYLE_ID]

	if has_missing_price:
		styles["cell_styles"][(grand_total_row_idx, 0)] = [_WARNING_STYLE_ID]

	inventory_part_texts = ["Inventory Part "] + [f"{row['item_code']}: {row['item_name']}" for row in rows]

	column_widths = [
		_autofit_column_width(inventory_part_texts, 57.86),
		None,
		10.14,
		None,
		11,
		None,
		12,
	]

	filename = f"{_resolve_pick_list_label(pick_list)} - Pick List"

	return {
		"data": data,
		"column_widths": column_widths,
		"styles": styles,
		"filename": filename,
		"last_item_row_idx": last_item_row_idx,
		"total_cells": total_cells,
		"has_missing_price": has_missing_price,
	}


def _merged_format(wb, style_ids: list[int]):
	merged = {}
	for style_id in style_ids:
		merged.update(_STYLES[style_id])
	return wb.add_format(merged)


@frappe.whitelist()
def export_pick_list_cost_excel(pick_list):
	"""Stream the Pick List cost template as .xlsx."""
	if not frappe.has_permission("Pick List", "read", pick_list):
		frappe.throw("Not permitted", frappe.PermissionError)

	payload = _build_pick_list_excel_payload(pick_list)

	xlsx_stream = BytesIO()
	wb = xlsxwriter.Workbook(xlsx_stream)

	make_xlsx(
		payload["data"],
		payload["filename"],
		wb=wb,
		column_widths=payload["column_widths"],
		styles=payload["styles"],
	)

	ws = wb.get_worksheet_by_name(get_sanitized_sheet_name(payload["filename"]))

	# make_xlsx's column-style pass resets widths; re-apply.
	column_styles = payload["styles"]["column_styles"]
	for col_idx, width in enumerate(payload["column_widths"]):
		if width and col_idx in column_styles:
			ws.set_column(col_idx, col_idx, width, _merged_format(wb, column_styles[col_idx]))

	total_format = _merged_format(wb, column_styles[_TOTAL_COLUMN])
	last_row_total_format = _merged_format(wb, [*column_styles[_TOTAL_COLUMN], _BORDER_STYLE_ID])

	for row_idx, formula, value in payload["total_cells"]:
		cell_format = last_row_total_format if row_idx == payload["last_item_row_idx"] else total_format
		ws.write_formula(row_idx, 6, formula, cell_format, value)

	if payload["last_item_row_idx"] is not None:
		ws.autofilter(0, 0, payload["last_item_row_idx"], 6)

	wb.close()
	xlsx_stream.seek(0)

	provide_binary_file(payload["filename"], "xlsx", xlsx_stream.getvalue())
