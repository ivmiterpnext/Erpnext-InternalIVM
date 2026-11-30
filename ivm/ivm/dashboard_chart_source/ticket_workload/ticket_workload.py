import datetime

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	add_months,
	get_first_day,
	get_first_day_of_week,
	get_last_day,
	get_last_day_of_week,
	get_quarter_ending,
	get_quarter_start,
	getdate,
)

TIME_INTERVALS = ("Yearly", "Quarterly", "Monthly", "Weekly", "Daily")
TRAILING_MONTHS = {"Last Year": 12, "Last Quarter": 3, "Last Month": 1}


def _resolve_range(timespan, from_date, to_date, today):
	"""Return (range_start, range_end) dates for the chart's timespan filter."""
	if timespan == "Select Date Range" and from_date and to_date:
		return getdate(from_date), getdate(to_date)
	if timespan == "Last Week":
		return add_days(today, -6), today
	# "Last Year", missing, or unknown -> trailing 12 calendar months (existing default).
	# Month-based spans start on the first day of the earliest month and end on the last day
	# of the current month, matching the original 12-month window.
	months = TRAILING_MONTHS.get(timespan, 12)
	return get_first_day(add_months(today, -(months - 1))), get_last_day(today)


def _bucket_start(d, interval):
	if interval == "Daily":
		return d
	if interval == "Weekly":
		return get_first_day_of_week(d)
	if interval == "Quarterly":
		return get_quarter_start(d)
	if interval == "Yearly":
		return datetime.date(d.year, 1, 1)
	return get_first_day(d)  # Monthly


def _bucket_end(start, interval):
	if interval == "Daily":
		return start
	if interval == "Weekly":
		return get_last_day_of_week(start)
	if interval == "Quarterly":
		return get_quarter_ending(start)
	if interval == "Yearly":
		return datetime.date(start.year, 12, 31)
	return get_last_day(start)  # Monthly


def _next_bucket_start(start, interval):
	if interval == "Daily":
		return add_days(start, 1)
	if interval == "Weekly":
		return add_days(start, 7)
	if interval == "Quarterly":
		return add_months(start, 3)
	if interval == "Yearly":
		return add_months(start, 12)
	return add_months(start, 1)  # Monthly


def _bucket_key(start, interval):
	if interval == "Daily":
		return start.strftime("%m-%d-%Y")
	if interval == "Weekly":
		iso_year, iso_week, _weekday = start.isocalendar()
		return f"W{iso_week:02d}-{iso_year}"
	if interval == "Quarterly":
		return f"Q{(start.month - 1) // 3 + 1}-{start.year}"
	if interval == "Yearly":
		return str(start.year)
	return start.strftime("%m-%Y")  # Monthly, same as the original "MM-yyyy" label


def _build_buckets(range_start, range_end, interval):
	"""Whole calendar periods (per interval) that cover the range, in order."""
	buckets = []
	cur = _bucket_start(range_start, interval)
	while cur <= range_end:
		buckets.append(
			{
				"start": cur,
				"end": _bucket_end(cur, interval),
				"key": _bucket_key(cur, interval),
			}
		)
		cur = _next_bucket_start(cur, interval)
	return buckets


@frappe.whitelist()
def get(
	chart_name=None,
	chart=None,
	no_cache=None,
	filters=None,
	from_date=None,
	to_date=None,
	timespan=None,
	time_interval=None,
	heatmap_year=None,
):
	"""Ticket workload for the session user, as 2 series. "Assigned" (line): distinct tickets with a
	`tabToDo` row for the user (reference_type='Issue') whose `creation` falls in the bucket,
	regardless of that ToDo's current status. "Resolved" (bar): tickets closed this bucket,
	split into those opened in the same bucket and those opened earlier (backlog), then summed.
	Buckets are driven by `time_interval` (Yearly/Quarterly/Monthly/Weekly/Daily) over the range
	resolved from `timespan`/`from_date`/`to_date`. Defaults (no timespan passed): trailing 12
	months, monthly buckets. The `filters` argument may carry a `user` to override the session
	user; absent that, the user is `frappe.session.user`.

	Deliberately uncached (no @cache_source): that decorator's cache key has no per-user
	dimension, which would leak one user's data to every other viewer.

	Uses `tabToDo` (indexed on reference_type/reference_name), not a `_assign LIKE` scan, and
	computes every bucket in two single-shot queries (`resolved_query` and `assigned_query`),
	each built on a generated bucket-spine CTE -- not a per-bucket query loop. The two queries
	stay separate because they use different underlying CTEs (`assigned` vs `assigned_todos`).
	Pre-filtering to just this user's assigned Issues first keeps the cross join small and fast.

	Only currently-active assignments count: `tabToDo` rows are never deleted on reassignment,
	they are marked `Cancelled`, so the join requires `t.status = 'Open'`.

	"Assigned" additionally requires the Issue's CURRENT `_assign` field to still contain the user
	(`i._assign LIKE '%user%'`), not just a historical `tabToDo` row. Without this, a ticket that
	was assigned to the user and then reassigned away was still counted as "Assigned" for the month
	of that assignment event, even though it is no longer theirs. Confirmed real case:
	ISS-2026-07336 for mtrainor@ivminc.com. This intentionally aligns the chart closer to what a
	plain Number Card can show. Known remaining gap: the bucket is still keyed on the ToDo
	`creation` date (assignment date), not the ticket's opening date, and Number Card cannot join
	to ToDo at all, so the two still don't fully reconcile.

	"Resolved"/closed is measured by `date_and_time_closed`, not `sla_resolution_date` -- the
	latter is never actually populated in this instance (confirmed separately).

	`date_and_time_closed` is a DATETIME and the bucket bounds are DATEs; comparing them directly
	makes a close on a bucket's last day (e.g. 2026-04-30 10:00) look like it's after bucket_end
	(2026-04-30 00:00), so it wrongly counted as still open and was dropped from the closed
	BETWEEN range. Cast to DATE in the `assigned` CTE so every comparison is date-to-date.

	Single-chart note: "Assigned" (line) and "Resolved" (bar) deliberately stay as 2 series, not
	split further, because frappe-charts' stacked-bar cumulative sum (`AxisChart.getAllYValues`)
	runs across every dataset in array order regardless of chartType -- a line dataset ahead of
	stacked bars gets folded into their cumulative base, making the bars appear to start from the
	line's value instead of 0. A prior attempt split "Resolved" into two stacked sub-series
	alongside this line and hit exactly that bug.
	"""
	if filters and isinstance(filters, str):
		filters = frappe.parse_json(filters)
	user = (filters or {}).get("user") or frappe.session.user

	today = getdate()
	range_start, range_end = _resolve_range(timespan, from_date, to_date, today)
	interval = time_interval if time_interval in TIME_INTERVALS else "Monthly"
	buckets = _build_buckets(range_start, range_end, interval)

	if not buckets:
		return {"labels": [], "datasets": []}

	range_lo = buckets[0]["start"]
	range_hi = buckets[-1]["end"]

	bucket_union_parts = []
	params = {"user": user}
	for idx, b in enumerate(buckets):
		bucket_union_parts.append(
			f"SELECT %(m{idx}_start)s AS month_start, %(m{idx}_end)s AS month_end, %(m{idx}_key)s AS month_key"
		)
		params[f"m{idx}_start"] = b["start"]
		params[f"m{idx}_end"] = b["end"]
		params[f"m{idx}_key"] = b["key"]

	months_sql = " UNION ALL ".join(bucket_union_parts)

	resolved_query = f"""
		WITH months AS (
			{months_sql}
		),
		assigned AS (
			SELECT DISTINCT i.name, i.opening_date, DATE(i.date_and_time_closed) AS date_and_time_closed, i.status
			FROM `tabIssue` i
			JOIN `tabToDo` t ON t.reference_type = 'Issue' AND t.reference_name = i.name
			WHERE t.allocated_to = %(user)s
				AND t.status = 'Open'
		)
		SELECT
			mo.month_key,
			SUM(CASE
				WHEN a.status IN ('Resolved', 'Closed')
					AND DATE(a.date_and_time_closed) BETWEEN mo.month_start AND mo.month_end
					AND a.opening_date BETWEEN mo.month_start AND mo.month_end
				THEN 1 ELSE 0
			END) AS closed_same_month,
			SUM(CASE
				WHEN a.status IN ('Resolved', 'Closed')
					AND DATE(a.date_and_time_closed) BETWEEN mo.month_start AND mo.month_end
					AND a.opening_date < mo.month_start
				THEN 1 ELSE 0
			END) AS closed_from_backlog
		FROM months mo
		CROSS JOIN assigned a
		GROUP BY mo.month_key, mo.month_start
		ORDER BY mo.month_start
	"""

	assigned_query = f"""
		WITH months AS (
			{months_sql}
		),
		assigned_todos AS (
			SELECT DISTINCT t.reference_name AS issue_name, DATE(t.creation) AS created_date
			FROM `tabToDo` t
			JOIN `tabIssue` i ON i.name = t.reference_name
			WHERE t.reference_type = 'Issue'
				AND t.allocated_to = %(user)s
				AND i._assign LIKE %(user_like)s
				AND DATE(t.creation) BETWEEN %(range_lo)s AND %(range_hi)s
		)
		SELECT
			mo.month_key,
			COUNT(DISTINCT CASE
				WHEN td.created_date BETWEEN mo.month_start AND mo.month_end
				THEN td.issue_name
			END) AS assigned_count
		FROM months mo
		CROSS JOIN assigned_todos td
		GROUP BY mo.month_key, mo.month_start
		ORDER BY mo.month_start
	"""

	resolved_rows = frappe.db.sql(resolved_query, params, as_dict=True)
	assigned_rows = frappe.db.sql(
		assigned_query,
		{**params, "range_lo": range_lo, "range_hi": range_hi, "user_like": f"%{user}%"},
		as_dict=True,
	)
	resolved_by_month = {row.month_key: row for row in resolved_rows}
	assigned_by_month = {row.month_key: row for row in assigned_rows}

	bucket_labels = [b["key"] for b in buckets]
	assigned_counts = [
		int((assigned_by_month.get(k) or {}).get("assigned_count") or 0) for k in bucket_labels
	]
	closed_same_month = [
		int((resolved_by_month.get(k) or {}).get("closed_same_month") or 0) for k in bucket_labels
	]
	closed_from_backlog = [
		int((resolved_by_month.get(k) or {}).get("closed_from_backlog") or 0) for k in bucket_labels
	]

	total_closed = [s + b for s, b in zip(closed_same_month, closed_from_backlog, strict=True)]

	return {
		"labels": bucket_labels,
		"datasets": [
			{"name": _("Assigned"), "values": assigned_counts, "chartType": "line"},
			{"name": _("Resolved"), "values": total_closed, "chartType": "bar"},
		],
	}
