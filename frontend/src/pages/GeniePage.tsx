import type { ChartConfig } from "../components/ChatDataChart";
import { useState } from "react";
import {
  askGenie, GenieResult, ApiError, GuardrailEvent, pinItem, deletePinnedItem,
} from "../lib/api";
import AnalyticalResponse from "../components/AnalyticalResponse";
import QueryOutcome from "../components/QueryOutcome";
import { geniePresentation } from "../lib/geniePresentation";
import MarkdownLite from "../components/MarkdownLite";
import { truncateTitle } from "../lib/text";
import QueryParametersPanel from "../components/QueryParametersPanel";

interface Props {
  token: string;
  onResult: (result: GenieResult) => void;
  sessionExpired: boolean;
  onSessionExpired: () => void;
}

export default function GeniePage({ token, onResult, sessionExpired, onSessionExpired }: Props) {
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GenieResult | null>(null);
  const [blockedEvents, setBlockedEvents] = useState<GuardrailEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pinned, setPinned] = useState(false);
  const [chartPinId, setChartPinId] = useState<string | null>(null);
  const [lastQuestion, setLastQuestion] = useState("");



  async function handleAsk(overrideQuestion?: string) {
    const q = overrideQuestion ?? question;
    if (!q.trim() || loading || sessionExpired) return;
    setLastQuestion(q);
    setLoading(true);
    setResult(null);
    setError(null);
    setBlockedEvents(null);
    setPinned(false);
    setChartPinId(null);
    try {
      const r = await askGenie(token, q);
      setResult(r);
      onResult(r);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        onSessionExpired();
        setError("Your session has expired — sign in again to ask new questions.");
      } else if (e instanceof ApiError && e.events) {
        setBlockedEvents(e.events);
      } else if (e instanceof Error) {
        setError(e.message);
      }
    } finally {
      setLoading(false);
    }
  }

  async function handlePin() {
    if (!result) return;
    try {
      await pinItem(token, "genie", "table", truncateTitle(question) || "Genie result", {
        columns: result.columns, rows: result.rows,
      });
      setPinned(true);
    } catch {
      /* non-critical */
    }
  }

  async function handlePinChart(chartConfig?: ChartConfig) {
    if (!result) return;
    try {
      if (chartPinId) {
        await deletePinnedItem(token, chartPinId);
        setChartPinId(null);
      } else {
        const { id } = await pinItem(token, "genie", "chart", chartConfig?.title?.trim() || truncateTitle(question) || "Genie chart", {
          columns: result.columns, rows: result.rows, chartConfig,
        });
        setChartPinId(id);
      }
    } catch {
      /* non-critical */
    }
  }

  const { queryConfirmed, hasRows, hasNumeric, outcome } = geniePresentation(result);

  return (
    <div className="rz-two-col" style={styles.pageWithSidebar}>
      <aside className="rz-col-left rz-card-col" style={styles.sidebar}>
        <QueryParametersPanel
          engine="genie"
          token={token}
          disabled={loading || sessionExpired}
          onCreateQuery={(query) => setQuestion(query)}
          onRunQuery={(query) => handleAsk(query)}
        />
      </aside>

      <div className="rz-col-main" style={styles.page}>
      <div style={styles.threadBar}>
        <div style={styles.threadTitle}>
          <span style={styles.threadLabel}>Genie conversation</span>
          <strong>{lastQuestion ? truncateTitle(lastQuestion, 70) : "New analytical conversation"}</strong>
        </div>
        <button style={styles.rerunBtn} disabled={!lastQuestion || loading || sessionExpired} onClick={() => handleAsk(lastQuestion)}>↻ Rerun</button>
      </div>
      <div style={styles.promptCard}>
        <label style={styles.label} htmlFor="question">Ask your data</label>
        <div style={styles.inputRow}>
          <textarea
            id="question"
            style={styles.textarea}
            rows={2}
            placeholder="Ask your question..."
            value={question}
            disabled={sessionExpired}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); handleAsk(); } }}
          />
          <button style={styles.askButton} onClick={() => handleAsk()} disabled={loading || sessionExpired}>
            {loading ? "Asking…" : "Ask"}
          </button>
        </div>
        <div style={styles.inputHint}>Ctrl/Cmd + Enter to run · Parameters are configured per tenant.</div>
        {sessionExpired && (
          <div style={styles.sessionNote}>Your session has expired — sign in again (top right) to ask new questions.</div>
        )}
      </div>
      {loading && <div role="status" style={styles.noRows}>Waiting for Genie’s response…</div>}

      {blockedEvents && (
        <div style={styles.blockedCard}>
          <div style={styles.blockedTitle}>This question was blocked by a safety guardrail</div>
          {blockedEvents.map((e, i) => (
            <div key={i} style={styles.blockedEvent}>
              <span style={styles.blockedPolicy}>{e.policy}</span>
              <span>{e.detail}</span>
            </div>
          ))}
        </div>
      )}

      {error && <div style={styles.errorCard}>{error}</div>}

      {result && !blockedEvents && (
        <div style={styles.resultCard}>
          <div style={styles.resultHeader}>
            {result.summary && (
              <div style={styles.summary}>
                <MarkdownLite text={result.summary} />
              </div>
            )}
            <div style={styles.cornerBadges}>
              {hasNumeric && result.guardrails.grounding && (
                <span
                  style={{
                    ...styles.groundingBadge,
                    ...(result.guardrails.grounding.flagged ? styles.groundingBadgeFlagged : styles.groundingBadgeOk),
                  }}
                  title="Numeric consistency check against returned rows; this is not proof of result accuracy."
                >
                  {result.guardrails.grounding.flagged ? "⚠" : "✓"} Grounding {result.guardrails.grounding.score}/100
                </span>
              )}
              {hasRows && <button style={styles.pinButton} onClick={handlePin} disabled={pinned}>
                {pinned ? "📌 Pinned" : "📌 Pin text"}
              </button>}
            </div>
          </div>

          <QueryOutcome status={outcome} />
          {!queryConfirmed && <p style={styles.noRows}>Specify a dataset you can access, for example: “How many records are in [dataset name]?” This reply is not a record count.</p>}
          <AnalyticalResponse
            token={token}
            summary={result.summary}
            hideSummary
            data={hasRows ? { columns: result.columns, rows: result.rows } : null}
            sql={queryConfirmed ? result.sql : null}
            processingStatus={null}
            onPinChart={(chartConfig) => handlePinChart(chartConfig)}
            chartPinned={Boolean(chartPinId)}
            onDataChange={(next) => setResult(prev => prev ? { ...prev, columns: next.columns, rows: next.rows, row_count: next.rows.length } : prev)}
          />
          {hasNumeric && (
            <div style={styles.chartPinRow}>
              <button style={styles.pinButton} onClick={() => handlePinChart()}>
                {chartPinId ? "📊 Unpin chart" : "📊 Pin chart"}
              </button>
            </div>
          )}
        </div>
      )}
      </div>
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  pageWithSidebar: {},
  sidebar: { padding: 20 },
  sideLabel: {
    fontSize: 11.5, fontFamily: "var(--mono)", letterSpacing: 0.5, textTransform: "uppercase",
    color: "var(--ink-soft)", marginBottom: 14,
  },
  configNote: { fontSize: 12.5, color: "var(--ink-soft)", lineHeight: 1.5 },
  fieldLabel: { display: "block", fontSize: 12.5, color: "var(--ink-soft)", marginBottom: 6, marginTop: 14 },
  select: {
    width: "100%", padding: "9px 10px", fontSize: 13.5, border: "1px solid var(--line)",
    borderRadius: 6, color: "var(--primary)", fontWeight: 600, background: "var(--surface)",
  },
  applyBtn: {
    width: "100%", marginTop: 20, padding: "10px 0", background: "var(--primary)", color: "white",
    border: "none", borderRadius: 8, fontWeight: 700, fontSize: 13, cursor: "pointer",
  },
  suggestionList: { display: "flex", flexDirection: "column", gap: 6 },
  suggestionBtn: {
    textAlign: "left", fontSize: 12.5, padding: "8px 10px", border: "1px solid var(--line)",
    borderRadius: 6, background: "var(--surface)", color: "var(--ink)", cursor: "pointer",
  },
  // overflowY: "auto" is the piece that was missing — min-height:0 (from
  // the .rz-col-main CSS class) lets this pane shrink to fit, but without
  // an explicit overflow here, content taller than that shrunk box just
  // gets clipped by the outer .rz-two-col (overflow:hidden) with no way
  // to reach the hidden part — exactly the "content goes off-screen with
  // no scrollbar" symptom.
  // No maxWidth/margin:auto — previously centered the card in a fixed
  // 860px column, leaving large empty gaps on both sides on wider
  // screens. Now it fills the available width instead.
  page: { flex: 1, padding: "32px 32px 60px", overflowY: "auto" },
  promptCard: {
    background: "var(--surface)",
    border: "1px solid var(--line)",
    borderRadius: 10,
    padding: 20,
    marginBottom: 20,
  },
  label: {
    display: "block",
    fontSize: 11.5,
    fontFamily: "var(--mono)",
    letterSpacing: 0.5,
    textTransform: "uppercase",
    color: "var(--ink-soft)",
    marginBottom: 10,
  },
  threadBar: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 10 },
  threadTitle: { display: "flex", alignItems: "center", gap: 8, minWidth: 0, color: "var(--ink)", fontSize: 12 },
  threadLabel: { fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: .4, fontSize: 9.5, color: "var(--ink-soft)" },
  rerunBtn: { border: "1px solid var(--line)", background: "var(--surface)", color: "var(--ink)", borderRadius: 7, padding: "6px 9px", cursor: "pointer", fontSize: 11, fontWeight: 700 },
  inputRow: { display: "flex", gap: 10 },
  textarea: { flex: 1, minHeight: 52, maxHeight: 170, resize: "vertical", padding: "11px 14px", fontSize: 14, lineHeight: 1.5, border: "1px solid var(--line)", borderRadius: 8, outline: "none", fontFamily: "var(--sans)", background: "var(--surface)", color: "var(--ink)" },
  inputHint: { marginTop: 6, fontSize: 10.5, color: "var(--ink-soft)" },
  askButton: {
    padding: "0 20px",
    background: "var(--primary)",
    color: "white",
    border: "none",
    borderRadius: 8,
    fontWeight: 600,
    fontSize: 13.5,
    cursor: "pointer",
  },
  sessionNote: {
    marginTop: 10,
    fontSize: 12.5,
    color: "#8A5A00",
  },
  blockedCard: {
    background: "var(--danger-soft)",
    border: "1px solid rgba(179,38,30,0.25)",
    borderRadius: 10,
    padding: 16,
    marginBottom: 20,
  },
  blockedTitle: { fontWeight: 700, color: "var(--danger)", marginBottom: 8, fontSize: 13.5 },
  blockedEvent: { display: "flex", gap: 10, fontSize: 12.5, color: "var(--ink)", padding: "4px 0" },
  blockedPolicy: { fontFamily: "var(--mono)", fontWeight: 700 },
  errorCard: {
    background: "var(--paper)",
    border: "1px solid var(--line)",
    borderRadius: 10,
    padding: 16,
    fontSize: 13,
    color: "var(--ink-soft)",
    marginBottom: 20,
  },
  resultCard: {
    background: "var(--surface)",
    border: "1px solid var(--line)",
    borderRadius: 10,
    padding: 20,
  },
  resultHeader: { display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 },
  pinButton: {
    flexShrink: 0, fontSize: 12, background: "none", border: "1px solid var(--line)", borderRadius: 6,
    padding: "6px 10px", cursor: "pointer", color: "var(--ink-soft)",
  },
  chartPinRow: { display: "flex", justifyContent: "flex-end", marginBottom: 8 },
  summary: { fontSize: 14.5, lineHeight: 1.6, marginTop: 0, marginBottom: 16 },
  cornerBadges: { display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6, flexShrink: 0 },
  groundingBadge: { fontSize: 11, fontFamily: "var(--mono)", borderRadius: 4, padding: "3px 7px", border: "1px solid", whiteSpace: "nowrap" },
  groundingBadgeOk: { background: "rgba(22,138,82,0.08)", color: "#168A52", borderColor: "rgba(22,138,82,0.3)" },
  groundingBadgeFlagged: { background: "#FFF7E6", color: "#8A5A00", borderColor: "#F0C36D" },
  tableWrap: { overflowX: "auto", border: "1px solid var(--line)", borderRadius: 8 },
  table: { width: "100%", borderCollapse: "collapse", fontSize: 12.5 },
  th: {
    textAlign: "left",
    padding: "8px 10px",
    background: "var(--paper)",
    borderBottom: "1px solid var(--line)",
    fontFamily: "var(--mono)",
    fontWeight: 600,
    whiteSpace: "nowrap",
  },
  td: {
    padding: "8px 10px",
    borderBottom: "1px solid var(--line)",
    whiteSpace: "nowrap",
  },
  noRows: { fontSize: 13, color: "var(--ink-soft)" },
};
