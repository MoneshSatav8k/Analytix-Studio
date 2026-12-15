import { useEffect, useState } from "react";

export const EXECUTION_STEPS = [
  { key: "understanding", label: "Understanding the question...", detail: "Intent parsing & semantic routing" },
  { key: "data", label: "Finding the right data", detail: "Schema lookup & table discovery" },
  { key: "planning", label: "Drafting a step-by-step plan to calculate the answer", detail: "Planning" },
  { key: "result", label: "Preliminary result", detail: "Intermediate execution — click to view" },
  { key: "inspect", label: "Inspecting...", detail: "Validation / error self-correction" },
] as const;

interface Props {
  loading: boolean;
  completed?: boolean;
  processingStatus?: string[] | null;
  activeIndex?: number;
  compact?: boolean;
  collapsible?: boolean;
  defaultOpen?: boolean;
}

export default function ExecutionStepper({ loading, completed = false, processingStatus, activeIndex, compact = false, collapsible = false, defaultOpen = false }: Props) {
  const [localIndex, setLocalIndex] = useState(0);

  useEffect(() => {
    if (!loading) return;
    setLocalIndex(0);
    const timer = window.setInterval(() => setLocalIndex((v) => Math.min(v + 1, EXECUTION_STEPS.length - 1)), 900);
    return () => window.clearInterval(timer);
  }, [loading]);

  const current = activeIndex ?? localIndex;
  const done = completed || (!loading && !!processingStatus);

  const body = (
    <div style={styles.steps}>
      {EXECUTION_STEPS.map((step, index) => {
        const stepDone = done || index < current;
        const active = !done && index === current;
        const backendText = processingStatus?.[index];
        return (
          <div key={step.key} style={styles.stepRow}>
            <div style={{ ...styles.dot, ...(stepDone ? styles.dotDone : {}), ...(active ? styles.dotActive : {}) }}>
              {stepDone ? "✓" : index + 1}
            </div>
            <div style={styles.stepBody}>
              <div style={{ ...styles.stepLabel, ...(active ? styles.stepLabelActive : {}) }}>{backendText || step.label}</div>
              <div style={styles.detail}>{step.detail}</div>
            </div>
          </div>
        );
      })}
    </div>
  );

  if (collapsible && !loading) {
    return (
      <details style={{ ...styles.wrap, ...(compact ? styles.compact : {}) }} open={defaultOpen}>
        <summary style={styles.summary}>
          <span style={styles.completeIcon}>✓</span>
          <span style={styles.title}>Execution complete</span>
          <span style={styles.expandHint}>View details</span>
        </summary>
        <div style={styles.collapsedBody}>{body}</div>
      </details>
    );
  }

  return (
    <div style={{ ...styles.wrap, ...(compact ? styles.compact : {}) }}>
      <div style={styles.header}>
        <span style={styles.title}>{loading ? "Agent execution" : "Execution complete"}</span>
        {loading && <span style={styles.live}>LIVE</span>}
      </div>
      {body}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  wrap: { border: "1px solid var(--line)", borderRadius: 10, background: "var(--paper)", padding: 12, marginBottom: 12 },
  compact: { marginBottom: 8, padding: 10 },
  header: { display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 },
  title: { fontSize: 11, fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: .5, color: "var(--ink-soft)", fontWeight: 700 },
  live: { fontSize: 9, fontFamily: "var(--mono)", color: "var(--primary)", border: "1px solid var(--primary)", borderRadius: 999, padding: "2px 6px" },
  steps: { display: "grid", gap: 8 },
  stepRow: { display: "flex", gap: 9, alignItems: "flex-start" },
  dot: { width: 21, height: 21, flex: "0 0 21px", borderRadius: "50%", border: "1px solid var(--line)", display: "grid", placeItems: "center", fontSize: 9, fontFamily: "var(--mono)", color: "var(--ink-soft)", background: "var(--surface)" },
  dotDone: { background: "var(--accent-soft)", color: "var(--accent)", borderColor: "rgba(22,138,82,.35)" },
  dotActive: { background: "var(--primary-soft)", color: "var(--primary)", borderColor: "var(--primary)" },
  stepBody: { minWidth: 0 },
  stepLabel: { fontSize: 12, color: "var(--ink)", lineHeight: 1.35 },
  stepLabelActive: { color: "var(--primary)", fontWeight: 700 },
  detail: { fontSize: 10.5, color: "var(--ink-soft)", marginTop: 1 },
  summary: { display: "flex", alignItems: "center", gap: 8, cursor: "pointer", listStyle: "none" },
  completeIcon: { width: 20, height: 20, borderRadius: "50%", display: "grid", placeItems: "center", background: "var(--accent-soft)", color: "var(--accent)", fontSize: 11, fontWeight: 800 },
  expandHint: { marginLeft: "auto", color: "var(--primary)", fontSize: 10.5, fontWeight: 700 },
  collapsedBody: { marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--line)" },
};
