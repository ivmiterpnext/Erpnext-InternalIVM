import json

import frappe

MODULE_SHORTCUTS = [
	{
		"label": "Deployments",
		"url": "/desk/deployments/deployments",
		"icon": "clipboard-list",
		"color": "Blue",
	},
	{"label": "IT", "url": "/desk/it/it", "icon": "monitor", "color": "Green"},
	{
		"label": "Warehouse",
		"url": "/desk/warehousing",
		"icon": "warehouse",
		"color": "Orange",
	},
	{
		"label": "Vending Management",
		"url": "/desk/vending-management/vending-management",
		"icon": "shopping-cart",
		"color": "Purple",
	},
]


def execute():
	"""Create a dedicated IVM Home workspace -- a simple directory page linking out to
	the four core ivm modules -- and pin it as the first entry on ivm's own dock, ahead
	of Deployments/IT/Warehousing/Vending Management. Also fixes the stale duplicate
	idx those four picked up from earlier patches by renumbering them in a stable order.

	Idempotent: skips workspace creation if it already exists, and skips dock changes
	if the Home entry is already pinned."""

	if not frappe.db.exists("Workspace", "IVM Home"):
		content = [
			{
				"id": "ivmhomehdr",
				"type": "header",
				"data": {"text": '<span class="h4"><b>Welcome to IVM</b></span>', "col": 12},
			},
			{"id": "ivmhomespc", "type": "spacer", "data": {"col": 12}},
		]
		for entry in MODULE_SHORTCUTS:
			content.append(
				{
					"id": f"ivmhomesc{entry['label'][:3].lower()}",
					"type": "shortcut",
					"data": {"shortcut_name": entry["label"], "col": 3},
				}
			)

		workspace = frappe.get_doc(
			{
				"doctype": "Workspace",
				"name": "IVM Home",
				"label": "IVM Home",
				"title": "IVM Home",
				"module": "IVM",
				"public": 1,
				"is_hidden": 0,
				"content": json.dumps(content),
				"shortcuts": [
					{
						"label": entry["label"],
						"type": "URL",
						"url": entry["url"],
						"icon": entry["icon"],
						"color": entry["color"],
					}
					for entry in MODULE_SHORTCUTS
				],
			}
		)
		workspace.insert(ignore_permissions=True)

	dock_name = frappe.db.get_value("Dock", {"app": "ivm", "user": "", "standard": 0}, "name")
	if dock_name:
		dock = frappe.get_doc("Dock", dock_name)
		already_has_home = any(
			item.link_type == "Workspace" and item.link_to == "IVM Home" for item in dock.items
		)
		if not already_has_home:
			ordered_module_titles = ["Deployments", "IT", "Warehouse", "Vending Management"]
			by_title = {item.title: item for item in dock.items}

			dock.items = []
			dock.append(
				"items",
				{
					"link_type": "Workspace",
					"link_to": "IVM Home",
					"title": "Home",
					"icon": "house",
					"added": 1,
					"hidden": 0,
				},
			)
			for title in ordered_module_titles:
				item = by_title.get(title)
				if item:
					dock.append(
						"items",
						{
							"link_type": item.link_type,
							"link_to": item.link_to,
							"title": item.title,
							"icon": item.icon,
							"added": item.added,
							"hidden": item.hidden,
						},
					)
			dock.save(ignore_permissions=True)
