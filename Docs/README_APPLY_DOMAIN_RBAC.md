# Analytix — Domain RBAC / Tenant Admin Patch

This patch is for the **current Analytix project**. It does not depend on the separate GitHub project.

## What changes

### 1. Domain-based roles
Every tenant gets a protected `Tenant Admin` role plus business-role templates selected from the tenant's industry:

- Insurance
- Banking
- Financial Services
- Healthcare
- Retail
- Manufacturing
- Logistics
- FMCG
- Education
- Real Estate
- Other / generic

`Team Member` is no longer created for new tenants. Legacy `Team Member` assignments are migrated to a safe industry default business role.

### 2. Tenant Admin boundary
Only `Tenant Admin` receives these reserved permissions:

- `tenant:admin`
- `data_access:manage`
- `semantic:manage`
- `schema:read_all`

Business/custom roles cannot be given those permissions through the custom-role API.

`Data Access` and `Semantic Layer` are therefore Tenant Admin-only in both the UI and backend APIs.

`Manage Schema & Tables`, tenant lifecycle, user administration, Query Parameters, Manage Tabs, and platform Audit remain Platform Super Admin-only.

### 3. Manage Tabs no longer creates `Custom — UUID` roles
Manage Tabs is now a **restrictive override only**:

`effective tab access = role grants tab AND user override has not disabled it`

It can switch off Ask AI, Genie, Use Cases, or Dashboards for one user. It cannot grant a feature their role does not already have, and it cannot grant Tenant Admin capabilities.

Legacy `Custom — UUID` roles are hidden from role selectors. They are kept temporarily for assigned users so access is not silently lost; assigning a real domain role from Users > Change role removes the old personal role and resets per-user tab overrides.

### 4. Genie/tab revocation bug
`/me` effective permissions now include per-user tab overrides. The frontend refreshes `/me`:

- on login/load,
- when the window gets focus,
- when the browser tab becomes visible,
- every 15 seconds while visible,
- immediately after any API returns `403`.

Backend permission checks apply immediately, so even before the next UI refresh a revoked user cannot call the protected API.

### 5. Backend feature gates
- Ask AI -> `data:query`
- Genie -> `genie:access`
- Use Cases read/run -> `usecase:access`
- Use Case create/edit/delete -> `usecase:manage`
- Dashboards -> `dashboard:manage`
- Data Access admin -> `data_access:manage`
- Semantic Model / Semantic Learning / schema annotations / metadata provisioning -> `semantic:manage`
- Databricks catalog/schema/table discovery for the tenant governance workspace -> `semantic:manage`

Tenant Admin also has `schema:read_all`, giving administrative visibility across onboarded resources in its **own tenant database only**.

## Important: DataAccessPage.tsx
The user's current project already contains `frontend/src/pages/DataAccessPage.tsx`. This patch deliberately does **not** replace that page. `AppShell.tsx` imports the existing page and shows it only when `/me` includes `data_access:manage`.

The integration assumes the existing page accepts `token` as a prop, matching the current Data Access implementation used by the project.

## Apply order

### 0. Backup
Back up `ryze_infinity` and all tenant PostgreSQL databases first.

### 1. Replace the files from this patch
Preserve your existing `.env`, `frontend/src/pages/DataAccessPage.tsx`, tenant data, credentials and local configuration.

### 2. Platform database migration
Open pgAdmin Query Tool on the platform DB (`PLATFORM_DATABASE_URL`, normally `ryze_infinity`) and run:

```text
database/domain_rbac_platform_migration.sql
```

This only expands the supported industry constraint. The role catalog itself belongs inside each tenant DB.

### 3. Migrate existing tenant databases
From the backend folder with your virtual environment active:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python scripts\migrate_domain_rbac.py
```

The script is idempotent. Run it again safely if a tenant failed because its database was temporarily unavailable.

For each tenant it reports whether a Tenant Admin is assigned. It intentionally **does not automatically choose an existing user to become Tenant Admin**.

### 4. Assign Tenant Admin deliberately
Log in as Platform Super Admin:

1. Open **Users**.
2. Find the intended administrator for each tenant.
3. Click **Change role**.
4. Select **Tenant Admin**.
5. Save.

Do this for every tenant that should have a tenant administrator.

### 5. Reassign legacy users
If a user displays `Custom Access (Legacy)`, choose an appropriate real domain role from **Users > Change role**. The legacy `Custom — UUID` role is then removed if no longer assigned.

### 6. Restart

```powershell
# backend
uvicorn app.main:app --reload

# frontend, separate terminal
npm run dev
```

Hard refresh with `Ctrl + Shift + R`.

## Critical validation checks

### Role list
For an Insurance tenant, the role dropdown should show `Tenant Admin` and Insurance personas. It must not show `Team Member` or `Custom — <uuid>`.

Switch to a Banking tenant and verify the list changes to Banking personas.

### Tenant Admin
Login as Tenant Admin. It should show:
- Ask AI
- Genie
- Use Cases
- Dashboards
- Data Access
- Semantic Layer

It should **not** show Platform Super Admin pages such as Tenants, Users, Query Parameters, Manage Tabs, Manage Schema & Tables, or Platform Audit.

### Normal business user
A normal business role should not show Data Access or Semantic Layer. Calling those APIs directly must return `403`.

### Manage Tabs / Genie regression
1. Give a user a role that normally grants Genie.
2. In Platform Super Admin > Manage Tabs, uncheck Genie and save.
3. In that user's session, click/focus the window or wait at most 15 seconds.
4. Genie must disappear.
5. `POST /data/ask-genie` must return `403` immediately after revocation even if the old tab was still visible for a moment.
6. Re-check Genie: it can only be enabled when the assigned role grants it.

### No privilege elevation
Assign `Read Only Viewer` (Other domain) or a role without Genie. Manage Tabs must show Genie disabled/not granted by role. It must not be possible to use Manage Tabs to add Genie, Data Access, or Semantic permissions.

## Tests run on this patch

- Frontend TypeScript (`tsc --noEmit`) — PASS using a temporary compatibility stub for the already-existing local `DataAccessPage.tsx`.
- Backend Python compile — PASS.
- 46 runnable backend unit/security tests — PASS.
- The separate tenant-routing test module could not be collected in this Linux test container because its Python environment does not have `python-jose` installed. The project `requirements.txt` already lists `python-jose==3.3.0`; run the full suite in the project's configured virtual environment.
