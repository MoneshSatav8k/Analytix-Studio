import KpiDiscoveryPanel from "../components/KpiDiscoveryPanel";
import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  fetchSemanticModel,
  saveSemanticProfile,
  saveSemanticConcept,
  saveSemanticTerm,
  saveSemanticMetric,
  saveSemanticDimension,
  saveSemanticCompatibility,
  SemanticModel,
} from "../lib/api";

interface Props {
  token: string;
  sessionExpired: boolean;
  onSessionExpired: () => void;
}

const blankConcept = { concept_key: "", display_name: "", concept_type: "metric", description: "" };
const blankTerm = { concept_key: "", term: "" };
const blankMetric = {
  concept_key: "", metric_key: "", display_name: "", description: "",
  aggregation_type: "sum", formula_expression: "", unit_type: "",
};
const blankDimension = {
  concept_key: "", dimension_key: "", display_name: "", description: "", data_category: "",
};
const blankCompatibility = {
  metric_key: "", dimension_key: "", is_allowed: true, requires_review: false, reason: "",
};

export default function SemanticModelPage({ token, sessionExpired, onSessionExpired }: Props) {
  const [model, setModel] = useState<SemanticModel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [profile, setProfile] = useState<any>({});
  const [concept, setConcept] = useState(blankConcept);
  const [term, setTerm] = useState(blankTerm);
  const [metric, setMetric] = useState(blankMetric);
  const [dimension, setDimension] = useState(blankDimension);
  const [compatibility, setCompatibility] = useState(blankCompatibility);

  async function load() {
    setError(null);
    try {
      const data = await fetchSemanticModel(token);
      setModel(data);
      setProfile(data.profile);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setError(e instanceof Error ? e.message : "Unable to load semantic model.");
    }
  }

  useEffect(() => { load(); }, [token]);

  const conceptKeys = useMemo(() => model?.concepts.map((x) => x.concept_key) ?? [], [model]);
  const metricKeys = useMemo(() => model?.metrics.map((x) => x.metric_key) ?? [], [model]);
  const dimensionKeys = useMemo(() => model?.dimensions.map((x) => x.dimension_key) ?? [], [model]);

  async function run(action: () => Promise<any>, success: string) {
    if (busy || sessionExpired) return;
    setBusy(true); setMsg(null); setError(null);
    try {
      await action();
      setMsg(success);
      await load();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      setError(e instanceof Error ? e.message : "Unable to save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={s.page}>
      <div style={s.header}>
        <div>
          <h2 style={s.title}>Semantic Model</h2>
          <div style={s.subtitle}>
            Configure this tenant's own business language. Nothing here is hard-coded to insurance, banking,
            healthcare, or any country.
          </div>
        </div>
        <div style={s.badge}>{model ? `v${model.profile.version}` : "…"}</div>
      </div>

      <KpiDiscoveryPanel token={token} />

      {error && <div style={s.error}>{error}</div>}
      {msg && <div style={s.success}>{msg}</div>}

      <section style={s.card}>
        <h3 style={s.cardTitle}>1. Tenant profile</h3>
        <div style={s.help}>These values select the tenant's business and regional context. Tenant definitions always take priority over generic domain assumptions.</div>
        <div style={s.grid}>
          <Field label="Domain" value={profile.domain ?? ""} onChange={(v) => setProfile({ ...profile, domain: v })} placeholder="insurance / banking / retail / other" />
          <Field label="Sub-domain" value={profile.subdomain ?? ""} onChange={(v) => setProfile({ ...profile, subdomain: v })} placeholder="P&C / life / cards / lending..." />
          <Field label="Country code" value={profile.country_code ?? ""} onChange={(v) => setProfile({ ...profile, country_code: v.toUpperCase() })} placeholder="IN / US / GB" />
          <Field label="Locale" value={profile.locale ?? ""} onChange={(v) => setProfile({ ...profile, locale: v })} placeholder="en-IN / en-US" />
          <Field label="Currency" value={profile.currency_code ?? ""} onChange={(v) => setProfile({ ...profile, currency_code: v.toUpperCase() })} placeholder="INR / USD / GBP" />
          <Field label="Regulatory profile" value={profile.regulatory_profile ?? ""} onChange={(v) => setProfile({ ...profile, regulatory_profile: v })} placeholder="Tenant-specific label" />
        </div>
        <button style={s.primary} disabled={busy || sessionExpired} onClick={() => run(
          () => saveSemanticProfile(token, {
            domain: profile.domain || null, subdomain: profile.subdomain || null,
            country_code: profile.country_code || null, locale: profile.locale || null,
            currency_code: profile.currency_code || null, timezone_name: profile.timezone_name || null,
            regulatory_profile: profile.regulatory_profile || null,
          }),
          "Tenant semantic profile saved."
        )}>Save profile</button>
      </section>

      <section style={s.card}>
        <h3 style={s.cardTitle}>2. Business concepts</h3>
        <div style={s.help}>A concept is a tenant-approved business meaning. Examples are only illustrative; the engine does not assume them.</div>
        <div style={s.grid}>
          <Field label="Concept key" value={concept.concept_key} onChange={(v) => setConcept({ ...concept, concept_key: slug(v) })} placeholder="loss_ratio" />
          <Field label="Display name" value={concept.display_name} onChange={(v) => setConcept({ ...concept, display_name: v })} placeholder="Loss Ratio" />
          <label style={s.field}><span>Type</span><select style={s.input} value={concept.concept_type} onChange={(e) => setConcept({ ...concept, concept_type: e.target.value })}>
            <option value="metric">Metric</option><option value="dimension">Dimension</option>
            <option value="entity">Entity</option><option value="date">Date</option>
            <option value="identifier">Identifier</option><option value="boolean">Boolean</option>
            <option value="other">Other</option>
          </select></label>
          <Field label="Description" value={concept.description} onChange={(v) => setConcept({ ...concept, description: v })} placeholder="Meaning approved by this tenant" />
        </div>
        <button style={s.primary} disabled={!concept.concept_key || !concept.display_name || busy} onClick={() => run(
          () => saveSemanticConcept(token, concept),
          `Saved concept ${concept.display_name}.`
        )}>Save concept</button>

        <SimpleTable headers={["Key","Name","Type","Description"]} rows={(model?.concepts ?? []).map(x => [x.concept_key, x.display_name, x.concept_type, x.description ?? ""])} />
      </section>

      <section style={s.card}>
        <h3 style={s.cardTitle}>3. Terms & ambiguity</h3>
        <div style={s.help}>
          Link words users type to concepts. The same term may intentionally map to multiple concepts; Ask AI will then ask the user which meaning they want instead of guessing.
        </div>
        <div style={s.grid}>
          <SelectField label="Concept" value={term.concept_key} values={conceptKeys} onChange={(v) => setTerm({ ...term, concept_key: v })} />
          <Field label="User term" value={term.term} onChange={(v) => setTerm({ ...term, term: v })} placeholder="loss" />
        </div>
        <button style={s.primary} disabled={!term.concept_key || !term.term || busy} onClick={() => run(
          () => saveSemanticTerm(token, { ...term, language_code: "en", priority: 100, scope_type: "tenant" }),
          `Saved term "${term.term}".`
        )}>Save term</button>
        <SimpleTable headers={["Term","Concept","Language"]} rows={(model?.terms ?? []).map(x => [x.term, x.concept_key, x.language_code])} />
      </section>

      <section style={s.card}>
        <h3 style={s.cardTitle}>4. Metrics</h3>
        <div style={s.grid}>
          <SelectField label="Metric concept" value={metric.concept_key} values={conceptKeys} onChange={(v) => setMetric({ ...metric, concept_key: v })} />
          <Field label="Metric key" value={metric.metric_key} onChange={(v) => setMetric({ ...metric, metric_key: slug(v) })} placeholder="loss_ratio" />
          <Field label="Display name" value={metric.display_name} onChange={(v) => setMetric({ ...metric, display_name: v })} placeholder="Loss Ratio" />
          <label style={s.field}><span>Aggregation</span><select style={s.input} value={metric.aggregation_type} onChange={(e) => setMetric({ ...metric, aggregation_type: e.target.value })}>
            <option value="sum">Sum</option><option value="avg">Average</option><option value="count">Count</option>
            <option value="count_distinct">Distinct count</option><option value="ratio">Ratio</option>
            <option value="derived">Derived</option><option value="custom">Custom</option>
          </select></label>
          <Field label="Semantic formula" value={metric.formula_expression} onChange={(v) => setMetric({ ...metric, formula_expression: v })} placeholder="approved semantic expression; no physical SQL" />
          <Field label="Unit" value={metric.unit_type} onChange={(v) => setMetric({ ...metric, unit_type: v })} placeholder="percent / currency / count" />
        </div>
        <button style={s.primary} disabled={!metric.concept_key || !metric.metric_key || !metric.display_name || busy} onClick={() => run(
          () => saveSemanticMetric(token, metric),
          `Saved metric ${metric.display_name}.`
        )}>Save metric</button>
        <SimpleTable headers={["Key","Name","Aggregation","Formula"]} rows={(model?.metrics ?? []).map(x => [x.metric_key, x.display_name, x.aggregation_type ?? "", x.formula_expression ?? ""])} />
      </section>

      <section style={s.card}>
        <h3 style={s.cardTitle}>5. Dimensions</h3>
        <div style={s.grid}>
          <SelectField label="Dimension concept" value={dimension.concept_key} values={conceptKeys} onChange={(v) => setDimension({ ...dimension, concept_key: v })} />
          <Field label="Dimension key" value={dimension.dimension_key} onChange={(v) => setDimension({ ...dimension, dimension_key: slug(v) })} placeholder="product" />
          <Field label="Display name" value={dimension.display_name} onChange={(v) => setDimension({ ...dimension, display_name: v })} placeholder="Product" />
          <Field label="Data category" value={dimension.data_category} onChange={(v) => setDimension({ ...dimension, data_category: v })} placeholder="categorical / date / geography" />
        </div>
        <button style={s.primary} disabled={!dimension.concept_key || !dimension.dimension_key || !dimension.display_name || busy} onClick={() => run(
          () => saveSemanticDimension(token, dimension),
          `Saved dimension ${dimension.display_name}.`
        )}>Save dimension</button>
        <SimpleTable headers={["Key","Name","Category"]} rows={(model?.dimensions ?? []).map(x => [x.dimension_key, x.display_name, x.data_category ?? ""])} />
      </section>

      <section style={s.card}>
        <h3 style={s.cardTitle}>6. Metric ↔ dimension compatibility</h3>
        <div style={s.help}>No compatibility record means the semantic engine will not treat that combination as approved.</div>
        <div style={s.grid}>
          <SelectField label="Metric" value={compatibility.metric_key} values={metricKeys} onChange={(v) => setCompatibility({ ...compatibility, metric_key: v })} />
          <SelectField label="Dimension" value={compatibility.dimension_key} values={dimensionKeys} onChange={(v) => setCompatibility({ ...compatibility, dimension_key: v })} />
          <label style={s.check}><input type="checkbox" checked={compatibility.is_allowed} onChange={(e) => setCompatibility({ ...compatibility, is_allowed: e.target.checked })} /> Allowed</label>
          <label style={s.check}><input type="checkbox" checked={compatibility.requires_review} onChange={(e) => setCompatibility({ ...compatibility, requires_review: e.target.checked })} /> Requires review</label>
          <Field label="Reason / note" value={compatibility.reason} onChange={(v) => setCompatibility({ ...compatibility, reason: v })} placeholder="Why this combination is valid or restricted" />
        </div>
        <button style={s.primary} disabled={!compatibility.metric_key || !compatibility.dimension_key || busy} onClick={() => run(
          () => saveSemanticCompatibility(token, compatibility),
          "Compatibility rule saved."
        )}>Save compatibility</button>
        <SimpleTable headers={["Metric","Dimension","Allowed","Review","Reason"]} rows={(model?.compatibility ?? []).map(x => [
          x.metric_key, x.dimension_key, x.is_allowed ? "Yes" : "No", x.requires_review ? "Yes" : "No", x.reason ?? ""
        ])} />
      </section>
    </div>
  );
}

function slug(v: string) {
  return v.toLowerCase().trim().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
}

function Field({ label, value, onChange, placeholder }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string }) {
  return <label style={s.field}><span>{label}</span><input style={s.input} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} /></label>;
}

function SelectField({ label, value, values, onChange }: { label: string; value: string; values: string[]; onChange: (v: string) => void }) {
  return <label style={s.field}><span>{label}</span><select style={s.input} value={value} onChange={(e) => onChange(e.target.value)}>
    <option value="">Select…</option>{values.map(v => <option key={v} value={v}>{v}</option>)}
  </select></label>;
}

function SimpleTable({ headers, rows }: { headers: string[]; rows: string[][] }) {
  if (rows.length === 0) return <div style={s.empty}>Nothing configured yet.</div>;
  return <div style={s.tableWrap}><table style={s.table}><thead><tr>{headers.map(h => <th key={h} style={s.th}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} style={s.td}>{c}</td>)}</tr>)}</tbody></table></div>;
}

const s: Record<string, React.CSSProperties> = {
  page: { padding: 24, overflow: "auto", width: "100%", maxWidth: 1180, margin: "0 auto" },
  header: { display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, marginBottom: 18 },
  title: { margin: 0, fontSize: 24, color: "var(--ink)" },
  subtitle: { marginTop: 6, fontSize: 13, color: "var(--ink-soft)", maxWidth: 760, lineHeight: 1.5 },
  badge: { border: "1px solid var(--line)", borderRadius: 999, padding: "5px 10px", fontSize: 12, color: "var(--ink-soft)" },
  card: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 14, padding: 18, marginBottom: 16 },
  cardTitle: { margin: "0 0 6px", fontSize: 16, color: "var(--ink)" },
  help: { fontSize: 12.5, lineHeight: 1.5, color: "var(--ink-soft)", marginBottom: 14 },
  grid: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 12, alignItems: "end" },
  field: { display: "flex", flexDirection: "column", gap: 5, fontSize: 11.5, color: "var(--ink-soft)" },
  input: { minHeight: 36, border: "1px solid var(--line)", borderRadius: 8, padding: "7px 9px", background: "var(--surface)", color: "var(--ink)" },
  check: { display: "flex", alignItems: "center", gap: 7, minHeight: 36, fontSize: 12, color: "var(--ink)" },
  primary: { marginTop: 12, border: 0, borderRadius: 8, padding: "8px 13px", background: "var(--primary)", color: "#fff", fontWeight: 700, cursor: "pointer" },
  tableWrap: { overflowX: "auto", marginTop: 14, border: "1px solid var(--line)", borderRadius: 10 },
  table: { width: "100%", borderCollapse: "collapse", fontSize: 12 },
  th: { textAlign: "left", padding: "9px 10px", background: "var(--surface-2)", color: "var(--ink-soft)", borderBottom: "1px solid var(--line)" },
  td: { padding: "9px 10px", borderBottom: "1px solid var(--line)", color: "var(--ink)", verticalAlign: "top" },
  empty: { marginTop: 12, padding: 12, border: "1px dashed var(--line)", borderRadius: 8, fontSize: 12, color: "var(--ink-soft)" },
  error: { marginBottom: 12, padding: 10, borderRadius: 8, background: "rgba(220,38,38,.08)", color: "#b91c1c", fontSize: 12 },
  success: { marginBottom: 12, padding: 10, borderRadius: 8, background: "rgba(16,185,129,.08)", color: "#047857", fontSize: 12 },
};
