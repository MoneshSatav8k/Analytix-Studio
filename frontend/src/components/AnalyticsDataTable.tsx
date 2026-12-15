import { useMemo, useState } from "react";
import { ChatChartData } from "../lib/api";

interface Props {
  data: ChatChartData;
  title?: string;
}

function valueType(values: unknown[]): string {
  const present = values.filter(v => v !== null && v !== undefined && String(v).trim() !== "");
  if (!present.length) return "string";
  const numeric = present.every(v => Number(String(v).replace(/[$,%\s,]/g, "")) === Number(String(v).replace(/[$,%\s,]/g, "")));
  if (numeric) return present.some(v => String(v).includes("%")) ? "%" : present.some(v => String(v).includes("$")) ? "currency" : "number";
  if (present.every(v => !Number.isNaN(Date.parse(String(v))) && /[-/:]/.test(String(v)))) return "date";
  return "string";
}

function formatCell(value: unknown, type: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (type === "currency") return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 }).format(Number(String(value).replace(/[$,%\s,]/g, "")));
  if (type === "%") return `${String(value).replace(/%$/, "")}%`;
  if (type === "number") {
    const n = Number(String(value).replace(/[$,%\s,]/g, ""));
    return Number.isFinite(n) ? new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(n) : String(value);
  }
  return String(value);
}

export default function AnalyticsDataTable({ data, title = "Result table" }: Props) {
  const [fullscreen, setFullscreen] = useState(false);
  const types = useMemo(() => data.columns.map((_, i) => valueType(data.rows.map(r => r[i]))), [data]);
  const csv = useMemo(() => {
    const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    return [data.columns.map(esc).join(","), ...data.rows.map(r => r.map(esc).join(","))].join("\n");
  }, [data]);

  async function copy() {
    const text = [data.columns.join("\t"), ...data.rows.map(r => r.map(v => String(v ?? "")).join("\t"))].join("\n");
    await navigator.clipboard?.writeText(text);
  }
  function download() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    a.download = `analytix-result-${Date.now()}.csv`;
    a.click();
  }

  return (
    <div style={fullscreen ? styles.fullscreen : styles.wrap}>
      <div style={styles.header}>
        <div><strong>{title} ({data.rows.length} rows)</strong></div>
        <div style={styles.actions}>
          <button onClick={copy} style={styles.action}>Copy</button>
          <button onClick={download} style={styles.action}>Export CSV</button>
          <button onClick={() => setFullscreen(v => !v)} style={styles.action}>{fullscreen ? "Close" : "Fullscreen"}</button>
        </div>
      </div>
      <div style={styles.tableScroll}>
        <table style={styles.table}>
          <thead><tr>{data.columns.map((c, i) => <th key={c} style={styles.th}><span>{c}</span><small>{types[i]}</small></th>)}</tr></thead>
          <tbody>{data.rows.map((row, ri) => <tr key={ri}>{data.columns.map((_, ci) => <td key={ci} style={styles.td}>{formatCell(row[ci], types[ci])}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  wrap: { marginTop: 12, border: "1px solid #E2E8F0", borderRadius: 10, background: "#fff", overflow: "hidden" },
  fullscreen: { position: "fixed", inset: 20, zIndex: 1000, background: "#fff", border: "1px solid #CBD5E1", borderRadius: 12, boxShadow: "0 20px 70px rgba(15,23,42,.25)", padding: 14, overflow: "auto" },
  header: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, padding: "10px 12px", borderBottom: "1px solid #E2E8F0", fontSize: 12, color: "#0F172A" },
  count: { color: "#64748B", fontWeight: 500 },
  actions: { display: "flex", gap: 6, flexWrap: "wrap" },
  action: { border: "1px solid #CBD5E1", background: "#fff", borderRadius: 6, padding: "5px 8px", fontSize: 11, cursor: "pointer", color: "#334155" },
  tableScroll: { overflow: "auto", maxHeight: 420 },
  table: { width: "100%", borderCollapse: "collapse", fontSize: 12 },
  th: { textAlign: "left", padding: "8px 10px", background: "#F8FAFC", borderBottom: "1px solid #E2E8F0", whiteSpace: "nowrap" },
  td: { padding: "8px 10px", borderBottom: "1px solid #EEF2F7", whiteSpace: "nowrap", color: "#334155" },
};
