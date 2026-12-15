import { useEffect, useRef, useState } from "react";
import MyGovernance from "./MyGovernance";
import {
  GenieResult, ApiError,
  GuardrailActivityEntry, GuardrailInfo, HitlReview,
  fetchGuardrailActivity, fetchGuardrailsInfo, fetchHitlQueue, decideHitlCase,
} from "../lib/api";

interface Props {
  token: string;
  lastResult: GenieResult | null;
  userId: string;
  canAudit: boolean;
  canReview: boolean;
  onClose: () => void;
  onSessionExpired?: () => void;
}

// "grounding" and "audit" tabs removed on purpose:
//  - Grounding now shows as a badge directly on the Ask AI/Genie result
//    card itself (ChatDataChart-adjacent — see ChatPage.tsx/GeniePage.tsx),
//    not tucked away in a separate panel tab nobody opens.
//  - Audit Log is Platform Super Admin-only now (Master Admin's own Audit
//    Log tab, tenant + user filterable) — an ordinary tenant user's own
//    Governance panel no longer shows the raw audit trail at all.
type Tab = "mine" | "activity" | "hitl" | "sql" | "guardrails";

export default function GovernancePanel({ token, lastResult, userId, canAudit, canReview, onClose, onSessionExpired }: Props) {
  // "activity" first — the guardrail proxy layer's live activity feed and
  // review queue are the thing worth leading with in a client demo, not
  // a per-question SQL/grounding tab that's empty until you've asked
  // something in Genie specifically.
  const [tab, setTab] = useState<Tab>("mine");

  const tabs: Tab[] = ["mine", ...(canAudit ? ["activity", "sql", "guardrails"] as Tab[] : []), ...(canAudit || canReview ? ["hitl"] as Tab[] : [])];
  const activeTab = tabs.includes(tab) ? tab : "mine";
  return (
    <div style={styles.overlay} onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="My Governance" style={styles.panel} onClick={(e) => e.stopPropagation()}>
        <div style={styles.header}>
          <div>
            <div style={styles.title}>My Governance</div>
            <div style={styles.subtitle}>
              Track your requests and review decisions. Review controls are available only to authorized reviewers.
            </div>
          </div>
          <button style={styles.closeBtn} onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>

        <div style={styles.tabs}>
          {tabs.map((t) => (
            <button
              key={t}
              style={{ ...styles.tabBtn, ...(activeTab === t ? styles.tabBtnActive : {}) }}
              onClick={() => setTab(t)}
            >
              {t === "mine" && "My requests"}
              {t === "activity" && "Tenant activity"}
              {t === "hitl" && "Review queue"}
              {t === "sql" && "SQL"}
              {t === "guardrails" && "Guardrails"}
            </button>
          ))}
        </div>

        <div style={styles.body}>
          {activeTab === "mine" && <MyGovernance token={token} onSessionExpired={onSessionExpired} />}
          {activeTab === "activity" && canAudit && <ActivityTab token={token} onSessionExpired={onSessionExpired} />}
          {activeTab === "hitl" && (canAudit || canReview) && <HitlTab canReview={canReview} userId={userId} token={token} onSessionExpired={onSessionExpired} />}
          {activeTab === "sql" && canAudit && <SqlTab result={lastResult} />}
          {activeTab === "guardrails" && canAudit && <GuardrailsTab token={token} result={lastResult} />}
        </div>
      </div>
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return <div style={styles.empty}>{text}</div>;
}

// Human-readable label + tone for each guardrail action name, so the
// demo reads as "Jailbreak attempt blocked" instead of the raw
// "chat.message.blocked" action string used internally.
function describeActivity(entry: GuardrailActivityEntry): { label: string; tone: "block" | "flag" | "warn" } {
  const policyFromDetails = (entry.details?.events?.[0]?.policy as string | undefined) || (entry.details?.check as string | undefined);
  if (entry.action === "chat.message.hitl_flagged") return { label: "Flagged for human review", tone: "flag" };
  if (entry.action === "chat.llm_guardrail_unavailable") return { label: entry.details?.request_stopped ? "Required safety check unavailable — request stopped" : "Safety check unavailable — historical event", tone: "warn" };
  if (entry.action === "chat.llm_unavailable") return { label: "AI provider unavailable", tone: "warn" };
  if (entry.action === "chat.message.blocked") {
    const reasonText = entry.details?.reason || (entry.details?.check === "off_topic" ? "Off-topic question" : undefined);
    if (policyFromDetails === "JAILBREAK" || entry.details?.layer === "llm" && !entry.details?.check) {
      return { label: "Jailbreak / prompt-injection attempt blocked", tone: "block" };
    }
    if (entry.details?.check === "off_topic") return { label: "Off-topic question blocked", tone: "block" };
    return { label: reasonText ? `Blocked — ${reasonText}` : "Question blocked by guardrail", tone: "block" };
  }
  return { label: entry.action, tone: "warn" };
}

function ActivityTab({ token, onSessionExpired }: { token: string; onSessionExpired?: () => void }) {
  const [entries, setEntries] = useState<GuardrailActivityEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchGuardrailActivity(token)
      .then(setEntries)
      .catch((e: ApiError) => {
        if (e.status === 401) onSessionExpired?.();
        setError(e.message);
      });
  }, [token]);

  if (error) return <Empty text={`Couldn't load guardrail activity: ${error}`} />;
  if (!entries) return <Empty text="Loading…" />;
  if (entries.length === 0) return <Empty text="No guardrail activity yet — ask a question in Ask AI to generate some." />;

  return (
    <div>
      <div style={styles.sectionLabel}>Recent proxy-layer decisions (this tenant)</div>
      {entries.map((e) => {
        const { label, tone } = describeActivity(e);
        return (
          <div key={e.id} style={styles.activityRow}>
            <span style={{ ...styles.activityDot, ...(tone === "block" ? styles.dotBlock : tone === "flag" ? styles.dotFlag : styles.dotWarn) }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={styles.activityLabel}>{label}</div>
              {e.details?.message && <div style={styles.activityMsg}>&ldquo;{String(e.details.message).slice(0, 140)}&rdquo;</div>}
              <div style={styles.activityTime}>{new Date(e.created_at).toLocaleString()}</div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function HitlTab({ token, userId, canReview, onSessionExpired }: { token: string; userId: string; canReview: boolean; onSessionExpired?: () => void }) {
  const [reviews, setReviews] = useState<HitlReview[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<"pending" | "hold" | "all">("pending");
  const [userFilter, setUserFilter] = useState<string>("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const loadSequence = useRef(0);

  function load() {
    const request = ++loadSequence.current;
    setReviews(null); setError(null);
    fetchHitlQueue(token, filter !== "all" ? filter : undefined, userFilter || undefined)
      .then(rows => { if (request === loadSequence.current) setReviews(rows); })
      .catch((e: ApiError) => {
        if (request !== loadSequence.current) return;
        if (e.status === 401) onSessionExpired?.();
        setError(e.message);
      });
  }

  useEffect(() => { load(); return () => { ++loadSequence.current; }; }, [token, filter, userFilter]);

  async function handleDecision(id: string, decision: "approved" | "rejected" | "hold") {
    setBusyId(id);
    try {
      await decideHitlCase(token, id, decision, notes[id]?.trim());
      load();
    } catch (e) {
      if (e instanceof ApiError) setError(e.message);
    } finally {
      setBusyId(null);
    }
  }

  if (error) return <div><Empty text={`Couldn't load the review queue: ${error}`} /><button onClick={load}>Refresh queue</button></div>;
  if (!reviews) return <Empty text="Loading…" />;

  // Derived from whatever's already loaded — no separate "list every
  // user in this tenant" endpoint needed just for a filter dropdown.
  // Switching this filter re-fetches from the server (see load() above),
  // so once a name is chosen the list still reflects the current
  // pending/all toggle correctly, not just what happened to be loaded
  // before the filter was picked.
  const knownUsers = Array.from(
    new Map(reviews.filter((r) => r.user_id).map((r) => [r.user_id as string, r.user_name || "Unknown"])).entries()
  );

  return (
    <div>
      <p>{canReview ? "You can review other members’ requests. Add a note before recording a decision. Approval does not automatically execute a query." : "Read-only review queue. You do not have permission to record decisions."}</p>
      <div style={styles.hitlFilterRow}>
        <div style={styles.sectionLabel}>Human-in-the-loop queue</div>
        <div style={styles.toggle}>
          <button
            style={{ ...styles.toggleBtn, ...(filter === "pending" ? styles.toggleBtnActive : {}) }}
            onClick={() => setFilter("pending")}
          >
            Pending
          </button>
          <button
            style={{ ...styles.toggleBtn, ...(filter === "all" ? styles.toggleBtnActive : {}) }}
            onClick={() => setFilter("all")}
          >
            All (history)
          </button>
          <button style={styles.toggleBtn} onClick={() => setFilter("hold")}>On hold</button>
        </div>
      </div>

      {knownUsers.length > 0 && (
        <select
          style={styles.userFilterSelect}
          value={userFilter}
          onChange={(e) => setUserFilter(e.target.value)}
        >
          <option value="">All users</option>
          {knownUsers.map(([id, name]) => (
            <option key={id} value={id}>{name}</option>
          ))}
        </select>
      )}

      {reviews.length === 0 ? (
        <Empty text={filter === "pending" ? "No cases waiting for review." : "No HITL cases recorded yet."} />
      ) : (
        reviews.map((r) => (
          <div key={r.id} style={styles.hitlCard}>
            <div style={styles.hitlQuestion}>&ldquo;{r.question}&rdquo;</div>
            <div style={styles.hitlMeta}>
              {r.check_type} · asked by {r.user_name || "unknown user"} · {new Date(r.created_at).toLocaleString()}
            </div>
            <div style={styles.hitlReason}>{r.reason}</div>
            {(r.status === "pending" || r.status === "hold") && canReview && r.user_id !== userId ? (
              <div>
                <label htmlFor={`review-note-${r.id}`}>Review note (8–1000 characters)</label>
                <textarea id={`review-note-${r.id}`} value={notes[r.id] || ""} maxLength={1000} style={{ width: "100%", boxSizing: "border-box", marginTop: 6 }} onChange={e => setNotes(previous => ({ ...previous, [r.id]: e.target.value }))} />
              <div style={styles.hitlActions}>
                <button
                  style={styles.approveBtn}
                  disabled={busyId === r.id || (notes[r.id] || "").trim().length < 8}
                  onClick={() => handleDecision(r.id, "approved")}
                >
                  ✓ Approve
                </button>
                <button
                  style={styles.holdBtn}
                  disabled={busyId === r.id || (notes[r.id] || "").trim().length < 8}
                  onClick={() => handleDecision(r.id, "hold")}
                >
                  ⏸ Hold
                </button>
                <button
                  style={styles.rejectBtn}
                  disabled={busyId === r.id || (notes[r.id] || "").trim().length < 8}
                  onClick={() => handleDecision(r.id, "rejected")}
                >
                  ✕ Reject
                </button>
              </div>
              </div>
            ) : (
              <div style={{
                ...styles.hitlStatusBadge,
                ...(r.status === "approved" ? styles.hitlApproved : r.status === "rejected" ? styles.hitlRejected : r.status === "hold" ? styles.hitlHold : {}),
              }}>
                {{ pending: "Waiting for review", hold: "On hold", approved: "Approved", rejected: "Rejected" }[r.status]}{r.reviewed_by_name ? ` by ${r.reviewed_by_name}` : ""}
                {r.reviewed_at && ` · ${new Date(r.reviewed_at).toLocaleString()}`}
              </div>
            )}
            {r.status === "hold" && (
              <div style={{ ...styles.hitlStatusBadge, ...styles.hitlHold }}>
                On hold — awaiting a final decision
              </div>
            )}
          </div>
        ))
      )}
    </div>
  );
}

function SqlTab({ result }: { result: GenieResult | null }) {
  if (!result) return <Empty text="Ask a question first — the generated SQL will appear here." />;
  if (!result.sql) return <Empty text="Genie didn't generate SQL for the last question (e.g. it was out of scope)." />;
  return <pre style={styles.code}>{result.sql}</pre>;
}

function GuardrailsTab({ token, result }: { token: string; result: GenieResult | null }) {
  const [info, setInfo] = useState<GuardrailInfo[] | null>(null);

  useEffect(() => {
    fetchGuardrailsInfo(token).then(setInfo).catch(() => setInfo([]));
  }, [token]);

  const { input_events, llm_check } = result?.guardrails ?? { input_events: [], llm_check: null };

  return (
    <div>
      <div style={styles.sectionLabel}>What's protecting your questions</div>
      {info === null && <Empty text="Loading…" />}
      {info?.map((g) => (
        <div key={g.name} style={styles.guardrailInfoCard}>
          <div style={styles.guardrailInfoName}>{g.name}</div>
          <div style={styles.guardrailInfoStage}>{g.stage}</div>
          <div style={styles.guardrailInfoDesc}>{g.description}</div>
        </div>
      ))}

      <div style={{ ...styles.sectionLabel, marginTop: 20 }}>Regex pre-checks on your last question</div>
      {!result ? (
        <Empty text="Ask a question first — guardrail activity will appear here." />
      ) : input_events.length === 0 ? (
        <Empty text="No regex guardrail events on the last question." />
      ) : (
        input_events.map((e, i) => (
          <div key={i} style={styles.eventRow}>
            <span style={styles.eventPolicy}>{e.policy}</span>
            <span style={styles.eventDetail}>{e.detail}</span>
          </div>
        ))
      )}
      {result && (
        <>
          <div style={{ ...styles.sectionLabel, marginTop: 16 }}>LLM semantic check (second pass)</div>
          {llm_check?.ran ? (
            <div style={styles.eventRow}>
              <span style={styles.eventPolicy}>PASSED</span>
              <span style={styles.eventDetail}>via {llm_check.provider_used}</span>
            </div>
          ) : (
            <Empty text="LLM check did not run this time (all providers unreachable, or the question was already blocked by regex)." />
          )}
        </>
      )}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  overlay: {
    position: "fixed",
    inset: 0,
    background: "rgba(18,22,28,0.35)",
    display: "flex",
    justifyContent: "flex-end",
    zIndex: 50,
  },
  panel: {
    width: "min(520px, 100%)",
    height: "100%",
    background: "var(--surface)",
    borderLeft: "1px solid var(--line)",
    display: "flex",
    flexDirection: "column",
    boxShadow: "-8px 0 24px rgba(18,22,28,0.08)",
  },
  header: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "flex-start",
    padding: "18px 20px",
    borderBottom: "1px solid var(--line)",
  },
  title: { fontWeight: 700, fontSize: 15 },
  subtitle: { fontSize: 11.5, color: "var(--ink-soft)", marginTop: 3, maxWidth: 360 },
  closeBtn: {
    background: "none",
    border: "none",
    fontSize: 16,
    cursor: "pointer",
    color: "var(--ink-soft)",
    padding: 4,
  },
  tabs: { display: "flex", borderBottom: "1px solid var(--line)", padding: "0 12px" },
  tabBtn: {
    background: "none",
    border: "none",
    borderBottom: "2px solid transparent",
    padding: "12px 12px",
    fontSize: 12.5,
    fontWeight: 600,
    color: "var(--ink-soft)",
    cursor: "pointer",
  },
  tabBtnActive: {
    color: "var(--accent)",
    borderBottom: "2px solid var(--accent)",
  },
  // minHeight: 0 lets this pane actually shrink and scroll internally
  // instead of forcing the fixed-height panel taller than the viewport
  // once the audit log (or any tab) has enough content — same bug as
  // ChatPage's messages pane.
  body: { padding: 20, overflowY: "auto", flex: 1, minHeight: 0 },
  empty: { fontSize: 13, color: "var(--ink-soft)", lineHeight: 1.6 },
  code: {
    background: "var(--paper)",
    border: "1px solid var(--line)",
    borderRadius: 6,
    padding: 12,
    fontFamily: "var(--mono)",
    fontSize: 12,
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
  },
  sectionLabel: {
    fontSize: 11,
    fontFamily: "var(--mono)",
    letterSpacing: 0.5,
    textTransform: "uppercase",
    color: "var(--ink-soft)",
    marginBottom: 8,
  },
  eventRow: {
    display: "flex",
    gap: 10,
    padding: "8px 0",
    borderBottom: "1px solid var(--line)",
    fontSize: 12.5,
  },
  eventPolicy: {
    fontFamily: "var(--mono)",
    fontWeight: 700,
    color: "var(--primary)",
    flexShrink: 0,
  },
  eventDetail: { color: "var(--ink-soft)" },
  // Activity tab
  activityRow: {
    display: "flex", gap: 10, padding: "10px 0", borderBottom: "1px solid var(--line)",
  },
  activityDot: { width: 8, height: 8, borderRadius: "50%", marginTop: 5, flexShrink: 0 },
  dotBlock: { background: "var(--danger)" },
  dotFlag: { background: "#F4B942" },
  dotWarn: { background: "var(--ink-soft)" },
  activityLabel: { fontSize: 12.5, fontWeight: 600, color: "var(--ink)" },
  activityMsg: { fontSize: 11.5, color: "var(--ink-soft)", marginTop: 2, fontStyle: "italic" },
  activityTime: { fontSize: 10.5, color: "var(--ink-soft)", marginTop: 3 },
  // HITL tab
  hitlFilterRow: { display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 },
  toggle: { display: "flex", gap: 4 },
  toggleBtn: {
    fontSize: 11, padding: "3px 10px", borderRadius: 6, border: "1px solid var(--line)",
    background: "var(--surface)", color: "var(--ink)", cursor: "pointer",
  },
  toggleBtnActive: { background: "var(--primary)", color: "#fff", borderColor: "var(--primary)" },
  hitlCard: {
    background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8,
    padding: 12, marginBottom: 10,
  },
  hitlQuestion: { fontSize: 13, fontWeight: 600, color: "var(--ink)" },
  hitlMeta: { fontSize: 10.5, color: "var(--ink-soft)", marginTop: 3, textTransform: "uppercase", fontFamily: "var(--mono)", letterSpacing: 0.3 },
  hitlReason: { fontSize: 12, color: "var(--ink-soft)", marginTop: 8, lineHeight: 1.5 },
  hitlActions: { display: "flex", gap: 6, marginTop: 10 },
  approveBtn: {
    flex: 1, fontSize: 11, fontWeight: 600, padding: "7px 8px", borderRadius: 6,
    border: "1px solid var(--success, #168A52)", background: "transparent", color: "#168A52", cursor: "pointer",
  },
  holdBtn: {
    flex: 1, fontSize: 11, fontWeight: 600, padding: "7px 8px", borderRadius: 6,
    border: "1px solid #B8860B", background: "transparent", color: "#B8860B", cursor: "pointer",
  },
  rejectBtn: {
    flex: 1, fontSize: 11, fontWeight: 600, padding: "7px 8px", borderRadius: 6,
    border: "1px solid var(--danger)", background: "transparent", color: "var(--danger)", cursor: "pointer",
  },
  hitlStatusBadge: { display: "inline-block", marginTop: 10, fontSize: 11, fontWeight: 600, padding: "4px 10px", borderRadius: 6 },
  hitlApproved: { background: "rgba(22,138,82,0.12)", color: "#168A52" },
  hitlRejected: { background: "var(--danger-soft)", color: "var(--danger)" },
  hitlHold: { background: "rgba(184,134,11,0.12)", color: "#B8860B", marginLeft: 6 },
  userFilterSelect: {
    width: "100%", marginBottom: 12, padding: "7px 10px", fontSize: 12.5,
    border: "1px solid var(--line)", borderRadius: 6, background: "var(--surface)", color: "var(--ink)",
  },
  guardrailInfoCard: {
    background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8,
    padding: 12, marginBottom: 8,
  },
  guardrailInfoName: { fontSize: 12.5, fontWeight: 700, color: "var(--ink)" },
  guardrailInfoStage: { fontSize: 10.5, color: "var(--primary)", marginTop: 2, fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: 0.3 },
  guardrailInfoDesc: { fontSize: 12, color: "var(--ink-soft)", marginTop: 5, lineHeight: 1.5 },
};
