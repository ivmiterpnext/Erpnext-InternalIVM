## IVM

IVM customizations

## Dev Environment: Syncing Prod Data

### One-Time Setup: Prerequisites

To enable automated production backup restoration:

- **Azure CLI authenticated**: Run `az login` with an identity that has read access to the `ivm-apps-dev-kv-01` Key Vault.
- **Frappe Cloud API credentials in Key Vault**: The secrets `FrappeCloud-ApiKey` and `FrappeCloud-ApiSecret` must already exist in the vault (seeded by whoever administers it).

The `restore_from_prod.sh` script fetches these credentials automatically from Key Vault — no local credential files needed.

### Regular Use: Restore Latest Prod Backup to Dev

To pull the latest production (ivmportal.frappe.cloud) backup and restore it to dev.local:

```bash
./scripts/restore_from_prod.sh
./scripts/restore_from_prod.sh --history-days 365   # keep a year of history instead of 90 days
./scripts/restore_from_prod.sh --full               # skip history pruning entirely
```

This script:
1. Fetches the latest successful backup from Frappe Cloud via API
2. Downloads it to `/tmp/ivm-prod-restore/`
3. Restores the database to dev.local
4. **Preserves dev's site_config.json** — your local DB credentials, encryption key, and integration API keys are not overwritten
5. Resets the admin password to `admin`
6. Runs migrations and clears caches
7. Prints sanity-check row counts (CRM Deals, Contacts, Items)

### Manual Fallback: Restore from Downloaded Backup

If you've manually downloaded a backup from the Frappe Cloud dashboard (**Settings → Backups → Download**), restore it directly:

```bash
./scripts/restore_from_prod.sh /path/to/downloaded-backup.sql.gz
```

This skips the API fetch and restores from the local file instead.

To re-prune the current dev.local without restoring anything:

```bash
./scripts/restore_from_prod.sh --prune-only
```

### HubSpot Webhook Testing in Dev

Production receives live HubSpot webhooks directly (no relay service in between). Production then forwards a best-effort copy of each raw webhook payload to a dev tunnel URL, configured via the `hubspot_dev_relay_url` site config key on prod. If dev is offline, the forward silently fails — this is expected.

To receive webhooks on dev.local, use [ngrok](https://ngrok.com) to expose `localhost:8000`. Every ngrok account (including free) gets one automatically-assigned Dev Domain that's stable across sessions — you don't pick the name, and custom/reserved static domains now require a paid plan (passing a custom subdomain via `--url` fails with `ERR_NGROK_313` on the free plan).

**One-time setup:**
```bash
ngrok config add-authtoken <your-token>
```

**Each dev session:**
```bash
ngrok http 8000
```
The terminal's `Forwarding` line shows your assigned domain, e.g. `https://<random-name>.ngrok-free.dev -> http://localhost:8000`. It's also visible anytime on the [ngrok dashboard](https://dashboard.ngrok.com) → Domains page without starting a tunnel. Note the domain isn't necessarily `.ngrok-free.app` — ngrok may assign `.ngrok-free.dev` or other TLDs depending on the account.

No changes are needed on prod between sessions since the domain is stable once assigned — `hubspot_dev_relay_url` is set once via:
```bash
bench --site ivmportal.frappe.cloud set-config hubspot_dev_relay_url "https://<your-assigned-domain>/api/method/ivm.integrations.hubspot.webhook.handle_webhook"
```

#### License

MIT
