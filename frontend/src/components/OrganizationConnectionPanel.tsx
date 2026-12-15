import { useEffect, useState } from "react";
import { configurePersonalDatabricksPolicy, configureOrganizationGenie, fetchEngineCapabilities, getFederationProfiles, getOrganizationConnection,
  OrganizationConnectionStatus, saveOrganizationConnection, testOrganizationConnection } from "../lib/api";

export default function OrganizationConnectionPanel({ token }: { token: string }) {
  const [status, setStatus] = useState<OrganizationConnectionStatus | null>(null);
  const [host, setHost] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [pat, setPat] = useState("");
  const [authMethod, setAuthMethod] = useState<"pat" | "oauth_m2m" | "workload_identity">("oauth_m2m");
  const [profiles, setProfiles] = useState<Array<{id: string}>>([]);
  const [profileId, setProfileId] = useState("");
  const [profileError, setProfileError] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [includeGenieScope, setIncludeGenieScope] = useState(false);
  const [space, setSpace] = useState("");
  const [allowPersonal, setAllowPersonal] = useState(false);
  const [genieEnabled, setGenieEnabled] = useState(false);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setProfiles([]); setProfileId(""); setProfileError("");
    getFederationProfiles(token).then(value => { if (active) setProfiles(value.profiles); })
      .catch(() => { if (active) setProfileError("Runtime identities could not be loaded. Contact your deployment administrator."); });
    setStatus(null); setClientId(""); setClientSecret(""); setAuthMethod("oauth_m2m"); setPat(""); setSpace(""); setHost(""); setWarehouse("");
    setAllowPersonal(false); setGenieEnabled(false); setOpen(false); setInfo(""); setError("");
    getOrganizationConnection(token).then(value => {
      if (active) { setAllowPersonal(value.personal_databricks_allowed === true); setStatus(value); setGenieEnabled(Boolean(value.genie_enabled)); setAuthMethod(value.configured ? value.auth_method ?? "pat" : "oauth_m2m"); setIncludeGenieScope(Boolean(value.oauth_scopes?.includes("genie"))); }
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : "Could not load connection status"); });
    return () => { active = false; };
  }, [token]);
  function accessChanged() { window.dispatchEvent(new Event("analytix:access-changed")); }
  async function save() {
    setBusy(true); setError(""); setInfo("");
    try {
      const next = await saveOrganizationConnection(token, {
        host: host.trim(), warehouse_id: warehouse.trim(), auth_method: authMethod,
        ...(authMethod === "pat" ? { pat: pat || undefined } : authMethod === "workload_identity" ? {
          federation_profile_id: profileId, oauth_scopes: includeGenieScope ? ["sql", "genie"] : ["sql"],
        } : {
          client_id: clientId.trim() || undefined, client_secret: clientSecret || undefined,
          oauth_scopes: includeGenieScope ? ["sql", "genie"] : ["sql"],
        }), genie_enabled: false,
      });
      setStatus(next); setGenieEnabled(false); setPat(""); setClientSecret(""); setOpen(false);
      setInfo("Connection saved. Check access before onboarding data. Genie is off until you enable it below.");
      accessChanged();
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to save connection"); }
    finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setError(""); setInfo("");
    try {
      const result = await testOrganizationConnection(token);
      setInfo(`Connection check passed. ${result.discoverable_catalog_count} catalogs are accessible.`);
    } catch (e) { setError(e instanceof Error ? e.message : "Connection check failed"); }
    finally { setBusy(false); }
  }
  async function savePersonalPolicy() {
    setBusy(true); setError(""); setInfo("");
    try {
      const result = await configurePersonalDatabricksPolicy(token, allowPersonal);
      setAllowPersonal(result.personal_databricks_allowed);
      setInfo(result.personal_databricks_allowed
        ? "Personal Databricks connections allowed. Existing saved connections may now be used by Analytix AI. Genie continues to use the company identity."
        : "Personal Databricks connections disabled. New requests use the company connection. Previously saved credentials remain stored until removed.");
      accessChanged();
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to save personal connection policy"); }
    finally { setBusy(false); }
  }
  async function saveGenie() {
    setBusy(true); setError(""); setInfo("");
    try {
      const next = await configureOrganizationGenie(token, genieEnabled, space.trim() || undefined);
      setStatus(next); setSpace(""); accessChanged();
      if (!genieEnabled) { setInfo("Genie disabled. Analytix AI continues to use its existing analysis path."); return; }
      const capability = await fetchEngineCapabilities(token);
      setInfo(capability.genie.available
        ? "Genie enabled and Space access check passed for the organization identity. Every query rechecks access."
        : "Setting saved, but Genie access is not available. Check the active source, Space permissions and your Genie permission.");
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to update Genie access"); }
    finally { setBusy(false); }
  }
  const input: React.CSSProperties = { padding: "10px 12px", border: "1px solid var(--line)", borderRadius: 8,
    width: "100%", boxSizing: "border-box", font: "inherit", marginTop: 6, background: "var(--surface)", color: "var(--ink)" };
  const button: React.CSSProperties = { padding: "10px 15px", border: "1px solid var(--line)", borderRadius: 8,
    font: "inherit", fontWeight: 600, cursor: "pointer", background: "var(--surface)", color: "var(--ink)" };
  return <section style={{ background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 12,
    padding: 22, marginBottom: 20 }} aria-label="Company data connection">
    <h3 style={{ margin: "0 0 9px", fontSize: 19 }}>Company data connection</h3>
    <p style={{ color: "var(--ink-soft)" }}>Customer Tenant Admins configure the company connection here. Databricks Genie is optional; Analytix AI operates independently.</p>
    <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
      <strong>Status: {status === null ? "Loading / unavailable" : status.configured ? "Configured" : "Not configured"}</strong>
      <button style={button} type="button" disabled={busy || status === null}
        onClick={() => { setOpen(!open); setPat(""); setClientSecret(""); }}>{open ? "Cancel" : status?.configured ? "Change connection" : "Set up Databricks"}</button>
      <button style={button} type="button" disabled={busy || !status?.configured} onClick={() => void test()}>Check connection</button>
    </div>
    {open && <form onSubmit={e => { e.preventDefault(); void save(); }} style={{ display: "grid", gap: 15, marginTop: 18, maxWidth: 640 }}>
      <label>Databricks workspace address<input style={input} required value={host} onChange={e => setHost(e.target.value)} autoComplete="off" /></label>
      <label>SQL warehouse ID<input style={input} required value={warehouse} onChange={e => setWarehouse(e.target.value)} autoComplete="off" /></label>
      <label>Authentication method<select style={input} value={authMethod} onChange={e => {
        setAuthMethod(e.target.value as "pat" | "oauth_m2m" | "workload_identity"); setPat(""); setClientSecret(""); setClientId("");
      }}><option value="oauth_m2m">Service principal OAuth (Databricks)</option><option value="pat">PAT (legacy)</option><option value="workload_identity" disabled={profiles.length === 0}>Workload identity (secretless)</option></select></label>
      {authMethod === "pat" ? <label>Company access token {status?.credential_configured ? "(leave blank to retain)" : "(required)"}
        <input style={input} type="password" required={!status?.credential_configured || status.auth_method !== "pat"} value={pat}
          onChange={e => setPat(e.target.value)} autoComplete="new-password" /></label> : authMethod === "workload_identity" ? <>
        <label>Provisioned runtime identity<select style={input} required value={profileId} onChange={e => setProfileId(e.target.value)}>
          <option value="">Choose an identity</option>{profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.id}</option>)}
        </select></label>
        <label><input type="checkbox" checked={includeGenieScope} onChange={e => setIncludeGenieScope(e.target.checked)} /> Include Genie API scope as well as SQL</label>
        <small>The deployment administrator provisions the runtime identity and the customer approves its Databricks trust policy. No customer secret is entered here.</small>
      </> : <>
        <label>Databricks service principal client ID {status?.auth_method === "oauth_m2m" && status.client_id_configured ? "(leave blank to retain)" : "(required)"}
          <input style={input} required={!(status?.auth_method === "oauth_m2m" && status.client_id_configured)} value={clientId} onChange={e => setClientId(e.target.value)} autoComplete="off" /></label>
        <label>Databricks OAuth client secret {status?.auth_method === "oauth_m2m" && status.credential_configured ? "(leave blank to retain for the same identity/workspace)" : "(required)"}
          <input style={input} type="password" required={!(status?.auth_method === "oauth_m2m" && status.credential_configured)} value={clientSecret} onChange={e => setClientSecret(e.target.value)} autoComplete="new-password" /></label>
        <label><input type="checkbox" checked={includeGenieScope} onChange={e => setIncludeGenieScope(e.target.checked)} /> Include Genie API scope as well as SQL</label>
      </>}
      {profileError && <small role="status">{profileError}</small>}
      {authMethod !== "workload_identity" && <small style={{ color: "var(--ink-soft)" }}>Use a Databricks-issued OAuth secret, not a Microsoft Entra application secret. OAuth still stores a client secret through the configured secret store; it is not secretless federation. No stored secret is displayed. A workspace or identity change requires a new credential.</small>}
      <button style={button} type="submit" disabled={busy || !host.trim() || !warehouse.trim()}>Save company connection</button>
    </form>}
    {status?.configured && <form onSubmit={e => { e.preventDefault(); void savePersonalPolicy(); }}
      style={{ borderTop: "1px solid var(--line)", marginTop: 20, paddingTop: 16, display: "grid", gap: 12, maxWidth: 640 }}>
      <h4 style={{ margin: 0 }}>Personal connection policy</h4>
      <label><input type="checkbox" checked={allowPersonal} disabled={busy} onChange={e => setAllowPersonal(e.target.checked)} /> Allow personal Databricks connections for Analytix AI</label>
      <small>Off by default. Enable only if your organization approves users connecting to their own workspaces. This does not change Genie access or delete stored credentials. Requests already running are not cancelled.</small>
      <button style={button} type="submit" disabled={busy}>Save personal connection policy</button>
    </form>}
    {status?.configured && <form onSubmit={e => { e.preventDefault(); void saveGenie(); }}
      style={{ borderTop: "1px solid var(--line)", marginTop: 20, paddingTop: 16, display: "grid", gap: 12, maxWidth: 640 }}>
      <h4 style={{ margin: 0 }}>Optional Databricks Genie</h4>
      <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <input type="checkbox" checked={genieEnabled} disabled={busy} onChange={e => setGenieEnabled(e.target.checked)} />
        Enable Genie for users with Genie permission
      </label>
      {genieEnabled && <label>Approved Genie Space ID {status.genie_configured ? "(leave blank to retain)" : "(required)"}
        <input style={input} value={space} required={!status.genie_configured} onChange={e => setSpace(e.target.value)} autoComplete="off" />
      </label>}
      <small style={{ color: "var(--ink-soft)" }}>Enable only after approving the Space and its data access for the intended audience. Genie runs with the company connection identity. Analytix row rules are not translated into Genie Space permissions. A Space access check does not guarantee every query will succeed.</small>
      <button style={button} type="submit" disabled={busy || (genieEnabled && !space.trim() && !status.genie_configured)}>Save Genie setting</button>
    </form>}
    {info && <p role="status" style={{ color: "var(--ink)" }}>{info}</p>}
    {error && <p role="alert" style={{ color: "var(--danger)" }}>{error}</p>}
  </section>;
}
