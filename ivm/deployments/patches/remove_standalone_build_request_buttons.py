"""
Delete the 5 standalone Button Custom Fields on Project
(custom_generate_<equipment>_build_requests). They were replaced by grid
toolbar buttons added via Grid.add_custom_button() in Project.js, placed
next to each equipment table's "Add row" button instead of as separate
full-width fields.

Removing the Custom Field entries from ivm/ivm/custom/project.json only
stops them being recreated/updated on future syncs -- it does not delete
the records already in the DB (sync_customizations() only adds/updates,
never deletes). This patch removes them explicitly.

Uses frappe.db.delete (direct SQL) rather than frappe.delete_doc:
confirmed by direct testing that frappe.delete_doc silently no-ops on at
least one other doctype in this app (Custom DocPerm, for orphaned
permission rows) with no error and no traceback, and the same symptom was
observed here -- Patch Log recorded this patch as complete while the five
records remained live. frappe.db.delete bypasses whatever document
controller/hook side effect is causing that silent failure. Safe to
re-run."""

import frappe

FIELDS_TO_DELETE = [
	"Project-custom_generate_smartstation_build_requests",
	"Project-custom_generate_smartlocker_build_requests",
	"Project-custom_generate_smartsync_build_requests",
	"Project-custom_generate_smartvault_build_requests",
	"Project-custom_generate_smartcenter_build_requests",
]


def execute():
	frappe.db.delete("Custom Field", {"name": ["in", FIELDS_TO_DELETE]})
