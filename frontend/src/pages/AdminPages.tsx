import { useEffect, useState } from "react";
import {
  fetchCompanies, createCompany, updateCompany, setCompanyActive, deleteCompany,
  fetchUsers, createUser, updateUser, setUserActive, deleteUser, resetUserPassword,
  fetchQueryParameters, saveQueryParameters, fetchAdminGenieConfig, saveAdminGenieConfig,
  fetchAdminAuditLog,
  fetchTenantRoles, fetchUserTabAccess, setUserPermissions, setUserRole,
  Company, AdminUser, QueryParameterConnection, AdminAuditEntry, ApiError, GenieField, GenieConfig, TenantRole, UserTabAccess,
} from "../lib/api";
import ConfirmDialog from "../components/ConfirmDialog";
import { LIMITS, companyName, databricksHost, email as validateEmail, password as validatePassword, required, minLength, maxLength, simpleIdentifier, firstError } from "../lib/validation";

// Master Admin — real platform administration, not a testing convenience.
// Every action here writes through backend/app/routers/admin.py's
// SECURITY DEFINER functions into the TARGET tenant's own private schema
// (database/move_query_parameters_to_tenant_schema.sql) — nothing here
// touches Ask AI, Genie, or Use Cases; this manages platform structure
// only (tenants, users, query connections, audit).
//
// Each export below is a fully independent top-level PAGE, not a tab
// inside one shared "Admin" screen — AppShell.tsx renders each one as
// its own item directly in the main menu bar, visible to Super Admin
// only, the same way Ask AI or Dashboards are their own top-level items
// for an ordinary user. Every page loads its own data rather than
// sharing state through a parent wrapper, matching how every other
// top-level page in this app (ChatPage, GeniePage, etc.) already works.

interface PageProps {
  token: string;
  sessionExpired: boolean;
  onSessionExpired: () => void;
}

const PLATFORM_TENANT_ID = "00000000-0000-0000-0000-000000000000";

const INDUSTRIES = [
  ["insurance", "Insurance"],
  ["banking", "Banking"],
  ["financial_services", "Financial Services"],
  ["healthcare", "Healthcare"],
  ["retail", "Retail"],
  ["manufacturing", "Manufacturing"],
  ["logistics", "Logistics"],
  ["fmcg", "FMCG"],
  ["education", "Education"],
  ["real_estate", "Real Estate"],
  ["other", "Other"],
] as const;

function industryLabel(value: string): string {
  return INDUSTRIES.find(([code]) => code === value)?.[1] ?? value.replace(/_/g, " ");
}

type TenantHealthCompany = Company & {
  database_exists?: boolean;
  database_status?: "healthy" | "missing" | string;
  database_message?: string;
};

// ============================================================================
// Tenants — create (with optional initial query parameters right away) +
// list with inline edit / enable-disable / delete.
// ============================================================================
export function TenantsPage({ token, sessionExpired, onSessionExpired }: PageProps) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  function loadCompanies() {
    fetchCompanies(token)
      .then(setCompanies)
      .catch((e: ApiError) => {
        if (e.status === 401) onSessionExpired();
        setLoadError(e.message);
      });
  }
  useEffect(loadCompanies, [token]);

  const [name, setName] = useState("");
  const [industry, setIndustry] = useState("insurance");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Company | null>(null);
  const [nameTouched, setNameTouched] = useState(false);
  const normalizedName = name.trim().replace(/\s+/g, " ").toLowerCase();
  const duplicateTenantName = Boolean(normalizedName) && companies.some(
    (c) => c.name.trim().replace(/\s+/g, " ").toLowerCase() === normalizedName,
  );
  const tenantNameError = nameTouched
    ? companyName(name) || (duplicateTenantName ? "A tenant with this company name already exists." : null)
    : null;

  async function handleCreate() {
    if (busy || sessionExpired) return;
    setMsg(null);
    setNameTouched(true);
    const validationError = firstError(
      companyName(name),
      duplicateTenantName ? "A tenant with this company name already exists." : null,
    );
    if (validationError) { setMsg(validationError); return; }
    setBusy(true);
    try {
      const c = await createCompany(token, name.trim(), industry);
      setMsg(`Created "${c.name}". The customer's Tenant Admin can configure its data connection in Data Access.`);
      setName(""); setNameTouched(false);
      loadCompanies();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    const tenantName = deleteTarget.name;
    try {
      await deleteCompany(token, deleteTarget.id);
      setDeleteTarget(null);
      setMsg(`Deleted "${tenantName}" and removed its tenant database.`);
      loadCompanies();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setDeleteTarget(null);
      setMsg(e instanceof Error ? e.message : "Tenant deletion failed. The tenant was not removed.");
    }
  }

  return (
    <div style={styles.page}>
      <PageHeader title="Tenants" sessionExpired={sessionExpired} loadError={loadError} />

      <section style={styles.card}>
        <div style={styles.cardTitle}>Add a tenant</div>
        <label style={styles.label}>Company name</label>
        <input
          style={tenantNameError ? { ...styles.input, ...styles.invalidInput } : styles.input}
          value={name}
          disabled={sessionExpired}
          onChange={(e) => setName(e.target.value)}
          onBlur={() => setNameTouched(true)}
          placeholder="e.g. Northwind Healthcare"
          maxLength={LIMITS.company}
          aria-invalid={Boolean(tenantNameError)}
          aria-describedby={tenantNameError ? "tenant-name-error" : undefined}
        />
        {tenantNameError && <div id="tenant-name-error" style={styles.fieldError}>{tenantNameError}</div>}
        <label style={styles.label}>Industry</label>
        <select style={styles.input} value={industry} disabled={sessionExpired} onChange={(e) => setIndustry(e.target.value)}>
          {INDUSTRIES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select>

        <p style={{ color: "var(--ink-soft)", fontSize: 13 }}>
          Create the workspace only. Customer Tenant Admins manage their own data connections.
          Do not collect customer passwords, access tokens or client secrets here.
        </p>

        <button style={styles.btn} onClick={handleCreate} disabled={busy || sessionExpired || Boolean(companyName(name)) || duplicateTenantName}>
          {busy ? "Creating…" : "Create tenant"}
        </button>
        {msg && <div style={styles.msg}>{msg}</div>}
      </section>

      <div style={styles.listCard}>
        <div style={styles.cardTitle}>Tenants on this platform</div>
        {companies.map((c) => {
          const tenant = c as TenantHealthCompany;
          const isPlatformTenant = c.id === PLATFORM_TENANT_ID;
          const databaseMissing = tenant.database_status === "missing" || tenant.database_exists === false;
          const databaseMessage = tenant.database_message || "Tenant database is not present in PostgreSQL.";
          return (
            <div key={c.id}>
              <div style={databaseMissing ? { ...styles.rowLine, ...styles.warningRow } : styles.rowLine}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                    {databaseMissing && (
                      <span
                        style={styles.warningIcon}
                        title={databaseMessage}
                        aria-label="Tenant database missing"
                      >
                        ⚠
                      </span>
                    )}
                    <span style={{ fontWeight: 600 }}>{c.name}</span>{" "}
                    <span style={{ color: "var(--ink-soft)" }}>· {c.industry}</span>
                    {isPlatformTenant && <span style={styles.internalTag}>Internal — not a customer</span>}
                    {databaseMissing && <span style={styles.missingDbBadge}>Database missing</span>}
                  </div>
                  {databaseMissing && (
                    <div style={styles.databaseWarningText}>
                      {databaseMessage} This tenant remains registered so Super Admin can review and remove the stale registration.
                    </div>
                  )}
                </div>
                <div style={styles.rowActions}>
                  {!isPlatformTenant && !databaseMissing && (
                    <button style={styles.smallBtn} onClick={() => setExpandedId(expandedId === c.id ? null : c.id)}>
                      {expandedId === c.id ? "Close" : "Manage"}
                    </button>
                  )}
                  {!isPlatformTenant && databaseMissing && (
                    <button
                      style={{ ...styles.smallBtn, ...styles.disabledBtn }}
                      disabled
                      title="Manage is unavailable because the tenant database is missing."
                    >
                      Manage
                    </button>
                  )}
                  {!isPlatformTenant && (
                    <button style={styles.dangerSmallBtn} onClick={() => setDeleteTarget(c)}>Delete</button>
                  )}
                </div>
              </div>
              {!databaseMissing && expandedId === c.id && (
                <TenantDetailPanel
                  token={token} company={c} sessionExpired={sessionExpired}
                  onSessionExpired={onSessionExpired} onChanged={loadCompanies}
                />
              )}
            </div>
          );
        })}
      </div>

      {deleteTarget && (
        <ConfirmDialog
          title={`Delete "${deleteTarget.name}"?`}
          message={
            ((deleteTarget as TenantHealthCompany).database_status === "missing" || (deleteTarget as TenantHealthCompany).database_exists === false)
              ? "The physical tenant database is already missing. This will remove the remaining platform registration, users/routing references, and other tenant records that still exist. Retained audit history will NOT be deleted."
              : "This permanently removes the tenant database and all tenant-specific data, users, credentials, semantic configuration, dashboards, and routing records. Audit history is archived and retained. This can't be undone."
          }
          confirmLabel="Delete tenant"
          danger
          onConfirm={confirmDelete}
          onCancel={() => setDeleteTarget(null)}
        />
      )}
    </div>
  );
}

// Rename/re-industry only — Query Parameters now has its own dedicated
// page (see QueryParametersPage below), so this stays focused on the
// tenant's basic identity rather than duplicating the connection form
// in two places.
function TenantDetailPanel({
  token, company, sessionExpired, onSessionExpired, onChanged,
}: {
  token: string; company: Company; sessionExpired: boolean;
  onSessionExpired: () => void; onChanged: () => void;
}) {
  const [name, setName] = useState(company.name);
  const [industry, setIndustry] = useState(company.industry);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [nameTouched, setNameTouched] = useState(false);
  const tenantNameError = nameTouched ? companyName(name) : null;

  async function handleSaveDetails() {
    setMsg(null);
    setNameTouched(true);
    const validationError = companyName(name);
    if (validationError) { setMsg(validationError); return; }
    setBusy(true);
    setMsg(null);
    try {
      await updateCompany(token, company.id, name.trim(), industry);
      setMsg("Saved.");
      onChanged();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={styles.detailPanel}>
      <div style={styles.detailSectionTitle}>Tenant details</div>
      <div style={styles.qpGrid}>
        <div>
          <input
            style={tenantNameError ? { ...styles.input, ...styles.invalidInput } : styles.input}
            value={name}
            disabled={sessionExpired}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => setNameTouched(true)}
            placeholder="Name"
            maxLength={LIMITS.company}
            aria-invalid={Boolean(tenantNameError)}
          />
          {tenantNameError && <div style={styles.fieldError}>{tenantNameError}</div>}
        </div>
        <select style={styles.input} value={industry} disabled={sessionExpired} onChange={(e) => setIndustry(e.target.value)}>
          {INDUSTRIES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select>
      </div>
      <button style={styles.smallBtn} onClick={handleSaveDetails} disabled={busy || sessionExpired}>Save details</button>
      {msg && <div style={styles.msg}>{msg}</div>}
      <div style={styles.hintInline}>Manage its Databricks connection from the Query Parameters page.</div>
    </div>
  );
}

// ============================================================================
// Users — create + list with disable/enable/delete/reset-password
// ============================================================================
export function UsersPage({ token, sessionExpired, onSessionExpired }: PageProps) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [users, setUsersList] = useState<AdminUser[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  function loadUsers() {
    fetchUsers(token).then(setUsersList).catch((e: ApiError) => {
      if (e.status === 401) onSessionExpired();
      setLoadError(e.message);
    });
  }
  useEffect(() => {
    fetchCompanies(token).then(setCompanies).catch(() => {});
    loadUsers();
  }, [token]);

  const [tenantId, setTenantId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [roles, setRoles] = useState<TenantRole[]>([]);
  const [roleId, setRoleId] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [resetMsg, setResetMsg] = useState<{ userId: string; password: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<AdminUser | null>(null);
  const [roleEditUser, setRoleEditUser] = useState<AdminUser | null>(null);
  const [roleEditOptions, setRoleEditOptions] = useState<TenantRole[]>([]);
  const [roleEditId, setRoleEditId] = useState("");

  useEffect(() => {
    if (!tenantId && companies.length > 0) setTenantId(companies[0].id);
  }, [companies]);

  useEffect(() => {
    if (!tenantId) { setRoles([]); setRoleId(""); return; }
    fetchTenantRoles(token, tenantId).then(r => { setRoles(r); setRoleId(""); }).catch(() => { setRoles([]); setRoleId(""); });
  }, [tenantId, token]);

  const selectedTenant = companies.find((c) => c.id === tenantId);
  const tenantAdminRoles = roles.filter((r) => r.is_tenant_admin);
  const businessRoles = roles.filter((r) => !r.is_tenant_admin);

  async function beginRoleEdit(user: AdminUser) {
    setMsg(null);
    try {
      const available = await fetchTenantRoles(token, user.tenant_id);
      setRoleEditUser(user);
      setRoleEditOptions(available);
      setRoleEditId(user.role_id && available.some((r) => r.id === user.role_id) ? user.role_id : "");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Could not load roles for this tenant.");
    }
  }

  async function saveRoleEdit() {
    if (!roleEditUser || !roleEditId) return;
    setBusy(true);
    setMsg(null);
    try {
      const result = await setUserRole(token, roleEditUser.id, roleEditUser.tenant_id, roleEditId);
      setMsg(`Role updated to ${result.role_name}. Any previous per-user tab overrides were reset to the role defaults.`);
      setRoleEditUser(null);
      setRoleEditOptions([]);
      setRoleEditId("");
      loadUsers();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Could not update the user's role.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreate() {
    if (busy || sessionExpired) return;
    setMsg(null);
    const validationError = firstError(
      required(tenantId, "Tenant"),
      required(displayName, "Display name"), minLength(displayName, 2, "Display name"), maxLength(displayName, LIMITS.name, "Display name"),
      validateEmail(email),
      validatePassword(password, false),
      required(roleId, "Role"),
    );
    if (validationError) { setMsg(validationError); return; }
    setBusy(true);
    try {
      const created = await createUser(token, tenantId, displayName.trim(), email.trim(), password.trim() || undefined, roleId || undefined);
      setMsg(created.temporary_password ? `Created ${displayName}. Temporary password: ${created.temporary_password}` : `Created ${displayName} — they can sign in immediately.`);
      setDisplayName(""); setEmail(""); setPassword("");
      loadUsers();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleActive(u: AdminUser) {
    try {
      await setUserActive(token, u.id, !u.is_active);
      loadUsers();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
    }
  }

  async function handleReset(u: AdminUser) {
    try {
      const r = await resetUserPassword(token, u.id);
      setResetMsg({ userId: u.id, password: r.temporary_password });
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    try {
      await deleteUser(token, deleteTarget.id);
      setDeleteTarget(null);
      loadUsers();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
    }
  }

  return (
    <div style={styles.page}>
      <PageHeader title="Users" sessionExpired={sessionExpired} loadError={loadError} />

      <section style={styles.card}>
        <div style={styles.cardTitle}>Add a user</div>
        <label style={styles.label}>Tenant</label>
        <select style={styles.input} value={tenantId} disabled={sessionExpired} onChange={(e) => setTenantId(e.target.value)}>
          {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <label style={styles.label}>Display name</label>
        <input style={styles.input} value={displayName} disabled={sessionExpired} onChange={(e) => setDisplayName(e.target.value)} placeholder="e.g. Priya Nair" maxLength={LIMITS.name} />
        <label style={styles.label}>Email</label>
        <input style={styles.input} type="email" maxLength={LIMITS.email} value={email} disabled={sessionExpired} onChange={(e) => setEmail(e.target.value)} placeholder="e.g. priya.nair@company.com" />
        <label style={styles.label}>Password (optional)</label>
        <input style={styles.input} type="password" value={password} disabled={sessionExpired} onChange={(e) => setPassword(e.target.value)} placeholder="Leave blank to generate a temporary password" minLength={8} maxLength={LIMITS.password} />
        <label style={styles.label}>Role</label>
        <select style={styles.input} value={roleId} disabled={sessionExpired || !tenantId} onChange={(e) => setRoleId(e.target.value)}>
          <option value="">Select a role…</option>
          {tenantAdminRoles.length > 0 && (
            <optgroup label="Tenant administration">
              {tenantAdminRoles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </optgroup>
          )}
          {businessRoles.length > 0 && (
            <optgroup label={`${industryLabel(selectedTenant?.industry || "other")} roles`}>
              {businessRoles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </optgroup>
          )}
        </select>
        <div style={styles.hintInline}>Tenant Admin is the only tenant role that can manage Data Access and the Semantic Layer. Business roles cannot receive those admin permissions.</div>
        <button style={styles.btn} onClick={handleCreate} disabled={busy || sessionExpired}>
          {busy ? "Creating…" : "Create user"}
        </button>
        {msg && <div style={styles.msg}>{msg}</div>}
      </section>

      <div style={styles.listCard}>
        <div style={styles.cardTitle}>Users on this platform</div>
        {users.map((u) => (
          <div key={u.id}>
            <div style={styles.rowLine}>
              <div>
                <span style={{ fontWeight: 600 }}>{u.display_name}</span>{" "}
                <span style={{ color: "var(--ink-soft)" }}>· {u.email} · {u.tenant_name}</span>
                {u.role_name && <span style={styles.roleTag}>{u.role_name}</span>}
                {!u.is_active && <span style={styles.inactiveTag}>disabled</span>}
                {resetMsg?.userId === u.id && (
                  <div style={styles.tempPasswordNote}>
                    Temporary password (shown once): <code style={styles.code}>{resetMsg.password}</code>
                  </div>
                )}
              </div>
              <div style={styles.rowActions}>
                <button style={styles.smallBtn} onClick={() => beginRoleEdit(u)}>Change role</button>
                <button style={styles.smallBtn} onClick={() => handleReset(u)}>Reset password</button>
                <button style={styles.smallBtn} onClick={() => handleToggleActive(u)}>{u.is_active ? "Disable" : "Enable"}</button>
                <button style={styles.dangerSmallBtn} onClick={() => setDeleteTarget(u)}>Delete</button>
              </div>
            </div>
            {roleEditUser?.id === u.id && (
              <div style={styles.detailPanel}>
                <div style={styles.detailSectionTitle}>Assign domain role</div>
                <div style={styles.qpGrid}>
                  <select style={styles.input} value={roleEditId} onChange={(e) => setRoleEditId(e.target.value)} disabled={sessionExpired}>
                    <option value="">Select a role…</option>
                    {roleEditOptions.some((r) => r.is_tenant_admin) && (
                      <optgroup label="Tenant administration">
                        {roleEditOptions.filter((r) => r.is_tenant_admin).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                      </optgroup>
                    )}
                    <optgroup label={`${industryLabel(companies.find((c) => c.id === u.tenant_id)?.industry || "other")} roles`}>
                      {roleEditOptions.filter((r) => !r.is_tenant_admin).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                    </optgroup>
                  </select>
                  <div style={styles.rowActions}>
                    <button style={styles.smallBtn} disabled={!roleEditId || busy || sessionExpired} onClick={saveRoleEdit}>Save role</button>
                    <button style={styles.smallBtn} onClick={() => { setRoleEditUser(null); setRoleEditOptions([]); setRoleEditId(""); }}>Cancel</button>
                  </div>
                </div>
                {u.role_name === "Custom Access (Legacy)" && <div style={styles.databaseWarningText}>This user still has a legacy Manage Tabs role. Assign a real domain role to remove the internal legacy access role.</div>}
              </div>
            )}
          </div>
        ))}
      </div>

      {deleteTarget && (
        <ConfirmDialog
          title={`Delete ${deleteTarget.display_name}?`}
          message="This permanently removes their account. This can't be undone."
          confirmLabel="Delete user"
          danger
          onConfirm={confirmDelete}
          onCancel={() => setDeleteTarget(null)}
        />
      )}
    </div>
  );
}

// ============================================================================
// Audit Log — tenant-wise (and optionally user-wise) filterable feed
// ============================================================================
export function AuditLogPage({ token, sessionExpired }: PageProps) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [users, setUsersList] = useState<AdminUser[]>([]);
  const [tenantId, setTenantId] = useState<string>("");
  const [userId, setUserId] = useState<string>("");
  const [entries, setEntries] = useState<AdminAuditEntry[] | null>(null);

  useEffect(() => {
    fetchCompanies(token).then(setCompanies).catch(() => {});
    fetchUsers(token).then(setUsersList).catch(() => {});
  }, [token]);

  useEffect(() => {
    fetchAdminAuditLog(token, tenantId || undefined, userId || undefined).then(setEntries).catch(() => setEntries([]));
  }, [token, tenantId, userId]);

  const usersForTenant = tenantId ? users.filter((u) => u.tenant_id === tenantId) : users;

  return (
    <div style={styles.page}>
      <PageHeader title="Audit Log" sessionExpired={sessionExpired} loadError={null} />

      <div style={styles.filterRow}>
        <select style={styles.input} value={tenantId} onChange={(e) => { setTenantId(e.target.value); setUserId(""); }}>
          <option value="">All tenants</option>
          {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <select style={styles.input} value={userId} onChange={(e) => setUserId(e.target.value)}>
          <option value="">All users</option>
          {usersForTenant.map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}
        </select>
      </div>

      <div style={styles.listCard}>
        {entries === null && <div style={styles.hint}>Loading…</div>}
        {entries?.length === 0 && <div style={styles.hint}>No activity found for this filter.</div>}
        {entries?.map((e) => (
          <div key={e.id} style={styles.auditRow}>
            <div style={styles.auditAction}>{e.action}</div>
            <div style={styles.auditMeta}>
              {e.tenant_name}{e.user_display_name ? ` · ${e.user_display_name}` : ""} · {new Date(e.created_at).toLocaleString()}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ============================================================================
// Query Parameters — pick a tenant, view/edit its Databricks connection.
// Now its own page (was previously buried inside a tenant's "Manage"
// panel on the Tenants page) — writes through the same
// upsert_data_source_connection_for_admin, into that tenant's OWN
// private schema, never a shared public table.
// ============================================================================
export function QueryParametersPage({ token, sessionExpired, onSessionExpired }: PageProps) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [tenantId, setTenantId] = useState("");
  const [fields, setFields] = useState<GenieField[]>([]);
  const [template, setTemplate] = useState("");
  const [suggestedQuestions, setSuggestedQuestions] = useState<string[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchCompanies(token).then((cs) => {
      // The internal platform tenant has no Databricks data of its own —
      // exclude it here so it's never accidentally selected and given a
      // connection that has nothing meaningful to query.
      const real = cs.filter((c) => c.id !== PLATFORM_TENANT_ID);
      setCompanies(real);
      if (real.length > 0) setTenantId(real[0].id);
    }).catch((e: ApiError) => {
      if (e.status === 401) onSessionExpired();
    });
  }, [token]);

  useEffect(() => {
    if (!tenantId) return;
    fetchAdminGenieConfig(token, tenantId).then((config) => {
      setFields(config.fields);
      setTemplate(config.template ?? "");
      setSuggestedQuestions(config.suggested_questions);
      setMsg(null);
    }).catch((e: ApiError) => { if (e.status === 401) onSessionExpired(); });
  }, [token, tenantId]);

  async function handleSave() {
    setBusy(true);
    setMsg(null);
    try {
      await saveAdminGenieConfig(token, tenantId, {
        fields, template, suggested_questions: suggestedQuestions,
      });
      setMsg("Query parameters saved for this tenant.");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={styles.page}>
      <PageHeader title="Query Parameters" sessionExpired={sessionExpired} loadError={null} />

      <section style={styles.card}>
        <label style={styles.label}>Tenant</label>
        <select style={styles.input} value={tenantId} disabled={sessionExpired} onChange={(e) => setTenantId(e.target.value)}>
          {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>

        <div style={{ ...styles.cardTitle, marginTop: 18 }}>Tenant query parameters</div>
        {fields.map((field, index) => (
          <div key={`${field.field_name}-${index}`} style={styles.parameterEditor}>
            <input
              style={styles.input}
              placeholder="Parameter name"
              value={field.field_name}
              disabled={sessionExpired}
              onChange={(e) => setFields((current) => current.map((item, i) => i === index ? { ...item, field_name: e.target.value } : item))}
            />
            <input
              style={styles.input}
              placeholder="Options separated by commas"
              value={field.options.join(", ")}
              disabled={sessionExpired}
              onChange={(e) => setFields((current) => current.map((item, i) => i === index ? { ...item, options: e.target.value.split(",").map((option) => option.trim()).filter(Boolean) } : item))}
            />
            <button style={styles.dangerSmallBtn} onClick={() => setFields((current) => current.filter((_, i) => i !== index))}>Remove</button>
          </div>
        ))}
        <button style={styles.smallBtn} onClick={() => setFields((current) => [...current, { field_name: "", options: [] }])}>Add parameter</button>
        <label style={styles.label}>Question template</label>
        <textarea style={{ ...styles.input, minHeight: 70 }} value={template} disabled={sessionExpired} onChange={(e) => setTemplate(e.target.value)} placeholder="Use {parameter} placeholders in the tenant's question template" />
        <label style={styles.label}>Suggested questions, one per line</label>
        <textarea style={{ ...styles.input, minHeight: 90 }} value={suggestedQuestions.join("\n")} disabled={sessionExpired} onChange={(e) => setSuggestedQuestions(e.target.value.split("\n").map((question) => question.trim()).filter(Boolean))} placeholder="Which product line has the highest loss ratio?" />
        <button style={styles.btn} onClick={handleSave} disabled={busy || sessionExpired || !tenantId}>
          {busy ? "Saving…" : "Save query parameters"}
        </button>
        {msg && <div style={styles.msg}>{msg}</div>}
      </section>
    </div>
  );
}

// ============================================================================
// Manage Tabs — NOT YET BUILT. Placeholder so Super Admin can see this is
// coming, rather than the menu item silently not existing.
// ============================================================================
export function ManageTabsPage({ token, sessionExpired, onSessionExpired }: PageProps) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [users, setUsersList] = useState<AdminUser[]>([]);
  const [tenantId, setTenantId] = useState("");
  const [userId, setUserId] = useState("");
  const [access, setAccess] = useState<UserTabAccess | null>(null);
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchCompanies(token).then((cs) => {
      const realTenants = cs.filter((c) => c.id !== PLATFORM_TENANT_ID);
      setCompanies(realTenants);
      setTenantId((current) => current && realTenants.some((c) => c.id === current) ? current : realTenants[0]?.id || "");
    }).catch((e: ApiError) => { if (e.status === 401) onSessionExpired(); });
    fetchUsers(token).then(setUsersList).catch((e: ApiError) => { if (e.status === 401) onSessionExpired(); });
  }, [token]);

  const usersForTenant = tenantId ? users.filter((u) => u.tenant_id === tenantId) : [];
  const selectedUser = users.find((u) => u.id === userId);

  useEffect(() => {
    setUserId((current) => current && usersForTenant.some((u) => u.id === current) ? current : "");
    setAccess(null);
    setChecked({});
    setMsg(null);
  }, [tenantId, users.length]);

  useEffect(() => {
    if (!userId) { setAccess(null); setChecked({}); return; }
    setMsg(null);
    fetchUserTabAccess(token, userId).then((result) => {
      setAccess(result);
      const next: Record<string, boolean> = {};
      for (const tab of result.tabs) next[tab.code] = tab.effective;
      setChecked(next);
    }).catch((e: ApiError) => {
      if (e.status === 401) onSessionExpired();
      setAccess(null);
      setChecked({});
      setMsg(e.message);
    });
  }, [token, userId]);

  async function handleSave() {
    if (!selectedUser || !access) return;
    setBusy(true);
    setMsg(null);
    try {
      // Manage Tabs is intentionally restrictive: it can switch OFF a tab
      // already granted by the role, but cannot switch ON a capability the
      // role does not have. Role changes belong on the Users page.
      const enabledCodes = access.tabs
        .filter((tab) => tab.allowed_by_role && checked[tab.code])
        .map((tab) => tab.code);
      const saved = await setUserPermissions(token, selectedUser.id, selectedUser.tenant_id, enabledCodes);
      setAccess(saved);
      const next: Record<string, boolean> = {};
      for (const tab of saved.tabs) next[tab.code] = tab.effective;
      setChecked(next);
      setMsg(`Saved. ${selectedUser.display_name}'s role remains unchanged; these are restrictive per-user tab settings.`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={styles.page}>
      <PageHeader title="Manage Tabs" sessionExpired={sessionExpired} loadError={null} />

      <section style={styles.card}>
        <label style={styles.label}>Tenant</label>
        <select style={styles.input} value={tenantId} disabled={sessionExpired} onChange={(e) => { setTenantId(e.target.value); setUserId(""); }}>
          <option value="">Select a tenant…</option>
          {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>

        <label style={styles.label}>User</label>
        <select style={styles.input} value={userId} disabled={sessionExpired || !tenantId} onChange={(e) => setUserId(e.target.value)}>
          <option value="">{tenantId ? "Select a user…" : "Select a tenant first…"}</option>
          {usersForTenant.map((u) => <option key={u.id} value={u.id}>{u.display_name} — {u.role_name || "Role not assigned"}</option>)}
        </select>

        {userId && access && (
          <>
            <div style={{ ...styles.cardTitle, marginTop: 18 }}>Tabs this user can see</div>
            <div style={styles.hintInline}>
              Manage Tabs can only remove access already granted by the assigned role. To grant a new capability, change the user's domain role on the Users page. Data Access and Semantic Layer are Tenant Admin-only and cannot be delegated here.
            </div>
            {access.tabs.map((tab) => (
              <label key={tab.code} style={{ ...styles.checkboxRow, opacity: tab.allowed_by_role ? 1 : 0.55 }}>
                <input
                  type="checkbox"
                  checked={checked[tab.code] ?? false}
                  disabled={sessionExpired || !tab.allowed_by_role}
                  onChange={(e) => setChecked((prev) => ({ ...prev, [tab.code]: e.target.checked }))}
                />
                <span>
                  {tab.label}
                  {!tab.allowed_by_role && <span style={styles.hintInline}> — not granted by {selectedUser?.role_name || "assigned role"}</span>}
                </span>
              </label>
            ))}
            <button style={styles.btn} onClick={handleSave} disabled={busy || sessionExpired}>
              {busy ? "Saving…" : "Save tab access"}
            </button>
            {msg && <div style={styles.msg}>{msg}</div>}
          </>
        )}
        {msg && (!userId || !access) && <div style={styles.msg}>{msg}</div>}
      </section>
    </div>
  );
}

// ============================================================================
// Manage Schema & Tables — NOT YET BUILT. Placeholder.
// ============================================================================
export function ManageSchemaTablesPage({ sessionExpired }: PageProps) {
  return (
    <div style={styles.page}>
      <PageHeader title="Manage Schema & Tables" sessionExpired={sessionExpired} loadError={null} />
      <ComingSoon
        description="Browse each tenant's real Databricks schemas/tables (kept in sync automatically as new ones appear) and control which specific schema/table a user can query. If a schema or table hasn't been granted to the app's own Databricks identity yet, this will say so clearly (\u201cPlease first grant access from Databricks RBAC\u201d) rather than silently failing."
      />
    </div>
  );
}

function ComingSoon({ description }: { description: string }) {
  return (
    <div style={styles.card}>
      <div style={styles.cardTitle}>Coming soon</div>
      <div style={{ fontSize: 13.5, color: "var(--ink)", lineHeight: 1.6 }}>{description}</div>
    </div>
  );
}

function PageHeader({ title, sessionExpired, loadError }: { title: string; sessionExpired: boolean; loadError: string | null }) {
  return (
    <>
      <div style={styles.pageTitle}>{title}</div>
      {sessionExpired && (
        <div style={styles.expiredNote}>
          Your session has expired — sign in again (top right) to make changes.
        </div>
      )}
      {loadError && <div style={styles.errorNote}>{loadError}</div>}
    </>
  );
}

const styles: Record<string, React.CSSProperties> = {
  page: { maxWidth: 960, margin: "0 auto", padding: "32px 24px 60px" },
  pageTitle: { fontSize: 20, fontWeight: 700, color: "var(--ink)", marginBottom: 18 },
  expiredNote: { background: "#FFF7E6", border: "1px solid #F0C36D", borderRadius: 8, padding: "10px 14px", fontSize: 12.5, color: "#8A5A00", marginBottom: 20 },
  errorNote: { background: "var(--danger-soft)", border: "1px solid rgba(179,38,30,0.25)", borderRadius: 8, padding: "10px 14px", fontSize: 12.5, color: "var(--danger)", marginBottom: 20 },
  card: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 10, padding: 18, marginBottom: 20 },
  cardTitle: { fontSize: 11.5, fontFamily: "var(--mono)", letterSpacing: 0.5, textTransform: "uppercase", color: "var(--ink-soft)", marginBottom: 12 },
  label: { display: "block", fontSize: 12, fontWeight: 600, margin: "10px 0 5px" },
  input: { width: "100%", padding: "9px 11px", fontSize: 13.5, border: "1px solid var(--line)", borderRadius: 6, fontFamily: "var(--sans)", background: "var(--surface)", color: "var(--ink)" },
  invalidInput: { borderColor: "var(--danger)" },
  fieldError: { marginTop: 5, fontSize: 11.5, color: "var(--danger)", lineHeight: 1.35 },
  checkboxRow: { display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--ink-soft)", margin: "14px 0 8px" },
  qpGrid: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginBottom: 10 },
  parameterEditor: { display: "grid", gridTemplateColumns: "minmax(150px, 0.8fr) minmax(220px, 1.6fr) auto", gap: 8, alignItems: "center", marginBottom: 10 },
  btn: { marginTop: 14, padding: "10px 18px", background: "var(--primary)", color: "white", border: "none", borderRadius: 6, fontWeight: 600, fontSize: 13.5, cursor: "pointer" },
  msg: { marginTop: 10, fontSize: 12.5, color: "var(--accent)", lineHeight: 1.5 },
  listCard: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 10, padding: 18 },
  rowLine: { display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 13, padding: "10px 0", borderBottom: "1px solid var(--line)" },
  rowActions: { display: "flex", gap: 6, flexShrink: 0 },
  warningRow: { background: "#FFF9E8", borderRadius: 7, paddingLeft: 8, paddingRight: 8 },
  warningIcon: { color: "#B26A00", fontSize: 16, lineHeight: 1, flexShrink: 0 },
  missingDbBadge: { fontSize: 10.5, fontWeight: 700, color: "#8A5A00", background: "#FFF1C7", border: "1px solid #E9C66B", borderRadius: 999, padding: "2px 7px", textTransform: "uppercase" },
  databaseWarningText: { marginTop: 5, fontSize: 11.5, color: "#8A5A00", lineHeight: 1.45, maxWidth: 620 },
  smallBtn: { fontSize: 11.5, background: "none", border: "1px solid var(--line)", borderRadius: 6, padding: "5px 10px", cursor: "pointer", color: "var(--ink)" },
  disabledBtn: { cursor: "not-allowed", opacity: 0.45 },
  dangerSmallBtn: { fontSize: 11.5, background: "none", border: "1px solid var(--danger)", borderRadius: 6, padding: "5px 10px", cursor: "pointer", color: "var(--danger)" },
  inactiveTag: { marginLeft: 8, fontSize: 10.5, fontWeight: 700, color: "var(--danger)", textTransform: "uppercase" },
  roleTag: { marginLeft: 8, fontSize: 10.5, fontWeight: 700, color: "var(--primary)", background: "var(--primary-soft)", borderRadius: 999, padding: "2px 7px" },
  internalTag: { marginLeft: 8, fontSize: 10.5, fontWeight: 700, color: "var(--ink-soft)", textTransform: "uppercase" },
  tempPasswordNote: { marginTop: 6, fontSize: 12, color: "var(--ink-soft)" },
  code: { fontFamily: "var(--mono)", background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 4, padding: "1px 6px" },
  detailPanel: { background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, padding: 14, margin: "6px 0 14px" },
  detailSectionTitle: { fontSize: 11.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: 0.4, color: "var(--ink-soft)", marginBottom: 8 },
  hintInline: { fontWeight: 400, textTransform: "none", letterSpacing: 0, fontSize: 11.5, color: "var(--ink-soft)", marginTop: 8 },
  filterRow: { display: "flex", gap: 10, marginBottom: 16 },
  hint: { fontSize: 13, color: "var(--ink-soft)" },
  auditRow: { padding: "10px 0", borderBottom: "1px solid var(--line)" },
  auditAction: { fontSize: 13, fontFamily: "var(--mono)", fontWeight: 600 },
  auditMeta: { fontSize: 11.5, color: "var(--ink-soft)", marginTop: 2 },
};
