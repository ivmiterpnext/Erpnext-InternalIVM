#!/bin/bash
set -euo pipefail

# Restore dev.local database from latest production (ivmportal.frappe.cloud) backup
#
# Usage:
#   ./scripts/restore_from_prod.sh                    # Automated: fetch latest backup via Frappe Cloud API
#   ./scripts/restore_from_prod.sh /path/to/backup.sql.gz  # Manual: restore from local backup file
#   ./scripts/restore_from_prod.sh --history-days 365 ...  # Keep 365 days of Version/Communication/Data Import Log (default 90)
#   ./scripts/restore_from_prod.sh --full ...         # Skip history pruning entirely
#   ./scripts/restore_from_prod.sh --prune-only       # Prune the current dev.local in place; no download/restore

# Configuration
SITE="dev.local"
PROD_SITE="ivmportal.frappe.cloud"
FC_URL="https://cloud.frappe.io"
BENCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
BACKUP_DIR="/tmp/ivm-prod-restore"
SITE_CONFIG="$BENCH_DIR/sites/$SITE/site_config.json"
DB_ROOT_USER="root"
DB_ROOT_PASSWORD="root_dev_local"

# Resolve the bench executable explicitly rather than relying on PATH.
# Non-interactive/non-login shells (cron, CI, agent tool invocations) often
# don't source the same shell rc files an interactive terminal does, so
# `bench` can be missing from PATH even when it works fine when you type it
# yourself. Under `set -e`, a plain `bench` call failing with "command not
# found" inside a `VAR=$(...)` assignment aborts the script silently with no
# error text — exactly what happened here (died right after "Fetching
# Frappe Cloud credentials..." with zero output). Resolving explicitly turns
# that into a clear, actionable error instead.
if command -v bench &> /dev/null; then
    BENCH_CMD="bench"
elif [ -x "$HOME/.local/bin/bench" ]; then
    BENCH_CMD="$HOME/.local/bin/bench"
else
    echo "Error: 'bench' not found on PATH or at \$HOME/.local/bin/bench." >&2
    echo "Locate it manually (e.g. 'pip show frappe-bench' or 'find / -name bench -type f -not -path \"*/node_modules/*\"') and either add its directory to PATH or update BENCH_CMD in this script." >&2
    exit 1
fi

usage() {
    cat >&2 <<'EOF'
Usage:
  restore_from_prod.sh [--history-days N | --full] [backup.sql.gz]
  restore_from_prod.sh --prune-only [--history-days N]
EOF
}

HISTORY_DAYS=90
HISTORY_DAYS_SET=false
FULL=false
PRUNE_ONLY=false
BACKUP_ARG=""

while [ $# -gt 0 ]; do
    case "$1" in
        --history-days)
            if [ $# -lt 2 ]; then
                echo "Error: --history-days requires a value" >&2
                usage
                exit 2
            fi
            HISTORY_DAYS="$2"
            HISTORY_DAYS_SET=true
            shift 2
            ;;
        --full)
            FULL=true
            shift
            ;;
        --prune-only)
            PRUNE_ONLY=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "Error: unknown option: $1" >&2
            usage
            exit 2
            ;;
        *)
            if [ -n "$BACKUP_ARG" ]; then
                echo "Error: only one backup file may be given" >&2
                usage
                exit 2
            fi
            BACKUP_ARG="$1"
            shift
            ;;
    esac
done

if [ "$FULL" = true ] && [ "$HISTORY_DAYS_SET" = true ]; then
    echo "Error: --full cannot be combined with --history-days" >&2
    usage
    exit 2
fi
if [ "$FULL" = true ] && [ "$PRUNE_ONLY" = true ]; then
    echo "Error: --full cannot be combined with --prune-only" >&2
    usage
    exit 2
fi
if [ "$PRUNE_ONLY" = true ] && [ -n "$BACKUP_ARG" ]; then
    echo "Error: --prune-only does not take a backup file" >&2
    usage
    exit 2
fi
if ! [[ "$HISTORY_DAYS" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: --history-days must be a positive integer (got: $HISTORY_DAYS)" >&2
    usage
    exit 2
fi

if [ "$PRUNE_ONLY" = true ]; then
    echo "=== Prune-only: trimming $SITE history to the last $HISTORY_DAYS days ==="
    cd "$BENCH_DIR"
    if ! "$BENCH_CMD" --site "$SITE" set-config mute_emails 1; then
        echo "Error: failed to set mute_emails on $SITE"
        exit 1
    fi
    if ! "$BENCH_CMD" --site "$SITE" execute ivm.dev_tools.prune_history.run --kwargs "{'days': $HISTORY_DAYS}"; then
        echo "Error: history prune failed"
        exit 1
    fi
    if ! "$BENCH_CMD" --site "$SITE" clear-cache; then
        echo "Error: Failed to clear cache"
        exit 1
    fi
    echo ""
    echo "=== Prune-only Complete ==="
    echo "Timestamp: $(date)"
    echo "Retention: last $HISTORY_DAYS days (Version, Communication, Data Import Log)"
    exit 0
fi

# Determine mode: manual (file path given) or automated (fetch from API)
BACKUP_FILE=""
MANUAL_MODE=false

if [ -n "$BACKUP_ARG" ]; then
    MANUAL_MODE=true
    BACKUP_FILE="$BACKUP_ARG"
    if [ ! -f "$BACKUP_FILE" ]; then
        echo "Error: Backup file not found: $BACKUP_FILE"
        exit 1
    fi
    echo "Manual mode: using backup file $BACKUP_FILE"
else
    echo "Automated mode: fetching latest backup from Frappe Cloud API"
fi

# ============================================================================
# AUTOMATED MODE: Fetch backup from Frappe Cloud API
# ============================================================================

if [ "$MANUAL_MODE" = false ]; then
    # Check jq is installed
    if ! command -v jq &> /dev/null; then
        echo "Error: jq is required for JSON parsing but not installed."
        echo "Install it with: sudo apt-get install jq (Debian/Ubuntu) or brew install jq (macOS)"
        exit 1
    fi
    
    echo "Fetching Frappe Cloud credentials from Azure Key Vault..."
    FC_CREDS_JSON=$(cd "$BENCH_DIR" && "$BENCH_CMD" --site "$SITE" execute \
      "ivm.integrations.keyvault.get_secrets" \
      --kwargs "{'names': ['FrappeCloud-ApiKey', 'FrappeCloud-ApiSecret']}" 2>&1)

    if [ -z "$FC_CREDS_JSON" ] || ! echo "$FC_CREDS_JSON" | jq -e . >/dev/null 2>&1; then
        echo "Failed to fetch Frappe Cloud credentials from Key Vault." >&2
        echo "Output was: $FC_CREDS_JSON" >&2
        echo "" >&2
        echo "Verify:" >&2
        echo "  - Secrets 'FrappeCloud-ApiKey' and 'FrappeCloud-ApiSecret' exist in the ivm-apps-dev-kv-01 vault" >&2
        echo "  - Your Azure identity has read access (check with: az account show)" >&2
        echo "  - azure_keyvault_url is set correctly in sites/dev.local/site_config.json" >&2
        echo "" >&2
        echo "Alternatively, pass a backup file directly:" >&2
        echo "  ./scripts/restore_from_prod.sh /path/to/backup.sql.gz" >&2
        exit 1
    fi

    FC_API_KEY=$(echo "$FC_CREDS_JSON" | jq -r '."FrappeCloud-ApiKey"')
    FC_API_SECRET=$(echo "$FC_CREDS_JSON" | jq -r '."FrappeCloud-ApiSecret"')

    if [ -z "$FC_API_KEY" ] || [ "$FC_API_KEY" = "null" ] || [ -z "$FC_API_SECRET" ] || [ "$FC_API_SECRET" = "null" ]; then
        echo "Key Vault returned empty values for FrappeCloud-ApiKey or FrappeCloud-ApiSecret." >&2
        echo "Verify the secrets are seeded correctly in the ivm-apps-dev-kv-01 vault." >&2
        exit 1
    fi

    echo "Credentials retrieved successfully."
    echo ""
    echo "Fetching backup list from Frappe Cloud..."
    
    # Fetch backup list
    BACKUP_LIST_RESPONSE=$(curl -s -w "\n%{http_code}" \
        -H "Authorization: token $FC_API_KEY:$FC_API_SECRET" \
        "$FC_URL/api/method/press.api.site.backups?name=$PROD_SITE")
    
    HTTP_CODE=$(echo "$BACKUP_LIST_RESPONSE" | tail -n1)
    BACKUP_LIST_BODY=$(echo "$BACKUP_LIST_RESPONSE" | head -n-1)
    
    if [ "$HTTP_CODE" != "200" ]; then
        echo "Error: Failed to fetch backup list (HTTP $HTTP_CODE)"
        echo "Response: $BACKUP_LIST_BODY"
        exit 1
    fi
    
    # Parse backup list: filter for successful backups, sort by creation descending, take first
    BACKUP_INFO=$(echo "$BACKUP_LIST_BODY" | jq -r '.message | map(select(.status == "Success")) | sort_by(.creation) | reverse | .[0] | "\(.name)|\(.creation)"' 2>/dev/null)
    
    if [ -z "$BACKUP_INFO" ] || [ "$BACKUP_INFO" = "null" ]; then
        echo "Error: No successful backups found for $PROD_SITE"
        exit 1
    fi
    
    BACKUP_ID=$(echo "$BACKUP_INFO" | cut -d'|' -f1)
    BACKUP_DATE=$(echo "$BACKUP_INFO" | cut -d'|' -f2)
    
    echo "Latest successful backup: $BACKUP_ID (created: $BACKUP_DATE)"
    echo ""
    echo "Fetching download link..."
    
    # Fetch download link
    DOWNLOAD_LINK_RESPONSE=$(curl -s -w "\n%{http_code}" \
        -H "Authorization: token $FC_API_KEY:$FC_API_SECRET" \
        "$FC_URL/api/method/press.api.site.get_backup_link?name=$PROD_SITE&backup=$BACKUP_ID&file=database")
    
    HTTP_CODE=$(echo "$DOWNLOAD_LINK_RESPONSE" | tail -n1)
    DOWNLOAD_LINK_BODY=$(echo "$DOWNLOAD_LINK_RESPONSE" | head -n-1)
    
    if [ "$HTTP_CODE" != "200" ]; then
        echo "Error: Failed to fetch download link (HTTP $HTTP_CODE)"
        echo "Response: $DOWNLOAD_LINK_BODY"
        exit 1
    fi
    
    DOWNLOAD_URL=$(echo "$DOWNLOAD_LINK_BODY" | jq -r '.message' 2>/dev/null)
    
    if [ -z "$DOWNLOAD_URL" ] || [ "$DOWNLOAD_URL" = "null" ]; then
        echo "Error: Could not extract download URL from response"
        exit 1
    fi
    
    # Create backup directory and download
    mkdir -p "$BACKUP_DIR"
    
    echo "Downloading backup..."
    curl -L -o "$BACKUP_DIR/prod-latest.sql.gz" "$DOWNLOAD_URL"
    
    # Verify downloaded file
    if [ ! -f "$BACKUP_DIR/prod-latest.sql.gz" ] || [ ! -s "$BACKUP_DIR/prod-latest.sql.gz" ]; then
        echo "Error: Downloaded backup file is empty or missing"
        exit 1
    fi
    
    # Check file is gzip
    if ! file "$BACKUP_DIR/prod-latest.sql.gz" | grep -q gzip; then
        echo "Error: Downloaded file does not appear to be gzip format"
        file "$BACKUP_DIR/prod-latest.sql.gz"
        exit 1
    fi
    
    BACKUP_FILE="$BACKUP_DIR/prod-latest.sql.gz"
    echo "✓ Backup downloaded successfully"
fi

# ============================================================================
# RESTORE PROCESS (both modes)
# ============================================================================

echo ""
echo "=== Starting Restore Process ==="
echo ""

# Ensure backup directory exists for site_config backup
mkdir -p "$BACKUP_DIR"

# Snapshot dev's current site_config.json
echo "Backing up current site_config.json..."
cp "$SITE_CONFIG" "$BACKUP_DIR/site_config.json.bak"

# Run restore
echo "Restoring database from: $BACKUP_FILE"
cd "$BENCH_DIR"
if ! "$BENCH_CMD" --site "$SITE" restore --db-root-username "$DB_ROOT_USER" --db-root-password "$DB_ROOT_PASSWORD" "$BACKUP_FILE"; then
    echo "Error: bench restore failed"
    exit 1
fi

# Restore dev's site_config.json (preserves DB credentials, encryption key, API keys)
echo "Restoring site_config.json (preserving dev credentials)..."
cp "$BACKUP_DIR/site_config.json.bak" "$SITE_CONFIG"

# ============================================================================
# SAFETY: Disable live email sync/send on dev — prod's DB dump re-enables
# these flags on every restore; re-disable them here so dev never polls or
# sends through real company mailboxes.
#
# Deliberately placed here — right after the DB import and before
# set-admin-password/migrate — rather than at the very end of the script.
# `bench migrate` runs background jobs and dev.local's own bench
# worker/scheduler processes are typically already running against the
# freshly-restored (real prod) data at this point, so there is a live
# window where a scheduled job could poll/send through real company
# mailboxes if these settings aren't applied immediately. Confirmed in
# practice on 2026-12-02: `migrate` failed (transient QueueOverloaded), and
# because this block used to run after migrate, the email accounts stayed
# live and had to be disabled by hand mid-incident. `migrate` and
# `set-admin-password` do not depend on these settings being applied first,
# so moving this earlier has no downside.
#
# mute_emails also already survives future restores via the
# site_config.json preserve step above, but pinned here too for redundancy
# (and because it must happen after that cp, not before — set-config writes
# directly to site_config.json, which the preserve step would otherwise
# clobber if this ran first).
# ============================================================================

echo ""
echo "Re-applying dev email safety settings..."

"$BENCH_CMD" --site "$SITE" set-config mute_emails 1

if ! "$BENCH_CMD" --site "$SITE" execute "frappe.db.set_value('Email Account', ['Accounts Receivables', 'ICS Support', 'IT Support', 'IVM Support', 'Vending Management'], {'enable_incoming': 0})"; then
    echo "Warning: Failed to disable incoming mail sync on dev (non-fatal)"
fi

if ! "$BENCH_CMD" --site "$SITE" execute "frappe.db.set_value('Email Account', ['Accounts Receivables', 'ICS Support', 'IVM Support', 'Vending Management'], {'enable_outgoing': 0})"; then
    echo "Warning: Failed to disable outgoing mail on dev O365 accounts (non-fatal)"
fi

if [ "$FULL" = false ]; then
    echo "Pruning history to the last $HISTORY_DAYS days..."
    if ! "$BENCH_CMD" --site "$SITE" execute ivm.dev_tools.prune_history.run --kwargs "{'days': $HISTORY_DAYS}"; then
        echo "Error: history prune failed"
        exit 1
    fi
else
    echo "Skipping history prune (--full)."
fi

# Reset admin password
echo "Resetting admin password..."
if ! "$BENCH_CMD" --site "$SITE" set-admin-password admin; then
    echo "Error: Failed to set admin password"
    exit 1
fi

# Run migrations
echo "Running migrations..."
if ! "$BENCH_CMD" --site "$SITE" migrate; then
    echo "Error: Migration failed"
    exit 1
fi

# Rebuild frontend assets — migrate does not do this, and stale asset
# manifests (e.g. for the CRM Vue SPA) cause blank screens after a restore.
echo "Rebuilding frontend assets..."
if ! "$BENCH_CMD" build; then
    echo "Error: Asset build failed"
    exit 1
fi

# Clear caches
echo "Clearing caches..."
if ! "$BENCH_CMD" --site "$SITE" clear-cache; then
    echo "Error: Failed to clear cache"
    exit 1
fi

if ! "$BENCH_CMD" --site "$SITE" clear-website-cache; then
    echo "Error: Failed to clear website cache"
    exit 1
fi

# Clean up the downloaded backup file — restore succeeded, no need to keep a
# ~5GB+ compressed dump around. Only removes auto-downloaded files, never a
# manually-supplied backup path.
if [ "$MANUAL_MODE" = false ]; then
    echo "Cleaning up downloaded backup file..."
    rm -f "$BACKUP_DIR/prod-latest.sql.gz"
fi

# ============================================================================
# SANITY CHECK: Print row counts
# ============================================================================

echo ""
echo "=== Sanity Check: Row Counts ==="

DEAL_COUNT=$("$BENCH_CMD" --site "$SITE" execute "frappe.db.count('CRM Deal')" 2>/dev/null || echo "?")
CONTACT_COUNT=$("$BENCH_CMD" --site "$SITE" execute "frappe.db.count('Contact')" 2>/dev/null || echo "?")
ITEM_COUNT=$("$BENCH_CMD" --site "$SITE" execute "frappe.db.count('Item')" 2>/dev/null || echo "?")

echo "CRM Deal records: $DEAL_COUNT"
echo "Contact records: $CONTACT_COUNT"
echo "Item records: $ITEM_COUNT"

# ============================================================================
# COMPLETION SUMMARY
# ============================================================================

echo ""
echo "=== Restore Complete ==="
echo "Timestamp: $(date)"

if [ "$MANUAL_MODE" = false ]; then
    echo "Backup ID: $BACKUP_ID"
    echo "Backup Date: $BACKUP_DATE"
else
    echo "Backup File: $BACKUP_FILE"
fi

echo ""
echo "Dev site ($SITE) has been restored from production ($PROD_SITE)."
echo "Site config (DB credentials, encryption key, API keys) has been preserved."
echo ""
