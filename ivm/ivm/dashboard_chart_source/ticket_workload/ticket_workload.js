frappe.provide("frappe.dashboards.chart_sources");

frappe.dashboards.chart_sources["Ticket Workload"] = {
	method: "ivm.ivm.dashboard_chart_source.ticket_workload.ticket_workload.get",
	filters: [
		{
			fieldname: "user",
			label: __("User"),
			fieldtype: "Link",
			options: "User",
			default: frappe.session.user,
		},
	],
};
