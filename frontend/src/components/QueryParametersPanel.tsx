import { useEffect, useRef, useState } from "react";
import {
  fetchGenieConfig, prepareBuilderQuestion, fetchBuilderFilterValues,
  type GenieConfig, type BuilderSelection, type PreparedBuilderQuestion,
} from "../lib/api";

interface Props {
  token: string;
  disabled?: boolean;
  engine?: "ask" | "genie";
  onCreateQuery: (query: string, selection?: BuilderSelection) => void;
  onRunQuery: (query: string, selection?: BuilderSelection) => void;
}
const calculations: Record<string, string> = {
  count_rows: "Count records", sum: "Total", avg: "Average of stored values", min: "Minimum", max: "Maximum",
};

export default function QueryParametersPanel({ token, disabled = false, engine = "ask", onCreateQuery, onRunQuery }: Props) {
  const [config, setConfig] = useState<GenieConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selection, setSelection] = useState<BuilderSelection | null>(null);
  const [prepared, setPrepared] = useState<PreparedBuilderQuestion | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [values, setValues] = useState<(string | number | boolean)[]>([]);
  const [valuesNote, setValuesNote] = useState("");
  const [valuesLoading, setValuesLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const requestSeq = useRef(0);
  const previewSeq = useRef(0);
  const valuesSeq = useRef(0);

  useEffect(() => {
    const refresh = () => {
      ++requestSeq.current; ++previewSeq.current; ++valuesSeq.current;
      setConfig(null); setSelection(null); setPrepared(null); setValues([]); setLoading(true);
      setRevision(v => v + 1);
    };
    window.addEventListener("analytix:access-changed", refresh);
    window.addEventListener("focus", refresh);
    return () => { window.removeEventListener("analytix:access-changed", refresh); window.removeEventListener("focus", refresh); };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const id = ++requestSeq.current;
    setLoading(true); setError(null); setConfig(null); setSelection(null); setPrepared(null);
    fetchGenieConfig(token).then(cfg => {
      if (cancelled || id !== requestSeq.current) return;
      setConfig(cfg);
      const first = cfg.builder?.datasets[0];
      if (first) setSelection({ dataset: first.id, measure: "records", calculation: "count_rows" });
    }).catch(e => {
      if (!cancelled && id === requestSeq.current) setError(e instanceof Error ? e.message : "Could not load your available data.");
    }).finally(() => { if (!cancelled && id === requestSeq.current) setLoading(false); });
    return () => { cancelled = true; };
  }, [token, revision]);

  const datasets = config?.builder?.datasets || [];
  const dataset = datasets.find(d => d.id === selection?.dataset);
  const measure = dataset?.measures.find(m => m.id === selection?.measure);
  const datasetId = selection?.dataset;
  const filterField = selection?.filter_field;

  useEffect(() => {
    let cancelled = false;
    const id = ++valuesSeq.current;
    setValues([]); setValuesNote(""); setValuesLoading(false);
    if (!datasetId || !filterField) return;
    setValuesLoading(true);
    fetchBuilderFilterValues(token, datasetId, filterField).then(result => {
      if (cancelled || id !== valuesSeq.current) return;
      setValues(result.values);
      setValuesNote(result.truncated ? "Showing up to 50 permitted values. Some values may be omitted." : result.values.length ? "Values come from your permitted rows." : "No selectable values are available.");
    }).catch(e => {
      if (!cancelled && id === valuesSeq.current) setValuesNote(e instanceof Error ? e.message : "Could not load filter values.");
    }).finally(() => { if (!cancelled && id === valuesSeq.current) setValuesLoading(false); });
    return () => { cancelled = true; };
  }, [token, datasetId, filterField, revision]);

  useEffect(() => {
    let cancelled = false;
    const id = ++previewSeq.current;
    setPrepared(null); setPreparing(false); setError(null);
    if (!selection || !dataset || (selection.filter_field && selection.filter_value === undefined)
      || (selection.date_field && (!selection.start_date || !selection.end_date))) return;
    setPreparing(true);
    const timer = window.setTimeout(() => {
      prepareBuilderQuestion(token, selection).then(result => {
        if (!cancelled && id === previewSeq.current) setPrepared(result);
      }).catch(e => {
        if (!cancelled && id === previewSeq.current) setError(e instanceof Error ? e.message : "Check your selected parameters.");
      }).finally(() => { if (!cancelled && id === previewSeq.current) setPreparing(false); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [token, selection, dataset, revision]);

  function change(next: BuilderSelection) {
    ++previewSeq.current; setPrepared(null); setSelection(next);
  }
  const inactive = disabled || loading;
  const ready = !inactive && !preparing && !!prepared && !!selection;
  const selectStyle = styles.select;
  return (
    <div>
      <div style={styles.sideLabel}>Query Parameters</div>
      <div style={styles.scopeNote}>Build a question from your assigned data</div>
      {loading && <div style={styles.note}>Loading available choices…</div>}
      {!loading && !datasets.length && <div style={styles.note}>{config?.guidance_message || "No ready datasets are available for your current access."}</div>}
      {!!config?.builder?.omitted_ambiguous_datasets && <div style={styles.note}>Some datasets need distinct business labels before they can appear here. Contact your Tenant Admin.</div>}
      {dataset && selection && <>
        <label style={styles.fieldLabel} htmlFor="builder-dataset">Analyze</label>
        <select id="builder-dataset" style={selectStyle} value={selection.dataset} disabled={inactive}
          onChange={e => change({ dataset: e.target.value, measure: "records", calculation: "count_rows" })}>
          {datasets.map(d => <option key={d.id} value={d.id}>{d.label}</option>)}
        </select>
        <label style={styles.fieldLabel} htmlFor="builder-measure">Measure</label>
        <select id="builder-measure" style={selectStyle} value={selection.measure} disabled={inactive}
          onChange={e => {
            const next = dataset.measures.find(m => m.id === e.target.value)!;
            change({ ...selection, measure: next.id, calculation: next.calculations[0] });
          }}>
          {dataset.measures.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
        </select>
        {dataset.measures.length === 1 && <div style={styles.note}>This dataset has no available numeric measures. You can count records and explore its dimensions.</div>}
        <label style={styles.fieldLabel} htmlFor="builder-calculation">Calculation</label>
        <select id="builder-calculation" style={selectStyle} value={selection.calculation} disabled={inactive}
          onChange={e => change({ ...selection, calculation: e.target.value })}>
          {measure?.calculations.map(c => <option key={c} value={c}>{calculations[c] || c}</option>)}
        </select>
        <label style={styles.fieldLabel} htmlFor="builder-group">Break down by</label>
        <select id="builder-group" style={selectStyle} value={selection.group_by || ""} disabled={inactive || !dataset.dimensions.length}
          onChange={e => change({ ...selection, group_by: e.target.value })}>
          <option value="">No breakdown</option>
          {dataset.dimensions.map(d => <option key={d.id} value={d.id}>{d.label}</option>)}
        </select>
        <label style={styles.fieldLabel} htmlFor="builder-filter">Filter</label>
        <select id="builder-filter" style={selectStyle} value={selection.filter_field || ""} disabled={inactive || !dataset.dimensions.length}
          onChange={e => { ++valuesSeq.current; setValues([]); change({ ...selection, filter_field: e.target.value, filter_value: undefined }); }}>
          <option value="">No filter</option>
          {dataset.dimensions.map(d => <option key={d.id} value={d.id}>{d.label}</option>)}
        </select>
        {selection.filter_field && <>
          <label style={styles.fieldLabel} htmlFor="builder-value">Equals</label>
          <select id="builder-value" style={selectStyle} disabled={inactive || valuesLoading || !values.length}
            value={selection.filter_value === undefined ? "" : String(values.findIndex(v => v === selection.filter_value))}
            onChange={e => change({ ...selection, filter_value: e.target.value === "" ? undefined : values[Number(e.target.value)] })}>
            <option value="">{valuesLoading ? "Loading permitted values…" : "Choose a value"}</option>
            {values.map((v, i) => <option key={i} value={i}>{String(v)}</option>)}
          </select>
          <div style={styles.note}>{valuesNote}</div>
        </>}
        <label style={styles.fieldLabel} htmlFor="builder-date">Date basis</label>
        <select id="builder-date" style={selectStyle} value={selection.date_field || ""} disabled={inactive || !dataset.dates.length}
          onChange={e => change({ ...selection, date_field: e.target.value, start_date: "", end_date: "" })}>
          <option value="">{dataset.dates.length ? "All available dates" : "No date field available"}</option>
          {dataset.dates.map(d => <option key={d.id} value={d.id}>{d.label}</option>)}
        </select>
        {selection.date_field && <>
          <label style={styles.fieldLabel} htmlFor="builder-start">From</label>
          <input id="builder-start" type="date" style={selectStyle} value={selection.start_date || ""} disabled={inactive}
            onChange={e => change({ ...selection, start_date: e.target.value })} />
          <label style={styles.fieldLabel} htmlFor="builder-end">Through</label>
          <input id="builder-end" type="date" style={selectStyle} value={selection.end_date || ""} disabled={inactive}
            onChange={e => change({ ...selection, end_date: e.target.value })} />
        </>}
        {preparing && <div style={styles.note}>Checking your selections…</div>}
        {prepared && <div style={styles.preview}><div style={styles.previewLabel}>Your question</div>{prepared.question}</div>}
        <div style={styles.buttonRow}>
          <button style={styles.secondaryBtn} disabled={!ready} onClick={() => prepared && onCreateQuery(prepared.question, selection)}>Create Question</button>
          {engine === "ask" && <button style={styles.primaryBtn} disabled={!ready} onClick={() => prepared && onRunQuery(prepared.question, selection)}>Run Query</button>}
        </div>
        {engine === "genie" && <div style={styles.note}>Create a question to review in Genie. Genie uses its Space permissions; this builder does not apply Analytix row restrictions to Genie.</div>}
        {!!prepared?.alternatives?.length && <>
          <div style={styles.suggestionTitle}>Other ways to view this measure</div>
          <div style={styles.suggestionList}>{prepared.alternatives.map((alternative, i) =>
            <button key={i} style={styles.suggestionBtn} disabled={inactive} onClick={() => change(alternative.selection)}>{alternative.question}</button>
          )}</div>
        </>}
      </>}
      {error && <div role="alert" style={styles.error}>{error}</div>}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  sideLabel: { fontSize: 11.5, fontFamily: "var(--mono)", textTransform: "uppercase", color: "var(--ink-soft)", marginBottom: 6 },
  scopeNote: { fontSize: 12, color: "var(--primary)", marginBottom: 12, fontWeight: 600 },
  fieldLabel: { display: "block", fontSize: 12.5, color: "var(--ink-soft)", marginBottom: 6, marginTop: 14 },
  select: { width: "100%", boxSizing: "border-box", minWidth: 0, padding: "9px 8px", border: "1px solid var(--line)", borderRadius: 6, color: "var(--ink)", background: "var(--surface)", fontSize: 13 },
  note: { fontSize: 12, color: "var(--ink-soft)", lineHeight: 1.5, marginTop: 8 },
  error: { fontSize: 12, color: "#b91c1c", marginTop: 10, lineHeight: 1.5 },
  buttonRow: { display: "flex", flexWrap: "wrap", gap: 8, marginTop: 14 },
  secondaryBtn: { padding: "10px 8px", border: "1px solid var(--primary)", borderRadius: 7, background: "var(--surface)", color: "var(--primary)", cursor: "pointer", flex: 1 },
  primaryBtn: { padding: "10px 8px", border: 0, borderRadius: 7, background: "var(--primary)", color: "white", cursor: "pointer", flex: 1 },
  preview: { padding: 10, border: "1px solid var(--line)", borderRadius: 8, marginTop: 14, fontSize: 12, lineHeight: 1.5, overflowWrap: "anywhere" },
  previewLabel: { fontSize: 10, color: "var(--ink-soft)", textTransform: "uppercase", marginBottom: 6 },
  suggestionTitle: { marginTop: 18, marginBottom: 8, fontSize: 11, fontWeight: 600 },
  suggestionList: { display: "grid", gap: 6 },
  suggestionBtn: { textAlign: "left", border: "1px solid var(--line)", borderRadius: 7, padding: 8, background: "var(--surface)", color: "var(--ink)", fontSize: 12, lineHeight: 1.4, cursor: "pointer" },
};
