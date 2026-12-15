import type { ChartConfig } from "../components/ChatDataChart";
import { useState, useRef, useEffect } from "react";
import {
  sendChatMessage, assistChatPrompt, fetchConversations, fetchConversationMessages, fetchUseCases, pinItem, deletePinnedItem, deleteConversation,
  BuilderSelection, submitFeedback, ApiError, GuardrailEvent, ConversationSummary, UseCase, ChatChartData, GenieResult,
} from "../lib/api";
import ConfirmDialog from "../components/ConfirmDialog";
import ConversationHistoryPanel from "../components/ConversationHistoryPanel";
import MarkdownLite from "../components/MarkdownLite";
import { truncateTitle } from "../lib/text";
import QueryParametersPanel from "../components/QueryParametersPanel";
import AnalyticalResponse from "../components/AnalyticalResponse";
import QueryOutcome from "../components/QueryOutcome";

const SIDEBAR_VISIBLE_LIMIT = 6;

interface Props {
  token: string;
  sessionExpired: boolean;
  onSessionExpired: () => void;
  pendingQuestion?: string | null;
  onPendingQuestionConsumed?: () => void;
  // Optional so ChatPage doesn't hard-require a caller that doesn't
  // care (e.g. tests) — but AppShell wires this to the same lastResult
  // state Genie feeds, so the Governance panel's SQL/Guardrails/
  // Grounding tabs reflect Ask AI activity too, not just Genie's.
  onResult?: (result: GenieResult) => void;
}

interface DisplayMessage {
  role: "user" | "assistant";
  content: string;
  toolUsed?: boolean;
  toolAvailable?: boolean;
  blockedEvents?: GuardrailEvent[] | null;
  chartData?: ChatChartData | null;
  grounding?: { score: number; flagged: boolean } | null;
  intent?: Record<string, any> | null;
  conversationContext?: Record<string, any> | null;
  processingStatus?: string[];
  executionStatus?: string;
  traceability?: Record<string, any> | null;
  needsClarification?: boolean;
  clarificationOptions?: string[];
  feedbackGiven?: "helpful" | "not_helpful" | null;
  // Presence of an id means "currently pinned" — tracked separately for
  // text vs. chart, since either, both, or neither may be pinned
  // independently for the same message.
  textPinId?: string | null;
  chartPinId?: string | null;
}

function formatRelativeTime(iso: string): string {
  const date = new Date(iso);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMin = Math.round(diffMs / 60000);
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin} minute${diffMin === 1 ? "" : "s"} ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `${diffHr} hour${diffHr === 1 ? "" : "s"} ago`;
  const isSameYear = date.getFullYear() === now.getFullYear();
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: isSameYear ? undefined : "numeric" });
}

function isToday(iso: string): boolean {
  const d = new Date(iso);
  const now = new Date();
  return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
}

function groupConversationsByDate(conversations: ConversationSummary[]): { label: string; items: ConversationSummary[] }[] {
  const today = conversations.filter((c) => isToday(c.updated_at));
  const previous = conversations.filter((c) => !isToday(c.updated_at));
  const groups: { label: string; items: ConversationSummary[] }[] = [];
  if (today.length > 0) groups.push({ label: "Today", items: today });
  if (previous.length > 0) groups.push({ label: "Previous", items: previous });
  return groups;
}

function stripSuggestedQuestions(markdown: string): string {
  return markdown
    .replace(/(?:^|\n)#{1,6}\s*Suggested\s+(?:Next\s+)?Questions\s*\n[\s\S]*?(?=\n---|\n#{1,6}\s|$)/i, "")
    .replace(/\n---\s*$/g, "")
    .trim();
}

export default function ChatPage({ token, sessionExpired, onSessionExpired, pendingQuestion, onPendingQuestionConsumed, onResult }: Props) {
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [input, setInput] = useState("");
  const [draftSelection, setDraftSelection] = useState<BuilderSelection | undefined>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastQuestion, setLastQuestion] = useState("");
  const [lastGuidedSelection, setLastGuidedSelection] = useState<BuilderSelection | undefined>();
  const [promptHelp, setPromptHelp] = useState<any | null>(null);
  const [promptHelpLoading, setPromptHelpLoading] = useState(false);
  const [accessRevision, setAccessRevision] = useState(0);
  useEffect(() => {
    const refresh = () => { ++promptAssistSeq.current; setPromptHelp(null); setAccessRevision(v => v + 1); };
    window.addEventListener("analytix:access-changed", refresh);
    window.addEventListener("focus", refresh);
    return () => { window.removeEventListener("analytix:access-changed", refresh); window.removeEventListener("focus", refresh); };
  }, []);

  const [historyOpen, setHistoryOpen] = useState(false);
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement>(null);
  const promptAssistSeq = useRef(0);

  function refreshConversations() {
    fetchConversations(token).then(setConversations).catch(() => {});
  }

  useEffect(() => {
    refreshConversations();
    fetchUseCases(token).then(setUseCases).catch(() => {});
  }, [token]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);



  useEffect(() => {
    if (pendingQuestion) {
      send(pendingQuestion);
      onPendingQuestionConsumed?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingQuestion]);

  async function openConversation(id: string) {
    setConversationId(id);
    try {
      const msgs = await fetchConversationMessages(token, id);
      setMessages(msgs.map((m) => ({ role: m.role, content: m.content, chartData: m.chart_data ?? null })));
    } catch {
      setMessages([]);
    }
  }

  function startNewConversation() {
    setInput(""); setDraftSelection(undefined); setLastGuidedSelection(undefined); setLastQuestion("");
    setConversationId(null);
    setMessages([]);
    setError(null);
  }

  async function handleDeleteConversation(e: React.MouseEvent, id: string) {
    e.stopPropagation();
    setPendingDeleteId(id);
  }

  async function confirmDelete() {
    if (!pendingDeleteId) return;
    await deleteConversation(token, pendingDeleteId);
    if (pendingDeleteId === conversationId) {
      startNewConversation();
    }
    setPendingDeleteId(null);
    refreshConversations();
  }

  useEffect(() => {
    const requestId = ++promptAssistSeq.current;
    setPromptHelp(null);
    const text = input.trim();
    if (text.length < 3 || loading || sessionExpired) {
      setPromptHelp(null);
      setPromptHelpLoading(false);
      return;
    }

    const timer = window.setTimeout(async () => {
      setPromptHelpLoading(true);
      try {
        const res = await assistChatPrompt(token, text);
        // Ignore an older response if the user has already typed more text.
        if (requestId === promptAssistSeq.current) setPromptHelp(res);
      } catch (e) {
        // Suggestions are optional UI help. Never interrupt the user while typing.
        if (e instanceof ApiError && e.status === 401) onSessionExpired();
        if (requestId === promptAssistSeq.current) setPromptHelp(null);
      } finally {
        if (requestId === promptAssistSeq.current) setPromptHelpLoading(false);
      }
    }, 450);

    return () => window.clearTimeout(timer);
  }, [input, token, loading, sessionExpired, onSessionExpired, accessRevision]);

  async function send(userText: string, guidedSelection?: BuilderSelection) {
    if (!userText.trim() || loading || sessionExpired) return;
    const selectedParameters = guidedSelection || (userText === input ? draftSelection : undefined);
    setLastGuidedSelection(selectedParameters);
    setError(null);
    const nextMessages: DisplayMessage[] = [...messages, { role: "user", content: userText }];
    setMessages(nextMessages);
    setInput("");
    setPromptHelp(null);
    setLastQuestion(userText);
    setLoading(true);

    try {
      const res = await sendChatMessage(token, conversationId, userText, selectedParameters);
      setDraftSelection(undefined);
      // A blocked FIRST message returns an empty conversation_id (nothing
      // was actually created/persisted server-side) — don't track it,
      // or the next message would incorrectly look like a reply within
      // a "real" conversation that doesn't exist.
      if (res.conversation_id) {
        setConversationId(res.conversation_id);
      }
      if (res.needs_clarification) {
        setMessages([...nextMessages, {
          role: "assistant",
          content: res.clarification_question || res.reply || "Please choose the intended business meaning.",
          needsClarification: true,
          clarificationOptions: res.clarification_options || [],
          traceability: res.traceability,
        }]);
      } else if (res.blocked) {
        const semanticBlock = res.blocked_events?.some((e) => e.policy === "SEMANTIC_COMPATIBILITY");
        const pendingReview = res.blocked_events?.some((e) => e.policy === "PENDING_REVIEW");
        setMessages([...nextMessages, {
          role: "assistant",
          content: semanticBlock
            ? (res.reply || "This analytical combination is not approved for this tenant.")
            : pendingReview
              ? "This request is pending governance review."
              : "This message was blocked by a safety guardrail.",
          blockedEvents: res.blocked_events,
        }]);
      } else {
        setMessages([...nextMessages, {
          role: "assistant", content: res.reply, toolUsed: res.tool_used, toolAvailable: res.tool_available,
          chartData: res.chart_data, grounding: res.grounding, intent: res.intent, conversationContext: res.conversation_context,
          executionStatus: res.execution_status, processingStatus: res.processing_status, traceability: res.traceability,
        }]);
      }
      // Feeds the SAME lastResult state Genie populates, so the
      // Governance panel's SQL/Guardrails/Grounding tabs reflect Ask AI
      // activity too — previously those tabs only ever updated from the
      // Genie tab, so they stayed empty no matter how many questions
      // were asked here.
      onResult?.({
        sql: res.sql,
        summary: res.blocked ? null : res.reply,
        columns: res.chart_data?.columns ?? [],
        rows: res.chart_data?.rows ?? [],
        row_count: res.chart_data?.rows?.length ?? 0,
        conversation_id: res.conversation_id || conversationId || "",
        message_id: "",
        guardrails: {
          input_events: res.blocked ? (res.blocked_events ?? []) : res.guardrail_input_events,
          llm_check: { ran: !res.blocked, provider_used: res.provider_used },
          grounding: res.grounding,
        },
      });
      if (res.conversation_id) {
        refreshConversations();
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        onSessionExpired();
        setError("Your session has expired — sign in again to keep chatting.");
      } else if (e instanceof Error) {
        setError(e.message);
      }
      // Even on failure, the user's message may have been persisted
      // server-side before the LLM call failed — refresh so the sidebar
      // reflects that rather than looking empty/stale.
      refreshConversations();
    } finally {
      setLoading(false);
    }
  }

  // The user's question, not the assistant's answer, makes a far better
  // pin title — answers routinely open with boilerplate like "Based on
  // company data for the current year in our records...", which reads
  // as meaningless filler once shortened, whereas the question itself
  // ("What's our loss ratio by product line?") is exactly what the
  // pinned card is about. Falls back to the answer only if, for some
  // reason, there's no preceding user message to pull from.
  function titleFor(index: number): string {
    for (let i = index - 1; i >= 0; i--) {
      if (messages[i].role === "user") return truncateTitle(messages[i].content);
    }
    return truncateTitle(messages[index].content);
  }

  async function handlePinText(index: number) {
    const m = messages[index];
    try {
      if (m.textPinId) {
        await deletePinnedItem(token, m.textPinId);
        setMessages((prev) => prev.map((msg, i) => (i === index ? { ...msg, textPinId: null } : msg)));
      } else {
        const { id } = await pinItem(token, "ask_ai", "insight", titleFor(index), { text: m.content });
        setMessages((prev) => prev.map((msg, i) => (i === index ? { ...msg, textPinId: id } : msg)));
      }
    } catch {
      /* pin/unpin failure is non-critical; silently ignore for now */
    }
  }

  async function handlePinChart(index: number, chartConfig?: ChartConfig) {
    const m = messages[index];
    if (!m.chartData) return;
    try {
      if (m.chartPinId) {
        await deletePinnedItem(token, m.chartPinId);
        setMessages((prev) => prev.map((msg, i) => (i === index ? { ...msg, chartPinId: null } : msg)));
      } else {
        const { id } = await pinItem(token, "ask_ai", "chart", chartConfig?.title?.trim() || titleFor(index), {
          columns: m.chartData.columns, rows: m.chartData.rows, chartConfig,
        });
        setMessages((prev) => prev.map((msg, i) => (i === index ? { ...msg, chartPinId: id } : msg)));
      }
    } catch {
      /* pin/unpin failure is non-critical; silently ignore for now */
    }
  }

  async function handleFeedback(index: number, helpful: boolean) {
    const m = messages[index];
    if (m.role !== "assistant") return;
    try {
      await submitFeedback(token, {
        conversation_id: conversationId,
        message_content: m.content,
        question: messages.slice().reverse().find((msg) => msg.role === "user")?.content ?? null,
        sql: m.traceability?.query ?? null,
        feedback_type: helpful ? "helpful" : "not_helpful",
        reason: helpful ? null : "Incorrect answer",
      });
      setMessages((prev) => prev.map((msg, i) => (i === index ? { ...msg, feedbackGiven: helpful ? "helpful" : "not_helpful" } : msg)));
    } catch {
      // Feedback is non-blocking and only collected for later evaluation.
    }
  }


  const inlinePromptSuggestions: string[] = promptHelp
    ? Array.from(new Set([promptHelp.improved_prompt, ...(promptHelp.suggestions || [])]))
        .filter((q): q is string => Boolean(q && q.trim() && q.trim().toLowerCase() !== input.trim().toLowerCase()))
        .slice(0, 4)
    : [];

  // Never promote free-form LLM prose into executable recommendations.
  const composerSuggestions = inlinePromptSuggestions;



  return (
    <div className="rz-three-col" style={styles.page}>
      <aside className="rz-col-left rz-card-col" style={styles.historySidebar}>
        <button style={styles.newConvoBtn} onClick={startNewConversation}>
          <span style={styles.plusIcon}>+</span> New conversation
        </button>

        {conversations.length === 0 && <div style={styles.emptyHistory}>No conversations yet.</div>}

        {groupConversationsByDate(conversations.slice(0, SIDEBAR_VISIBLE_LIMIT)).map((group) => (
          <div key={group.label}>
            <div style={styles.groupLabel}>{group.label}</div>
            {group.items.map((c) => (
              <div
                key={c.id}
                style={{ ...styles.convoRow, ...(c.id === conversationId ? styles.convoItemActive : {}) }}
              >
                <button style={styles.convoItem} onClick={() => openConversation(c.id)}>
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" style={styles.convoIcon}>
                    <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" />
                  </svg>
                  <div style={styles.convoText}>
                    <div style={styles.convoTitle}>{c.title}</div>
                    <div style={styles.convoTime}>{formatRelativeTime(c.updated_at)}</div>
                  </div>
                </button>
                <button
                  style={styles.deleteConvoBtn}
                  title="Delete conversation (kept in the audit log)"
                  onClick={(e) => handleDeleteConversation(e, c.id)}
                >
                  ✕
                </button>
              </div>
            ))}
          </div>
        ))}

        {conversations.length > SIDEBAR_VISIBLE_LIMIT && (
          <button style={styles.moreBtn} onClick={() => setHistoryOpen(true)}>
            More… ({conversations.length - SIDEBAR_VISIBLE_LIMIT} older)
          </button>
        )}
      </aside>

      {pendingDeleteId && (
        <ConfirmDialog
          title="Do you want to delete this conversation?"
          message="It will still be visible in the Governance audit log."
          confirmLabel="Delete"
          danger
          onConfirm={confirmDelete}
          onCancel={() => setPendingDeleteId(null)}
        />
      )}

      {historyOpen && (
        <ConversationHistoryPanel
          token={token}
          onOpenConversation={(id) => openConversation(id)}
          onClose={() => { setHistoryOpen(false); refreshConversations(); }}
        />
      )}

      <div className="rz-col-main rz-card-col" style={styles.chatColumn}>
        <div style={styles.messages}>
          {messages.length === 0 && (
            <div style={styles.emptyState}>
              Ask a question, or pick a suggestion on the right. This assistant
              can hold a conversation — feel free to ask follow-ups.
            </div>
          )}

          {messages.map((m, i) => (
            <div key={i} style={{ ...styles.bubbleRow, justifyContent: m.role === "user" ? "flex-end" : "flex-start" }}>
              <div style={m.role === "user" ? styles.userBubble : styles.assistantBubble}>
                {m.blockedEvents ? (
                  <div>
                    <div style={styles.blockedTitle}>Blocked by a safety guardrail</div>
                    {m.blockedEvents.map((ev, j) => (
                      <div key={j} style={styles.blockedEvent}><span style={{ fontWeight: 700 }}>{ev.policy}</span> — {ev.detail}</div>
                    ))}
                  </div>
                ) : (
                  <>
                    {m.role === "assistant" && (
                      <QueryOutcome status={m.executionStatus} events={m.processingStatus} />
                    )}
                    <div style={styles.bubbleText}>
                      {m.role === "assistant" ? <MarkdownLite text={stripSuggestedQuestions(m.content)} /> : m.content}
                    </div>
                    {m.role === "assistant" && m.needsClarification && (m.clarificationOptions?.length ?? 0) > 0 && (
                      <div style={styles.clarificationOptions}>
                        {m.clarificationOptions!.map((option) => (
                          <button
                            key={option}
                            type="button"
                            style={styles.clarificationBtn}
                            onClick={() => send(option)}
                            disabled={loading || sessionExpired}
                          >
                            {option}
                          </button>
                        ))}
                      </div>
                    )}
                    {m.role === "assistant" && (
                      <AnalyticalResponse
                        token={token}
                        summary={null}
                        hideSummary
                        data={m.chartData || null}
                        sql={m.traceability?.query || null}
                        processingStatus={null}
                        traceability={m.traceability}
                        onPinChart={m.chartData ? (chartConfig) => handlePinChart(i, chartConfig) : undefined}
                        chartPinned={Boolean(m.chartPinId)}
                        onDataChange={(next) => setMessages(prev => prev.map((msg, mi) => mi === i ? { ...msg, chartData: next } : msg))}
                      />
                    )}
                    {m.role === "assistant" && (
                      <div style={styles.badgeRow}>
                        {m.toolUsed ? (
                          <span style={styles.badgeData}>✓ Used real company data</span>
                        ) : (
                          <span style={styles.badgeGeneral}>
                            {m.toolAvailable === false ? "No governed data access this turn" : "No verified company result"}
                          </span>
                        )}
                        {m.grounding && (
                          <span
                            style={{ ...styles.groundingBadge, ...(m.grounding.flagged ? styles.groundingBadgeFlagged : styles.groundingBadgeOk) }}
                            title={m.grounding.flagged
                              ? "Some figures in this answer couldn't be traced back to the real data returned."
                              : "Every figure in this answer traces back to the real data returned."}
                          >
                            {m.grounding.flagged ? "⚠" : "✓"} Grounding {m.grounding.score}/100
                          </span>
                        )}
                        <button style={styles.pinBtn} onClick={() => handlePinText(i)} title="Pin text to dashboard">
                          {m.textPinId ? "📌 Unpin text" : "📌 Pin text"}
                        </button>
                      </div>
                    )}

                    {m.role === "assistant" && (
                      <div style={styles.feedbackBlock}>
                        <div style={styles.feedbackHeader}>Was this answer helpful?</div>
                        <div style={styles.feedbackRow}>
                          <button
                            style={{ ...styles.feedbackBtn, ...(m.feedbackGiven === "helpful" ? styles.feedbackBtnActive : {}) }}
                            onClick={() => handleFeedback(i, true)}
                          >
                            👍
                          </button>
                          <button
                            style={{ ...styles.feedbackBtn, ...(m.feedbackGiven === "not_helpful" ? styles.feedbackBtnActive : {}) }}
                            onClick={() => handleFeedback(i, false)}
                          >
                            👎
                          </button>
                        </div>
                        {(m.intent || m.grounding || m.traceability?.query) && (
                          <details style={styles.answerDetails}>
                            <summary style={styles.answerDetailsSummary}>Answer metadata</summary>
                            <div style={styles.answerDetailsBody}>
                              {m.intent && <div><strong>Intent:</strong> {m.intent.intent || "lookup"} · {m.intent.metric || "metric"}</div>}
                              {m.grounding && <div><strong>Grounding:</strong> {m.grounding.score}/100</div>}
                              {m.traceability?.query && <div><strong>Semantic plan:</strong><pre style={styles.metaPre}>{String(m.traceability.query)}</pre></div>}
                            </div>
                          </details>
                        )}
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          ))}

          {loading && (
            <div style={{ ...styles.bubbleRow, justifyContent: "flex-start" }}>
              <div style={{ ...styles.assistantBubble, maxWidth: "88%" }}>
                <span style={styles.typingDots}>Working on your analysis…</span>
              </div>
            </div>
          )}
          {error && (
            <div style={styles.errorNote}>
              <span>{error}</span>
              {lastQuestion && <button style={styles.retryBtn} disabled={loading || sessionExpired} onClick={() => send(lastQuestion, lastGuidedSelection)}>Retry query</button>}
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <div style={styles.threadBar}>
          <div style={styles.threadTitle}>
            <span style={styles.threadLabel}>Conversation</span>
            <strong>{lastQuestion ? truncateTitle(lastQuestion, 70) : "New analytical conversation"}</strong>
          </div>
        </div>
        <div style={styles.composerArea}>
          {(promptHelpLoading || composerSuggestions.length > 0) && (
            <div style={styles.suggestionArea}>
              <span style={styles.suggestionLabel}>Suggested questions</span>
              <div style={styles.inlineSuggestionWrap}>
                {promptHelpLoading && composerSuggestions.length === 0 && (
                  <span style={styles.suggestionLoading}>Finding relevant questions…</span>
                )}
                {composerSuggestions.map((q) => (
                  <button
                    key={q}
                    type="button"
                    style={styles.inlineSuggestionChip}
                    onClick={() => send(q)}
                    disabled={loading || sessionExpired}
                    title="Ask this question"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div style={styles.composerBox}>
            <textarea
              style={styles.textarea}
              rows={2}
              placeholder={sessionExpired ? "Sign in again to keep chatting" : "Ask your question..."}
              value={input}
              disabled={sessionExpired}
              onChange={(e) => { setInput(e.target.value); setDraftSelection(undefined); }}
              onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(input); } }}
            />
            <button style={styles.sendBtn} onClick={() => send(input)} disabled={!input.trim() || loading || sessionExpired} title="Send question">
              Send
            </button>
          </div>

          <div style={styles.inputHint}>Ctrl/Cmd + Enter to run</div>
        </div>
      </div>

      <aside className="rz-col-right rz-card-col" style={styles.rightPanel}>
        <QueryParametersPanel
          token={token}
          disabled={loading || sessionExpired}
          onCreateQuery={(query, selection) => { setInput(query); setDraftSelection(selection); }}
          onRunQuery={(query, selection) => send(query, selection)}
        />
      </aside>
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  page: {},
  historySidebar: { padding: 16 },
  newConvoBtn: {
    width: "100%", display: "flex", alignItems: "center", justifyContent: "center", gap: 8,
    padding: "12px 0", background: "var(--primary)", color: "white", border: "none",
    borderRadius: 10, fontWeight: 700, fontSize: 13.5, cursor: "pointer", marginBottom: 20,
  },
  plusIcon: { fontSize: 15, fontWeight: 700, lineHeight: 1 },
  groupLabel: {
    fontSize: 10.5, fontFamily: "var(--mono)", letterSpacing: 0.6, textTransform: "uppercase",
    color: "var(--ink-soft)", fontWeight: 700, margin: "18px 4px 8px",
  },
  sideLabel: {
    fontSize: 10.5, fontFamily: "var(--mono)", letterSpacing: 0.5, textTransform: "uppercase",
    color: "var(--ink-soft)", marginBottom: 10,
  },
  emptyHistory: { fontSize: 12, color: "var(--ink-soft)" },
  convoRow: {
    display: "flex", alignItems: "center", borderRadius: 9, marginBottom: 3, color: "var(--ink-soft)",
  },
  convoItem: {
    flex: 1, minWidth: 0, display: "flex", alignItems: "flex-start", gap: 10, textAlign: "left",
    background: "none", border: "none", borderRadius: 9, padding: 11, cursor: "pointer",
    color: "inherit",
  },
  convoItemActive: { background: "var(--primary-soft)", color: "var(--primary)" },
  deleteConvoBtn: {
    flexShrink: 0, background: "none", border: "none", color: "var(--ink-soft)", cursor: "pointer",
    fontSize: 12, padding: "6px 10px", opacity: 0.6,
  },
  convoIcon: { flexShrink: 0, marginTop: 1 },
  convoText: { minWidth: 0, flex: 1 },
  convoTitle: {
    fontSize: 12, fontWeight: 600, color: "inherit", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
  },
  convoTime: { fontSize: 10, color: "var(--ink-soft)", marginTop: 3 },
  moreBtn: {
    width: "100%", marginTop: 10, padding: "9px 0", background: "none", color: "var(--primary)",
    border: "1px solid var(--line)", borderRadius: 8, fontSize: 12.5, fontWeight: 600, cursor: "pointer",
  },
  chatColumn: { display: "flex", flexDirection: "column", minHeight: 0 },
  // minHeight: 0 is required here (not just flex: 1) — without it, a flex
  // item won't shrink below its content's natural size, so once enough
  // messages accumulate this pane refuses to be the thing that scrolls
  // and instead pushes the whole app shell taller than the viewport,
  // which drags the footer up into the middle of the page.
  messages: { flex: 1, minHeight: 0, overflowY: "auto", padding: "24px 28px", display: "flex", flexDirection: "column", gap: 14 },
  emptyState: { color: "var(--ink-soft)", fontSize: 13.5, lineHeight: 1.6, maxWidth: 480 },
  bubbleRow: { display: "flex" },
  userBubble: { maxWidth: "70%", background: "var(--primary)", color: "white", padding: "10px 14px", borderRadius: "12px 12px 2px 12px", fontSize: 13.5, lineHeight: 1.5 },
  assistantBubble: { maxWidth: "90%", background: "var(--surface)", border: "1px solid var(--line)", padding: "10px 14px", borderRadius: "12px 12px 12px 2px", fontSize: 13.5, lineHeight: 1.5 },
  bubbleText: { whiteSpace: "pre-wrap" },
  badgeRow: { marginTop: 8, display: "flex", alignItems: "center", gap: 8 },
  chartPinRow: { marginTop: 6, display: "flex", justifyContent: "flex-end" },
  badgeData: { fontSize: 11, fontFamily: "var(--mono)", background: "var(--accent-soft)", color: "var(--accent)", borderRadius: 4, padding: "2px 6px" },
  badgeGeneral: { fontSize: 11, fontFamily: "var(--mono)", background: "var(--paper)", color: "var(--ink-soft)", border: "1px solid var(--line)", borderRadius: 4, padding: "2px 6px" },
  groundingBadge: { fontSize: 11, fontFamily: "var(--mono)", borderRadius: 4, padding: "2px 6px", border: "1px solid" },
  groundingBadgeOk: { background: "rgba(22,138,82,0.08)", color: "#168A52", borderColor: "rgba(22,138,82,0.3)" },
  groundingBadgeFlagged: { background: "#FFF7E6", color: "#8A5A00", borderColor: "#F0C36D" },
  pinBtn: { fontSize: 11, background: "none", border: "1px solid var(--line)", borderRadius: 4, padding: "2px 6px", cursor: "pointer", color: "var(--ink-soft)" },
  feedbackBlock: { marginTop: 12, borderTop: "1px solid var(--line)", paddingTop: 10 },
  feedbackHeader: { fontSize: 11, letterSpacing: 0.4, textTransform: "uppercase", color: "var(--ink-soft)", marginBottom: 6 },
  feedbackRow: { display: "flex", gap: 8 },
  feedbackBtn: { border: "1px solid var(--line)", background: "var(--paper)", borderRadius: 6, cursor: "pointer", padding: "5px 9px" },
  feedbackBtnActive: { background: "var(--primary-soft)", borderColor: "var(--primary)" },
  metaBox: { marginTop: 10, background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, padding: 8 },
  metaTitle: { fontSize: 10.5, textTransform: "uppercase", letterSpacing: 0.5, color: "var(--ink-soft)", marginBottom: 4 },
  metaText: { fontSize: 12, lineHeight: 1.5, color: "var(--ink)" },
  answerDetails: { marginTop: 10, border: "1px solid var(--line)", borderRadius: 8, background: "var(--paper)", padding: "8px 10px", fontSize: 11.5 },
  answerDetailsSummary: { cursor: "pointer", fontWeight: 700, color: "var(--ink-soft)", listStyle: "none" },
  answerDetailsBody: { display: "grid", gap: 8, marginTop: 9, color: "var(--ink-soft)" },
  metaPre: { margin: "5px 0 0", padding: 7, whiteSpace: "pre-wrap", overflowWrap: "anywhere", border: "1px solid var(--line)", borderRadius: 6, background: "var(--surface)", color: "var(--ink)", fontFamily: "var(--mono)", fontSize: 10.5 },
  blockedTitle: { fontWeight: 700, color: "var(--danger)", marginBottom: 4, fontSize: 12.5 },
  blockedEvent: { fontSize: 12, color: "var(--ink)" },
  typingDots: { color: "var(--ink-soft)", fontSize: 13 },
  errorNote: { fontSize: 12.5, color: "var(--danger)", background: "var(--danger-soft)", border: "1px solid rgba(179,38,30,0.25)", borderRadius: 8, padding: "8px 12px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 },
  retryBtn: { border: "1px solid var(--danger)", background: "var(--surface)", color: "var(--danger)", borderRadius: 7, padding: "6px 10px", fontWeight: 700, cursor: "pointer", whiteSpace: "nowrap" },
  threadBar: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, padding: "9px 28px", borderTop: "1px solid var(--line)", background: "var(--paper)" },
  threadTitle: { display: "flex", alignItems: "center", gap: 8, minWidth: 0, color: "var(--ink)", fontSize: 12 },
  threadLabel: { fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: .4, fontSize: 9.5, color: "var(--ink-soft)" },
  composerArea: { padding: "12px 28px 10px", borderTop: "1px solid var(--line)", background: "var(--surface)" },
  composerBox: { display: "flex", alignItems: "stretch", gap: 10, padding: "8px 9px 8px 14px", border: "1px solid var(--line)", borderRadius: 18, background: "var(--paper)", boxShadow: "0 2px 9px rgba(20, 24, 40, 0.05)" },
  textarea: { flex: 1, minHeight: 52, maxHeight: 150, resize: "none", padding: "7px 4px", fontSize: 14, lineHeight: 1.5, border: "none", outline: "none", background: "transparent", color: "var(--ink)", fontFamily: "var(--sans)" },
  inputHint: { paddingTop: 7, fontSize: 10.5, color: "var(--ink-soft)" },
  suggestionArea: { marginBottom: 10 },
  suggestionLabel: { display: "block", fontSize: 10.5, fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: .45, color: "var(--ink-soft)", marginBottom: 7 },
  inlineSuggestionWrap: { display: "flex", flexWrap: "wrap", gap: 8 },
  inlineSuggestionChip: { maxWidth: "100%", padding: "8px 13px", border: "1px solid var(--line)", borderRadius: 18, background: "var(--paper)", color: "var(--ink)", fontSize: 12, lineHeight: 1.25, cursor: "pointer", textAlign: "left", whiteSpace: "normal" },
  suggestionLoading: { fontSize: 11.5, color: "var(--ink-soft)", padding: "6px 2px" },
  clarificationOptions: { display: "flex", flexWrap: "wrap", gap: 8, marginTop: 10 },
  clarificationBtn: { padding: "7px 11px", border: "1px solid var(--primary)", borderRadius: 16, background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11.5, fontWeight: 600, cursor: "pointer" },
  promptHelper: { margin: "0 28px 8px", padding: 10, border: "1px solid var(--line)", borderRadius: 8, background: "var(--paper)" },
  promptHelperTop: { display: "flex", justifyContent: "space-between", gap: 12, fontSize: 11.5, color: "var(--ink)" },
  promptReason: { marginTop: 6, fontSize: 11.5, color: "var(--ink-soft)" },
  improvedPromptBtn: { display: "block", width: "100%", textAlign: "left", marginTop: 8, padding: "7px 9px", border: "1px solid var(--primary)", borderRadius: 6, background: "var(--primary-soft)", color: "var(--primary)", cursor: "pointer", fontSize: 11.5 },
  promptSuggestionRow: { display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 },
  promptSuggestionChip: { border: "1px solid var(--line)", borderRadius: 999, background: "var(--surface)", color: "var(--ink)", padding: "5px 8px", cursor: "pointer", fontSize: 10.5 },
  sendBtn: { minWidth: 92, minHeight: 52, alignSelf: "center", border: "none", borderRadius: 12, background: "var(--primary)", color: "white", fontSize: 13.5, fontWeight: 800, cursor: "pointer", padding: "0 18px" },
  rightPanel: { padding: 20, overflowY: "auto" },
  fieldLabel: { display: "block", fontSize: 12.5, color: "var(--ink-soft)", marginBottom: 6, marginTop: 14 },
  select: { width: "100%", padding: "9px 10px", fontSize: 13.5, border: "1px solid var(--line)", borderRadius: 6, color: "var(--primary)", fontWeight: 600, background: "var(--surface)" },
  runBtn: { width: "100%", marginTop: 20, padding: "11px 0", background: "var(--primary)", color: "white", border: "none", borderRadius: 8, fontWeight: 700, fontSize: 13.5, cursor: "pointer" },
  suggestionBtn: {
    display: "block", width: "100%", textAlign: "left", padding: "9px 11px", marginBottom: 7, fontSize: 12,
    background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, cursor: "pointer", color: "var(--ink)",
  },
};
