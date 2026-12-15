# Increment 04: personal Databricks connection policy

## What changes

Personal Databricks connections are now OFF by default, including for existing
installations with personal credentials. A customer Tenant Admin can explicitly
allow them from Data Access > Company data connection > Personal connection
policy. Platform Super Admin and ordinary users cannot change this setting.
The policy is stored in the tenant's active Databricks connection JSON as
allow_personal_databricks. Only boolean true permits personal connections.
No connection, multiple active Databricks connections, absent or malformed
policy values all deny personal overrides. There is no SQL migration.

When disabled:

- New Analytix AI requests resolve the organization connection before accessing
  any session or persisted personal Databricks credential.
- Personal Databricks save, validation and PAT rotation requests return 403,
  including direct requests that bypass the frontend. Tests of existing
  credentials skip the Databricks credential and do not retrieve its secret.
- Metadata discovery, semantic context and semantic query compilation select
  shared metadata rather than the user's personal metadata source. The legacy
  schema context cache uses a separate organization key, so an old personal
  schema cache entry is not reused after disabling personal connections.
- The personal credentials dialog disables its Databricks inputs. It refreshes
  status on focus and same-window access-change events. The backend checks on
  each new operation even when a browser still displays an older policy state.
- Existing personal secrets are retained. Users can still delete their personal
  credentials using the existing Delete action (which also removes their saved
  LLM credentials). This increment does not purge every user's stored secrets.

When enabled, existing personal connection precedence applies to Analytix AI:
session first, saved credentials next, organization connection as fallback.
Previously saved connections may become usable again. Explicit opt-in requires
exactly one active organization Databricks connection. The policy survives
workspace/authentication changes, so the admin should review it during changes.

Genie always uses the approved organization identity; this policy does not enable
Genie, grant Genie permissions or translate Analytix rules into Genie permissions.
Personal LLM/BYOK policy remains unchanged and needs a separate governance
increment. This is a source identity control, not complete SaaS governance.

## Apply and check

1. Apply after Increments 01, 02 and 03. Back up current source and tenant data.
2. Before rollout, verify each tenant's organization connection and shared
   metadata are ready. Users who relied only on personal connections will need
   the company source configured or explicit Tenant Admin approval. Personal
   metadata is not copied into shared metadata automatically.
3. Copy changed-files/ into your project root, preserving folders. Alternatively
   use the included Git patch. Do not both copy and apply the patch.
4. Restart the backend and rebuild/restart the frontend with your usual commands.
5. Log in as Tenant Admin, open Data Access and check the connection. Keep
   Allow personal Databricks connections off for enterprise-only operation.
   If personal access is approved, check the box and save the policy.
6. Test with an ordinary user who already has personal credentials. With the
   policy off, new queries and metadata use the company source; personal save,
   validation and PAT rotation are rejected. Verify shared metadata grants too.
7. If needed, enable personal access, verify it works, then disable it and check
   that a fresh query uses the company source. Genie should continue to use its
   company identity throughout. Repeat in a second tenant to verify isolation.

No dependency installation or database migration is required for this increment.

## Limits and rollout behavior

The control takes effect on the next resolution of a client or metadata source.
Requests and Databricks jobs already running are not cancelled. Already issued
source tokens and previously displayed answers remain subject to their existing
lifetimes/retention. A mid-flight policy change is not a global cancellation.
Existing source row and column permissions remain independently necessary.

The frontend status flags for saved Databricks credentials indicate storage,
not permission to use them. personal_databricks_allowed is the current effective
policy. The organization-policy endpoint is tenant-admin-only, while personal
credential status returns that effective boolean for the authenticated user.

A policy toggle is audited without credential contents. Use the current tenant
DB isolation and existing authentication boundaries; this change does not
replace those controls. No real customer account or production DB was contacted.

## Validation and rollback

209 backend tests passed, including 33 new policy cases. The frontend production
build passed with its existing large-bundle warning. The tests cover direct API
bypass attempts, default denial, tenant-admin authorization, saved/session
credentials, retained-secret deletion, metadata selection and stale schema cache
avoidance. HTTP/database operations use fixtures. Browser UI and live Databricks
acceptance tests remain pending.

Local source commit is recorded in Manifest.json. Reverting this increment also
removes the policy enforcement: older source resumes its previous personal
credential precedence regardless of the retained JSON policy. Review this
behavior before reverting; do not treat the JSON flag as protection with old code.
