// __user placeholder support for sidebar filters.
// Frappe core now natively converts item.filters into route_options correctly (the old
// array-encoding bug this file used to work around is fixed upstream). This patch only
// substitutes __user with the current session user before core's own get_route() runs —
// it no longer touches get_path/make or blanks out filters.
//
// Example: a filter value of _assign like "%__user%" resolves to the current logged-in user.
(function () {
	if (!frappe.ui?.sidebar_item) return;
	if (frappe.ui.sidebar_item._ivm_user_filter_patched) return;
	frappe.ui.sidebar_item._ivm_user_filter_patched = true;

	const _orig_get_route = frappe.ui.sidebar_item.get_route;
	frappe.ui.sidebar_item.get_route = function (item, edit_mode = false, shell = null) {
		if (item?.filters && typeof item.filters === "string" && item.filters.includes("__user")) {
			item = { ...item, filters: item.filters.replace(/__user/g, frappe.session.user) };
		}
		return _orig_get_route.call(this, item, edit_mode, shell);
	};
})();

// __user placeholder support for Workspace Shortcut stats_filter.
// frappe.utils.process_filter_expression() backs ShortcutWidget's both the click-route
// filter (via get_filter_from_json, which calls this internally) and the count badge query
// (frappe/public/js/frappe/widgets/shortcut_widget.js). Substitute __user with the current
// session user before the original eval runs, mirroring the sidebar_item patch above but for
// the Workspace page's shortcut widgets instead of the left-nav sidebar.
// The stored stats_filter already wraps __user in quotes (e.g. "%__user%"), so the
// substitution is bare (no added quotes) — otherwise new Function() throws.
(function () {
	if (!frappe.utils) return;
	if (frappe.utils._ivm_user_filter_patched) return;
	frappe.utils._ivm_user_filter_patched = true;

	const _orig_process_filter_expression = frappe.utils.process_filter_expression;
	frappe.utils.process_filter_expression = function (filter) {
		if (filter && typeof filter === "string" && filter.includes("__user")) {
			filter = filter.replace(/__user/g, frappe.session.user);
		}
		return _orig_process_filter_expression.call(this, filter);
	};
})();
