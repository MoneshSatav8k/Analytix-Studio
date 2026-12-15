import { useEffect, useState } from "react";
import { ChatChartData, runSqlQuery, fetchMe } from "../lib/api";

interface Props {
  token: string;
  sql: string | null;
  disabled?: boolean;
  onResult?: (data: ChatChartData, sql: string) => void;
}

export default function SqlWorkbench({ token, sql, disabled = false, onResult }: Props) {
  const [open, setOpen] = useState(false);
  const [canExecute, setCanExecute] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    let sequence = 0;
    const refresh = () => {
      const request = ++sequence;
      setCanExecute(false);
      fetchMe(token).then(me => {
        if (active && request === sequence) setCanExecute(!me.permissions.includes("platform:manage") &&
          ["data:query", "tenant:admin", "schema:read_all"].every(p => me.permissions.includes(p)));
      }).catch(() => { if (active && request === sequence) setCanExecute(false); });
    };
    refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("analytix:access-changed", refresh);
    return () => { active = false; window.removeEventListener("focus", refresh); window.removeEventListener("analytix:access-changed", refresh); };
  }, [token, open]);
  const [value, setValue] = useState(sql || "");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setValue(sql || ""), [sql]);

  async function run() {
    if (!value.trim() || running || disabled || !canExecute || value.trim().startsWith("{")) return;
    setRunning(true);
    setError(null);
    try {
      const result = await runSqlQuery(token, value);
      onResult?.({ columns: result.columns || [], rows: result.rows || [] }, value);
    } catch (e) {
      setError(e instanceof Error ? e.message : "SQL execution failed");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div style={styles.wrap}>
      <button style={styles.header} onClick={() => { setCanExecute(false); setOpen(v => !v); }}>
        <span><strong>Technical details</strong><span style={styles.hint}> · Query / execution plan</span></span>
        <span>{open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <div style={styles.body}>
          <textarea
            value={value}
            onChange={e => setValue(e.target.value)}
            spellCheck={false}
            readOnly={!canExecute || Boolean(sql?.trim().startsWith("{"))}
            disabled={disabled}
            style={styles.editor}
            aria-label="SQL editor"
          />
          <div style={styles.footer}>
            <span style={styles.note}>Direct SQL execution requires Tenant Admin approval and full-schema access. Semantic plans are view-only.</span>
            {canExecute && !value.trim().startsWith("{") && <button style={styles.run} disabled={!value.trim() || running || disabled} onClick={run}>{running ? "Running…" : "▶ Run"}</button>}
          </div>
          {error && <div style={styles.error}>{error}</div>}
        </div>
      )}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  wrap: { border: "1px solid var(--line)", borderRadius: 10, marginTop: 12, overflow: "hidden", background: "var(--paper)" },
  header: { width: "100%", border: 0, background: "transparent", padding: "10px 12px", display: "flex", justifyContent: "space-between", cursor: "pointer", color: "var(--ink)", textAlign: "left" },
  hint: { color: "var(--ink-soft)", fontSize: 11 },
  body: { borderTop: "1px solid var(--line)", padding: 10 },
  editor: { width: "100%", minHeight: 190, resize: "vertical", boxSizing: "border-box", background: "#0B1020", color: "#D9E4FF", border: "1px solid #202A46", borderRadius: 8, padding: 12, fontFamily: "var(--mono)", fontSize: 12, lineHeight: 1.55, outline: "none" },
  footer: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginTop: 8 },
  note: { fontSize: 10.5, color: "var(--ink-soft)" },
  run: { border: 0, borderRadius: 7, padding: "7px 12px", background: "var(--primary)", color: "white", fontWeight: 700, cursor: "pointer" },
  error: { marginTop: 8, padding: 8, borderRadius: 7, background: "var(--danger-soft)", color: "var(--danger)", fontSize: 12 },
};
