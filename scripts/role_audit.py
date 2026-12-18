import csv
import math
import os
import re
from collections import Counter, defaultdict
from datetime import timedelta

import frappe
from frappe.utils import now_datetime

APPS_ROOT = os.path.abspath(os.path.join(frappe.get_app_path("ivm"), "..", ".."))
IVM_ROOT = os.path.join(APPS_ROOT, "ivm")
OUTPUT_DIR = os.path.join(IVM_ROOT, "docs", "agent", "role-audit")
AUDIT_SCRIPT_PATH = os.path.join(IVM_ROOT, "scripts", "role_audit.py")

SKIPPED_DIRECTORIES = {"node_modules", ".git", "__pycache__", "dist", "build", ".yarn", "assets"}
SCANNED_EXTENSIONS = (".py", ".json", ".js")

ORGCHART_ROLES = [
	"CEO",
	"COO",
	"CTO",
	"President",
	"Support",
	"Warehouse",
	"Regional Sales Director",
	"Sales Representatives",
	"Management",
	"Operations",
	"ITAdmin",
	"Graphic Designer",
	"S&I Manager",
]
CORE_PERMISSION_THRESHOLD = 0.8
CLUSTER_SIMILARITY_THRESHOLD = 0.8
ELEVATION_SHARE_THRESHOLD = 0.5
RECENT_ACTIVITY_DAYS = 180
TOP_DOCTYPES_PER_USER = 5

EXCLUDED_USERS = ["Administrator", "Guest"]
MCP_ACCOUNT = "itops@ivminc.com"
HUBSPOT_SYNC_ROLE = "Integration"
SERVICE_ACCOUNT_PROFILES = {
	"hubspot@ivm.local": ("Service - HubSpot", {"Integration"}),
	"automation@ivminc.com": ("Service - Automation", {"Stock Manager"}),
	MCP_ACCOUNT: ("Service - MCP", None),
}

PERMISSION_FLAGS = [
	("read", "r"),
	("write", "w"),
	("create", "c"),
	("delete", "d"),
	("submit", "s"),
	("cancel", "C"),
	("amend", "a"),
	("report", "R"),
	("export", "x"),
	("import", "i"),
	("share", "S"),
	("print", "p"),
	("email", "e"),
	("if_owner", "o"),
]

ROLE_COLUMNS = [
	"role",
	"desk_access",
	"is_custom",
	"owner",
	"docperm_rows",
	"custom_docperm_rows",
	"enabled_users",
	"disabled_users",
	"role_profiles",
	"non_user_has_role_refs",
	"workflow_state_refs",
	"workflow_transition_refs",
	"notification_refs",
	"runtime_code_files",
	"test_code_files",
]
USER_CLUSTER_COLUMNS = [
	"user",
	"full_name",
	"last_login",
	"last_active",
	"has_api_key",
	"interactive_login",
	"account_type",
	"current_role_profiles",
	"current_module_profile",
	"cluster_id",
	"role_count",
	"roles",
	"top_recent_doctypes",
]
USER_DIFF_COLUMNS = [
	"user",
	"account_type",
	"cluster_id",
	"proposed_profiles",
	"proposed_module_profile",
	"roles_kept",
	"roles_gained",
	"roles_lost",
	"orgchart_roles_held",
	"needs_review",
	"review_reasons",
]


def write_csv(filename, header, rows):
	with open(os.path.join(OUTPUT_DIR, filename), "w", newline="") as handle:
		writer = csv.writer(handle)
		writer.writerow(header)
		writer.writerows(rows)


def join_values(values):
	return "; ".join(sorted(str(value) for value in values))


def count_by_key(query):
	return {key: count for key, count in frappe.db.sql(query) if key}


def fetch_role_reference_counts():
	return {
		"docperm_rows": count_by_key("SELECT role, COUNT(*) FROM `tabDocPerm` GROUP BY role"),
		"custom_docperm_rows": count_by_key("SELECT role, COUNT(*) FROM `tabCustom DocPerm` GROUP BY role"),
		"workflow_state_refs": count_by_key(
			"SELECT allow_edit, COUNT(*) FROM `tabWorkflow Document State` GROUP BY allow_edit"
		),
		"workflow_transition_refs": count_by_key(
			"SELECT allowed, COUNT(*) FROM `tabWorkflow Transition` GROUP BY allowed"
		),
		"notification_refs": count_by_key(
			"SELECT receiver_by_role, COUNT(*) FROM `tabNotification Recipient` GROUP BY receiver_by_role"
		),
	}


def fetch_user_role_assignments():
	return frappe.db.sql(
		"""SELECT hr.parent AS user, hr.role, u.enabled FROM `tabHas Role` hr
		JOIN `tabUser` u ON u.name = hr.parent
		WHERE hr.parenttype = 'User' AND hr.parent NOT IN %(excluded)s""",
		{"excluded": EXCLUDED_USERS},
		as_dict=True,
	)


def fetch_non_user_has_role_refs():
	refs = defaultdict(Counter)
	for role, parenttype, count in frappe.db.sql(
		"""SELECT role, parenttype, COUNT(*) FROM `tabHas Role`
		WHERE parenttype NOT IN ('User', 'Role Profile') GROUP BY role, parenttype"""
	):
		refs[role][parenttype] = count
	return refs


def fetch_role_profiles_by_role():
	profiles = defaultdict(set)
	for role, profile in frappe.db.sql(
		"SELECT role, parent FROM `tabHas Role` WHERE parenttype = 'Role Profile'"
	):
		profiles[role].add(profile)
	return profiles


def fetch_docperm_apps_by_role():
	apps = defaultdict(set)
	for role, app_name in frappe.db.sql(
		"""SELECT DISTINCT dp.role, md.app_name FROM `tabDocPerm` dp
		JOIN `tabDocType` dt ON dt.name = dp.parent
		JOIN `tabModule Def` md ON md.name = dt.module"""
	):
		apps[role].add(app_name)
	return apps


def iter_source_files():
	for directory, subdirectories, filenames in os.walk(APPS_ROOT):
		subdirectories[:] = [name for name in subdirectories if name not in SKIPPED_DIRECTORIES]
		for filename in filenames:
			path = os.path.join(directory, filename)
			if filename.endswith(SCANNED_EXTENSIONS) and path != AUDIT_SCRIPT_PATH:
				yield path


def is_test_file(path):
	return os.path.basename(path).startswith("test_") or f"{os.sep}tests{os.sep}" in path


def scan_source_references(role_names):
	alternatives = "|".join(re.escape(role) for role in sorted(role_names, key=len, reverse=True))
	quoted_role_pattern = re.compile(f"[\"']({alternatives})[\"']")
	references = {
		"runtime_apps": defaultdict(set),
		"runtime_files": Counter(),
		"test_files": Counter(),
		"fixture_role_apps": defaultdict(set),
	}
	role_fixture_suffix = os.path.join("fixtures", "role.json")
	for path in iter_source_files():
		try:
			with open(path, encoding="utf-8", errors="ignore") as handle:
				matched_roles = set(quoted_role_pattern.findall(handle.read()))
		except OSError:
			continue
		app_name = os.path.relpath(path, APPS_ROOT).split(os.sep)[0]
		for role in matched_roles:
			if path.endswith(role_fixture_suffix):
				references["fixture_role_apps"][role].add(app_name)
			elif is_test_file(path):
				references["test_files"][role] += 1
			else:
				references["runtime_apps"][role].add(app_name)
				references["runtime_files"][role] += 1
	return references


def classify_role_owner(role, docperm_apps, source_references):
	fixture_apps = source_references["fixture_role_apps"].get(role, set())
	if "ivm" in fixture_apps:
		return "ivm-fixture"
	owners = docperm_apps.get(role, set()) | fixture_apps | source_references["runtime_apps"].get(role, set())
	return join_values(owners) if owners else "orphan"


def build_role_records(user_assignments):
	roles = frappe.get_all("Role", fields=["name", "desk_access", "is_custom"], order_by="name asc")
	reference_counts = fetch_role_reference_counts()
	non_user_refs = fetch_non_user_has_role_refs()
	profiles_by_role = fetch_role_profiles_by_role()
	docperm_apps = fetch_docperm_apps_by_role()
	source_references = scan_source_references([role.name for role in roles])
	enabled_users = Counter(row.role for row in user_assignments if row.enabled)
	disabled_users = Counter(row.role for row in user_assignments if not row.enabled)

	records = []
	for role in roles:
		records.append(
			{
				"role": role.name,
				"desk_access": role.desk_access,
				"is_custom": role.is_custom,
				"owner": classify_role_owner(role.name, docperm_apps, source_references),
				"docperm_rows": reference_counts["docperm_rows"].get(role.name, 0),
				"custom_docperm_rows": reference_counts["custom_docperm_rows"].get(role.name, 0),
				"enabled_users": enabled_users[role.name],
				"disabled_users": disabled_users[role.name],
				"role_profiles": join_values(profiles_by_role.get(role.name, set())),
				"non_user_has_role_refs": join_values(
					f"{parenttype}:{count}" for parenttype, count in non_user_refs.get(role.name, {}).items()
				),
				"workflow_state_refs": reference_counts["workflow_state_refs"].get(role.name, 0),
				"workflow_transition_refs": reference_counts["workflow_transition_refs"].get(role.name, 0),
				"notification_refs": reference_counts["notification_refs"].get(role.name, 0),
				"runtime_code_files": source_references["runtime_files"][role.name],
				"test_code_files": source_references["test_files"][role.name],
			}
		)
	return records


def permission_signature(row):
	return "".join(code if row[field] else "-" for field, code in PERMISSION_FLAGS)


def build_orgchart_matrix_rows():
	fields = ["parent", "permlevel", "role"] + [field for field, _ in PERMISSION_FLAGS]
	signatures = defaultdict(dict)
	for row in frappe.get_all("Custom DocPerm", filters={"role": ["in", ORGCHART_ROLES]}, fields=fields):
		key = (row.parent, row.permlevel)
		existing = signatures[key].get(row.role)
		signature = permission_signature(row)
		signatures[key][row.role] = f"{existing}|{signature}" if existing else signature

	required_matches = math.ceil(CORE_PERMISSION_THRESHOLD * len(ORGCHART_ROLES))
	matrix_rows = []
	for (doctype, permlevel), signature_by_role in sorted(signatures.items()):
		modal_signature, modal_count = Counter(signature_by_role.values()).most_common(1)[0]
		variant_roles = [role for role in ORGCHART_ROLES if signature_by_role.get(role) != modal_signature]
		matrix_rows.append(
			[
				doctype,
				permlevel,
				*[signature_by_role.get(role, "") for role in ORGCHART_ROLES],
				modal_count >= required_matches,
				join_values(variant_roles),
			]
		)
	return matrix_rows


def fetch_recent_doctypes_by_user():
	cutoff = now_datetime() - timedelta(days=RECENT_ACTIVITY_DAYS)
	counts = defaultdict(Counter)
	for owner, doctype, count in frappe.db.sql(
		"SELECT owner, ref_doctype, COUNT(*) FROM `tabVersion` WHERE creation > %s GROUP BY owner, ref_doctype",
		cutoff,
	):
		counts[owner][doctype] = count
	return counts


def classify_account(user):
	interactive_login = bool(user.last_login)
	if (
		user.name in SERVICE_ACCOUNT_PROFILES
		or user.name.endswith("@ivm.local")
		or (user.api_key and not interactive_login)
	):
		return "service"
	if not user.last_login and not user.last_active:
		return "mailbox-suspect"
	return "human"


def jaccard_similarity(first, second):
	union = first | second
	return len(first & second) / len(union) if union else 1.0


def cluster_users(roles_by_user):
	parent = {user: user for user in roles_by_user}

	def find_root(user):
		while parent[user] != user:
			parent[user] = parent[parent[user]]
			user = parent[user]
		return user

	users = sorted(roles_by_user)
	for index, first in enumerate(users):
		for second in users[index + 1 :]:
			if (
				jaccard_similarity(roles_by_user[first], roles_by_user[second])
				>= CLUSTER_SIMILARITY_THRESHOLD
			):
				parent[find_root(first)] = find_root(second)

	members_by_root = defaultdict(list)
	for user in users:
		members_by_root[find_root(user)].append(user)
	ordered_clusters = sorted(members_by_root.values(), key=lambda members: (-len(members), members[0]))
	return {f"C{index:02d}": members for index, members in enumerate(ordered_clusters, start=1)}


def summarize_cluster_tiers(members, roles_by_user):
	role_frequency = Counter(role for user in members for role in roles_by_user[user])
	tiers = {"base": set(), "elevation": set(), "noise": set()}
	for role, holder_count in role_frequency.items():
		share = holder_count / len(members)
		if share == 1:
			tiers["base"].add(role)
		elif share >= ELEVATION_SHARE_THRESHOLD:
			tiers["elevation"].add(role)
		else:
			tiers["noise"].add(role)
	return tiers


def build_human_diff(user, held_roles, cluster_id, tiers, cluster_size):
	proposed_roles = tiers["base"] | (held_roles & tiers["elevation"])
	roles_lost = held_roles - proposed_roles
	proposed_profiles = [f"{cluster_id}-base"]
	if held_roles & tiers["elevation"]:
		proposed_profiles.append(f"{cluster_id}-elevation")
	review_reasons = []
	if roles_lost:
		review_reasons.append("roles lost")
	if cluster_size == 1:
		review_reasons.append("singleton cluster")
	if HUBSPOT_SYNC_ROLE in held_roles:
		review_reasons.append("Integration role on human user - HubSpot sync role")
	return proposed_profiles, cluster_id, proposed_roles, roles_lost, review_reasons


def build_service_diff(user, held_roles):
	profile_name, profile_roles = SERVICE_ACCOUNT_PROFILES.get(user.name, ("Service - TBD", None))
	if profile_roles is None:
		return [profile_name], "", set(), set(), ["service scope pending - see mcp_account_activity.csv"]
	return [profile_name], "", set(profile_roles), held_roles - profile_roles, ["service account"]


def build_user_outputs(user_assignments):
	users = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", EXCLUDED_USERS]},
		fields=["name", "full_name", "last_login", "last_active", "api_key", "module_profile"],
		order_by="name asc",
	)
	roles_by_user = defaultdict(set)
	for row in user_assignments:
		roles_by_user[row.user].add(row.role)
	profiles_by_user = defaultdict(set)
	for row in frappe.get_all("User Role Profile", fields=["parent", "role_profile"]):
		profiles_by_user[row.parent].add(row.role_profile)
	recent_doctypes = fetch_recent_doctypes_by_user()

	account_types = {user.name: classify_account(user) for user in users}
	human_roles = {
		user.name: roles_by_user[user.name] for user in users if account_types[user.name] == "human"
	}
	clusters = cluster_users(human_roles)
	cluster_by_user = {member: cluster_id for cluster_id, members in clusters.items() for member in members}
	tiers_by_cluster = {
		cluster_id: summarize_cluster_tiers(members, human_roles) for cluster_id, members in clusters.items()
	}

	cluster_rows, diff_rows = [], []
	for user in users:
		held_roles = roles_by_user[user.name]
		account_type = account_types[user.name]
		cluster_id = cluster_by_user.get(user.name, "")
		top_doctypes = recent_doctypes[user.name].most_common(TOP_DOCTYPES_PER_USER)
		cluster_rows.append(
			[
				user.name,
				user.full_name,
				user.last_login,
				user.last_active,
				bool(user.api_key),
				bool(user.last_login),
				account_type,
				join_values(profiles_by_user[user.name]),
				user.module_profile or "",
				cluster_id,
				len(held_roles),
				join_values(held_roles),
				"; ".join(f"{doctype}:{count}" for doctype, count in top_doctypes),
			]
		)

		if account_type == "human":
			proposed_profiles, module_profile, proposed_roles, roles_lost, review_reasons = build_human_diff(
				user, held_roles, cluster_id, tiers_by_cluster[cluster_id], len(clusters[cluster_id])
			)
		elif account_type == "service":
			proposed_profiles, module_profile, proposed_roles, roles_lost, review_reasons = (
				build_service_diff(user, held_roles)
			)
		else:
			proposed_profiles, module_profile, proposed_roles, roles_lost = [], "", set(), set()
			review_reasons = ["mailbox-suspect - never logged in, no activity"]
		if not profiles_by_user[user.name]:
			review_reasons.append("no current role profile")

		diff_rows.append(
			[
				user.name,
				account_type,
				cluster_id,
				join_values(proposed_profiles),
				module_profile,
				join_values(held_roles & proposed_roles),
				join_values(proposed_roles - held_roles),
				join_values(roles_lost),
				join_values(held_roles & set(ORGCHART_ROLES)),
				bool(review_reasons and review_reasons != ["service account"]),
				join_values(review_reasons),
			]
		)

	return {
		"cluster_rows": cluster_rows,
		"diff_rows": diff_rows,
		"clusters": clusters,
		"tiers_by_cluster": tiers_by_cluster,
		"account_types": account_types,
		"recent_doctypes": recent_doctypes,
		"roles_by_user": roles_by_user,
	}


def build_module_profile_rows():
	existing_modules = set(frappe.get_all("Module Def", pluck="name"))
	user_counts = defaultdict(Counter)
	for profile, enabled, count in frappe.db.sql(
		"""SELECT module_profile, enabled, COUNT(*) FROM `tabUser`
		WHERE IFNULL(module_profile, '') != '' GROUP BY module_profile, enabled"""
	):
		user_counts[profile]["enabled" if enabled else "disabled"] = count
	blocked_modules = defaultdict(list)
	for profile, module in frappe.db.sql(
		"SELECT parent, module FROM `tabBlock Module` WHERE parenttype = 'Module Profile'"
	):
		blocked_modules[profile].append(module)

	rows = []
	for profile in frappe.get_all("Module Profile", pluck="name", order_by="name asc"):
		for module in sorted(blocked_modules[profile]) or [""]:
			rows.append(
				[
					profile,
					module,
					(module in existing_modules) if module else "",
					user_counts[profile]["enabled"],
					user_counts[profile]["disabled"],
				]
			)
	return rows


def build_mcp_activity_rows():
	rows = []
	for doctype, count, first_seen, last_seen in frappe.db.sql(
		"""SELECT ref_doctype, COUNT(*), MIN(creation), MAX(creation) FROM `tabVersion`
		WHERE owner = %s GROUP BY ref_doctype ORDER BY COUNT(*) DESC""",
		MCP_ACCOUNT,
	):
		rows.append(["Version", doctype, "change", count, first_seen, last_seen])
	for operation, doctype, count, first_seen, last_seen in frappe.db.sql(
		"""SELECT operation, reference_doctype, COUNT(*), MIN(creation), MAX(creation) FROM `tabActivity Log`
		WHERE user = %s OR owner = %s GROUP BY operation, reference_doctype""",
		(MCP_ACCOUNT, MCP_ACCOUNT),
	):
		rows.append(["Activity Log", doctype, operation, count, first_seen, last_seen])
	access_rows = frappe.db.sql(
		"""SELECT COALESCE(NULLIF(export_from, ''), NULLIF(report_name, ''), NULLIF(page, ''), method),
		file_type, COUNT(*), MIN(creation), MAX(creation) FROM `tabAccess Log`
		WHERE user = %s GROUP BY 1, 2""",
		MCP_ACCOUNT,
	)
	for target, file_type, count, first_seen, last_seen in access_rows:
		rows.append(["Access Log", target, file_type or "access", count, first_seen, last_seen])
	if not access_rows:
		rows.append(["Access Log", "", "no rows - API reads not observable", 0, "", ""])
	return rows


def fetch_role_profile_usage():
	usage = {profile: Counter() for profile in frappe.get_all("Role Profile", pluck="name")}
	for profile, enabled, count in frappe.db.sql(
		"""SELECT urp.role_profile, u.enabled, COUNT(*) FROM `tabUser Role Profile` urp
		JOIN `tabUser` u ON u.name = urp.parent GROUP BY urp.role_profile, u.enabled"""
	):
		usage.setdefault(profile, Counter())["enabled" if enabled else "disabled"] = count
	return usage


def markdown_table(header, rows):
	lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
	lines += ["| " + " | ".join(str(value) for value in row) + " |" for row in rows]
	return lines


def write_proposed_model(role_records, user_outputs, module_rows, orgchart_rows, mcp_rows):
	account_counts = Counter(user_outputs["account_types"].values())
	profile_usage = fetch_role_profile_usage()
	orphan_records = [record for record in role_records if record["owner"] == "orphan"]
	fixture_records = [record for record in role_records if record["owner"] == "ivm-fixture"]
	unused_profiles = sorted(profile for profile, counts in profile_usage.items() if not counts["enabled"])
	needs_review = [row for row in user_outputs["diff_rows"] if row[9]]
	core_rows = [row for row in orgchart_rows if row[-2]]

	lines = [
		"# Role Model Proposal (DRAFT)",
		"",
		f"Auto-generated by `scripts/role_audit.py` on {now_datetime():%Y-%m-%d %H:%M} from `{frappe.local.site}`.",
		"Cluster IDs are placeholders. Function names and the mapping to standard ERPNext roles are assigned during review.",
		'Role ownership is a quoted-string match, so a label sharing a role\'s name (e.g. "Analytics") can mark a role as standard. Errors lean towards keeping roles.',
		"",
		"## Summary",
		f"- Roles: {len(role_records)} (orphan: {len(orphan_records)}, ivm-fixture: {len(fixture_records)})",
		f"- Enabled system users: {sum(account_counts.values())} "
		f"(human: {account_counts['human']}, service: {account_counts['service']}, "
		f"mailbox-suspect: {account_counts['mailbox-suspect']})",
		f"- Role profiles: {len(profile_usage)} (no enabled users: {len(unused_profiles)})",
		f"- Function clusters: {len(user_outputs['clusters'])}",
		f"- Users needing review: {len(needs_review)}",
		"",
		"## Orphan roles (deletion candidates)",
		*markdown_table(
			["Role", "Enabled users", "Disabled users", "Custom DocPerm", "Role profiles"],
			[
				[
					r["role"],
					r["enabled_users"],
					r["disabled_users"],
					r["custom_docperm_rows"],
					r["role_profiles"],
				]
				for r in orphan_records
			],
		),
		"",
		"## ivm-fixture roles",
		*markdown_table(
			["Role", "Enabled users", "Disabled users", "Custom DocPerm", "Org-chart"],
			[
				[
					r["role"],
					r["enabled_users"],
					r["disabled_users"],
					r["custom_docperm_rows"],
					r["role"] in ORGCHART_ROLES,
				]
				for r in fixture_records
			],
		),
		"",
		"## Role profiles without enabled users (deletion candidates)",
		*markdown_table(
			["Role profile", "Disabled users"],
			[[profile, profile_usage[profile]["disabled"]] for profile in unused_profiles],
		),
		"",
		"## Module profiles",
		"- Blocked modules that do not exist: "
		+ (join_values({f"{row[0]}/{row[1]}" for row in module_rows if row[2] is False}) or "none"),
		*markdown_table(
			["Module profile", "Enabled users", "Disabled users", "Blocked modules"],
			[
				[profile, enabled, disabled, sum(1 for row in module_rows if row[0] == profile and row[1])]
				for profile, enabled, disabled in sorted({(row[0], row[3], row[4]) for row in module_rows})
			],
		),
		"",
		"## Org-chart permission core",
		f"- DocType/permlevel combinations: {len(orgchart_rows)}",
		f"- Core (identical across >= {int(CORE_PERMISSION_THRESHOLD * 100)}% of org-chart roles): {len(core_rows)}",
		f"- Variant: {len(orgchart_rows) - len(core_rows)}",
		"",
		"## Proposed function clusters",
	]

	for cluster_id, members in user_outputs["clusters"].items():
		tiers = user_outputs["tiers_by_cluster"][cluster_id]
		cluster_doctypes = Counter()
		for member in members:
			cluster_doctypes.update(user_outputs["recent_doctypes"][member])
		lines += [
			"",
			f"### {cluster_id} ({len(members)} users)",
			f"- Members: {join_values(members)}",
			f"- Base roles (100%): {join_values(tiers['base']) or 'none'}",
			f"- Elevation candidates (50-99%): {join_values(tiers['elevation']) or 'none'}",
			f"- Noise (<50%): {join_values(tiers['noise']) or 'none'}",
			f"- Top doctypes edited ({RECENT_ACTIVITY_DAYS}d): "
			+ (
				"; ".join(f"{doctype}:{count}" for doctype, count in cluster_doctypes.most_common(8))
				or "none"
			),
		]

	service_users = sorted(user for user, kind in user_outputs["account_types"].items() if kind == "service")
	lines += [
		"",
		"## Service accounts",
		*markdown_table(
			["User", "Proposed profile", "Proposed roles", "Current roles"],
			[
				[
					user,
					SERVICE_ACCOUNT_PROFILES.get(user, ("Service - TBD", None))[0],
					join_values(SERVICE_ACCOUNT_PROFILES.get(user, ("", None))[1] or []) or "TBD",
					join_values(user_outputs["roles_by_user"][user]),
				]
				for user in service_users
			],
		),
		"",
		f"## MCP account ({MCP_ACCOUNT})",
		*markdown_table(
			["Source", "Target", "Operation", "Count", "First", "Last"],
			mcp_rows[:15],
		),
		"",
		"## Open questions",
		"- Name each cluster and map its base roles to standard ERPNext roles.",
		"- receivable@ handling (mailbox-suspect).",
		"- Integration role on human users.",
		"- MCP account scope.",
	]

	with open(os.path.join(OUTPUT_DIR, "proposed_model.md"), "w") as handle:
		handle.write("\n".join(lines) + "\n")


def run_role_audit():
	os.makedirs(OUTPUT_DIR, exist_ok=True)
	user_assignments = fetch_user_role_assignments()

	role_records = build_role_records(user_assignments)
	write_csv(
		"roles.csv", ROLE_COLUMNS, [[record[column] for column in ROLE_COLUMNS] for record in role_records]
	)

	orgchart_rows = build_orgchart_matrix_rows()
	write_csv(
		"orgchart_perm_matrix.csv",
		["doctype", "permlevel", *ORGCHART_ROLES, "core", "variant_roles"],
		orgchart_rows,
	)

	user_outputs = build_user_outputs(user_assignments)
	write_csv("user_clusters.csv", USER_CLUSTER_COLUMNS, user_outputs["cluster_rows"])
	write_csv("user_diff.csv", USER_DIFF_COLUMNS, user_outputs["diff_rows"])

	module_rows = build_module_profile_rows()
	write_csv(
		"module_profiles.csv",
		["module_profile", "blocked_module", "module_exists", "users_enabled", "users_disabled"],
		module_rows,
	)

	mcp_rows = build_mcp_activity_rows()
	write_csv(
		"mcp_account_activity.csv",
		["source", "target", "operation", "count", "first_seen", "last_seen"],
		mcp_rows,
	)

	write_proposed_model(role_records, user_outputs, module_rows, orgchart_rows, mcp_rows)
	print(f"Role audit written to {OUTPUT_DIR}")  # noqa: T201


run_role_audit()
