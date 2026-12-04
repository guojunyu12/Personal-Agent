import { currentUserId, ensureSession, sessionExpired } from "./identity.js?v=__APP_VERSION__";
import { setViewTz } from "./core.js?v=__APP_VERSION__";

const LIGHT_TIMEOUT = 20000;
const HEAVY_TIMEOUT = 150000;
const TURN_TIMEOUT = 600000;
const TURN_POLL_INTERVAL = 2000;

export class ApiError extends Error {
  constructor({ kind = "http", status = 0, code = "", message = "", detail = null } = {}) {
    super(message || `${kind} ${status}`);
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

function learnTz(data) {
  const d = data && data.data;
  const tz = (data && data.tz) || (d && (d.tz || (d.proposal && d.proposal.tz) || (d.schedule_proposal && d.schedule_proposal.tz)));
  if (typeof tz === "string") setViewTz(tz);
}

async function request(path, opts = {}) {
  const open = /^\/(api\/)?health/.test(path);
  if (!open) await ensureSession();
  try {
    return await rawRequest(path, opts);
  } catch (err) {
    if (!open && err.status === 401) throw sessionExpired();
    throw err;
  }
}

async function rawRequest(path, { method = "GET", json, timeout = LIGHT_TIMEOUT } = {}) {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), timeout);
  let res;
  let raw = "";
  try {
    res = await fetch(path, {
      method,
      headers: json !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: json !== undefined ? JSON.stringify(json) : undefined,
      signal: ctrl.signal,
      credentials: "same-origin",
    });
    raw = await res.text();
  } catch (err) {
    throw new ApiError({
      kind: err && err.name === "AbortError" ? "timeout" : "network",
      message: String((err && err.message) || err),
    });
  } finally {
    window.clearTimeout(timer);
  }
  let data = null;
  if (raw) {
    try {
      data = JSON.parse(raw);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const detail = data && data.detail !== undefined ? data.detail : data || raw.slice(0, 400);
    const obj = detail && typeof detail === "object" && !Array.isArray(detail) ? detail : null;
    throw new ApiError({
      status: res.status,
      code: (obj && obj.code) || "",
      message: typeof detail === "string" ? detail : (obj && obj.message) || "",
      detail,
    });
  }
  if (data == null) throw new ApiError({ kind: "parse", status: res.status, detail: raw.slice(0, 400) });
  const traceId = res.headers.get("X-Trace-Id") || "";
  if (traceId && typeof data === "object" && !Array.isArray(data)) {
    Object.defineProperty(data, "traceId", { value: traceId, enumerable: false });
  }
  learnTz(data);
  return data;
}

const enc = encodeURIComponent;

// Thread identity survives reloads and is always scoped to the request owner.
const chatThreads = new Map();
function chatThread(owner) {
  if (chatThreads.has(owner)) return chatThreads.get(owner);
  try { return localStorage.getItem(`ja.chat.thread.v1:${owner}`) || ""; }
  catch { return ""; }
}

function rememberThread(owner, threadId) {
  if (!threadId) return;
  chatThreads.set(owner, threadId);
  try { localStorage.setItem(`ja.chat.thread.v1:${owner}`, threadId); } catch { /* tab only */ }
}

function completedTurn(response) {
  if (!response || !response.status) throw new ApiError({ kind: "parse" });
  if (response.status === "error" || response.ok === false) {
    throw new ApiError({ status: 500, code: "turn_failed" });
  }
  return response;
}

function recoverable(err) {
  return err.kind !== "session" &&
    (["timeout", "network", "parse"].includes(err.kind) || err.status >= 500);
}

async function turnRequest(path, json) {
  const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
    byte => byte.toString(16).padStart(2, "0")).join("");
  const deadline = Date.now() + TURN_TIMEOUT;
  let stopped = false;
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = window.setTimeout(() => reject(new ApiError({ kind: "timeout" })), TURN_TIMEOUT);
  });
  const deliver = async () => {
    let response;
    try {
      response = await request(path, {
        method: "POST", json: { ...json, request_id: requestId }, timeout: HEAVY_TIMEOUT,
      });
    } catch (err) {
      if (!recoverable(err)) throw err;
      // The synchronous server worker may still be running. Never POST again:
      // poll the saved response for this exact turn, including after proxy errors.
      while (!stopped && Date.now() < deadline) {
        let turn;
        try {
          turn = await request(`/api/turns/${enc(requestId)}`, {
            timeout: Math.min(LIGHT_TIMEOUT, deadline - Date.now()),
          });
        } catch (pollError) {
          if (!recoverable(pollError) && pollError.status !== 404) throw pollError;
        }
        if (turn && turn.status === "completed") return completedTurn(turn.response);
        if (turn && turn.status === "failed") {
          throw new ApiError({
            kind: turn.code === "turn_timeout" ? "timeout" : "http",
            status: 500, code: turn.code,
          });
        }
        if (!stopped && Date.now() < deadline) {
          await new Promise(resolve => window.setTimeout(resolve,
            Math.min(TURN_POLL_INTERVAL, deadline - Date.now())));
        }
      }
      throw new ApiError({ kind: "timeout" });
    }
    return completedTurn(response);
  };
  try {
    return await Promise.race([deliver(), timeout]);
  } finally {
    stopped = true;
    window.clearTimeout(timer);
  }
}

export const api = {
  schedules: () => request("/api/schedules"),
  schedule: (id) => request(`/api/schedules/${enc(id)}`),
  scheduleRuns: (id) => request(`/api/schedules/${enc(id)}/runs?limit=30`),
  updateSchedule: (id, patch) => request(`/api/schedules/${enc(id)}`, { method: "PATCH", json: patch }),
  scheduleAction: (id, action) => request(`/api/schedules/${enc(id)}/${action}`, { method: "POST" }),
  deleteSchedule: (id) => request(`/api/schedules/${enc(id)}`, { method: "DELETE" }),
  decideSchedule: (id, confirmed) => request(`/api/schedules/proposals/${enc(id)}/decide`, { method: "POST", json: { confirmed } }),
  async health() {
    try {
      return await request("/api/health");
    } catch (err) {
      if (err.status === 404) return request("/health");
      throw err;
    }
  },
  capabilities() {
    return request("/api/capabilities");
  },
  async chat(message, { replyTo, threadId } = {}) {
    const owner = currentUserId();
    const res = await turnRequest("/api/chat", {
      user_id: owner,
      message: message || "",
      reply_to: replyTo || null,
      thread_id: threadId || chatThread(owner) || null,
    });
    rememberThread(owner, res.thread_id);
    return res;
  },
  /** Explicit writing request: always a fresh draft thread. */
  draft(requestText) {
    return turnRequest("/api/draft", { user_id: currentUserId(), request: requestText });
  },
  secrets() {
    return request(`/api/secrets?user_id=${enc(currentUserId())}`);
  },
  /** Values go only to the vault endpoint; callers must not keep or log them. */
  saveSecret(key, values, purpose = "") {
    return request("/api/secrets", {
      method: "POST",
      json: { user_id: currentUserId(), key, purpose, values },
    });
  },
  deleteSecret(key) {
    return request(`/api/secrets/${enc(key)}?user_id=${enc(currentUserId())}`, { method: "DELETE" });
  },
  async confirm(threadId, confirmed, { edits = null, reason = "" } = {}) {
    // One-time, owner-bound token: a replayed confirm is refused by the server.
    const tok = await request(`/api/confirm/${enc(threadId)}/token`, { method: "POST" });
    const body = {
      user_id: currentUserId(),
      thread_id: threadId,
      confirmed,
      channel: "web",
      confirm_token: (tok.data && tok.data.confirm_token) || "",
    };
    if (confirmed && edits) body.edits = edits;
    if (!confirmed && reason) body.reason = reason;
    return request("/api/confirm", { method: "POST", json: body, timeout: HEAVY_TIMEOUT });
  },
  decision(threadId) {
    return request(`/api/confirm/${enc(threadId)}`);
  },
  continueTask(threadId) {
    return request("/api/continue", { method: "POST", json: { thread_id: threadId }, timeout: HEAVY_TIMEOUT });
  },
  profile() {
    return request(`/api/profile/${enc(currentUserId())}`);
  },
  saveProfile(patch) {
    return request("/api/profile", {
      method: "POST",
      json: { user_id: currentUserId(), profile: patch },
      timeout: HEAVY_TIMEOUT,
    });
  },
  // Fitness user workspace APIs. All calls stay behind the same session
  // identity and request wrapper, so the server enforces user isolation.
  fitnessProfile() { return request("/api/fitness/profile"); },
  updateFitnessProfile(patch) { return request("/api/fitness/profile", { method: "PATCH", json: patch }); },
  fitnessGoals() { return request("/api/fitness/goals"); },
  createFitnessGoal(body) { return request("/api/fitness/goals", { method: "POST", json: body }); },
  updateFitnessGoal(id, body) { return request(`/api/fitness/goals/${enc(id)}`, { method: "PATCH", json: body }); },
  fitnessConstraints() { return request("/api/fitness/constraints"); },
  createFitnessConstraint(body) { return request("/api/fitness/constraints", { method: "POST", json: body }); },
  updateFitnessConstraint(id, body) { return request(`/api/fitness/constraints/${enc(id)}`, { method: "PATCH", json: body }); },
  bodyMetrics({ startDate = "", endDate = "" } = {}) {
    const q = new URLSearchParams(); if (startDate) q.set("start_date", startDate); if (endDate) q.set("end_date", endDate);
    return request(`/api/fitness/body-metrics${q.toString() ? `?${q}` : ""}`);
  },
  createBodyMetric(body) { return request("/api/fitness/body-metrics", { method: "POST", json: body }); },
  healthData({ start = "", end = "", dataType = "", provider = "", includeRevoked = false } = {}) {
    const q = new URLSearchParams(); if (start) q.set("start", start); if (end) q.set("end", end); if (dataType) q.set("data_type", dataType); if (provider) q.set("provider", provider); if (includeRevoked) q.set("include_revoked", "true");
    return request(`/api/fitness/health-data${q.toString() ? `?${q}` : ""}`);
  },
  createHealthData(body) { return request("/api/fitness/health-data", { method: "POST", json: body }); },
  importHealthData(body) { return request("/api/fitness/health-data/import", { method: "POST", json: body }); },
  revokeHealthData(id, body = {}) { return request(`/api/fitness/health-data/${enc(id)}/revoke`, { method: "POST", json: body }); },
  deleteHealthData(id, body = {}) { return request(`/api/fitness/health-data/${enc(id)}`, { method: "DELETE", json: body }); },
  healthDataStatus() { return request("/api/fitness/health-data/status"); },
  healthDataProviders() { return this.healthDataStatus(); },
  healthDataConnections() { return request("/api/fitness/health-data/connections"); },
  createHealthDataConnection(body) { return request("/api/fitness/health-data/connections", { method: "POST", json: body }); },
  updateHealthDataConnection(id, body) { return request(`/api/fitness/health-data/connections/${enc(id)}`, { method: "PATCH", json: body }); },
  syncHealthData(connectionId, body) { return request(`/api/fitness/health-data/connections/${enc(connectionId)}/sync`, { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  healthDataSyncs(connectionId) { return request(`/api/fitness/health-data/connections/${enc(connectionId)}/syncs`); },
  revokeHealthDataConnection(connectionId) { return request(`/api/fitness/health-data/connections/${enc(connectionId)}/revoke`, { method: "POST", json: { confirm: true } }); },
  retryHealthDataSync(syncId, body) { return request(`/api/fitness/health-data/syncs/${enc(syncId)}/retry`, { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  // Legacy route names are kept as documentation markers for older clients;
  // the active wrappers above use the connection-scoped P2-4 routes.
  _legacyHealthDataRoutes: ["/api/fitness/health-data/providers", "/api/fitness/health-data/sync"],
  currentWorkoutPlan() { return request("/api/fitness/workout-plans/current"); },
  generateWorkoutPlan(body) { return request("/api/fitness/workout-plans/generate", { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  confirmWorkoutPlan(body) { return request("/api/fitness/workout-plans/confirm", { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  startWorkoutSession(body) { return request("/api/fitness/workout-sessions", { method: "POST", json: body }); },
  workoutSession(id) { return request(`/api/fitness/workout-sessions/${enc(id)}`); },
  logWorkoutSet(id, body) { return request(`/api/fitness/workout-sessions/${enc(id)}/sets`, { method: "POST", json: body }); },
  finishWorkoutSession(id, body) { return request(`/api/fitness/workout-sessions/${enc(id)}/finish`, { method: "POST", json: body }); },
  nutritionTargets() { return request("/api/fitness/nutrition/targets"); },
  createNutritionTarget(body) { return request("/api/fitness/nutrition/targets", { method: "POST", json: body }); },
  updateNutritionTarget(id, body) { return request(`/api/fitness/nutrition/targets/${enc(id)}`, { method: "PATCH", json: body }); },
  ingredients({ q = "", category = "" } = {}) {
    const params = new URLSearchParams(); if (q) params.set("q", q); if (category) params.set("category", category);
    return request(`/api/fitness/ingredients${params.toString() ? `?${params}` : ""}`);
  },
  mealPlans(date = "") { return request(`/api/fitness/meal-plans${date ? `?plan_date=${enc(date)}` : ""}`); },
  mealPlan(id) { return request(`/api/fitness/meal-plans/${enc(id)}`); },
  generateMealPlan(body) { return request("/api/fitness/recipes/generate", { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  replaceMealIngredient(id, body) { return request(`/api/fitness/meal-plans/${enc(id)}/replace-ingredient`, { method: "POST", json: body }); },
  mealLogs(date = "") { return request(`/api/fitness/meal-logs${date ? `?date=${enc(date)}` : ""}`); },
  createMealLog(body) { return request("/api/fitness/meal-logs", { method: "POST", json: body }); },
  mealSummary(date) { return request(`/api/fitness/meal-logs/summary?date=${enc(date)}`); },
  // Food image recognition keeps only a user-scoped reference/hash on the
  // server.  Recognition returns an editable draft; the confirm call is the
  // only endpoint that can create an official meal check-in.
  createFoodImage(body) { return request("/api/fitness/food-images", { method: "POST", json: body }); },
  foodImage(id) { return request(`/api/fitness/food-images/${enc(id)}`); },
  recognizeFoodImage(id, body = {}) { return request(`/api/fitness/food-images/${enc(id)}/recognize`, { method: "POST", json: body, timeout: HEAVY_TIMEOUT }); },
  foodRecognitionDraft(id) { return request(`/api/fitness/food-recognition-drafts/${enc(id)}`); },
  confirmFoodRecognitionDraft(id, body) { return request(`/api/fitness/food-recognition-drafts/${enc(id)}/confirm`, { method: "POST", json: body }); },
  weeklyFitnessReview({ startDate = "", endDate = "" } = {}) {
    const params = new URLSearchParams(); if (startDate) params.set("start_date", startDate); if (endDate) params.set("end_date", endDate);
    return request(`/api/fitness/weekly-review${params.toString() ? `?${params}` : ""}`);
  },
  fitnessReminderSettings() { return request("/api/fitness/reminders/settings"); },
  updateFitnessReminderSettings(body) { return request("/api/fitness/reminders/settings", { method: "PATCH", json: body }); },
  fitnessReminders({ status = "", startDate = "", endDate = "" } = {}) {
    const params = new URLSearchParams(); if (status) params.set("status", status); if (startDate) params.set("date_from", startDate); if (endDate) params.set("date_to", endDate);
    return request(`/api/fitness/reminders${params.toString() ? `?${params}` : ""}`);
  },
  fitnessReminderTodos({ status = "pending" } = {}) {
    // The server returns active in-app todos as one user-scoped collection;
    // filtering is kept in the workspace so completed history can still be
    // shown alongside the active inbox.
    return request("/api/fitness/reminders/todos");
  },
  updateFitnessReminderStatus(id, status, body = {}) { return request(`/api/fitness/reminders/${enc(id)}/status`, { method: "POST", json: { ...body, status } }); },
  cancelFitnessReminder(id, body = {}) { return request(`/api/fitness/reminders/${enc(id)}/cancel`, { method: "POST", json: body }); },
  retryFitnessReminder(id, body = {}) { return request(`/api/fitness/reminders/${enc(id)}/retry`, { method: "POST", json: body }); },
  tickFitnessReminders() { return request("/api/fitness/reminders/tick", { method: "POST", json: {} }); },
  notificationChannels() { return request("/api/fitness/notifications/channels"); },
  pauseNotificationChannel(channel) { return request(`/api/fitness/notifications/channels/${enc(channel)}/pause`, { method: "POST", json: {} }); },
  resumeNotificationChannel(channel) { return request(`/api/fitness/notifications/channels/${enc(channel)}/resume`, { method: "POST", json: {} }); },
  testNotificationChannel(channel, body = {}) { return request(`/api/fitness/notifications/channels/${enc(channel)}/test`, { method: "POST", json: body }); },
  _legacyNotificationRoutes: ["/api/fitness/reminders/channels", "/pause", "/resume", "/test"],
  knowledgeSearch({ q = "", knowledgeBase = "", mode = "hybrid", topK = 5, threshold = "" } = {}) {
    const params = new URLSearchParams(); if (q) params.set("q", q); if (knowledgeBase) params.set("knowledge_base", knowledgeBase); if (mode) params.set("mode", mode); if (topK) params.set("top_k", String(topK)); if (threshold !== "") params.set("threshold", String(threshold));
    return request(`/api/fitness/knowledge/search?${params}`);
  },
  memory({ q = "", limit = 15 } = {}) {
    return request(`/api/memory/${enc(currentUserId())}?limit=${limit}&q=${enc(q)}`);
  },
  memoryCard(threadId) {
    const q = threadId ? `?thread_id=${enc(threadId)}` : "";
    return request(`/api/memory/${enc(currentUserId())}/card${q}`);
  },
  memoryUpdateFact(factId, value, threadId) {
    return request(`/api/memory/${enc(currentUserId())}/facts/${enc(factId)}`, {
      method: "PATCH",
      json: { value, thread_id: threadId || null },
    });
  },
  memoryDeleteFact(factId, threadId) {
    const q = threadId ? `?thread_id=${enc(threadId)}` : "";
    return request(`/api/memory/${enc(currentUserId())}/facts/${enc(factId)}${q}`, { method: "DELETE" });
  },
  memoryUpdateEvent(eventId, value, threadId) {
    return request(`/api/memory/${enc(currentUserId())}/events/${enc(eventId)}`, {
      method: "PATCH",
      json: { value, thread_id: threadId || null },
    });
  },
  memoryDeleteEvent(eventId, threadId) {
    const q = threadId ? `?thread_id=${enc(threadId)}` : "";
    return request(`/api/memory/${enc(currentUserId())}/events/${enc(eventId)}${q}`, { method: "DELETE" });
  },
  memoryForget(threadId) {
    return request(`/api/memory/${enc(currentUserId())}/forget`, {
      method: "POST",
      json: { confirm: true, thread_id: threadId || null },
    });
  },
  proactivePending() {
    return request(`/api/proactive/pending?user_id=${enc(currentUserId())}&limit=5`);
  },
  dismissProactive(id) {
    return request(`/api/proactive/items/${enc(id)}/dismiss`, { method: "POST" });
  },
  feedback({ traceId, threadId = "", value, comment = "" }) {
    return request("/api/feedback", {
      method: "POST",
      json: { user_id: currentUserId(), trace_id: traceId, thread_id: threadId || "", value, comment },
    });
  },
};

const TECHNICAL = /(Error|Exception|Traceback|stub|JWT|_[a-z]|[a-z]_[a-z]|=|https?:)/;

function plainServerMessage(message) {
  const m = String(message || "").trim();
  if (!m || TECHNICAL.test(m) || !/[一-鿿]/.test(m)) return "";
  return m.replace(/[。.]$/, "");
}

/** Plain-Chinese, next-step copy for any failure. Raw status/detail only via debugText(). */
export function friendlyError(err, ctx = "") {
  if (!(err instanceof ApiError)) {
    return { text: "出了点小问题，这一步没完成。稍后再试一次。", retry: true };
  }
  if (err.kind === "network") {
    return { text: "网络好像断开了，这一步没完成。检查网络后点「重试」。", retry: true };
  }
  if (err.kind === "timeout") {
    return { text: "这次处理太久了，我先停了下来。点「重试」再来一次。", retry: true };
  }
  if (err.kind === "parse") {
    return { text: "服务这次的回复不完整。稍后点「重试」。", retry: true };
  }
  const { status } = err;
  const onCard = ctx === "confirm" || ctx === "continue";
  if (err.kind === "session") {
    return { text: err.code === "unavailable" ? "暂时无法确认你的身份。点页面顶部的「稍后再试」。" : "登录已过期，之前的记录在原账号下。点页面顶部的「重新开始」继续。", retry: false };
  }
  if (status === 401) {
    return { text: "登录状态失效了。刷新页面重新进入，再回到这里继续。", retry: false };
  }
  if (status === 403) {
    return onCard
      ? { text: "这张卡片不属于当前账号，所以没法操作。", retry: false }
      : { text: "当前账号没有权限做这一步。确认账号无误后再试。", retry: false };
  }
  if (status === 404) {
    if (onCard) {
      return { text: "找不到这份草稿对应的会话了（服务可能刚重启过）。把需求再跟我说一次，我重新写一版。", retry: false };
    }
    return { text: "这个功能暂时用不了，稍后再试。", retry: true };
  }
  if (status === 409 && plainServerMessage(err.message)) {
    return { text: `${plainServerMessage(err.message)}。`, retry: false };
  }
  if (status === 400 || status === 422) {
    const m = plainServerMessage(err.message);
    return { text: m ? `${m}。` : "这次的内容我没法处理。换个说法，或者刷新页面后再试。", retry: false };
  }
  if (status === 429) {
    return { text: "操作有点频繁，稍等几秒再试。", retry: true };
  }
  if (status >= 500) {
    return { text: "服务开了个小差，这一步没完成。稍后点「重试」，或者换个说法再发。", retry: true };
  }
  return { text: "这一步没完成，稍后再试。", retry: true };
}

export function debugText(err) {
  if (!(err instanceof ApiError)) return String((err && err.stack) || err);
  let detail = "";
  try {
    detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
  } catch {
    detail = String(err.detail);
  }
  return `${err.kind} ${err.status || ""} ${err.code || ""}\n${detail || err.message}`.trim();
}
