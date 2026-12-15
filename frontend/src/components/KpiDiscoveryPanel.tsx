import { useEffect, useState } from "react";

const API = "http://127.0.0.1:8000";
type Candidate = { key:string; name:string; formula_description:string; review_warning:string; candidate_fields:Record<string,{catalog:string; schema:string; table:string; column:string}>; publishable:boolean };
export default function KpiDiscoveryPanel({ token }: { token:string }) {
  const [items,setItems] = useState<Candidate[]>([]);
  const [busy,setBusy] = useState(false);
  const [catalogs,setCatalogs] = useState<string[]>([]);
  const [catalog,setCatalog] = useState("");
  const [schemaNames,setSchemaNames] = useState<string[]>([]);
  const [scopes,setScopes] = useState<Array<{catalog:string;schema_name:string}>>([]);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const [notes,setNotes] = useState<Record<string,string>>({});
  const [submitted,setSubmitted] = useState<Record<string,string>>({});
  const [certs,setCerts] = useState<Array<{proposal_key:string;version:number;status:string;mapping_sha256:string}>>([]);
  const [validation,setValidation] = useState<Record<string,any>>({});
  const [confirms,setConfirms] = useState<Record<string,Record<string,boolean>>>({});
  const [decisionNotes,setDecisionNotes] = useState<Record<string,string>>({});
  async function loadApprovals(){
    const r=await fetch(`${API}/kpi-discovery/certifications`,{headers:{Authorization:`Bearer ${token}`}});
    if(!r.ok)throw new Error(`Approved measures unavailable (${r.status}); run tenant migration first`);
    const j=await r.json();setCerts(j.certifications||[]);
  }
  async function openValidation(key:string){
    setError("");try{
      const r=await fetch(`${API}/kpi-discovery/validation/${encodeURIComponent(key)}`,{headers:{Authorization:`Bearer ${token}`}});
      if(!r.ok)throw new Error(`Validation details unavailable (${r.status})`);
      const data=await r.json();setValidation(v=>({...v,[key]:data}));
    }catch(e){setError(String(e));}
  }
  async function decide(key:string,decision:"certify"|"request_changes"|"reject"){
    setBusy(true);setError("");try{
      const flags=confirms[key]||{};
      const r=await fetch(`${API}/kpi-discovery/validation/${encodeURIComponent(key)}/decision`,{
        method:"POST",headers:{Authorization:`Bearer ${token}`,"Content-Type":"application/json"},
        body:JSON.stringify({decision,notes:decisionNotes[key]||"",
          confirmed_population_period:!!flags.confirmed_population_period,
          confirmed_join_grain:!!flags.confirmed_join_grain,
          confirmed_units:!!flags.confirmed_units,
          confirmed_reconciliation:!!flags.confirmed_reconciliation})
      });
      if(!r.ok){const j=await r.json().catch(()=>({}));throw new Error(j.detail||`Decision failed (${r.status})`);}
      setNotice(`Decision saved: ${decision}. Approved metrics are in the tenant registry, but not yet enforced by Ask AI / Genie.`);
      await loadApprovals();
    }catch(e){setError(String(e));}finally{setBusy(false);}
  }
  async function revoke(key:string){
    const reason=decisionNotes[key]||"";if(reason.trim().length<12){setError("Enter a revocation reason (12+ characters) in the decision notes field.");return;}
    setBusy(true);setError("");try{
      const r=await fetch(`${API}/kpi-discovery/certifications/${encodeURIComponent(key)}/revoke`,{
        method:"POST",headers:{Authorization:`Bearer ${token}`,"Content-Type":"application/json"},body:JSON.stringify({reason})});
      if(!r.ok)throw new Error(`Revocation failed (${r.status})`);
      setNotice("Approval removed.");await loadApprovals();
    }catch(e){setError(String(e));}finally{setBusy(false);}
  }
  async function getDiscover(path:string) {
    const r=await fetch(`${API}/metadata/managed-${path}`,{headers:{Authorization:`Bearer ${token}`}});
    if(!r.ok) throw new Error(`Discovery failed (${r.status})`);
    const j=await r.json();
    return ((j.catalogs||j.schemas||[]) as string[]);
  }
  async function discoverCatalogs(){ try {setCatalogs(await getDiscover("catalogs"));}catch(e){setError(String(e));} }
  async function discoverSchemas(c:string){setCatalog(c);setSchemaNames([]);if(!c)return;try{setSchemaNames(await getDiscover(`schemas?catalog=${encodeURIComponent(c)}`));}catch(e){setError(String(e));}}
  async function onboard(){
    if(scopes.length===0)return;setBusy(true);setError("");
    try {
      const r=await fetch(`${API}/metadata/onboard-selected`,{method:"POST",headers:{Authorization:`Bearer ${token}`,"Content-Type":"application/json"},body:JSON.stringify({selections:scopes})});
      if(!r.ok)throw new Error(`Onboarding failed (${r.status})`);
      const j=await r.json();setNotice(`${(j.results||[]).filter((x:{status:string})=>x.status==='ready').length} of ${scopes.length} schemas onboarded. Review failed scopes before using candidates.`);
      await load();
    }catch(e){setError(String(e));}finally{setBusy(false);}
  }
  async function load() {
    setBusy(true);setError("");
    try {
      const res=await fetch(`${API}/kpi-discovery/suggestions`,{headers:{Authorization:`Bearer ${token}`}});
      if(!res.ok)throw new Error(`KPI discovery failed (${res.status})`);
      const body=await res.json();setItems(body.suggestions || []);setNotice(body.message || ""); await loadApprovals();
    }catch(e){setError(e instanceof Error?e.message:"Unable to load candidates");}
    finally{setBusy(false);}
  }
  useEffect(()=>{void load();},[token]);
  async function review(key:string, decision:"accept_for_validation"|"reject") {
    if((notes[key]||"").trim().length<8) {setError("Please enter a review note of at least 8 characters.");return;}
    setBusy(true);setError("");
    try{
      const res=await fetch(`${API}/kpi-discovery/suggestions/${encodeURIComponent(key)}/review`,{
        method:"POST",headers:{Authorization:`Bearer ${token}`,"Content-Type":"application/json"},
        body:JSON.stringify({decision,notes:notes[key]})
      });
      if(!res.ok) throw new Error(`Review could not be saved (${res.status})`);
      setSubmitted(p=>({...p,[key]:decision}));
      setNotice("Review recorded. Candidate is not yet published; independent metric validation is still required.");
    }catch(e){setError(e instanceof Error?e.message:"Unable to save review");}
    finally{setBusy(false);}
  }
  return <section style={{padding:22,marginBottom:20,border:"1px solid #d6deed",borderRadius:14,background:"#fff",boxShadow:"0 2px 12px rgba(18,34,69,.04)"}}>
    <div style={{display:"flex",justifyContent:"space-between",gap:12,alignItems:"center"}}>
      <div><h3 style={{margin:0}}>Suggested Business Measures</h3><p style={{color:"#64748b"}}>Analytix suggests useful business calculations from your connected data. You choose what to approve.</p></div>
      <button type="button" disabled={busy} onClick={()=>void load()}>Refresh suggestions</button>
    </div>
    <details style={{marginBottom:14}}><summary><strong>1. Choose data to use</strong></summary>
      <p>Find the data areas available to your company, then choose which ones Analytix can learn about.</p>
      <button type="button" disabled={busy} onClick={()=>void discoverCatalogs()}>Find available data</button>
      <select aria-label="Data group" value={catalog} onChange={e=>void discoverSchemas(e.target.value)} style={{marginLeft:8,padding:10,borderRadius:9,border:"1px solid #cbd5e1",font:"inherit"}}><option value="">Choose data group</option>{catalogs.map(c=><option key={c}>{c}</option>)}</select>
      <div style={{display:"flex",flexWrap:"wrap",gap:8,marginTop:8}}>{schemaNames.map(sc=><label key={sc} style={{border:"1px solid #dbe2ef",padding:8,borderRadius:6}}>
        <input type="checkbox" checked={scopes.some(x=>x.catalog===catalog&&x.schema_name===sc)} onChange={e=>setScopes(p=>e.target.checked?[...p.filter(x=>!(x.catalog===catalog&&x.schema_name===sc)),{catalog,schema_name:sc}]:p.filter(x=>!(x.catalog===catalog&&x.schema_name===sc)))}/>{sc}
      </label>)}</div>
      <p>{scopes.length} data areas selected.</p>
      <button disabled={busy||scopes.length===0} onClick={()=>void onboard()}>Add selected data</button>
    </details>
    <strong>2. Review suggested measures</strong>
    <p style={{fontSize:13,color:"#64748b"}}>Review the suggested calculations. Analytix checks basic field information, but it does not yet verify the calculations using live data.</p>
    {error && <p role="alert" style={{color:"#b91c1c"}}>{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!busy && items.length===0 && <p>No suggested measures yet. Choose your company data above and try again.</p>}
    {items.map(c=><article key={c.key} style={{padding:20,border:"1px solid #e2e8f0",borderRadius:12,marginTop:14,background:"#fff"}}>
      <div style={{fontWeight:700,fontSize:17}}>{c.name} · {certs.some(x=>x.proposal_key===c.key&&x.status==="certified") ? "Approved" : "Needs review"}</div>
      <p>{c.formula_description}</p>
      <p style={{fontSize:13,color:"#9a3412"}}>Review: {c.review_warning}</p>
      <details><summary>See data used for this calculation</summary>
        {Object.entries(c.candidate_fields).map(([k,f])=><div key={k} style={{fontSize:12}}>{k}: {f.catalog}.{f.schema}.{f.table}.{f.column}</div>)}
      </details>
      <label style={{display:"block",marginTop:12}}>Your notes (required)
        <textarea value={notes[c.key]||""} onChange={e=>setNotes(p=>({...p,[c.key]:e.target.value}))} style={{display:"block",width:"100%",minHeight:72,boxSizing:"border-box",padding:12,border:"1px solid #cbd5e1",borderRadius:9,font:"inherit",marginTop:7}} placeholder="Describe what should be checked, or why this measure should not be used" />
      </label>
      <div style={{display:"flex",gap:8,marginTop:8,flexWrap:"wrap"}}>
        <button type="button" disabled={busy} onClick={()=>void review(c.key,"accept_for_validation")}>Send for review</button>
        <button type="button" disabled={busy} onClick={()=>void review(c.key,"reject")}>Reject</button>
        {submitted[c.key] && <span role="status">Saved: {submitted[c.key].replace(/_/g, " ")}</span>}
      </div>
      <details style={{marginTop:16,padding:16,background:"#f8fafc",borderRadius:11,border:"1px solid #e2e8f0"}}>
        <summary style={{cursor:"pointer",fontWeight:700}}>3. Approve this measure</summary>
        <button type="button" disabled={busy} onClick={()=>void openValidation(c.key)} style={{marginTop:10,padding:"10px 14px",borderRadius:9,fontWeight:600}}>Check data details</button>
        {validation[c.key] && <div style={{marginTop:10,fontSize:13}}>
          <div><strong>Basic data checks (not a full calculation test):</strong></div>
          {Object.entries(validation[c.key].automated_metadata_checks||{}).map(([k,v])=><div key={k}>{v?"✓":"✕"} {k.replace(/_/g," ")}</div>)}
          <div style={{marginTop:8}}><strong>Still needs checking:</strong> {(validation[c.key].not_automatically_verified||[]).join(", ")}</div>
          <div>Last review: {validation[c.key].latest_review?.decision||"None"}</div>
          <div>Data version ID: <code>{validation[c.key].mapping_sha256?.slice(0,16)}…</code></div>
          {([['confirmed_population_period','I checked which records and dates are included'],
              ['confirmed_join_grain','I checked that records are counted only once'],
              ['confirmed_units','I checked measurement units and division by zero'],
              ['confirmed_reconciliation','I compared example results with trusted company figures']] as const).map(([field,label])=><label key={field} style={{display:"block",marginTop:8}}>
              <input type="checkbox" checked={!!confirms[c.key]?.[field]} onChange={e=>setConfirms(p=>({...p,[c.key]:{...(p[c.key]||{}),[field]:e.target.checked}}))}/>{label}
          </label>)}
          <label style={{display:"block",marginTop:10}}>Reason for decision (at least 12 characters)
            <textarea value={decisionNotes[c.key]||""} onChange={e=>setDecisionNotes(p=>({...p,[c.key]:e.target.value}))} style={{display:"block",width:"100%",minHeight:72,padding:12,border:"1px solid #cbd5e1",borderRadius:9,font:"inherit",boxSizing:"border-box",marginTop:7}} />
          </label>
          <div style={{display:"flex",gap:8,flexWrap:"wrap",marginTop:9}}>
            <button type="button" disabled={busy||!!certs.find(x=>x.proposal_key===c.key&&x.status==="certified")} onClick={()=>void decide(c.key,"certify")}>Approve measure</button>
            <button type="button" disabled={busy} onClick={()=>void decide(c.key,"request_changes")}>Request changes</button>
            <button type="button" disabled={busy} onClick={()=>void decide(c.key,"reject")}>Reject measure</button>
            {certs.some(x=>x.proposal_key===c.key&&x.status==="certified") && <button type="button" disabled={busy} onClick={()=>void revoke(c.key)}>Remove approval</button>}
          </div>
        </div>}
      </details>
    </article>)}
  </section>;
}
