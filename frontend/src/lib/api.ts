/**
 * Everything that talks to the backend lives here, in one place.
 * The backend address is the only thing that would change if this app
 * were ever pointed at a different environment — nothing else in the app
 * should need to know the URL.
 */
const API_BASE = "http://127.0.0.1:8000";

export interface DemoUser {
  id: string;
  display_name: string;
  email: string;
  tenant_name: string;
}

export interface MeResponse {
  user_id: string;
  display_name: string;
  email: string;
  tenant_id: string;
  tenant_name: string;
  industry: string;
  roles: string[];
  permissions: string[];
}

export interface GuardrailEvent {
  policy: string;
  detail: string;
}

export interface GroundingInfo {
  score: number;
  flagged: boolean;
}

export interface GenieResult {
  query_executed?: boolean;
  execution_status?: string;
  sql: string | null;
  summary: string | null;
  columns: string[];
  rows: (string | null)[][];
  row_count: number;
  conversation_id: string;
  message_id: string;
  guardrails: {
    input_events: GuardrailEvent[];
    llm_check: { ran: boolean; provider_used: string | null };
    grounding: GroundingInfo | null;
  };
}

export interface Company {
  id: string;
  name: string;
  industry: string;
}

export interface UseCase {
  id: string;
  title: string;
  description: string;
  category: string;
  sample_question: string;
  icon_key: string;
  generated_sql: string | null;
  has_cached_query: boolean;
}

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface StoredMessage {
  role: "user" | "assistant";
  content: string;
  chart_data?: ChatChartData | null;
}

export interface PinnedItem {
  id: string;
  source: string;
  item_type: "insight" | "table" | "chart";
  title: string;
  payload: any;
  created_at: string;
  is_mine: boolean;
  owner_name: string | null;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatChartData {
  columns: string[];
  rows: any[][];
}

export interface PromptAssistResponse {
  quality_score: number;
  quality: "good" | "needs_improvement" | "weak" | string;
  needs_clarification: boolean;
  reasons: string[];
  improved_prompt: string;
  suggestions: string[];
  recommended_visualization: string;
  intent: Record<string, any>;
  approved_dataset_count: number;
  approved_field_count: number;
  semantic_status?: string | null;
}

export interface ChatResponse {
  conversation_id: string;
  reply: string;
  tool_used: boolean;
  tool_question: string | null;
  provider_used: string | null;
  tool_available: boolean;
  execution_status?: string;
  blocked: boolean;
  blocked_events: GuardrailEvent[] | null;
  chart_data: ChatChartData | null;
  sql: string | null;
  guardrail_input_events: GuardrailEvent[];
  grounding: GroundingInfo | null;
  intent?: Record<string, any> | null;
  conversation_context?: Record<string, any> | null;
  processing_status?: string[];
  traceability?: Record<string, any> | null;
  needs_clarification?: boolean;
  clarification_question?: string | null;
  clarification_options?: string[];
}

export async function submitFeedback(
  token: string,
  data: {
    conversation_id?: string | null;
    message_content?: string | null;
    question?: string | null;
    sql?: string | null;
    feedback_type: string;
    reason?: string | null;
  }
): Promise<{ id: string; status: string }> {
  const res = await fetch(`${API_BASE}/chat/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(data),
  });
  return handle<{ id: string; status: string }>(res);
}

// Structured error so the UI can tell a guardrail block (400, with
// policy detail) apart from a plain connection/permission failure.
export class ApiError extends Error {
  status: number;
  events?: GuardrailEvent[];
  constructor(message: string, status: number, events?: GuardrailEvent[]) {
    super(message);
    this.status = status;
    this.events = events;
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    let events: GuardrailEvent[] | undefined;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (body.detail?.message) {
        detail = body.detail.message;
        events = body.detail.events;
      }
    } catch {
      /* response wasn't JSON — fall back to the status text above */
    }
    if (res.status === 403 && typeof window !== "undefined") {
      // A role or Manage Tabs setting may have changed while this session is
      // open. AppShell listens for this and refreshes /me immediately so a
      // revoked feature disappears instead of remaining visible until reload.
      window.dispatchEvent(new Event("analytix:access-changed"));
    }
    throw new ApiError(detail, res.status, events);
  }
  return res.json();
}

export async function fetchDemoUsers(): Promise<DemoUser[]> {
  const res = await fetch(`${API_BASE}/auth/demo-users`);
  return handle<DemoUser[]>(res);
}

export async function demoLogin(userId: string): Promise<string> {
  const res = await fetch(`${API_BASE}/auth/demo-login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  const data = await handle<{ access_token: string }>(res);
  return data.access_token;
}

export type OAuthProviderName = "microsoft" | "google" | "github" | "facebook";

export async function fetchAuthProviders(): Promise<Record<OAuthProviderName, boolean>> {
  const res = await fetch(`${API_BASE}/auth/providers`);
  return handle(res);
}

export function oauthStartUrl(provider: OAuthProviderName): string {
  return `${API_BASE}/auth/oauth/${provider}/start`;
}

export async function signup(data: {
  email: string; password: string; display_name: string; company_name: string; industry?: string;
}): Promise<string> {
  const res = await fetch(`${API_BASE}/auth/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const body = await handle<{ access_token: string }>(res);
  return body.access_token;
}

export async function loginWithPassword(email: string, password: string): Promise<string> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const body = await handle<{ access_token: string }>(res);
  return body.access_token;
}

export async function fetchMe(token: string): Promise<MeResponse> {
  const res = await fetch(`${API_BASE}/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<MeResponse>(res);
}

export async function askGenie(token: string, question: string): Promise<GenieResult> {
  const res = await fetch(`${API_BASE}/data/ask-genie`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ question }),
  });
  return handle<GenieResult>(res);
}

// ── Governance: guardrail proxy-layer activity + HITL review queue ──────
// NOTE: fetchAuditLog / GET /audit/log was removed — raw audit history
// is Platform Super Admin-only now (see fetchAdminAuditLog above), not
// something an ordinary tenant user's Governance panel shows anymore.

export interface GuardrailActivityEntry {
  id: string;
  user_id: string | null;
  action: string;
  details: Record<string, any>;
  created_at: string;
}

export interface GuardrailInfo {
  name: string;
  stage: string;
  description: string;
  pattern_count?: number;
}

export interface MyReview {
  id: string;
  question: string;
  status: "pending" | "approved" | "rejected" | "hold";
  created_at: string;
  reviewed_at: string | null;
  decision_note: string | null;
}
export async function fetchMyReviews(token: string, status = ""): Promise<MyReview[]> {
  return handle(await fetch(`${API_BASE}/governance/my-reviews${status ? `?status=${encodeURIComponent(status)}` : ""}`, {
    headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
  }));
}
export interface ConnectionContext {
  mode: string;
  message: string;
  personal_allowed: boolean;
  company_configured: boolean;
  live_verified: boolean;
  genie_message: string;
}
export async function fetchConnectionContext(token: string): Promise<ConnectionContext> {
  return handle(await fetch(`${API_BASE}/credentials/connection-context`, {
    headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
  }));
}

export interface HitlReview {
  id: string;
  question: string;
  check_type: string;
  reason: string;
  status: "pending" | "approved" | "rejected" | "hold";
  created_at: string;
  reviewed_at: string | null;
  decision_note: string | null;
  user_id: string | null;
  user_name: string | null;
  reviewed_by_name: string | null;
}

export async function fetchGuardrailActivity(token: string): Promise<GuardrailActivityEntry[]> {
  const res = await fetch(`${API_BASE}/governance/activity`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<GuardrailActivityEntry[]>(res);
}

export async function fetchGuardrailsInfo(token: string): Promise<GuardrailInfo[]> {
  const res = await fetch(`${API_BASE}/governance/guardrails-info`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<GuardrailInfo[]>(res);
}

export async function fetchHitlQueue(token: string, status?: string, userId?: string): Promise<HitlReview[]> {
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (userId) params.set("user_id", userId);
  const qs = params.toString() ? `?${params}` : "";
  const res = await fetch(`${API_BASE}/governance/hitl${qs}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<HitlReview[]>(res);
}

export async function decideHitlCase(
  token: string, reviewId: string, decision: "approved" | "rejected" | "hold", note?: string
): Promise<{ id: string; status: string }> {
  const res = await fetch(`${API_BASE}/governance/hitl/${reviewId}/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ decision, note: note ?? null }),
  });
  return handle<{ id: string; status: string }>(res);
}

// ── Platform Admin (testing convenience — see backend for the honest
// distinction between this and normal Tenant Admin capability) ─────────
export async function fetchCompanies(token: string): Promise<Company[]> {
  const res = await fetch(`${API_BASE}/admin/companies`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<Company[]>(res);
}

export async function createCompany(token: string, name: string, industry: string): Promise<Company & { connection_configured?: boolean }> {
  const res = await fetch(`${API_BASE}/admin/companies`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ name, industry }),
  });
  return handle(res);
}

export interface MetadataStatus {
  configured: boolean; status: string; source_key: string; catalog_name?: string; schema_name?: string;
  metadata_version?: number; enrichment_mode?: string; table_count: number; column_count: number; last_error?: string | null;
}

export async function fetchMetadataStatus(token: string): Promise<MetadataStatus> {
  const res = await fetch(`${API_BASE}/metadata/status`, { headers: { Authorization: `Bearer ${token}` } });
  return handle<MetadataStatus>(res);
}

export async function provisionMetadata(token: string, force = false): Promise<MetadataStatus> {
  const res = await fetch(`${API_BASE}/metadata/provision${force ? "?force=true" : ""}`, {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  });
  return handle<MetadataStatus>(res);
}

export async function createUser(
  token: string,
  tenantId: string,
  displayName: string,
  email: string,
  password?: string,
  roleId?: string
): Promise<{ id: string; display_name: string; email: string; temporary_password: string | null; role_id: string }> {
  const res = await fetch(`${API_BASE}/admin/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ tenant_id: tenantId, display_name: displayName, email, password, role_id: roleId }),
  });
  return handle(res);
}

export interface AdminUser {
  id: string;
  tenant_id: string;
  tenant_name: string;
  display_name: string;
  email: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  role_id?: string | null;
  role_name?: string | null;
}

export interface TenantRole {
  id: string;
  name: string;
  description?: string | null;
  permission_codes: string[];
  user_count: number;
  role_key?: string | null;
  is_system_role?: boolean;
  is_tenant_admin?: boolean;
}

export interface UserTabAccessItem {
  code: string;
  label: string;
  allowed_by_role: boolean;
  enabled: boolean;
  effective: boolean;
}

export interface UserTabAccess {
  user_id?: string;
  roles: { id: string; name: string }[];
  tabs: UserTabAccessItem[];
  base_permissions: string[];
  effective_permissions: string[];
}

export interface QueryParameterConnection {
  id: string;
  platform: string;
  config: { host?: string; warehouse_id?: string; catalog?: string; schema?: string };
  secret_ref: string | null;
  is_active: boolean;
  created_at: string;
}

export interface AdminAuditEntry {
  id: string;
  tenant_id: string;
  tenant_name: string;
  user_id: string | null;
  user_display_name: string | null;
  action: string;
  details: Record<string, unknown>;
  created_at: string;
}

async function adminFetch<T>(token: string, path: string, opts: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...opts,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}`, ...(opts.headers ?? {}) },
  });
  return handle<T>(res);
}

export async function updateCompany(token: string, tenantId: string, name: string, industry: string): Promise<Company> {
  return adminFetch(token, `/admin/companies/${tenantId}`, { method: "PUT", body: JSON.stringify({ name, industry }) });
}

export async function setCompanyActive(token: string, tenantId: string, active: boolean): Promise<{ id: string; is_active: boolean }> {
  return adminFetch(token, `/admin/companies/${tenantId}/${active ? "enable" : "disable"}`, { method: "PUT" });
}

export async function deleteCompany(token: string, tenantId: string): Promise<void> {
  await adminFetch(token, `/admin/companies/${tenantId}`, { method: "DELETE" });
}

export async function fetchUsers(token: string): Promise<AdminUser[]> {
  return adminFetch(token, "/admin/users");
}

export async function updateUser(token: string, userId: string, displayName: string, email: string): Promise<AdminUser> {
  return adminFetch(token, `/admin/users/${userId}`, { method: "PUT", body: JSON.stringify({ display_name: displayName, email }) });
}

export async function setUserActive(token: string, userId: string, active: boolean): Promise<{ id: string; is_active: boolean }> {
  return adminFetch(token, `/admin/users/${userId}/${active ? "enable" : "disable"}`, { method: "PUT" });
}

export async function deleteUser(token: string, userId: string): Promise<void> {
  await adminFetch(token, `/admin/users/${userId}`, { method: "DELETE" });
}

export async function resetUserPassword(token: string, userId: string): Promise<{ id: string; temporary_password: string }> {
  return adminFetch(token, `/admin/users/${userId}/reset-password`, { method: "POST" });
}

export async function fetchQueryParameters(token: string, tenantId: string): Promise<QueryParameterConnection[]> {
  return adminFetch(token, `/admin/tenants/${tenantId}/query-parameters`);
}

export async function saveQueryParameters(
  token: string, tenantId: string,
  data: { platform: string; host?: string; warehouse_id?: string; catalog?: string; schema_name?: string; secret_ref?: string; is_active: boolean }
): Promise<QueryParameterConnection> {
  return adminFetch(token, `/admin/tenants/${tenantId}/query-parameters`, { method: "PUT", body: JSON.stringify(data) });
}

export async function deleteQueryParameters(token: string, connectionId: string): Promise<void> {
  await adminFetch(token, `/admin/query-parameters/${connectionId}`, { method: "DELETE" });
}

export async function fetchTenantRoles(token: string, tenantId: string): Promise<TenantRole[]> {
  return adminFetch(token, `/admin/tenants/${tenantId}/roles`);
}

export async function fetchUserRoles(token: string, userId: string): Promise<{ role_id: string; role_name: string }[]> {
  return adminFetch(token, `/admin/users/${userId}/roles`);
}

export async function fetchAllPermissions(token: string): Promise<{ id: string; code: string; description: string }[]> {
  return adminFetch(token, `/admin/permissions`);
}

export async function setUserRole(
  token: string, userId: string, tenantId: string, roleId: string
): Promise<{ user_id: string; role_id: string; role_name: string }> {
  return adminFetch(token, `/admin/users/${userId}/role`, {
    method: "PUT", body: JSON.stringify({ tenant_id: tenantId, role_id: roleId }),
  });
}

export async function fetchUserTabAccess(token: string, userId: string): Promise<UserTabAccess> {
  return adminFetch(token, `/admin/users/${userId}/tab-access`);
}

// Backward-compatible function name: this no longer rewrites the user's role.
// It stores restrictive tab overrides only; the backend refuses privilege
// elevation beyond the assigned role.
export async function setUserPermissions(
  token: string, userId: string, tenantId: string, permissionCodes: string[]
): Promise<UserTabAccess> {
  return adminFetch(token, `/admin/users/${userId}/permissions`, {
    method: "PUT", body: JSON.stringify({ tenant_id: tenantId, permission_codes: permissionCodes }),
  });
}

export async function fetchAdminAuditLog(
  token: string, tenantId?: string, userId?: string
): Promise<AdminAuditEntry[]> {
  const params = new URLSearchParams();
  if (tenantId) params.set("tenant_id", tenantId);
  if (userId) params.set("user_id", userId);
  return adminFetch(token, `/admin/audit-log${params.toString() ? `?${params}` : ""}`);
}

export async function runSqlQuery(token: string, sql: string): Promise<ChatChartData> {
  const res = await fetch(`${API_BASE}/data/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ sql }),
  });
  return handle<ChatChartData>(res);
}

export async function assistChatPrompt(token: string, message: string): Promise<PromptAssistResponse> {
  const res = await fetch(`${API_BASE}/chat/prompt-assist`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ message }),
  });
  return handle<PromptAssistResponse>(res);
}

export async function sendChatMessage(
  token: string,
  conversationId: string | null,
  message: string,
  guidedSelection?: BuilderSelection
): Promise<ChatResponse> {
  const res = await fetch(`${API_BASE}/chat/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ conversation_id: conversationId, message, guided_selection: guidedSelection }),
  });
  return handle<ChatResponse>(res);
}

export async function fetchConversations(token: string): Promise<ConversationSummary[]> {
  const res = await fetch(`${API_BASE}/chat/conversations`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<ConversationSummary[]>(res);
}

export async function fetchConversationMessages(token: string, conversationId: string): Promise<StoredMessage[]> {
  const res = await fetch(`${API_BASE}/chat/conversations/${conversationId}/messages`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<StoredMessage[]>(res);
}

export async function deleteConversation(token: string, conversationId: string): Promise<void> {
  await fetch(`${API_BASE}/chat/conversations/${conversationId}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
}

export async function fetchUseCases(token: string): Promise<UseCase[]> {
  const res = await fetch(`${API_BASE}/use-cases`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<UseCase[]>(res);
}

export async function createUseCase(
  token: string,
  data: { title: string; description: string; category: string; sample_question: string; generated_sql?: string | null }
): Promise<{ id: string }> {
  const res = await fetch(`${API_BASE}/use-cases`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(data),
  });
  return handle(res);
}

export async function updateUseCase(
  token: string,
  id: string,
  data: { title: string; description: string; category: string; sample_question: string; generated_sql?: string | null }
): Promise<{ id: string }> {
  const res = await fetch(`${API_BASE}/use-cases/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(data),
  });
  return handle(res);
}

// Re-runs a use case's ALREADY-SAVED SQL directly — no LLM call. Only
// works once a use case actually has cached SQL (has_cached_query), set
// the one time it was previewed while being created.
export async function runUseCase(
  token: string, id: string
): Promise<{ sql: string; columns: string[]; rows: any[][] }> {
  const res = await fetch(`${API_BASE}/use-cases/${id}/run`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export async function deleteUseCase(token: string, id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/use-cases/${id}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
  await handle(res);
}

export async function fetchPinnedItems(token: string): Promise<PinnedItem[]> {
  const res = await fetch(`${API_BASE}/dashboard/items`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<PinnedItem[]>(res);
}

export async function pinItem(
  token: string,
  source: string,
  itemType: "insight" | "table" | "chart",
  title: string,
  payload: any
): Promise<{ id: string }> {
  const res = await fetch(`${API_BASE}/dashboard/items`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ source, item_type: itemType, title, payload }),
  });
  return handle(res);
}

export async function updatePinnedChart(token: string, id: string, title: string, chartConfig: unknown): Promise<void> {
  const res = await fetch(`${API_BASE}/dashboard/items/${encodeURIComponent(id)}/chart`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ title, chart_config: chartConfig }),
  });
  await handle(res);
}

export async function deletePinnedItem(token: string, id: string): Promise<void> {
  await fetch(`${API_BASE}/dashboard/items/${id}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
}

export interface DashboardShare {
  id: string;
  shared_with_user_id: string;
  display_name: string;
  email: string;
}

export async function fetchMyDashboardShares(token: string): Promise<DashboardShare[]> {
  const res = await fetch(`${API_BASE}/dashboard/shares`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export async function shareDashboard(token: string, email: string): Promise<{ shared_with: string }> {
  const res = await fetch(`${API_BASE}/dashboard/shares`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ email }),
  });
  return handle(res);
}

export async function unshareDashboard(token: string, shareId: string): Promise<void> {
  await fetch(`${API_BASE}/dashboard/shares/${shareId}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
}

// ── Per-user Credentials (Profile → Credentials) ────────────────────────
// See CREDENTIAL_MANAGEMENT_DESIGN.md. Raw secrets (PAT, LLM API key) are
// only ever sent TO the backend, never received back — every response
// here only ever contains masked strings like "dapi••••••••••••ABC3" or
// opaque status flags, never the real value.

export interface CredentialsInput {
  databricks_host?: string;
  databricks_warehouse_id?: string;
  databricks_genie_space_id?: string;
  databricks_catalog?: string;
  databricks_schema?: string;
  databricks_pat?: string;
  llm_mode?: "platform" | "user_only" | "user_with_fallback";
  llm_provider?: string;
  llm_api_key?: string;
}

export interface ValidateResult {
  databricks: { ok: boolean; detail: string } | null;
  llm: { ok: boolean; detail: string } | null;
}

export interface CredentialsStatus {
  personal_databricks_allowed: boolean;
  configured: boolean;
  persisted: boolean;
  databricks_connection_configured: boolean;
  genie_configured: boolean;
  databricks_pat_configured: boolean;
  llm_mode: "platform" | "user_only" | "user_with_fallback";
  llm_provider: string | null;
  llm_api_key_configured: boolean;
  last_validated_at: string | null;
  last_validation_ok: boolean | null;
}

export async function validateCredentials(token: string, data: CredentialsInput): Promise<ValidateResult> {
  const res = await fetch(`${API_BASE}/credentials/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(data),
  });
  return handle<ValidateResult>(res);
}

export async function fetchCredentialsStatus(token: string): Promise<CredentialsStatus> {
  const res = await fetch(`${API_BASE}/credentials/status`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<CredentialsStatus>(res);
}

export async function saveCredentials(
  token: string,
  data: CredentialsInput,
  persist: boolean
): Promise<CredentialsStatus> {
  const res = await fetch(`${API_BASE}/credentials/`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ ...data, persist }),
  });
  return handle<CredentialsStatus>(res);
}

export async function testStoredCredentials(token: string): Promise<ValidateResult> {
  const res = await fetch(`${API_BASE}/credentials/test`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<ValidateResult>(res);
}

export async function rotatePat(token: string, newPat: string): Promise<CredentialsStatus> {
  const res = await fetch(`${API_BASE}/credentials/rotate-pat`, {
    method: "PUT",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ secret: newPat }),
  });
  return handle<CredentialsStatus>(res);
}

export async function rotateLlmKey(token: string, newKey: string): Promise<CredentialsStatus> {
  const res = await fetch(`${API_BASE}/credentials/rotate-llm-key`, {
    method: "PUT",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ secret: newKey }),
  });
  return handle<CredentialsStatus>(res);
}

export async function deleteCredentials(token: string): Promise<void> {
  await fetch(`${API_BASE}/credentials/`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
}

// ── Genie dynamic configuration (query parameter dropdowns, question
// template, suggested questions) — set per tenant/user by a Platform
// Super Admin, never hardcoded here. See backend/app/routers/databricks.py
// ── /data/genie-config for how personal-vs-tenant-default is resolved.
export interface GenieField {
  field_name: string;
  options: string[];
}

export interface BuilderField { id: string; label: string; }
export interface BuilderMeasure extends BuilderField { calculations: string[]; }
export interface BuilderDataset extends BuilderField { measures: BuilderMeasure[]; dimensions: BuilderField[]; dates: BuilderField[]; }
export interface BuilderSelection {
  dataset: string;
  measure: string;
  calculation: string;
  group_by?: string;
  filter_field?: string;
  filter_value?: string | number | boolean;
  date_field?: string;
  start_date?: string;
  end_date?: string;
}
export interface PreparedBuilderQuestion {
  question: string;
  plan: Record<string, unknown>;
  alternatives: { question: string; selection: BuilderSelection }[];
}
export async function prepareBuilderQuestion(token: string, selection: BuilderSelection): Promise<PreparedBuilderQuestion> {
  return handle(await fetch(`${API_BASE}/data/question-builder/prepare`, {
    method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ selection }),
  }));
}
export async function fetchBuilderFilterValues(token: string, dataset: string, field: string): Promise<{ values: (string | number | boolean)[]; truncated: boolean }> {
  const response = await fetch(`${API_BASE}/data/question-builder/filter-values`, {
    method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ dataset, field }),
  });
  // Aggregate access can remain valid when detail-value access is denied.
  // Keep the form visible so the member can remove this optional filter.
  if (response.status === 403) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(typeof body.detail === "string" ? body.detail : "Filter values require detail access.", 403);
  }
  return handle(response);
}

export interface GenieConfig {
  builder?: { version: number; datasets: BuilderDataset[]; omitted_ambiguous_datasets?: number };
  scope?: string;
  guidance_status?: string;
  guidance_message?: string;
  fields: GenieField[];
  template: string | null;
  suggested_questions: string[];
}

export async function fetchGenieConfig(token: string): Promise<GenieConfig> {
  const res = await fetch(`${API_BASE}/data/genie-config`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<GenieConfig>(res);
}

export async function fetchAdminGenieConfig(token: string, tenantId: string): Promise<GenieConfig> {
  const res = await fetch(`${API_BASE}/admin/tenants/${tenantId}/genie-config`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<GenieConfig>(res);
}

export async function saveAdminGenieConfig(
  token: string,
  tenantId: string,
  data: GenieConfig,
): Promise<GenieConfig> {
  const res = await fetch(`${API_BASE}/admin/tenants/${tenantId}/genie-config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(data),
  });
  return handle<GenieConfig>(res);
}



// ============================================================================
// Tenant Semantic Model administration
// ============================================================================

export interface SemanticProfile {
  id: string;
  profile_name: string;
  domain: string | null;
  subdomain: string | null;
  country_code: string | null;
  locale: string | null;
  currency_code: string | null;
  timezone_name: string | null;
  regulatory_profile: string | null;
  version: number;
}

export interface SemanticConcept {
  concept_key: string;
  display_name: string;
  concept_type: string;
  description: string | null;
  scope_type: string;
  scope_value: string | null;
  semantic_version: number;
  status: string;
}

export interface SemanticTerm {
  concept_key: string;
  term: string;
  normalized_term: string;
  language_code: string;
  priority: number;
  is_primary: boolean;
  scope_type: string;
  scope_value: string | null;
}

export interface SemanticMetric {
  concept_key: string;
  metric_key: string;
  display_name: string;
  description: string | null;
  formula_expression: string | null;
  aggregation_type: string | null;
  unit_type: string | null;
  semantic_version: number;
}

export interface SemanticDimension {
  concept_key: string;
  dimension_key: string;
  display_name: string;
  description: string | null;
  data_category: string | null;
  semantic_version: number;
}

export interface SemanticCompatibility {
  metric_key: string;
  dimension_key: string;
  is_allowed: boolean;
  requires_review: boolean;
  reason: string | null;
}

export interface SemanticModel {
  profile: SemanticProfile;
  concepts: SemanticConcept[];
  terms: SemanticTerm[];
  metrics: SemanticMetric[];
  dimensions: SemanticDimension[];
  compatibility: SemanticCompatibility[];
}

export async function fetchSemanticModel(token: string): Promise<SemanticModel> {
  const res = await fetch(`${API_BASE}/semantic-admin/model`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle<SemanticModel>(res);
}

/**
 * Bulk-approve semantic onboarding suggestions that the backend has classified
 * as clear/high-confidence for the current tenant.
 */
export async function approveClearSemanticSuggestions(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/suggestions/approve-clear`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export async function saveSemanticProfile(
  token: string,
  body: Partial<SemanticProfile>
): Promise<{ status: string }> {
  const res = await fetch(`${API_BASE}/semantic-admin/profile`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function saveSemanticConcept(
  token: string,
  body: {
    concept_key: string; display_name: string; concept_type: string;
    description?: string | null; scope_type?: string; scope_value?: string | null;
  }
): Promise<{ status: string; concept_key: string }> {
  const res = await fetch(`${API_BASE}/semantic-admin/concepts`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function saveSemanticTerm(
  token: string,
  body: {
    concept_key: string; term: string; language_code?: string;
    priority?: number; is_primary?: boolean; scope_type?: string;
    scope_value?: string | null;
  }
): Promise<{ status: string }> {
  const res = await fetch(`${API_BASE}/semantic-admin/terms`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function saveSemanticMetric(token: string, body: any): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-admin/metrics`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function saveSemanticDimension(token: string, body: any): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-admin/dimensions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function saveSemanticCompatibility(token: string, body: any): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-admin/compatibility`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function importSemanticModel(token: string, body: any): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-admin/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return handle(res);
}


// -----------------------------------------------------------------------------
// Semantic learning / KPI discovery API
// Keep these wrappers together so SemanticModelPage can import the whole
// semantic-learning surface from one module.
// -----------------------------------------------------------------------------

export async function fetchSemanticLearningOverview(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/overview`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

// Alias kept for compatibility with pages that use "get" naming.
export const getSemanticLearningOverview = fetchSemanticLearningOverview;

export async function scanSemanticSuggestions(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/scan`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const scanSemanticLearning = scanSemanticSuggestions;

export async function approveSemanticSuggestion(token: string, suggestionId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/suggestions/${encodeURIComponent(suggestionId)}/approve`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export async function rejectSemanticSuggestion(token: string, suggestionId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/suggestions/${encodeURIComponent(suggestionId)}/reject`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export async function refreshSemanticMatches(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/matches/refresh`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export async function fetchSemanticMatches(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/matches`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const getSemanticMatches = fetchSemanticMatches;

export async function discoverKpiSuggestions(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/kpis/discover`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const discoverSemanticKpis = discoverKpiSuggestions;

export async function fetchKpiSuggestions(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/kpis`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const getKpiSuggestions = fetchKpiSuggestions;

export async function approveKpiSuggestion(token: string, suggestionId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/kpis/${encodeURIComponent(suggestionId)}/approve`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export async function rejectKpiSuggestion(token: string, suggestionId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/kpis/${encodeURIComponent(suggestionId)}/reject`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export async function fetchSemanticSchemaHealth(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/semantic-learning/schema-health`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const getSemanticSchemaHealth = fetchSemanticSchemaHealth;

export async function correctSemanticDictionaryTerm(
  token: string,
  learningId: string,
  conceptId: string
): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/dictionary/${encodeURIComponent(learningId)}/correct`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ concept_id: conceptId }),
    }
  );
  return handle(res);
}

export const correctLearnedTerm = correctSemanticDictionaryTerm;

export async function approveSemanticDictionaryTerm(token: string, learningId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/dictionary/${encodeURIComponent(learningId)}/approve`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export const approveLearnedTerm = approveSemanticDictionaryTerm;

export async function rejectSemanticDictionaryTerm(token: string, learningId: string): Promise<any> {
  const res = await fetch(
    `${API_BASE}/semantic-learning/dictionary/${encodeURIComponent(learningId)}/reject`,
    {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export const rejectLearnedTerm = rejectSemanticDictionaryTerm;


// -----------------------------------------------------------------------------
// Data Access administration API
// Mirrors backend/app/routers/data_access_admin.py.  Keep all wrappers here so
// DataAccessPage can import a stable API surface from src/lib/api.ts.
// -----------------------------------------------------------------------------

export type DataAccessResourceType =
  | "all"
  | "source"
  | "table"
  | "column"
  | "metric"
  | "dimension";

export type DataAccessOperation = "query" | "detail" | "export";
export type DataAccessEnforcementMode = "permissive" | "strict";

export interface RoleDataGrantInput {
  role_id: string;
  resource_type: DataAccessResourceType;
  resource_id?: string | null;
  can_query?: boolean;
  can_view_detail?: boolean;
  can_export?: boolean;
  row_filter_json?: Record<string, any> | null;
}

export interface UserDataOverrideInput {
  user_id: string;
  effect: "allow" | "deny";
  resource_type: DataAccessResourceType;
  resource_id?: string | null;
  can_query?: boolean;
  can_view_detail?: boolean;
  can_export?: boolean;
  row_filter_json?: Record<string, any> | null;
}

export interface TestDataAccessInput {
  user_id: string;
  resource_type: DataAccessResourceType;
  resource_id: string;
  operation?: DataAccessOperation;
}

export async function fetchDataAccessOverview(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/data-access-admin/overview`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

// Compatibility aliases for pages using get/load naming.
export const getDataAccessOverview = fetchDataAccessOverview;
export const loadDataAccessOverview = fetchDataAccessOverview;

export async function fetchDataAccessReadiness(token: string): Promise<any> {
  const res = await fetch(`${API_BASE}/data-access-admin/readiness`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handle(res);
}

export const getDataAccessReadiness = fetchDataAccessReadiness;

export async function testDataAccess(
  token: string,
  body: TestDataAccessInput
): Promise<any> {
  const res = await fetch(`${API_BASE}/data-access-admin/test-access`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export const testDataAccessDecision = testDataAccess;

export async function setDataAccessEnforcement(
  token: string,
  enforcementMode: DataAccessEnforcementMode
): Promise<any> {
  const res = await fetch(`${API_BASE}/data-access-admin/enforcement`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ enforcement_mode: enforcementMode }),
  });
  return handle(res);
}

export const updateDataAccessEnforcement = setDataAccessEnforcement;
export const setDataAccessEnforcementMode = setDataAccessEnforcement;

export async function addRoleDataGrant(
  token: string,
  body: RoleDataGrantInput
): Promise<{ status: string; id: string }> {
  const res = await fetch(`${API_BASE}/data-access-admin/role-grants`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function deleteRoleDataGrant(
  token: string,
  grantId: string
): Promise<{ status: string }> {
  const res = await fetch(
    `${API_BASE}/data-access-admin/role-grants/${encodeURIComponent(grantId)}`,
    {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

// Compatibility aliases matching the backend terminology.
export const addRoleGrant = addRoleDataGrant;
export const deleteRoleGrant = deleteRoleDataGrant;
export const removeRoleDataGrant = deleteRoleDataGrant;

export async function addUserDataOverride(
  token: string,
  body: UserDataOverrideInput
): Promise<{ status: string; id: string }> {
  const res = await fetch(`${API_BASE}/data-access-admin/user-overrides`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  return handle(res);
}

export async function deleteUserDataOverride(
  token: string,
  overrideId: string
): Promise<{ status: string }> {
  const res = await fetch(
    `${API_BASE}/data-access-admin/user-overrides/${encodeURIComponent(overrideId)}`,
    {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  return handle(res);
}

export const addUserOverride = addUserDataOverride;
export const deleteUserOverride = deleteUserDataOverride;
export const removeUserDataOverride = deleteUserDataOverride;

// Tenant-scoped Databricks metadata discovery (restored alongside credential hardening).
function readDiscoveryNames(payload: {columns?: string[]; rows?: unknown[][]}, preferred: string[]): string[] {
  const cols = payload.columns ?? [];
  const rows = payload.rows ?? [];
  const index = preferred.map(p => cols.findIndex(c => c.toLowerCase() === p)).find(i => i >= 0) ?? 0;
  return Array.from(new Set(rows.map(row => String(row?.[index] ?? "").trim()).filter(Boolean))).sort((a,b) => a.localeCompare(b));
}
async function tenantDiscovery(token: string, path: string): Promise<{columns: string[]; rows: unknown[][]}> {
  return handle(await fetch(`${API_BASE}${path}`, {headers: {Authorization: `Bearer ${token}`}}));
}
export async function discoverTenantCatalogs(token: string): Promise<string[]> {
  return readDiscoveryNames(await tenantDiscovery(token, "/data/discover/catalogs"), ["catalog"]);
}
export async function discoverTenantSchemas(token: string, catalog: string): Promise<string[]> {
  return readDiscoveryNames(await tenantDiscovery(token, `/data/discover/schemas?catalog=${encodeURIComponent(catalog)}`), ["database_name", "namespace", "schema_name"]);
}
export async function discoverTenantTables(token: string, catalog: string, schema: string): Promise<string[]> {
  return readDiscoveryNames(await tenantDiscovery(token, `/data/discover/tables?catalog=${encodeURIComponent(catalog)}&schema=${encodeURIComponent(schema)}`), ["tablename", "table_name"]);
}


/** Organization-managed connection. Secrets are write-only and never returned. */
export type OrganizationConnectionStatus = { personal_databricks_allowed?: boolean; configured: boolean; credential_configured: boolean; provider: string; genie_enabled?: boolean; genie_configured?: boolean; auth_method?: "pat" | "oauth_m2m" | "workload_identity"; client_id_configured?: boolean; oauth_scopes?: string[] };
export async function getOrganizationConnection(token: string): Promise<OrganizationConnectionStatus> {
  const res = await fetch(`${API_BASE}/metadata/organization-connection`, { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' });
  if (!res.ok) throw new Error(`Organization connection status failed (${res.status})`);
  return res.json();
}
export async function saveOrganizationConnection(token: string, data: {host:string; warehouse_id:string; pat?:string; genie_space_id?:string; genie_enabled?:boolean; auth_method?:"pat"|"oauth_m2m"|"workload_identity"; federation_profile_id?:string; client_id?:string; client_secret?:string; oauth_scopes?:Array<"sql"|"genie">}): Promise<OrganizationConnectionStatus> {
  const res = await fetch(`${API_BASE}/metadata/organization-connection`, { method:'PUT', headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json'}, body:JSON.stringify(data), cache:'no-store' });
  if (!res.ok) { const payload = await res.json().catch(()=>({})); throw new Error(typeof payload.detail==='string'?payload.detail:`Connection save failed (${res.status})`); }
  return res.json();
}
export async function testOrganizationConnection(token: string): Promise<{connected:boolean;discoverable_catalog_count:number}> {
  const res = await fetch(`${API_BASE}/metadata/organization-connection/test`, { method:'POST',headers:{Authorization:`Bearer ${token}`},cache:'no-store' });
  if (!res.ok) { const payload = await res.json().catch(()=>({})); throw new Error(typeof payload.detail==='string'?payload.detail:`Test failed (${res.status})`); }
  return res.json();
}

export async function configureOrganizationGenie(
  token: string, enabled: boolean, spaceId?: string,
): Promise<OrganizationConnectionStatus> {
  const response = await fetch(`${API_BASE}/metadata/organization-connection/genie`, {
    method: "PATCH", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ enabled, ...(spaceId !== undefined ? { space_id: spaceId } : {}) }),
    cache: "no-store",
  });
  return handle<OrganizationConnectionStatus>(response);
}

export type EngineCapabilities = {
  genie: { available: boolean; reason: string | null };
};
export async function fetchEngineCapabilities(token: string): Promise<EngineCapabilities> {
  const response = await fetch(`${API_BASE}/data/engine-capabilities`, {
    headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
  });
  return handle<EngineCapabilities>(response);
}

export async function getFederationProfiles(token: string): Promise<{profiles: Array<{id: string}>}> {
  const response = await fetch(`${API_BASE}/metadata/organization-connection/federation-profiles`, {
    headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
  });
  return handle<{profiles: Array<{id: string}>}>(response);
}

export async function configurePersonalDatabricksPolicy(token: string, allowed: boolean): Promise<{personal_databricks_allowed: boolean}> {
  const response = await fetch(`${API_BASE}/metadata/organization-connection/personal-policy`, {
    method: "PATCH", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({allowed}), cache: "no-store",
  });
  return handle<{personal_databricks_allowed: boolean}>(response);
}
