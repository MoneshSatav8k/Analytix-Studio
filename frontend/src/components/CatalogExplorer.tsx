import { useEffect, useState } from "react";
import { discoverTenantCatalogs, discoverTenantSchemas, discoverTenantTables } from "../lib/api";

type Props = { token: string; onSelect?: (value: { catalog: string; schema?: string; table?: string }) => void };
const container: React.CSSProperties = { border: "1px solid var(--border, #cbd5e1)", borderRadius: 12, padding: 16, marginBottom: 20 };
const control: React.CSSProperties = { border: "1px solid #94a3b8", borderRadius: 8, padding: "8px 10px", background: "var(--surface, transparent)", color: "inherit", maxWidth: "100%" };

export default function CatalogExplorer({ token, onSelect }: Props) {
  const [catalogs, setCatalogs] = useState<string[]>([]);
  const [catalog, setCatalog] = useState("");
  const [schemas, setSchemas] = useState<string[]>([]);
  const [schema, setSchema] = useState("");
  const [tables, setTables] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [generation, setGeneration] = useState(0);
  useEffect(() => { let active = true; setBusy(true); setError(""); setCatalog(""); setSchema(""); setTables([]);
    discoverTenantCatalogs(token).then((v) => { if (active) setCatalogs(v); }).catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "Catalog discovery failed"); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [token, generation]);
  useEffect(() => { let active = true; setSchemas([]); setSchema(""); setTables([]); if (!catalog) return;
    setBusy(true); setError(""); discoverTenantSchemas(token, catalog).then(v => { if (active) setSchemas(v); }).catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "Schema discovery failed"); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [token, catalog]);
  useEffect(() => { let active = true; setTables([]); if (!catalog || !schema) return;
    setBusy(true); setError(""); discoverTenantTables(token, catalog, schema).then(v => { if (active) setTables(v); }).catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "Table discovery failed"); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [token, catalog, schema]);
  return <section style={container} aria-label="Databricks catalog explorer">
    <div style={{display:"flex",justifyContent:"space-between",gap:12,alignItems:"center",marginBottom:12}}><div><strong>Databricks Catalog Explorer</strong><div style={{fontSize:12,opacity:.75}}>Read-only discovery of objects visible to the tenant connection. Selection does not grant access.</div></div><button style={control} onClick={() => setGeneration(x => x+1)} disabled={busy} type="button">Refresh</button></div>
    <div style={{display:"flex",gap:10,flexWrap:"wrap"}}>
      <label>Catalog <select aria-label="Catalog" style={control} value={catalog} onChange={e => { setCatalog(e.target.value); if(e.target.value) onSelect?.({catalog:e.target.value}); }}><option value="">Select catalog</option>{catalogs.map(c=><option key={c} value={c}>{c}</option>)}</select></label>
      <label>Schema <select aria-label="Schema" style={control} value={schema} disabled={!catalog} onChange={e => { setSchema(e.target.value); if(e.target.value) onSelect?.({catalog,schema:e.target.value}); }}><option value="">Select schema</option>{schemas.map(s=><option key={s} value={s}>{s}</option>)}</select></label>
    </div>
    {busy && <p role="status">Discovering authorized metadata…</p>}{error && <p role="alert" style={{color:"#ef4444"}}>{error}</p>}
    {schema && <div style={{marginTop:12}}><strong>Tables and views ({tables.length})</strong><div style={{display:"flex",flexWrap:"wrap",gap:8,marginTop:8}}>{tables.map(t=><button type="button" key={t} style={control} onClick={()=>onSelect?.({catalog,schema,table:t})}>{t}</button>)}</div>{!busy && tables.length===0 && <p>No visible tables returned.</p>}</div>}
  </section>;
}
