import OrganizationConnectionPanel from "../components/OrganizationConnectionPanel";
import { useEffect, useMemo, useState } from "react";
import {
  addRoleDataGrant,
  addUserDataOverride,
  ApiError,
  DataAccessOperation,
  DataAccessResourceType,
  deleteRoleDataGrant,
  deleteUserDataOverride,
  fetchDataAccessOverview,
  fetchDataAccessReadiness,
  setDataAccessEnforcement,
  testDataAccess,
} from "../lib/api";

interface Props { token: string }

type Overview = {
  enforcement_mode: "permissive" | "strict" | "unavailable";
  roles: Array<{ id: string; name: string }>;
  users: Array<{ id: string; display_name: string; email: string; is_active: boolean }>;
  resources: {
    sources: any[];
    tables: any[];
    columns: any[];
    metrics: any[];
    dimensions: any[];
  };
  role_grants: any[];
  user_overrides: any[];
};

const RESOURCE_TYPES: Array<{ value: DataAccessResourceType; label: string }> = [
  { value: "all", label: "All governed data" },
  { value: "source", label: "Data source" },
  { value: "table", label: "Dataset / Table" },
  { value: "column", label: "Column" },
  { value: "metric", label: "Metric" },
  { value: "dimension", label: "Dimension" },
];

function errorMessage(e: unknown) {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return "Something went wrong.";
}

export function AccessPolicyNotice({ mode }: { mode: Overview["enforcement_mode"] | undefined }) {
  if (mode === "unavailable") {
    return <div role="alert" style={styles.error}>
      Data access settings are missing or invalid. Access checks cannot be verified.
      Review your grants, then choose a mode in Advanced security settings.
    </div>;
  }
  if (mode === "permissive") {
    return <div role="alert" style={styles.error}>
      Permissive mode can allow access to data that has not been assigned. Review
      your grants and strict-mode readiness in Advanced security settings.
    </div>;
  }
  return null;
}

export default function DataAccessPage({ token }: Props) {
  const [activeStep, setActiveStep] = useState<"roles" | "users" | "test" | "review">("roles");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [confirmWideGrant, setConfirmWideGrant] = useState(false);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [readiness, setReadiness] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [quickRole,setQuickRole] = useState("");
  const [quickSchema,setQuickSchema] = useState("");
  const [quickExport,setQuickExport] = useState(false);
  const [roleId, setRoleId] = useState("");
  const [roleResourceType, setRoleResourceType] = useState<DataAccessResourceType>("table");
  const [roleResourceId, setRoleResourceId] = useState("");
  const [roleQuery, setRoleQuery] = useState(true);
  const [roleDetail, setRoleDetail] = useState(false);
  const [roleExport, setRoleExport] = useState(false);

  const [userId, setUserId] = useState("");
  const [effect, setEffect] = useState<"allow" | "deny">("deny");
  const [userResourceType, setUserResourceType] = useState<DataAccessResourceType>("table");
  const [userResourceId, setUserResourceId] = useState("");
  const [userQuery, setUserQuery] = useState(true);
  const [userDetail, setUserDetail] = useState(false);
  const [userExport, setUserExport] = useState(false);

  const [testUserId, setTestUserId] = useState("");
  const [testResourceType, setTestResourceType] = useState<DataAccessResourceType>("table");
  const [testResourceId, setTestResourceId] = useState("");
  const [testOperation, setTestOperation] = useState<DataAccessOperation>("query");
  const [testResult, setTestResult] = useState<any>(null);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [o, r] = await Promise.all([
        fetchDataAccessOverview(token),
        fetchDataAccessReadiness(token).catch(() => null),
      ]);
      setOverview(o);
      setReadiness(r);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(); }, [token]);

  const resourceOptions = useMemo(() => {
    if (!overview) return [] as Array<{ id: string; label: string }>;
    const r = overview.resources;
    switch (roleResourceType) {
      case "source": return r.sources.map((x) => ({ id: String(x.id), label: `${x.provider ?? "source"} · ${x.catalog_name ?? ""}.${x.schema_name ?? ""}` }));
      case "table": return r.tables.map((x) => ({ id: String(x.id), label: x.semantic_name || x.pseudo_name || String(x.id) }));
      case "column": return r.columns.map((x) => ({ id: String(x.id), label: `${x.table_name ?? "table"}.${x.semantic_name || x.pseudo_name || x.id}` }));
      case "metric": return r.metrics.map((x) => ({ id: String(x.id), label: x.display_name || x.metric_key || String(x.id) }));
      case "dimension": return r.dimensions.map((x) => ({ id: String(x.id), label: x.display_name || x.dimension_key || String(x.id) }));
      default: return [];
    }
  }, [overview, roleResourceType]);

  const userResourceOptions = useMemo(() => {
    if (!overview) return [] as Array<{ id: string; label: string }>;
    const r = overview.resources;
    switch (userResourceType) {
      case "source": return r.sources.map((x) => ({ id: String(x.id), label: `${x.provider ?? "source"} · ${x.catalog_name ?? ""}.${x.schema_name ?? ""}` }));
      case "table": return r.tables.map((x) => ({ id: String(x.id), label: x.semantic_name || x.pseudo_name || String(x.id) }));
      case "column": return r.columns.map((x) => ({ id: String(x.id), label: `${x.table_name ?? "table"}.${x.semantic_name || x.pseudo_name || x.id}` }));
      case "metric": return r.metrics.map((x) => ({ id: String(x.id), label: x.display_name || x.metric_key || String(x.id) }));
      case "dimension": return r.dimensions.map((x) => ({ id: String(x.id), label: x.display_name || x.dimension_key || String(x.id) }));
      default: return [];
    }
  }, [overview, userResourceType]);

  const testOptions = useMemo(() => {
    if (!overview) return [] as Array<{ id: string; label: string }>;
    const r = overview.resources;
    switch (testResourceType) {
      case "source": return r.sources.map((x) => ({ id: String(x.id), label: `${x.provider ?? "source"} · ${x.catalog_name ?? ""}.${x.schema_name ?? ""}` }));
      case "table": return r.tables.map((x) => ({ id: String(x.id), label: x.semantic_name || x.pseudo_name || String(x.id) }));
      case "column": return r.columns.map((x) => ({ id: String(x.id), label: `${x.table_name ?? "table"}.${x.semantic_name || x.pseudo_name || x.id}` }));
      case "metric": return r.metrics.map((x) => ({ id: String(x.id), label: x.display_name || x.metric_key || String(x.id) }));
      case "dimension": return r.dimensions.map((x) => ({ id: String(x.id), label: x.display_name || x.dimension_key || String(x.id) }));
      default: return [];
    }
  }, [overview, testResourceType]);

  async function changeMode(mode: "permissive" | "strict") {
    setBusy(true); setMessage(null); setError(null);
    try {
      await setDataAccessEnforcement(token, mode);
      setMessage(`Enforcement mode changed to ${mode}.`);
      await load();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  async function createRoleGrant() {
    if (!roleId) return setError("Select a role.");
    if (roleResourceType === "all" && !confirmWideGrant) return setError("Confirm the tenant-wide grant before saving.");
    if (roleResourceType !== "all" && !roleResourceId) return setError("Select a resource.");
    setBusy(true); setMessage(null); setError(null);
    try {
      await addRoleDataGrant(token, {
        role_id: roleId,
        resource_type: roleResourceType,
        resource_id: roleResourceType === "all" ? null : roleResourceId,
        can_query: roleQuery,
        can_view_detail: roleDetail,
        can_export: roleExport,
      });
      setConfirmWideGrant(false);
      setMessage("Role data access rule added. Use Test access to confirm effective permissions.");
      await load();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  async function createUserOverride() {
    if (!userId) return setError("Select a user.");
    if (userResourceType !== "all" && !userResourceId) return setError("Select a resource.");
    setBusy(true); setMessage(null); setError(null);
    try {
      await addUserDataOverride(token, {
        user_id: userId,
        effect,
        resource_type: userResourceType,
        resource_id: userResourceType === "all" ? null : userResourceId,
        can_query: userQuery,
        can_view_detail: userDetail,
        can_export: userExport,
      });
      setMessage("User data access override added.");
      await load();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  async function removeRoleGrant(id: string) {
    setBusy(true); setError(null);
    try { await deleteRoleDataGrant(token, id); await load(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  async function removeUserOverride(id: string) {
    setBusy(true); setError(null);
    try { await deleteUserDataOverride(token, id); await load(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  async function runAccessTest() {
    if (!testUserId || testResourceType === "all" || !testResourceId) {
      return setError("Select a user and a specific resource for the access test.");
    }
    setBusy(true); setError(null); setTestResult(null);
    try {
      setTestResult(await testDataAccess(token, {
        user_id: testUserId,
        resource_type: testResourceType,
        resource_id: testResourceId,
        operation: testOperation,
      }));
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  function resourceName(item: any) {
    const id = item.source_id || item.table_id || item.column_id || item.metric_id || item.dimension_id;
    if (!id) return "All governed data";
    const all = [
      ...(overview?.resources.sources ?? []),
      ...(overview?.resources.tables ?? []),
      ...(overview?.resources.columns ?? []),
      ...(overview?.resources.metrics ?? []),
      ...(overview?.resources.dimensions ?? []),
    ];
    const x = all.find((v: any) => String(v.id) === String(id));
    return x?.display_name || x?.semantic_name || x?.pseudo_name || x?.source_key || String(id);
  }

  async function assignSchema() {
    if (!quickRole || !quickSchema) { setError("Select a role and a ready schema."); return; }
    setBusy(true);setError(null);
    try {
      await addRoleDataGrant(token, {role_id:quickRole,resource_type:"source",resource_id:quickSchema,can_query:true,can_view_detail:false,can_export:quickExport});
      setMessage("Schema access assigned. Test effective access and confirm Databricks privileges before use.");
      await load();
    } catch(e){setError(errorMessage(e));}finally{setBusy(false);}
  }

  if (loading && !overview) return <div style={styles.page}>Loading Data Access…</div>;

  return (
    <div style={styles.page}>
      <div style={styles.headerRow}>
        <div>
          <h1 style={styles.title}>Data Access</h1>
          <div style={styles.sub}>Tenant Admin control for governed role- and user-level data authorization.</div>
        </div>
        <button style={styles.secondaryBtn} onClick={load} disabled={busy}>Refresh</button>
      </div>

      <OrganizationConnectionPanel token={token} />
      {error && <div style={styles.error}>{error}</div>}
      {message && <div style={styles.success}>{message}</div>}
      <AccessPolicyNotice mode={overview?.enforcement_mode} />

      <div style={styles.guide}>
        <b>Who can use which data?</b><div>Choose a role or employee, assign registered data resources, then test the result. Catalog discovery is not the same as granting access; Databricks privileges still apply.</div>
      </div>
      <section style={styles.card} aria-label="Quick schema access setup">
        <div style={styles.cardTitle}>Quick setup — Give a team access to a schema</div>
        <div style={styles.help}>Choose a role and a discovered, ready schema. This applies only to datasets onboarded through the tenant's shared connection.</div>
        <label style={styles.label}>1. Team role</label>
        <select style={styles.input} value={quickRole} onChange={e=>setQuickRole(e.target.value)}>
          <option value="">Choose role...</option>
          {(overview?.roles??[]).map(r=><option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
        <label style={styles.label}>2. Allowed schema</label>
        <select style={styles.input} value={quickSchema} onChange={e=>setQuickSchema(e.target.value)}>
          <option value="">Choose a ready schema...</option>
          {(overview?.resources.sources??[]).filter((x:any)=>x.source_key==="shared" && x.status==="ready").map((x:any)=><option key={x.id} value={String(x.id)}>{x.catalog_name}.{x.schema_name}</option>)}
        </select>
        <label style={{...styles.label,display:"flex",gap:8,alignItems:"center"}}>
          <input type="checkbox" checked={quickExport} onChange={e=>setQuickExport(e.target.checked)}/> Also allow export of permitted data
        </label>
        <button type="button" style={styles.primaryBtn} disabled={busy||!quickRole||!quickSchema} onClick={()=>void assignSchema()}>Assign schema access</button>
        <div style={styles.help}>Use the Test access tab afterward. Existing user-level Deny rules and Databricks permissions still apply. Strict-mode readiness must be checked before enabling strict enforcement.</div>
      </section>
      <div style={styles.steps} role="tablist" aria-label="Data Access setup steps">
        {([['roles','1 · Roles'],['users','2 · Employees'],['test','3 · Test access'],['review','4 · Review rules']] as const).map(([id,label]) => <button key={id} role="tab" aria-selected={activeStep===id} style={activeStep===id?styles.activeStep:styles.step} onClick={()=>setActiveStep(id)}>{label}</button>)}
      </div>
      <button style={styles.secondaryBtn} onClick={()=>setShowAdvanced(!showAdvanced)} aria-expanded={showAdvanced}>{showAdvanced?'Hide advanced security settings':'Advanced security settings'}</button>
      {showAdvanced && <section style={styles.card}>
        <div style={styles.cardTitle}>Enforcement</div>
        <div style={styles.rowWrap}>
          <div><b>Current mode:</b> {overview?.enforcement_mode ?? "—"}</div>
          <button style={styles.secondaryBtn} disabled={busy || overview?.enforcement_mode === "permissive"} onClick={() => changeMode("permissive")}>Permissive</button>
          <button style={styles.primaryBtn} disabled={busy || overview?.enforcement_mode === "strict"} onClick={() => changeMode("strict")}>Strict</button>
        </div>
        {readiness && (
          <div style={styles.readiness}>
            Strict-mode readiness: <b>{readiness.ready_for_strict ? "Ready" : "Not ready"}</b>
          </div>
        )}
      </section>}

      <div style={{display: activeStep === "roles" ? "block" : "none"}}>
        <section style={styles.card}>
          <div style={styles.cardTitle}>1. Assign access to a role</div>
          <div style={styles.help}>Choose a role and a specific registered resource. Start with a table or source; avoid unrestricted access.</div>
          <label style={styles.label}>Role</label>
          <select style={styles.input} value={roleId} onChange={(e) => setRoleId(e.target.value)}>
            <option value="">Select role…</option>
            {(overview?.roles ?? []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
          <label style={styles.label}>Resource type</label>
          <select style={styles.input} value={roleResourceType} onChange={(e) => { setRoleResourceType(e.target.value as DataAccessResourceType); setRoleResourceId(""); }}>
            {RESOURCE_TYPES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
          {roleResourceType !== "all" && <>
            <label style={styles.label}>Resource</label>
            <select style={styles.input} value={roleResourceId} onChange={(e) => setRoleResourceId(e.target.value)}>
              <option value="">Select resource…</option>
              {resourceOptions.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
            </select>
          </>}
          <div style={styles.checks}>
            <label><input type="checkbox" checked={roleQuery} onChange={(e) => setRoleQuery(e.target.checked)} /> Query</label>
            <label><input type="checkbox" checked={roleDetail} onChange={(e) => setRoleDetail(e.target.checked)} /> Detail</label>
            <label><input type="checkbox" checked={roleExport} onChange={(e) => setRoleExport(e.target.checked)} /> Export</label>
          </div>
          {roleResourceType === "all" && <label style={styles.checks}><input type="checkbox" checked={confirmWideGrant} onChange={e=>setConfirmWideGrant(e.target.checked)}/> I understand this grants access to all governed resources in this tenant.</label>}
          <button style={styles.primaryBtn} onClick={createRoleGrant} disabled={busy}>Save role permission</button>
        </section>

      </div>
      <div style={{display: activeStep === "users" ? "block" : "none"}}>
        <section style={styles.card}>
          <div style={styles.cardTitle}>2. Employee-specific exception</div>
          <div style={styles.help}>Use when one employee needs an explicit exception to their role. Deny is the safer default.</div>
          <label style={styles.label}>User</label>
          <select style={styles.input} value={userId} onChange={(e) => setUserId(e.target.value)}>
            <option value="">Select user…</option>
            {(overview?.users ?? []).filter((u) => u.is_active).map((u) => <option key={u.id} value={u.id}>{u.display_name} · {u.email}</option>)}
          </select>
          <label style={styles.label}>Effect</label>
          <select style={styles.input} value={effect} onChange={(e) => setEffect(e.target.value as "allow" | "deny")}>
            <option value="deny">Deny</option><option value="allow">Allow</option>
          </select>
          <label style={styles.label}>Resource type</label>
          <select style={styles.input} value={userResourceType} onChange={(e) => { setUserResourceType(e.target.value as DataAccessResourceType); setUserResourceId(""); }}>
            {RESOURCE_TYPES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
          {userResourceType !== "all" && <>
            <label style={styles.label}>Resource</label>
            <select style={styles.input} value={userResourceId} onChange={(e) => setUserResourceId(e.target.value)}>
              <option value="">Select resource…</option>
              {userResourceOptions.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
            </select>
          </>}
          <div style={styles.checks}>
            <label><input type="checkbox" checked={userQuery} onChange={(e) => setUserQuery(e.target.checked)} /> Query</label>
            <label><input type="checkbox" checked={userDetail} onChange={(e) => setUserDetail(e.target.checked)} /> Detail</label>
            <label><input type="checkbox" checked={userExport} onChange={(e) => setUserExport(e.target.checked)} /> Export</label>
          </div>
          <button style={styles.primaryBtn} onClick={createUserOverride} disabled={busy}>Save employee exception</button>
        </section>
      </div>

      <div style={{display: activeStep === "test" ? "block" : "none"}}><section style={styles.card}>
        <div style={styles.cardTitle}>3. Test effective permission</div>
        <div style={styles.help}>Simulate an operation for a selected employee before considering access configured.</div>
        <div style={styles.testGrid}>
          <select style={styles.input} value={testUserId} onChange={(e) => setTestUserId(e.target.value)}>
            <option value="">Select user…</option>
            {(overview?.users ?? []).filter((u) => u.is_active).map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}
          </select>
          <select style={styles.input} value={testResourceType} onChange={(e) => { setTestResourceType(e.target.value as DataAccessResourceType); setTestResourceId(""); }}>
            {RESOURCE_TYPES.filter((r) => r.value !== "all").map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
          <select style={styles.input} value={testResourceId} onChange={(e) => setTestResourceId(e.target.value)}>
            <option value="">Select resource…</option>
            {testOptions.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
          </select>
          <select style={styles.input} value={testOperation} onChange={(e) => setTestOperation(e.target.value as DataAccessOperation)}>
            <option value="query">Query</option><option value="detail">Detail</option><option value="export">Export</option>
          </select>
        </div>
        <button style={styles.secondaryBtn} onClick={runAccessTest} disabled={busy}>Test effective access</button>
        {testResult && <pre style={styles.pre}>{JSON.stringify(testResult, null, 2)}</pre>}
      </section></div>

      <div style={{display: activeStep === "review" ? "grid" : "none",gridTemplateColumns:"repeat(auto-fit,minmax(320px,1fr))",gap:16}}>
        <section style={styles.card}>
          <div style={styles.cardTitle}>4. Active role rules</div>
          {(overview?.role_grants ?? []).length === 0 ? <div style={styles.empty}>No role rules configured.</div> :
            (overview?.role_grants ?? []).map((g) => <div key={g.id} style={styles.ruleRow}>
              <div><b>{g.role_name}</b><div style={styles.meta}>{g.resource_type}: {resourceName(g)} · Q:{g.can_query ? "Y" : "N"} D:{g.can_view_detail ? "Y" : "N"} E:{g.can_export ? "Y" : "N"}</div></div>
              <button style={styles.deleteBtn} disabled={busy} onClick={() => removeRoleGrant(String(g.id))}>Remove</button>
            </div>)}
        </section>

        <section style={styles.card}>
          <div style={styles.cardTitle}>Active user overrides</div>
          {(overview?.user_overrides ?? []).length === 0 ? <div style={styles.empty}>No user overrides configured.</div> :
            (overview?.user_overrides ?? []).map((g) => <div key={g.id} style={styles.ruleRow}>
              <div><b>{g.display_name}</b> · {String(g.effect).toUpperCase()}<div style={styles.meta}>{g.resource_type}: {resourceName(g)}</div></div>
              <button style={styles.deleteBtn} disabled={busy} onClick={() => removeUserOverride(String(g.id))}>Remove</button>
            </div>)}
        </section>
      </div>
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  help: { color: "var(--ink-soft)",fontSize:13,marginBottom:12,lineHeight:1.5 },
  guide: { background:"var(--surface-2)",border:"1px solid var(--line)",padding:18,borderRadius:12,marginBottom:16,lineHeight:1.6 },
  steps: { display:"flex",flexWrap:"wrap",gap:8,margin:"16px 0" },
  step:{padding:"10px 14px",borderRadius:9,border:"1px solid var(--line)",background:"var(--surface)",color:"var(--ink)",cursor:"pointer"},
  activeStep:{padding:"10px 14px",borderRadius:9,border:"1px solid var(--primary)",background:"var(--primary)",color:"#fff",cursor:"pointer"},
  page: { maxWidth: 1180, width: "100%", margin: "0 auto", padding: "28px 24px 60px", color: "var(--ink)" },
  headerRow: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, marginBottom: 18 },
  title: { margin: 0, fontSize: 24, fontWeight: 750 },
  sub: { marginTop: 5, color: "var(--ink-soft)", fontSize: 13 },
  twoCol: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))", gap: 16 },
  card: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 12, padding: 18, marginBottom: 16 },
  cardTitle: { fontWeight: 750, fontSize: 14, marginBottom: 12 },
  label: { display: "block", fontSize: 12, fontWeight: 650, margin: "10px 0 5px", color: "var(--ink-soft)" },
  input: { width: "100%", boxSizing: "border-box", padding: "9px 10px", borderRadius: 7, border: "1px solid var(--line)", background: "var(--surface)", color: "var(--ink)" },
  checks: { display: "flex", flexWrap: "wrap", gap: 16, margin: "14px 0", fontSize: 13 },
  rowWrap: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 },
  readiness: { marginTop: 12, fontSize: 12.5, color: "var(--ink-soft)" },
  primaryBtn: { border: 0, borderRadius: 7, padding: "9px 14px", fontWeight: 700, cursor: "pointer", background: "var(--primary)", color: "white" },
  secondaryBtn: { border: "1px solid var(--line)", borderRadius: 7, padding: "9px 14px", fontWeight: 650, cursor: "pointer", background: "var(--surface)", color: "var(--ink)" },
  deleteBtn: { border: "1px solid var(--danger)", borderRadius: 6, padding: "6px 10px", cursor: "pointer", background: "transparent", color: "var(--danger)", flexShrink: 0 },
  ruleRow: { display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center", padding: "10px 0", borderBottom: "1px solid var(--line)", fontSize: 13 },
  meta: { color: "var(--ink-soft)", fontSize: 11.5, marginTop: 3 },
  empty: { color: "var(--ink-soft)", fontSize: 13 },
  error: { padding: "10px 12px", borderRadius: 8, marginBottom: 14, background: "var(--danger-soft)", color: "var(--danger)", border: "1px solid rgba(179,38,30,.25)" },
  success: { padding: "10px 12px", borderRadius: 8, marginBottom: 14, background: "rgba(28,124,84,.08)", color: "var(--accent)" },
  testGrid: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 10, marginBottom: 12 },
  pre: { marginTop: 12, padding: 12, borderRadius: 8, overflowX: "auto", background: "var(--paper)", border: "1px solid var(--line)", fontSize: 11.5 },
};
