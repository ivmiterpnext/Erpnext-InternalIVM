# Restoring `dev.local` from a Production Backup

Runbook + gotchas from the 2026-10-12 restore, which hit three separate multi-hour-cost
mistakes and uncovered four real bugs in `ivm/customer_consolidation/`. Read this fully
before running `scripts/restore_from_prod.sh` again — every pitfall below either wasted
real time or came within one lost file of destroying uncommitted review data.

## The script

`scripts/restore_from_prod.sh` (automated mode, no args) does all of this in one shot:
1. Fetches `FrappeCloud-ApiKey`/`FrappeCloud-ApiSecret` from Azure Key Vault.
2. Calls the Frappe Cloud Press API for the latest successful backup of
   `ivmportal.frappe.cloud`, downloads the database file to `/tmp/ivm-prod-restore/`.
3. Backs up `dev.local`'s own `site_config.json`, runs `bench restore`, then restores
   dev's `site_config.json` back over prod's (so dev keeps its own DB credentials,
   encryption key, and dev-pointed API keys — e.g. `icorp_api_base_url` stays
   `dev.icorpapi.ivminc.com`, not prod's).
4. Resets the admin password, runs `bench migrate`.
5. Re-disables incoming/outgoing on the real company Email Accounts (prod's dump
   re-enables them; `mute_emails=1` is also re-applied as a second layer).
6. Runs `bench build`, clears caches, prints a row-count sanity check.

Manual mode (`./scripts/restore_from_prod.sh /path/to/backup.sql.gz`) skips steps 1-2 and
uses a backup file already on disk — use this to retry after a failed run without
re-downloading 6+ GB.

## Gotcha 1: the agent's bash tool kills the whole process group on timeout, even with `nohup`+`disown`

A restore of a multi-GB prod backup realistically takes **35-50 minutes** (download +
import + migrate + asset build). No single bash tool call should try to block for that
long — but the first two attempts here used plain `nohup ... & disown` and got silently
reaped anyway the moment the *launching* command's own timeout fired, because the
timeout kill targets the process group, and plain `disown` only removes shell job-control
tracking — it does **not** move the process into its own process group/session.

**Fix: use `setsid`, not just `nohup`+`disown`.**
```bash
cd /home/lhammond/frappe-bench/apps/ivm && setsid nohup ./scripts/restore_from_prod.sh /tmp/ivm-prod-restore/prod-latest.sql.gz > /tmp/opencode/restore_log.txt 2>&1 < /dev/null &
disown -a
```
Verify it actually detached before trusting it to survive:
```bash
ps -o pid,ppid,pgid,sid,cmd -p <pid>
```
If `PGID` and `SID` both equal the process's own `PID`, it's in its own session and will
survive the launching tool call's timeout. If they match the shell's PGID instead, it
will die the instant that bash call's timeout expires — exactly what happened twice
before this was caught.

Then poll in separate, short-timeout bash calls (`sleep 300; pgrep -af restore_from_prod
...; tail ...`) rather than one giant blocking call. A silent log file between polls is
**expected and healthy** during the `bench restore` import phase — it has no per-table
progress output, so "no new log lines for 10+ minutes" does not mean it's stuck. Judge
progress from `mysqladmin -u root -proot_dev_local processlist` and
`SHOW TABLES` row counts instead, not log silence.

One attempt here got killed *mid-import* this way, before `setsid` was adopted — see
Gotcha 2 for the recovery.

## Gotcha 2: a restore killed mid-import leaves `dev.local` in a state `bench restore` itself can't recover from unscripted

If `bench restore` is interrupted (tool timeout, Ctrl-C, OOM, anything) partway through
the `gunzip | mysql` import, the database is left with some tables dropped/recreated and
others not — critically, **`tabSingles` (core, stores System Settings and other Single
doctypes) can end up missing entirely.**

This then blocks every subsequent `bench restore` attempt at the very first step,
*before* touching the import: `_new_site()` → `_is_scheduler_enabled()` reads
`System Settings.enable_scheduler` from the **current** (broken) `dev.local` database to
decide a flag, and that read throws `Table '...tabSingles' doesn't exist` and aborts the
whole restore immediately.

(Note: a similar-looking traceback — `Error in query: ... tabSingles ...` —
also prints completely harmlessly during a *successful* run and during a successful
`bench reinstall`. It's `frappe.database.database.py`'s debug-mode `traceback.print_stack()`
on a caught query error; it does not mean the current run failed. Only treat it as fatal
if the process has actually exited and the log has no further content, or `SHOW TABLES`
confirms a genuinely broken schema — see "How to tell if it's actually still running"
below.)

**Fix:** give `dev.local` a minimal valid baseline schema before retrying:
```bash
cd /home/lhammond/frappe-bench
bench --site dev.local reinstall --yes --db-root-username root --db-root-password root_dev_local
```
This drops and recreates the DB with a fresh `frappe`-only schema (confirms via
`SHOW TABLES LIKE 'tabSingles'` — should now exist with `enable_scheduler=0`). Only
`frappe` gets reinstalled, not `erpnext`/`ivm`/`lms` — that's fine, since the
subsequent `bench restore`'s raw SQL import replaces the *entire* schema anyway; the
reinstall only needs to satisfy that one pre-restore scheduler check.

**Side effect to clean up afterward:** this bare `reinstall` writes
`"installed_apps": ["frappe"]` into `sites/dev.local/site_config.json` — a stale,
incorrect cache that doesn't match the database's own `installed_apps` Default Value
(which *does* get correctly restored to the full list by the subsequent `bench restore`
import). `site_config.json`'s copy of this key does **not** get fixed automatically by
anything that follows. Confirm the correct list and fix it manually once the restore
is otherwise complete:
```bash
cat /home/lhammond/frappe-bench/sites/apps.txt   # authoritative list of apps on this bench
```
Then edit `site_config.json`'s `installed_apps` key to match (as of 2026-10:
`["frappe", "erpnext", "ivm", "payments", "lms", "crm", "insights", "wiki"]`).

### How to tell if a restore/migrate is actually still running vs. silently dead
```bash
pgrep -af restore_from_prod        # or "bench.*migrate" / "bench.*restore"
ps -o pid,etimes,stat,cmd -p <pid> # confirm it's the real PID, not a pgrep false-positive
mysqladmin -u root -proot_dev_local processlist 2>&1 | grep -v "show processlist"
mysql ... -e "SHOW TABLES;" | wc -l   # should trend toward ~337 for a full ivm+erpnext+lms+crm+wiki+insights schema
```
A query actively `Sleep`ing or `Updating`/`Sending data` in the processlist, or a table
count actively changing between checks, both mean it's healthy and working — don't kill
it just because the log file looks stale.

## Gotcha 3: `iCorp Client Link`'s bulk first-sync can silently wipe two decision CSVs — fixed 2026-10-12, but understand why

> **Status (2026-11-20): moot.** The `ivm/customer_consolidation/` package whose CSVs this gotcha protected was deleted in the teardown deploy, and the `on_update` write-back that caused the wipe was removed with it. The incident writeup below is kept as historical record. Do not back up `decisions/*.csv` for this reason anymore.

`iCorp Client Link` doesn't exist in prod's own database dump (it's a dev/review-only
doctype), so **every** restore recreates its table empty, and the first
`sync_icorp_client_links()` call afterward has to `.insert()` all ~1,390 clients fresh
rather than `frappe.db.set_value()` an existing row.

`.insert()` — unlike `.db.set_value()` — fires the doctype's `on_update` controller
hook. Before the 2026-10-12 fix, `on_update` *unconditionally* scheduled a
`_write_decisions_for_client(client_id, customer, rows)` callback via
`frappe.db.after_commit.add(...)` on every save, including a totally blank, just-inserted
record (`customer=""`, no `related_customers` rows) — on a site where
`customer_consolidation_review_site=1` (true on `dev.local`, since that's the intended
review site per `docs/agent/customer-consolidation.md`).

`_write_decisions_for_client` writes `icorp_client_assignments.csv` and
`customer_distinct_pairs.csv` **unconditionally** (full overwrite, not append) every
time it runs. With ~1,390 blank calls firing in sequence after the sync's transaction
committed, both files got overwritten down to just their header row — destroying 615
and 623 rows of real human review decisions in minutes, silently, with no error.
`customer_merges.csv` survived only because its write is conditionally gated behind
having at least one `"Duplicate - merge in"` related-customer row, which a blank fresh
Link never has.

**This is now fixed** (`on_update` skips scheduling the write-back entirely when both
`customer` and `related_customers` are empty — see `icorp_client_link.py`). But if this
guard is ever reverted or a similar bulk-insert path is added elsewhere touching this
doctype, the exact same cascade will recur on the next restore. **Always keep an
independent, timestamped copy of `ivm/customer_consolidation/decisions/*.csv` before any
restore+migrate cycle** — ideally by actually committing the (currently entirely
uncommitted) `ivm/customer_consolidation/` package to git, not just an ad-hoc `/tmp` copy.
A `/tmp` copy saved this exact restore from permanent data loss; it would not have if the
session had ended first.

Prod itself never had this specific exposure (its own site_config doesn't set
`customer_consolidation_review_site`, so `_write_decisions_for_client` never runs there
regardless), but any *future* first-time setup of a new review-site environment would
hit it identically.

## Gotcha 4: three more real bugs in `ivm/customer_consolidation/` surfaced only by running the *full* apply against real, fresh prod data

These bugs were latent because dev's day-to-day review work only ever touched a handful
of rows at a time. Running `apply_on_migrate` for real, for the first time, against a
freshly-restored prod database exercised all 202 merge rows and 615 assignment rows at
once and found:

1. **`create_missing_customers` rejected `Territory`/`Customer Group` group-node values**
   as invalid, but ~96% of this org's real Customers (including ones auto-created by the
   HubSpot Won-deal flow) use the root group node (`"All Territories"` / 
   `"All Customer Groups"`) directly. Fixed to default to `"All Territories"` /
   `"Commercial"` when blank or nonexistent, instead of rejecting. Note: **`Commercial`
   was chosen deliberately over `"All Customer Groups"`** for the Customer Group
   fallback — unlike Territory, `Customer.validate_customer_group()` in ERPNext core
   (see `docs/agent/gotchas.md`) *does* hard-`frappe.throw()` on save if
   `customer_group` is a group-type node, so defaulting to the group root there would
   have broken on save even though direct Territory group-node assignment is fine.
2. **`execute_merges` copied `icorp_client_id` onto the survivor before renaming away the
   loser** — self-colliding with the field's UNIQUE constraint whenever the loser still
   physically held that value at copy-time (hit exactly once in 202 merges: `Meta` →
   `Meta Platforms, Inc`). Fixed by excluding `icorp_client_id` from the automatic
   field-copy step; `set_customer_icorp_client_ids`/`apply_customer_record_ids` already
   backfill it correctly afterward based on `iCorp Client Link` ownership.
3. **`validate_client_assignments` checked customer existence against the raw,
   pre-merge-map value** instead of the merge-map-resolved one, so an assignment row
   whose customer had already been correctly merged away (e.g. `BNSF Railway Co` →
   `BNSF Railway`) always failed validation — directly contradicting the function's own
   docstring ("a customer being merged away is redirected via merge_map — that's not an
   error"). Fixed by computing `resolved_customer` before the existence check and
   validating that instead.
4. **`apply_on_migrate`'s hash-withholding gate treated routine `already_applied` merge
   skips the same as genuine failures** (`status=="blocked"` or `action=="error"`).
   Since a merge that succeeds once stays `"already_applied"` forever, this meant the
   hash would never save again after the *first* successful merge, forcing every future
   `bench migrate` — on every environment, including prod — to re-run the full
   ~20-40 minute apply (615-row assignment validation + 202-row merge validation)
   indefinitely, even with zero CSV changes. Fixed to only count `action=="error"` or
   `status=="blocked"` as reasons to withhold the hash.

See `docs/agent/changelog.md` (2026-10-12 entry) for the full incident writeup.

## Gotcha 5: `bench` isn't guaranteed to be on `PATH`, and email-safety settings used to run too late — both fixed in the script 2026-12-02

Two separate issues surfaced during the 2026-12-02 restore, both now fixed directly in
`scripts/restore_from_prod.sh`:

**`bench` missing from `PATH`.** The script called plain `bench` throughout. In at least
one environment, `bench` isn't on the shell's `PATH` at all — it lives at
`$HOME/.local/bin/bench` — even though it works fine when typed in an interactive login
shell (different shells source different rc files). Under `set -euo pipefail`, the very
first `bench` call — `FC_CREDS_JSON=$(cd "$BENCH_DIR" && bench --site "$SITE" execute ...)`
— failed with "command not found" inside a `VAR=$(...)` assignment, which `set -e` treats
as a fatal error and aborts the whole script **silently**: the log stopped dead right
after "Fetching Frappe Cloud credentials..." with no error text at all, because the
inner command's stderr was captured into `$FC_CREDS_JSON` and never reached by the
`echo ... >&2` error-handling lines further down — `set -e` killed the script before
those ran.

**Fix:** the script now resolves `bench` explicitly at startup (`command -v bench` →
fallback to `$HOME/.local/bin/bench` → loud, actionable error if neither exists) into a
`BENCH_CMD` variable, and every invocation uses `"$BENCH_CMD"` instead of bare `bench`.
If this ever recurs on a new environment, the script now fails immediately with a clear
message instead of dying silently — check `pip show frappe-bench` or
`find / -name bench -type f` to locate it, then either fix `PATH` or edit `BENCH_CMD`
directly in the script.

**Email-safety settings ran too late.** The `mute_emails`/incoming/outgoing-disable block
used to run *after* `bench migrate`. On 2026-12-02, `migrate` failed transiently (see
below) — and because dev.local's own `bench worker`/`bench schedule` processes are
already running continuously against the freshly-restored (real prod) database by this
point in the script, the real company email accounts stayed live with no safety net for
as long as it took to notice and fix by hand. Nothing about `set-admin-password` or
`migrate` depends on the email settings being applied first.

**Fix:** the email-safety block was moved to run immediately after the DB restore +
site_config.json preserve step, before `set-admin-password`/`migrate`. (It still has to
run *after* the site_config.json preserve `cp`, not before — `set-config mute_emails 1`
writes directly to `site_config.json`, which the preserve step would otherwise clobber.)

**New failure mode observed: `frappe.exceptions.QueueOverloaded: Too many queued
background jobs (600)`** on the first `migrate` attempt. This was transient — dev.local's
persistent `bench worker` had a backlog (partly ordinary HubSpot sync traffic) that
briefly pushed past the 600-job ceiling at the exact moment `migrate` tried to enqueue
its own batch of jobs. By the time it was checked moments later, the queue had drained to
161 and a plain retry of `bench --site dev.local migrate` succeeded with no further
changes needed. If this recurs: check queue depth with
`redis-cli -p 11000 llen "rq:queue:<bench-path-with-dashes>:long"` (and `:default`) —
if it's trending down on repeated checks, it's just draining, retry migrate once it's
comfortably under 600; it is not the same failure mode as Gotcha 2's mid-import crash and
does **not** need a `reinstall`.

## History pruning

The restore trims three high-volume tables to a recent window so dev.local stays small
(prod's full history is ~38GB, mostly `tabVersion`, `tabCommunication`, and
`tabData Import Log`). Pruning runs by default; three flags control it:

- `--history-days N` keeps the last N days (default 90, must be a positive integer).
- `--full` skips pruning and keeps the entire imported history. Cannot combine with `--history-days` or `--prune-only`.
- `--prune-only` skips download and restore and prunes the current dev.local in place (then clears cache). Cannot take a backup file.

Retention (sizes from the `creation` index): 90 days keeps about 1.4GB of ~38GB; 365 days keeps about 5.3GB.

A normal restore still needs about 41GB free on disk before pruning runs: the full dump is imported first, then pruned. Filtering the mysqldump stream itself was rejected as too fragile for multi-row INSERT syntax.

The prune itself is `ivm.dev_tools.prune_history.run(days)`. It copies the rows inside the window into a new table, swaps it in, and drops the old one. Orphaned `tabCommunication Link` and Communication-attached `tabFile` rows are then deleted in batches. Pruned file blobs stay on disk; only their `tabFile` rows are removed.

**Guard:** `run()` refuses to execute unless the site is `dev.local` or `test.local` and `mute_emails` is set. Anything else raises a `ValidationError` before touching the database.

## Checklist for the next restore

1. **Before anything else:** confirm `ivm/customer_consolidation/decisions/*.csv` is
   committed to git, or make an independent timestamped backup outside the repo
   (`cp -r ivm/customer_consolidation/decisions /tmp/decisions-backup-$(date +%s)/`).
2. Confirm you have ~41GB free on disk (the full dump imports before pruning; see "History pruning" above). Choose `--history-days N` or `--full` if the default 90-day window is wrong for this restore.
3. Download the latest backup (automated mode handles this) or confirm a manual backup
   file's timestamp is recent.
3. Launch the restore script with `setsid nohup ... & disown -a`, verify detachment via
   `ps -o pid,ppid,pgid,sid`, poll with short bash calls. The script resolves its own
   `bench` executable (`BENCH_CMD`, see Gotcha 5) — no need to pre-populate `PATH` with
   `bench`'s directory before launching.
4. If it dies mid-import: `bench --site dev.local reinstall --yes --db-root-username root
   --db-root-password root_dev_local`, then retry `./scripts/restore_from_prod.sh
   /tmp/ivm-prod-restore/prod-latest.sql.gz` (manual mode, reuses the already-downloaded
   file).
5. Once the script completes (ends with "=== Restore Complete ===" and a row-count sanity
   check), verify:
   - `site_config.json`'s `installed_apps` matches `sites/apps.txt` — fix if it still
     says `["frappe"]` from an earlier `reinstall`.
   - `ivm/customer_consolidation/decisions/*.csv` row counts are unchanged from your
     step-1 backup. If `icorp_client_assignments.csv`/`customer_distinct_pairs.csv` are
     header-only, restore them from the backup immediately and check whether Gotcha 3's
     `on_update` guard is actually present in the current `icorp_client_link.py`.
   - `SELECT defvalue FROM tabDefaultValue WHERE defkey='customer_consolidation_applied_hash'`
     has a value. If empty, check the Error Log for
     `"Customer consolidation: some decisions skipped on apply_on_migrate"` and read its
     `invalid_assignments`/`invalid_customer_creations`/`skipped_merges` (where
     `status=="blocked"` or `action=="error"` only) fields for what's actually blocking —
     ignore `already_applied`/informational `ambiguous`/`name_mismatch` entries.
   - `git -C apps/lms status --short` is clean (standard gotcha, see `CLAUDE.md`'s
     Fixtures section — unrelated to this restore but `bench build` can also leave a
     trivial `frontend/components.d.ts` diff; discard with `git checkout -- .` if so).
   - Scheduler state and Email Account incoming/outgoing flags match what you actually
     want for dev (the restore + script both touch these — see the script's own
     "Re-applying dev email safety settings" step for what it forces).
