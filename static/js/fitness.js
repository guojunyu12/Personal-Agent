import { api, friendlyError } from "./api.js?v=__APP_VERSION__";
import { ensureSession } from "./identity.js?v=__APP_VERSION__";

const root = document.querySelector("#fitness-content");
const statusEl = document.querySelector("#fitness-status");
const toastEl = document.querySelector("#fitness-toast");
const today = new Date().toISOString().slice(0, 10);
const state = {
  view: "profile", profile: {}, goals: [], constraints: [], metrics: [],
  plan: null, draft: null, session: null, target: null, mealPlan: null,
  logs: [], summary: null, ingredients: [], replacement: null, review: null,
  reminders: { settings: null, items: [], todos: [], filter: "pending", busy: false },
  devices: { providers: [], connections: [], records: [], busy: false },
  channels: { items: [], busy: false },
  knowledge: { query: "", results: [], busy: false },
  foodImage: { fileName: "", imageId: null, draft: null, error: "", busy: false, transientImageUrl: null },
  busy: false,
};

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const idempotency = (prefix) => `ui-${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
const value = (obj, key, fallback = "") => obj && obj[key] !== undefined && obj[key] !== null ? obj[key] : fallback;
const num = (v) => v === "" || v == null ? null : Number(v);
const formValue = (form, name) => form?.elements?.[name]?.value?.trim() || "";
const labelForMeal = { breakfast: "早餐", lunch: "午餐", dinner: "晚餐", snack: "加餐" };

function setStatus(text = "", kind = "") { statusEl.textContent = text; statusEl.className = `fitness-status ${kind}`; }
function toast(text, error = false) { toastEl.textContent = text; toastEl.className = `fitness-toast show${error ? " error" : ""}`; clearTimeout(toast.timer); toast.timer = setTimeout(() => { toastEl.className = "fitness-toast"; }, 3000); }
function fail(error) { const message = friendlyError(error, "fitness"); setStatus(message.text, "error"); toast(message.text, true); }
function empty(title, detail) { return `<div class="fitness-empty"><strong>${esc(title)}</strong><span>${esc(detail)}</span></div>`; }
function button(text, cls = "", attrs = "") { const type = /(?:^|\s)type=submit(?:\s|$)/.test(attrs) ? "" : 'type="button"'; return `<button class="fitness-btn ${cls}" ${type} ${attrs}>${esc(text)}</button>`; }
function card(title, body, actions = "") { return `<article class="fitness-card"><div class="fitness-card-header"><h2>${esc(title)}</h2>${actions}</div>${body}</article>`; }
function citationItems(value) {
  if (Array.isArray(value)) return value;
  if (Array.isArray(value?.citations)) return value.citations;
  if (Array.isArray(value?.references)) return value.references;
  if (Array.isArray(value?.results)) return value.results;
  return [];
}
function citationMarkup(value, title = "知识库参考") {
  const items = citationItems(value);
  if (!items.length) return "";
  const rows = items.slice(0, 8).map((item) => {
    const source = item.source || item.document || {};
    const name = item.source_name || item.document_title || source.source_name || source.title || source.name || "知识库文档";
    const updated = item.updated_at || item.document_updated_at || source.updated_at || source.updated || "更新时间未知";
    const version = item.version || source.version || "";
    const score = item.relevance ?? item.score;
    const chunk = item.chunk_id || item.fragment_id || item.id || "";
    return `<li class="knowledge-citation"><div><strong>${esc(name)}</strong>${version ? `<span class="fitness-chip">版本 ${esc(version)}</span>` : ""}</div><small>更新于 ${esc(updated)}${score == null ? "" : ` · 相关度 ${esc(Number(score).toFixed(2))}`}${chunk ? ` · 片段 ${esc(chunk)}` : ""}</small></li>`;
  }).join("");
  return card(title, `<ul class="knowledge-citations">${rows}</ul><p class="fitness-note">以上为知识库事实来源，仅供参考；具体安排请结合个人情况确认。</p>`);
}
function knowledgeSearchCard() {
  const knowledge = state.knowledge || { query: "", results: [], busy: false };
  const resultBody = knowledge.results.length
    ? citationMarkup(knowledge.results, "检索引用")
    : empty("还没有检索结果", "输入训练、饮食或安全主题，查看可追溯的知识库来源。");
  return card("知识库检索", `<form id="knowledge-search-form" class="fitness-form" novalidate><label class="fitness-field">搜索主题<input name="knowledge_query" value="${esc(knowledge.query)}" placeholder="例如：深蹲动作规范、训练后蛋白质" required></label>${button(knowledge.busy ? "正在检索…" : "搜索知识库", "ghost", "id=knowledge-search-submit")}</form>${resultBody}`);
}
function setBusy(buttonEl, busy) { if (!buttonEl) return; buttonEl.disabled = busy; buttonEl.setAttribute("aria-busy", String(busy)); if (busy) { buttonEl.dataset.label ||= buttonEl.textContent; buttonEl.textContent = "处理中…"; } else if (buttonEl.dataset.label) buttonEl.textContent = buttonEl.dataset.label; }
async function fileSha256(file) {
  if (!window.crypto?.subtle) throw new Error("当前浏览器不支持安全图片校验");
  const bytes = await file.arrayBuffer();
  const digest = await window.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
function fileDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("图片读取失败"));
    reader.onload = () => resolve(String(reader.result || ""));
    reader.readAsDataURL(file);
  });
}
function foodDraftId(draft) { return draft?.draft_id || draft?.id || draft?.recognition_id || ""; }
function foodCandidates(draft) { return draft?.candidates || draft?.items || draft?.foods || []; }
function candidateIngredientId(item) { return item?.ingredient_id || item?.food_id || item?.ingredient?.id || null; }
function candidateName(item) { return item?.name_zh || item?.ingredient?.name_zh || item?.name || item?.label || "待确认食材"; }
function candidateGrams(item) { return item?.grams ?? item?.estimated_grams ?? item?.portion_grams ?? item?.amount_g ?? ""; }

async function load(view = state.view) {
  state.view = view; setStatus("正在加载…");
  try {
    if (view === "profile") {
      const [profile, goals, constraints] = await Promise.all([api.fitnessProfile(), api.fitnessGoals(), api.fitnessConstraints()]);
      state.profile = profile?.data?.profile || {}; state.goals = goals?.data?.goals || []; state.constraints = constraints?.data?.health_constraints || [];
    } else if (view === "metrics") state.metrics = (await api.bodyMetrics()).data?.metrics || [];
    else if (view === "workout") { try { state.plan = (await api.currentWorkoutPlan()).data?.plan || null; } catch (error) { if (error.status !== 404) throw error; state.plan = null; } }
    else if (view === "nutrition") {
      const [targets, plans, logs, summary] = await Promise.all([api.nutritionTargets(), api.mealPlans(today), api.mealLogs(today), api.mealSummary(today)]);
      state.target = targets.data?.targets?.[0] || targets.data?.target || null; state.mealPlan = plans.data?.plans?.[0] || plans.data?.plan || null; state.logs = logs.data?.logs || []; state.summary = summary.data?.summary || summary.data || null;
    } else if (view === "review") state.review = (await api.weeklyFitnessReview()).data?.review || null;
    else if (view === "reminders") {
      const filter = state.reminders.filter || "pending";
      const [settings, reminders, todos] = await Promise.all([
        api.fitnessReminderSettings(),
        api.fitnessReminders({ status: filter === "all" ? "" : filter }),
        api.fitnessReminderTodos(),
      ]);
      state.reminders.settings = settings?.data?.settings || settings?.settings || settings?.data || null;
      state.reminders.items = reminders?.data?.reminders || reminders?.data?.items || reminders?.reminders || reminders?.items || [];
      state.reminders.todos = todos?.data?.todos || todos?.data?.items || todos?.todos || todos?.items || [];
    } else if (view === "devices") {
      const [providers, connections, records] = await Promise.all([api.healthDataStatus(), api.healthDataConnections(), api.healthData({ includeRevoked: false })]);
      state.devices.providers = providers?.data?.providers || providers?.providers || [];
      state.devices.connections = connections?.data?.connections || connections?.data?.items || connections?.connections || [];
      state.devices.records = records?.data?.records || records?.records || [];
    } else if (view === "channels") {
      const result = await api.notificationChannels();
      state.channels.items = result?.data?.channels || result?.data?.items || result?.channels || result?.items || [];
    }
    setStatus(""); render();
  } catch (error) { fail(error); render(); }
}

function render() { ({ profile: renderProfile, metrics: renderMetrics, workout: renderWorkout, nutrition: renderNutrition, review: renderReview, reminders: renderReminders, devices: renderDevices, channels: renderChannels, chat: renderChat }[state.view] || renderProfile)(); }

function renderProfile() {
  const p = state.profile;
  const goals = state.goals.length ? `<ul class="fitness-list">${state.goals.map((goal) => `<li><span><b>${esc(goal.goal_type || "目标")}</b><br><small class="fitness-meta">${esc(goal.target_value ?? "未设定")} ${esc(goal.unit || "")} · ${esc(goal.status || "active")}</small></span>${button("编辑", "ghost", `data-edit-goal="${esc(goal.id)}"`)}</li>`).join("")}</ul>` : empty("还没有目标", "添加一个可追踪的目标，之后可随时编辑。");
  const constraints = state.constraints.length ? `<ul class="fitness-list">${state.constraints.map((item) => `<li><span><b>${esc(item.kind)}</b><br><small class="fitness-meta">${esc(item.value)} · ${esc(item.severity || "medium")}</small></span>${button("编辑", "ghost", `data-edit-constraint="${esc(item.id)}"`)}</li>`).join("")}</ul>` : empty("还没有禁忌或过敏", "疼痛、过敏和需要避开的食物都可以记录。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>我的健身档案</h1><p class="fitness-subtitle">资料只对当前账号可见，用于个性化建议。</p></div></div>
    ${card("个人资料", `<form id="profile-form" class="fitness-form" novalidate><div class="fitness-form-grid">
      <label class="fitness-field">年龄<input name="age" type="number" min="1" max="120" value="${esc(value(p, "age"))}"></label>
      <label class="fitness-field">性别<input name="gender" value="${esc(value(p, "gender"))}" placeholder="可选"></label>
      <label class="fitness-field">身高（cm）<input name="height_cm" type="number" min="30" max="250" step="0.1" value="${esc(value(p, "height_cm"))}"></label>
      <label class="fitness-field">体重（kg）<input name="weight_kg" type="number" min="1" max="500" step="0.1" value="${esc(value(p, "weight_kg"))}"></label>
      <label class="fitness-field">体脂率（%）<input name="body_fat_pct" type="number" min="0" max="100" step="0.1" value="${esc(value(p, "body_fat_pct"))}"></label>
      <label class="fitness-field">每周训练次数<input name="training_frequency_per_week" type="number" min="0" max="7" value="${esc(value(p, "training_frequency_per_week"))}"></label>
    </div><label class="fitness-field">主要目标<input name="primary_goal" required value="${esc(value(p, "primary_goal"))}" placeholder="例如：减脂、增肌、保持体能"><small>必填，帮助助手理解方向</small></label>
    <label class="fitness-field">器械（用逗号分隔）<input name="equipment" value="${esc((value(p, "equipment", []) || []).join(", "))}"></label>
    <label class="fitness-field">饮食偏好（用逗号分隔）<input name="dietary_preferences" value="${esc((value(p, "dietary_preferences", []) || []).join(", "))}"></label>
    ${button("保存档案", "primary", "id=save-profile")}</form>`)}
    <div class="fitness-grid two">${card("目标", `${goals}<form id="goal-form" class="fitness-form" novalidate><input type="hidden" name="goal_id"><div class="fitness-form-grid"><label class="fitness-field">目标类型<select name="goal_type"><option value="fitness">体能</option><option value="fat_loss">减脂</option><option value="muscle_gain">增肌</option><option value="strength">力量</option><option value="maintenance">保持</option></select></label><label class="fitness-field">目标值<input name="target_value" type="number" step="0.1" required></label><label class="fitness-field">单位<input name="unit" placeholder="kg、次、分钟"></label><label class="fitness-field">截止日期<input name="end_date" type="date"></label></div>${button("添加目标", "ghost", "id=save-goal")}</form>`)}${card("禁忌与过敏", `${constraints}<form id="constraint-form" class="fitness-form" novalidate><input type="hidden" name="constraint_id"><div class="fitness-form-grid"><label class="fitness-field">类型<select name="kind"><option value="allergy">过敏</option><option value="pain">疼痛</option><option value="contraindication">禁忌</option><option value="risk">风险</option></select></label><label class="fitness-field">严重程度<select name="severity"><option value="low">低</option><option value="medium" selected>中</option><option value="high">高</option><option value="critical">严重</option></select></label></div><label class="fitness-field">说明<input name="value" required placeholder="例如：膝关节不适、花生过敏"><small>必填，遇到严重不适请及时咨询专业人士</small></label>${button("添加记录", "ghost", "id=save-constraint")}</form>`)}</div>`;
  document.querySelector("#profile-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return; await mutate(() => api.updateFitnessProfile({ age: num(formValue(form, "age")), gender: formValue(form, "gender") || null, height_cm: num(formValue(form, "height_cm")), weight_kg: num(formValue(form, "weight_kg")), body_fat_pct: num(formValue(form, "body_fat_pct")), training_frequency_per_week: num(formValue(form, "training_frequency_per_week")), primary_goal: formValue(form, "primary_goal"), equipment: formValue(form, "equipment").split(",").map((x) => x.trim()).filter(Boolean), dietary_preferences: formValue(form, "dietary_preferences").split(",").map((x) => x.trim()).filter(Boolean) }), "档案已保存"); });
  document.querySelector("#save-goal")?.addEventListener("click", async (event) => { const form = document.querySelector("#goal-form"); if (!form.reportValidity()) return; const id = formValue(form, "goal_id"); const body = { goal_type: formValue(form, "goal_type"), target_value: num(formValue(form, "target_value")), unit: formValue(form, "unit") || null, end_date: formValue(form, "end_date") || null, status: "active", source: "user" }; await mutate(() => id ? api.updateFitnessGoal(id, body) : api.createFitnessGoal(body), id ? "目标已更新" : "目标已添加"); });
  document.querySelector("#save-constraint")?.addEventListener("click", async () => { const form = document.querySelector("#constraint-form"); if (!form.reportValidity()) return; const id = formValue(form, "constraint_id"); const body = { kind: formValue(form, "kind"), value: formValue(form, "value"), severity: formValue(form, "severity"), active: true, source: "user" }; await mutate(() => id ? api.updateFitnessConstraint(id, body) : api.createFitnessConstraint(body), id ? "记录已更新" : "记录已添加"); });
  root.querySelectorAll("[data-edit-goal]").forEach((el) => el.addEventListener("click", () => { const item = state.goals.find((goal) => String(goal.id) === el.dataset.editGoal); if (!item) return; const form = document.querySelector("#goal-form"); form.elements.goal_id.value = item.id; form.elements.goal_type.value = item.goal_type || "fitness"; form.elements.target_value.value = item.target_value ?? ""; form.elements.unit.value = item.unit || ""; form.elements.end_date.value = item.end_date || ""; document.querySelector("#save-goal").textContent = "保存目标修改"; form.scrollIntoView({ behavior: "smooth", block: "center" }); }));
  root.querySelectorAll("[data-edit-constraint]").forEach((el) => el.addEventListener("click", () => { const item = state.constraints.find((entry) => String(entry.id) === el.dataset.editConstraint); if (!item) return; const form = document.querySelector("#constraint-form"); form.elements.constraint_id.value = item.id; form.elements.kind.value = item.kind || "other"; form.elements.severity.value = item.severity || "medium"; form.elements.value.value = item.value || ""; document.querySelector("#save-constraint").textContent = "保存记录修改"; form.scrollIntoView({ behavior: "smooth", block: "center" }); }));
}

function renderMetrics() {
  const rows = state.metrics || []; const max = Math.max(...rows.map((row) => Number(row.weight_kg || 0)), 1);
  const bars = rows.slice(-14).map((row) => `<div class="fitness-bar-col"><div class="fitness-bar" style="height:${Math.max(4, Number(row.weight_kg || 0) / max * 100)}%" title="${esc(row.weight_kg || "")} kg"></div><span>${esc(String(row.measurement_date || "").slice(5))}</span></div>`).join("");
  const table = rows.length ? `<div class="fitness-table-wrap"><table class="fitness-table"><thead><tr><th>日期</th><th>体重</th><th>体脂</th><th>腰围</th></tr></thead><tbody>${rows.slice().reverse().slice(0, 20).map((row) => `<tr><td>${esc(row.measurement_date)}</td><td>${esc(row.weight_kg ?? "-")} kg</td><td>${esc(row.body_fat_pct ?? "-")}%</td><td>${esc(row.waist_cm ?? "-")} cm</td></tr>`).join("")}</tbody></table></div>` : empty("还没有指标记录", "录入一次数据后，这里会显示趋势。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>身体指标</h1><p class="fitness-subtitle">每次记录都是趋势的一部分，不追求单日波动。</p></div></div>${card("录入今天的数据", `<form id="metric-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">日期<input name="measurement_date" type="date" value="${today}" required></label><label class="fitness-field">体重（kg）<input name="weight_kg" type="number" step="0.1" min="1" required></label><label class="fitness-field">体脂率（%）<input name="body_fat_pct" type="number" min="0" max="100" step="0.1"></label><label class="fitness-field">腰围（cm）<input name="waist_cm" type="number" min="1" step="0.1"></label></div><label class="fitness-field">备注<textarea name="notes" placeholder="可选"></textarea></label>${button("保存指标", "primary", "id=save-metric")}</form>`)}${card("体重趋势", rows.length ? `<div class="fitness-bars">${bars}</div>` : empty("暂无趋势", "先录入一条指标记录。"))}${card("历史记录", table)}`;
  document.querySelector("#metric-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return; await mutate(() => api.createBodyMetric({ measurement_date: formValue(form, "measurement_date"), weight_kg: num(formValue(form, "weight_kg")), body_fat_pct: num(formValue(form, "body_fat_pct")), waist_cm: num(formValue(form, "waist_cm")), notes: formValue(form, "notes"), idempotency_key: idempotency("metric") }), "指标已记录"); });
}

function renderWorkout() {
  const plan = state.plan; const days = plan?.training_days || []; const draft = state.draft?.plan;
  if (!plan && draft) {
    root.innerHTML = `<div class="fitness-title-row"><div><h1>训练</h1><p class="fitness-subtitle">计划草稿已准备好，请确认后开始使用。</p></div></div>${card("待确认训练计划", `<h3>${esc(draft.title || "训练计划")}</h3><p>${esc(draft.training_days?.length || 0)} 个训练日 · ${esc(draft.cycle_weeks || 1)} 周</p>${button("确认并启用", "primary", "id=confirm-plan")} ${button("放弃草稿", "ghost", "id=reject-plan")}`)}`;
    document.querySelector("#confirm-plan")?.addEventListener("click", () => mutate(async () => { const response = await api.confirmWorkoutPlan({ draft_key: state.draft.draft_key, confirm: true, idempotency_key: idempotency("plan-confirm") }); state.plan = response.data?.plan || response.data?.result?.plan || null; state.draft = null; }, "训练计划已启用"));
    document.querySelector("#reject-plan")?.addEventListener("click", () => { state.draft = null; render(); }); return;
  }
  const dayOptions = days.map((day) => `<option value="${esc(day.id)}">第 ${esc(day.week_number)} 周 · ${esc(day.title || `训练日 ${day.day_number}`)}</option>`).join("");
  const dayCards = days.length ? `<label class="fitness-field">选择训练日<select id="workout-day-select">${dayOptions}</select></label><div id="workout-day-detail"></div>` : empty("计划还没有训练日", "重新生成计划，或在聊天中补充训练安排。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>训练</h1><p class="fitness-subtitle">${plan ? esc(plan.title || "当前训练计划") : "从一个简单计划开始"}</p></div></div>${plan ? `${card("当前训练计划", `${dayCards}${state.session ? renderSession() : ""}`)}${citationMarkup(plan.citations || plan.references || plan.knowledge_citations, "训练建议参考")}` : card("生成训练计划", `<form id="plan-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">计划目标<select name="goal_type"><option value="fitness">体能</option><option value="fat_loss">减脂</option><option value="muscle_gain">增肌</option><option value="strength">力量</option></select></label><label class="fitness-field">周期（周）<input name="cycle_weeks" type="number" min="1" max="12" value="1" required></label></div>${button("生成计划草稿", "primary", "id=generate-plan")}</form>`)}`;
  document.querySelector("#generate-plan")?.addEventListener("click", async (event) => { const form = document.querySelector("#plan-form"); if (!form.reportValidity()) return; const response = await mutateResult(() => api.generateWorkoutPlan({ goal_type: formValue(form, "goal_type"), cycle_weeks: Number(formValue(form, "cycle_weeks")), idempotency_key: idempotency("plan") }), "计划草稿已生成"); if (response) { state.draft = response.data || null; render(); } });
  const daySelect = document.querySelector("#workout-day-select"); daySelect?.addEventListener("change", () => renderDayDetail(days.find((day) => String(day.id) === daySelect.value)));
  if (daySelect) renderDayDetail(days[0]);
  document.querySelectorAll("[data-start-day]").forEach((el) => el.addEventListener("click", async () => { const day = days.find((item) => String(item.id) === el.dataset.startDay); if (!day) return; const response = await mutateResult(() => api.startWorkoutSession({ plan_id: plan.id, training_day_id: day.id, idempotency_key: idempotency("session") }), "训练会话已开始"); if (response) { state.session = response.data?.session || null; render(); } }));
  bindSessionActions();
}
function renderDayDetail(day) { const mount = document.querySelector("#workout-day-detail"); if (!mount || !day) return; const prescriptions = day.prescriptions || []; mount.innerHTML = `<div class="fitness-card"><div class="fitness-card-header"><h3>${esc(day.title)}</h3><span class="fitness-chip">${prescriptions.length} 个动作</span></div><p class="fitness-note">${esc(day.focus || day.notes || "按计划完成今天的动作")}</p><ul class="fitness-list">${prescriptions.map((item) => `<li><span><b>${esc(item.exercise?.name || item.name || `动作 #${item.exercise_id}`)}</b><br><small class="fitness-meta">${esc(item.sets || "-")} 组 · ${esc(item.reps || item.duration_seconds || "-")} · 休息 ${esc(item.rest_seconds || 0)} 秒</small></span></li>`).join("")}</ul>${button("开始这个训练日", "primary", `data-start-day="${esc(day.id)}"`)}</div>`; mount.querySelector("[data-start-day]")?.addEventListener("click", async () => { const response = await mutateResult(() => api.startWorkoutSession({ plan_id: state.plan.id, training_day_id: day.id, idempotency_key: idempotency("session") }), "训练会话已开始"); if (response) { state.session = response.data?.session || null; render(); } }); }
function renderSession() { const session = state.session; const plan = state.plan; const day = plan?.training_days?.find((item) => item.id === session.training_day_id); const prescriptions = day?.prescriptions || []; return `<div class="fitness-card session-card"><div class="fitness-card-header"><h3>训练进行中</h3><span class="fitness-chip">会话 #${esc(session.id)}</span></div><p class="fitness-note">先选择动作，再填写本组实际完成情况；缺少次数或时长时无法保存。</p><form id="set-log-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">动作<select name="prescription_id" required>${prescriptions.map((item) => `<option value="${esc(item.id)}">${esc(item.exercise?.name || `动作 #${item.exercise_id}`)}</option>`).join("")}</select></label><label class="fitness-field">完成组数<input name="set_number" type="number" min="1" value="1" required></label><label class="fitness-field">次数<input name="reps" type="number" min="1" placeholder="次数或填写时长"></label><label class="fitness-field">时长（秒）<input name="duration_seconds" type="number" min="1"></label><label class="fitness-field">重量（kg）<input name="weight_kg" type="number" min="0" step="0.1"></label><label class="fitness-field">本组 RPE<input name="rpe" type="number" min="0" max="10" step="0.5"></label></div><label class="fitness-field">本组备注<textarea name="notes"></textarea></label>${button("记录这一组", "ghost", "id=log-set")}</form><form id="finish-session-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">训练时长（秒）<input name="duration_seconds" type="number" min="1" value="1800" required></label><label class="fitness-field">整体疲劳（0-10）<input name="fatigue_rpe" type="number" min="0" max="10" step="0.5"></label></div><label class="fitness-field">训练备注<textarea name="notes"></textarea></label>${button("完成训练", "primary", "id=finish-session")}</form></div>`; }
function bindSessionActions() { document.querySelector("#log-set")?.addEventListener("click", async () => { const form = document.querySelector("#set-log-form"); if (!form.reportValidity()) return; const reps = num(formValue(form, "reps")); const duration = num(formValue(form, "duration_seconds")); if (reps == null && duration == null) { setStatus("请填写次数或时长后再记录这一组", "error"); return; } await mutate(() => api.logWorkoutSet(state.session.id, { prescription_id: num(formValue(form, "prescription_id")), exercise_id: state.plan.training_days.flatMap((day) => day.prescriptions || []).find((item) => String(item.id) === formValue(form, "prescription_id"))?.exercise_id, set_number: Number(formValue(form, "set_number")), completed: true, reps, duration_seconds: duration, weight_kg: num(formValue(form, "weight_kg")), rpe: num(formValue(form, "rpe")), notes: formValue(form, "notes"), idempotency_key: idempotency("set") }), "这一组已记录"); }); document.querySelector("#finish-session")?.addEventListener("click", async () => { const form = document.querySelector("#finish-session-form"); if (!form.reportValidity()) return; await mutate(() => api.finishWorkoutSession(state.session.id, { duration_seconds: num(formValue(form, "duration_seconds")), fatigue_rpe: num(formValue(form, "fatigue_rpe")), notes: formValue(form, "notes") }), "训练已完成"); state.session = null; render(); }); }

function foodImageCard() {
  const image = state.foodImage || {};
  const draft = image.draft;
  const imageStatus = image.busy
    ? "正在安全处理图片…"
    : image.fileName
      ? `已选择 ${image.fileName}，图片只发送必要的引用和哈希。`
      : "上传一张餐盘照片，识别结果会先作为草稿展示。";
  let draftBody = "";
  if (draft) {
    const candidates = foodCandidates(draft);
    const summary = draft.nutrition_summary || draft.nutrition || {};
    const needs = Array.isArray(draft.needs_confirmation) ? draft.needs_confirmation : [];
    const rows = candidates.length ? candidates.map((item, index) => {
      const nutrition = item.nutrition || item.nutrition_value || {};
      const id = candidateIngredientId(item);
      const name = candidateName(item);
      const confidence = item.confidence == null ? "待确认" : `${Math.round(Number(item.confidence) * 100)}%`;
      const nutritionText = nutrition.calories == null && nutrition.calories_per_100g == null
        ? "营养值将在食材库匹配后计算"
        : `${nutrition.calories ?? nutrition.calories_per_100g} kcal · 蛋白质 ${nutrition.protein_g ?? nutrition.protein_per_100g ?? "-"}g`;
      return `<div class="food-draft-row" data-draft-row="${index}" data-ingredient-id="${esc(id || "")}">
        <div class="food-draft-row-head"><strong data-draft-name>${esc(name)}</strong><span class="fitness-chip">置信度 ${esc(confidence)}</span></div>
        <div class="fitness-form-grid"><label class="fitness-field">确认食材
          <input data-draft-query value="${esc(name)}" placeholder="输入中文名称搜索" autocomplete="off">
          <small class="fitness-meta" data-draft-source>${esc(item.nutrition_source || "营养值以食材库为准")}</small>
        </label><label class="fitness-field">估算份量（g）
          <input data-draft-grams type="number" min="1" step="1" value="${esc(candidateGrams(item))}" required>
          <small class="fitness-meta">${esc(nutritionText)}</small>
        </label></div>
        <div class="food-draft-search" data-draft-results hidden></div>
        ${button("搜索并选择食材", "ghost", "data-draft-search-button")}
      </div>`;
    }).join("") : empty("没有识别到可确认的食材", "可以改用手动记录，或换一张更清晰、光线更好的照片。");
    const summaryText = summary.calories == null && summary.protein_g == null
      ? "确认后将按食材库重新计算营养汇总。"
      : `预计总热量 ${esc(summary.calories ?? "-")} kcal · 蛋白质 ${esc(summary.protein_g ?? "-")}g · 碳水 ${esc(summary.carbs_g ?? summary.carbohydrates_g ?? "-")}g`;
    const mode = draft.vision_mode === "live" ? "视觉模型已返回结果，请逐项确认。" : "当前为辅助识别结果（mock），请逐项确认。";
    draftBody = `<div class="food-draft" data-draft-id="${esc(foodDraftId(draft))}"><p class="fitness-note">${esc(mode)} 识别结果不会直接写入打卡。</p>${needs.length ? `<p class="food-confirm-hint">需要确认：${esc(needs.join("、"))}</p>` : ""}<div class="fitness-stat-grid food-draft-summary"><div class="fitness-stat"><b>${esc(summary.calories ?? "-")}</b><span>预计千卡</span></div><div class="fitness-stat"><b>${esc(summary.protein_g ?? "-")}g</b><span>预计蛋白质</span></div></div><p class="fitness-note">${summaryText}</p><div class="food-draft-rows">${rows}</div><form id="food-confirm-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">记录餐次<select name="meal_type"><option value="breakfast">早餐</option><option value="lunch">午餐</option><option value="dinner">晚餐</option><option value="snack">加餐</option></select></label><label class="fitness-field">总份量（g）<input name="portion_grams" type="number" min="1" step="1" required></label></div><label class="fitness-field">备注<textarea name="notes" placeholder="可选，例如：去掉了酱汁"></textarea></label><div class="fitness-actions">${button("确认食材并写入饮食打卡", "primary", "id=confirm-food-draft")} ${button("放弃识别结果", "ghost", "id=discard-food-draft")}</div><p class="fitness-note">确认后才会创建正式饮食记录；营养数值来自结构化食材库。</p></form></div>`;
  }
  return card("拍照记饮食（辅助）", `<p class="fitness-note">${imageStatus}</p><label class="fitness-field food-image-picker">选择餐盘图片<input id="food-image-input" type="file" accept="image/jpeg,image/png,image/webp" aria-describedby="food-image-help"></label><small id="food-image-help" class="fitness-meta">支持 JPG、PNG、WebP，单张不超过 10MB。图片原文不会写入聊天或审计日志。</small>${image.imageId && !draft && !image.busy ? `<div class="fitness-actions">${button("开始识别", "primary", "id=recognize-food-image")} ${button("清除图片", "ghost", "id=clear-food-image")}</div>` : ""}${draftBody}`);
}

async function recognizeFoodImage() {
  const image = state.foodImage || {};
  if (!image.imageId) { setStatus("请先选择一张餐盘图片", "error"); return; }
  image.busy = true; image.error = ""; render();
  try {
    const body = { idempotency_key: idempotency("food-recognize") };
    // The data URI is held only for this request and is never rendered or
    // persisted. The server strips it from drafts/audits before returning.
    if (image.transientImageUrl) body.transient_image_url = image.transientImageUrl;
    const response = await api.recognizeFoodImage(image.imageId, body);
    image.draft = response?.data?.draft || response?.draft || response?.data || null;
    if (!image.draft || !foodDraftId(image.draft)) throw new Error("识别结果不完整");
    toast(image.draft.vision_mode === "live" ? "识别完成，请确认食材和份量" : "已生成辅助识别草稿，请确认食材和份量");
  } catch (error) { image.error = "图片识别没有完成，可以换图重试或直接手动记录。"; fail(error); }
  finally { image.transientImageUrl = null; image.busy = false; render(); }
}

async function selectDraftIngredient(row, query) {
  const results = row.querySelector("[data-draft-results]");
  if (!results) return;
  results.hidden = false; results.innerHTML = `<span class="fitness-meta">正在搜索食材…</span>`;
  try {
    const response = await api.ingredients({ q: query.trim(), category: "" });
    const ingredients = response.data?.ingredients || response.data?.items || [];
    results.innerHTML = ingredients.length ? ingredients.map((ingredient) => `<button type="button" class="ingredient-choice" data-draft-ingredient="${esc(ingredient.id)}"><b>${esc(ingredient.name_zh || ingredient.name)}</b><small>${esc(ingredient.category || "")} · ${esc(ingredient.calories_per_100g ?? "-")} kcal/100g · 蛋白质 ${esc(ingredient.protein_per_100g ?? "-")}g</small></button>`).join("") : empty("没有找到食材", "换个中文名称再试，或改用手动饮食记录。");
    results.querySelectorAll("[data-draft-ingredient]").forEach((option) => option.addEventListener("click", () => {
      const selected = ingredients.find((item) => String(item.id) === option.dataset.draftIngredient);
      if (!selected) return;
      row.dataset.ingredientId = selected.id;
      row.querySelector("[data-draft-query]").value = selected.name_zh || selected.name;
      row.querySelector("[data-draft-name]").textContent = selected.name_zh || selected.name;
      row.querySelector("[data-draft-source]").textContent = "已匹配结构化食材库";
      results.hidden = true;
    }));
  } catch (error) { results.innerHTML = empty("食材搜索失败", "稍后重试，或改用手动饮食记录。"); fail(error); }
}

async function confirmFoodDraft() {
  const draft = state.foodImage?.draft;
  const form = document.querySelector("#food-confirm-form");
  if (!draft || !form || !form.reportValidity()) return;
  const rows = Array.from(document.querySelectorAll("[data-draft-row]"));
  const items = rows.map((row) => ({ ingredient_id: num(row.dataset.ingredientId), grams: num(row.querySelector("[data-draft-grams]")?.value) })).filter((item) => item.ingredient_id && item.grams);
  if (items.length !== rows.length) { setStatus("请为每项识别结果选择对应的食材，再确认写入", "error"); toast("还缺少食材选择", true); return; }
  const submit = document.querySelector("#confirm-food-draft"); setBusy(submit, true); setStatus("正在写入饮食打卡…");
  try {
    const response = await api.confirmFoodRecognitionDraft(foodDraftId(draft), { log_date: today, meal_type: formValue(form, "meal_type"), items, portion_grams: num(formValue(form, "portion_grams")), notes: formValue(form, "notes"), completed: true, idempotency_key: idempotency("food-confirm") });
    state.foodImage = { fileName: "", imageId: null, draft: null, error: "", busy: false };
    toast("食材已确认，饮食打卡已记录");
    await load("nutrition");
    return response;
  } catch (error) { fail(error); }
  finally { setBusy(submit, false); }
}

function bindFoodImageActions() {
  const input = document.querySelector("#food-image-input");
  input?.addEventListener("change", async () => {
    const file = input.files?.[0];
    if (!file) return;
    if (!file.type.startsWith("image/")) { setStatus("请选择 JPG、PNG 或 WebP 图片", "error"); input.value = ""; return; }
    if (file.size > 10 * 1024 * 1024) { setStatus("图片不能超过 10MB，请压缩后重试", "error"); input.value = ""; return; }
    const image = { fileName: file.name, imageId: null, draft: null, error: "", busy: true };
    state.foodImage = image; render();
    try {
      setStatus("正在安全处理图片…");
      const sha256 = await fileSha256(file);
      // The server stores only this opaque client reference and hash. Raw
      // image bytes never enter chat, audit, or model prompts as history.
      const transientImageUrl = await fileDataUrl(file);
      const response = await api.createFoodImage({ image_ref: `client-upload:${sha256}`, sha256, content_type: file.type, size_bytes: file.size, idempotency_key: idempotency("food-image") });
      const saved = response?.data?.image || response?.image || response?.data || {};
      image.imageId = saved.id || saved.image_id;
      if (!image.imageId) throw new Error("图片引用保存失败");
      image.transientImageUrl = transientImageUrl;
      image.busy = false; render();
      await recognizeFoodImage();
    } catch (error) { image.busy = false; image.error = "图片引用保存失败，可以稍后重试或直接手动记录。"; fail(error); render(); }
  });
  document.querySelector("#recognize-food-image")?.addEventListener("click", recognizeFoodImage);
  document.querySelector("#clear-food-image")?.addEventListener("click", () => { state.foodImage = { fileName: "", imageId: null, draft: null, error: "", busy: false, transientImageUrl: null }; render(); });
  document.querySelector("#confirm-food-draft")?.addEventListener("click", (event) => { event.preventDefault(); confirmFoodDraft(); });
  document.querySelector("#discard-food-draft")?.addEventListener("click", (event) => { event.preventDefault(); state.foodImage.draft = null; render(); });
  root.querySelectorAll("[data-draft-search-button]").forEach((searchButton) => searchButton.addEventListener("click", () => { const row = searchButton.closest("[data-draft-row]"); selectDraftIngredient(row, row?.querySelector("[data-draft-query]")?.value || ""); }));
}

function renderNutrition() {
  const plan = state.mealPlan; const meals = plan?.meals || [];
  const mealCards = meals.length ? meals.map((meal) => `<article class="fitness-card meal-card"><div class="fitness-card-header"><h3>${esc(labelForMeal[meal.meal_type] || meal.meal_type)}</h3><span class="fitness-chip">${esc(meal.calories ?? "-")} kcal</span></div><ul class="fitness-list">${(meal.items || []).map((item) => `<li><span><b>${esc(item.name || item.ingredient?.name_zh || `食材 #${item.ingredient_id}`)}</b><br><small class="fitness-meta">${esc(item.grams)}g · ${esc(item.calories ?? "-")} kcal · 蛋白质 ${esc(item.protein_g ?? "-")}g</small></span>${button("替换食材", "ghost", `data-replace-item="${esc(item.id)}" data-replace-meal="${esc(meal.id)}"`)}</li>`).join("")}</ul><form class="meal-log-form fitness-form" data-meal-type="${esc(meal.meal_type)}" data-meal-id="${esc(meal.id || "")}" novalidate><label class="fitness-field">确认份量（g）<input name="portion_grams" type="number" min="1" step="1" required></label><label class="fitness-field">实际热量（kcal）<input name="calories" type="number" min="0" required></label><label class="fitness-field">图片引用（可选）<input name="image_ref" placeholder="图片链接或相册引用"></label><label class="fitness-field">备注<input name="notes"></label>${button("记录这一餐", "primary", "type=submit")}</form><div class="replacement-panel" data-replacement-for="${esc(meal.id)}" hidden></div></article>`).join("") : empty("今天还没有食谱", "点击下方生成一份包含早餐、午餐、晚餐和加餐的食谱。");
  const target = state.target ? `<div class="fitness-stat-grid"><div class="fitness-stat"><b>${esc(state.target.calories)}</b><span>千卡</span></div><div class="fitness-stat"><b>${esc(state.target.protein_g)}g</b><span>蛋白质</span></div><div class="fitness-stat"><b>${esc(state.target.carbs_g)}g</b><span>碳水</span></div><div class="fitness-stat"><b>${esc(state.target.fat_g)}g</b><span>脂肪</span></div></div>` : empty("还没有饮食目标", "可先在聊天中告诉我目标，或创建饮食目标。");
  const summary = state.summary ? `<div class="fitness-stat-grid"><div class="fitness-stat"><b>${esc(state.summary.completed_count ?? 0)}/${esc(state.summary.meal_count ?? 0)}</b><span>已完成餐次</span></div><div class="fitness-stat"><b>${esc(state.summary.calories ?? state.summary.nutrition_total?.actual_calories ?? 0)}</b><span>已摄入千卡</span></div><div class="fitness-stat"><b>${esc(state.summary.protein_g ?? state.summary.nutrition_total?.actual_protein_g ?? 0)}g</b><span>蛋白质</span></div></div>` : empty("今天还没有打卡", "记录一餐后，这里会显示日汇总。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>饮食</h1><p class="fitness-subtitle">${plan ? esc(plan.plan_date || today) : today} · 记录实际摄入，不追求完美。</p></div></div>${card("今日目标", target)}${foodImageCard()}${plan ? `<div class="fitness-grid">${mealCards}</div>${citationMarkup(plan.citations || plan.references || plan.knowledge_citations, "食谱说明参考")}` : card("生成单日食谱", `${button("生成今天的食谱", "primary", "id=generate-meal")}`)}${card("今日打卡 · 当天汇总", summary)}`;
  document.querySelector("#generate-meal")?.addEventListener("click", (event) => mutate(async () => { const response = await api.generateMealPlan({ plan_date: today, meal_types: ["breakfast", "lunch", "dinner", "snack"], idempotency_key: idempotency("meal") }); state.mealPlan = response.data?.plan || null; }, "食谱已生成"));
  bindFoodImageActions();
  root.querySelectorAll(".meal-log-form").forEach((form) => form.addEventListener("submit", async (event) => { event.preventDefault(); if (!form.reportValidity()) return; await mutate(() => api.createMealLog({ log_date: today, meal_type: form.dataset.mealType, meal_plan_id: plan?.id || null, meal_id: num(form.dataset.mealId), portion_grams: num(formValue(form, "portion_grams")), actual_calories: num(formValue(form, "calories")), image_ref: formValue(form, "image_ref") || null, notes: formValue(form, "notes"), completed: true, source: "user", idempotency_key: idempotency("meal-log") }), "这一餐已记录"); }));
  root.querySelectorAll("[data-replace-item]").forEach((buttonEl) => buttonEl.addEventListener("click", () => openReplacement(buttonEl.dataset.replaceItem, buttonEl.dataset.replaceMeal)));
}
async function openReplacement(itemId, mealId) { const panel = document.querySelector(`[data-replacement-for="${mealId}"]`); if (!panel) return; panel.hidden = false; panel.innerHTML = `<div class="replacement-box"><h4>替换食材 · 搜索食材并选择</h4><div class="fitness-form-grid"><label class="fitness-field">搜索食材（中文名称）<input id="ingredient-search" placeholder="例如：鸡胸肉"></label><label class="fitness-field">分类<select id="ingredient-category"><option value="">全部分类</option><option>主食</option><option>protein</option><option>蔬菜</option><option>水果</option><option>豆制品</option><option>蛋类</option></select></label></div><div id="ingredient-results">正在加载食材…</div><div id="selected-ingredient" class="fitness-note"></div><label class="fitness-field">替换份量（g）<input id="replacement-grams" type="number" min="1" step="1" value="100"></label>${button("确认替换", "primary", "id=confirm-replacement")} ${button("取消", "ghost", "id=cancel-replacement")}</div>`; let selected = null; const current = state.mealPlan?.meals?.flatMap((meal) => meal.items || []).find((item) => String(item.id) === String(itemId)) || {}; const search = async () => { const results = panel.querySelector("#ingredient-results"); results.textContent = "正在搜索…"; try { const response = await api.ingredients({ q: panel.querySelector("#ingredient-search").value, category: panel.querySelector("#ingredient-category").value }); const ingredients = response.data?.ingredients || response.data?.items || []; results.innerHTML = ingredients.length ? `<div class="ingredient-choices">${ingredients.map((ingredient) => `<button type="button" class="ingredient-choice" data-ingredient="${esc(ingredient.id)}"><b>${esc(ingredient.name_zh || ingredient.name)}</b><small>${esc(ingredient.category)} · ${esc(ingredient.calories_per_100g ?? "-")} kcal/100g · 蛋白质 ${esc(ingredient.protein_per_100g ?? "-")}g</small></button>`).join("")}</div>` : empty("没有找到食材", "换个中文名称或分类再试。"); results.querySelectorAll("[data-ingredient]").forEach((option) => option.addEventListener("click", () => { selected = ingredients.find((ingredient) => String(ingredient.id) === option.dataset.ingredient); const grams = num(panel.querySelector("#replacement-grams").value) || 100; const calorieDiff = selected.calories_per_100g * grams / 100 - Number(current.calories || 0); const proteinDiff = selected.protein_per_100g * grams / 100 - Number(current.protein_g || 0); panel.querySelector("#selected-ingredient").textContent = `已选择：${selected.name_zh || selected.name} · 营养值 ${selected.calories_per_100g} kcal/100g · 蛋白质 ${selected.protein_per_100g}g · 预计热量变化 ${calorieDiff >= 0 ? "+" : ""}${calorieDiff.toFixed(1)} kcal，蛋白质变化 ${proteinDiff >= 0 ? "+" : ""}${proteinDiff.toFixed(1)}g`; results.querySelectorAll(".ingredient-choice").forEach((node) => node.classList.toggle("is-selected", node === option)); })); } catch (error) { fail(error); } }; panel.querySelector("#ingredient-search")?.addEventListener("input", search); panel.querySelector("#ingredient-category")?.addEventListener("change", search); panel.querySelector("#cancel-replacement")?.addEventListener("click", () => { panel.hidden = true; }); panel.querySelector("#confirm-replacement")?.addEventListener("click", async () => { if (!selected) { setStatus("请先搜索并选择一个替代食材", "error"); return; } await mutate(() => api.replaceMealIngredient(state.mealPlan.id, { meal_item_id: Number(itemId), replacement_ingredient_id: selected.id, grams: num(panel.querySelector("#replacement-grams").value), idempotency_key: idempotency("replace") }), "食材已替换，营养汇总已更新"); }); await search(); }

function renderReminders() {
  const data = state.reminders || { settings: null, items: [], todos: [], filter: "pending" };
  const settings = data.settings || {};
  const mergedItems = [...(data.items || []), ...(data.todos || [])].reduce((all, item) => {
    const key = String(item.id ?? item.reminder_id ?? item.task_id ?? `${item.title || item.kind}-${item.scheduled_at || item.due_at || ""}`);
    if (!all.some((entry) => String(entry.id ?? entry.reminder_id ?? entry.task_id ?? "") === key)) all.push(item);
    return all;
  }, []);
  const statusLabel = { pending: "待完成", scheduled: "待提醒", sent: "已提醒", completed: "已完成", skipped: "已跳过", cancelled: "已取消", failed: "失败" };
  const kindLabel = { workout: "训练提醒", training: "训练提醒", nutrition: "饮食打卡", meal: "饮食打卡", weekly_review: "周复盘", review: "周复盘", incomplete_task: "未完成任务", task: "待办" };
  const reminderId = (item) => item.id ?? item.reminder_id ?? item.task_id;
  const reminderStatus = (item) => item.status || (item.completed ? "completed" : "pending");
  const items = data.filter === "all" ? mergedItems : data.filter === "pending" ? mergedItems.filter((item) => ["pending", "notifying", "notified", "failed"].includes(reminderStatus(item))) : mergedItems.filter((item) => reminderStatus(item) === data.filter);
  const mode = settings.mode || settings.source_mode || settings.provider || "manual";
  const modeText = /mock/i.test(String(mode)) ? "mock" : /live/i.test(String(mode)) ? "live" : "manual";
  const statusFilter = `<label class="fitness-field reminder-filter">查看<select id="reminder-filter"><option value="pending" ${data.filter === "pending" ? "selected" : ""}>待完成</option><option value="all" ${data.filter === "all" ? "selected" : ""}>全部</option><option value="completed" ${data.filter === "completed" ? "selected" : ""}>已完成</option><option value="skipped" ${data.filter === "skipped" ? "selected" : ""}>已跳过</option></select></label>`;
  const selectedChannels = Array.isArray(settings.channels) ? settings.channels : ["in_app"];
  const settingsForm = `<form id="reminder-settings-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field reminder-switch">启用提醒<input name="enabled" type="checkbox" ${settings.enabled === false ? "" : "checked"}></label><label class="fitness-field">提醒频率<select name="frequency"><option value="daily" ${settings.frequency === "daily" || !settings.frequency ? "selected" : ""}>每天一次</option><option value="weekly" ${settings.frequency === "weekly" ? "selected" : ""}>每周一次</option><option value="per_event" ${settings.frequency === "per_event" ? "selected" : ""}>按事件</option></select></label><label class="fitness-field">时区<input name="timezone" value="${esc(settings.timezone || "Asia/Shanghai")}" placeholder="例如 Asia/Shanghai" required></label><label class="fitness-field">渠道（可多选）<select name="channels" multiple size="4"><option value="in_app" ${selectedChannels.includes("in_app") ? "selected" : ""}>仅应用内</option><option value="feishu" ${selectedChannels.includes("feishu") ? "selected" : ""}>飞书（需绑定）</option><option value="wechat" ${selectedChannels.includes("wechat") ? "selected" : ""}>微信（需绑定）</option><option value="email" ${selectedChannels.includes("email") ? "selected" : ""}>邮件（需配置）</option></select></label><label class="fitness-field">静默开始<input name="quiet_start" type="time" value="${esc(settings.quiet_start || settings.quiet_hours_start || "22:00")}"></label><label class="fitness-field">静默结束<input name="quiet_end" type="time" value="${esc(settings.quiet_end || settings.quiet_hours_end || "08:00")}"></label></div><p class="fitness-note">默认只在应用内生成提醒，不会主动发送外部消息。当前状态：${esc(modeText)}。</p>${button("保存提醒设置", "primary", "id=save-reminder-settings")}</form>`;
  const list = items.length ? `<ul class="fitness-list reminder-list">${items.map((item) => { const status = reminderStatus(item); const id = reminderId(item); const title = item.title || item.name || item.message || kindLabel[item.kind] || "健身待办"; const when = item.scheduled_at || item.due_at || item.remind_at || item.created_at || "时间未设置"; const canAct = id != null && !["completed", "skipped", "cancelled"].includes(status); return `<li class="reminder-item"><div><strong>${esc(title)}</strong><br><small class="fitness-meta">${esc(kindLabel[item.kind] || item.kind || "提醒")} · ${esc(when)} · ${esc(statusLabel[status] || status)}</small>${item.last_error ? `<br><small class="fitness-meta reminder-error">${esc(item.last_error)}</small>` : ""}</div><div class="fitness-actions">${canAct ? `${button("完成", "ghost", `data-reminder-action="completed" data-reminder-id="${esc(id)}"`)}${button("跳过", "ghost", `data-reminder-action="skipped" data-reminder-id="${esc(id)}"`)}${button("取消", "ghost", `data-reminder-action="cancel" data-reminder-id="${esc(id)}"`)}` : ""}${status === "failed" && id != null ? button("重试", "ghost", `data-reminder-action="retry" data-reminder-id="${esc(id)}"`) : ""}</div></li>`; }).join("")}</ul>` : empty("暂无提醒或待办", data.filter === "pending" ? "完成训练、饮食打卡或设置周复盘后，这里会显示下一步。" : "切换到“全部”查看历史记录。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>提醒与待办</h1><p class="fitness-subtitle">训练、饮食打卡和周复盘提醒都在这里管理。</p></div>${statusFilter}</div>${card("提醒设置", settingsForm)}${card("应用内待办", list)}`;
  document.querySelector("#reminder-filter")?.addEventListener("change", (event) => { state.reminders.filter = event.currentTarget.value; load("reminders"); });
  document.querySelector("#reminder-settings-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return; const channels = Array.from(form.elements.channels?.selectedOptions || []).map((option) => option.value); await mutate(() => api.updateFitnessReminderSettings({ enabled: form.elements.enabled.checked, frequency: formValue(form, "frequency"), timezone: formValue(form, "timezone"), channels: channels.length ? channels : ["in_app"], quiet_start: formValue(form, "quiet_start") || null, quiet_end: formValue(form, "quiet_end") || null }), "提醒设置已保存"); });
  root.querySelectorAll("[data-reminder-action]").forEach((action) => action.addEventListener("click", async () => { const id = action.dataset.reminderId; const next = action.dataset.reminderAction; if (!id) return; if (next === "retry") { await mutate(() => api.retryFitnessReminder(id), "提醒已加入重试"); return; } if (next === "cancel") { await mutate(() => api.cancelFitnessReminder(id), "提醒已取消"); return; } await mutate(() => api.updateFitnessReminderStatus(id, next), next === "completed" ? "已标记完成" : "已跳过"); }));
}

const connectorStatusLabel = { connected: "已连接", manual: "手动", mock: "mock", "manual/mock": "manual/mock", adapter_pending: "适配器待接入", failed: "失败", paused: "已暂停", revoked: "已撤销" };
function connectorStatus(item) {
  if (item?.paused === true || item?.enabled === false) return "paused";
  const value = item?.status || item?.connection_status || item?.state || item?.mode || "manual";
  const normalized = String(value).toLowerCase();
  if (normalized === "manual/mock") return "manual/mock";
  if (normalized.includes("pending")) return "adapter_pending";
  if (normalized.includes("fail")) return "failed";
  if (normalized.includes("revoke")) return "revoked";
  if (normalized.includes("pause")) return "paused";
  if (normalized.includes("connect")) return "connected";
  if (normalized.includes("mock")) return "mock";
  return "manual";
}
function connectorBadge(status) { const value = connectorStatus(status); const cssValue = value.replace(/[^a-z0-9_-]/gi, "_"); return `<span class="connector-status status-${esc(cssValue)}">${esc(connectorStatusLabel[value] || value)}</span>`; }
function connectorData(result) { return result?.data?.result || result?.data || result || {}; }
function connectorItems(value, keys = []) {
  for (const key of keys) if (Array.isArray(value?.[key])) return value[key];
  return Array.isArray(value) ? value : [];
}

function renderDevices() {
  const data = state.devices || { providers: [], connections: [], records: [], busy: false };
  const providers = connectorItems(data.providers, ["providers", "items"]).map((item) => typeof item === "string" ? { provider: item, name: item } : item);
  const connections = connectorItems(data.connections, ["connections", "items"]);
  const connectionMap = new Map(connections.map((item) => [String(item.provider || item.provider_id || item.name || item.id), item]));
  const rows = providers.map((provider) => {
    const key = String(provider.provider || provider.id || provider.name);
    const connection = connectionMap.get(key) || {};
    return { ...provider, ...connection, provider: key, connection_id: connection.id || provider.connection_id || null, name: provider.name || provider.provider_name || connection.display_name || key };
  });
  connections.forEach((item) => { const key = String(item.provider || item.provider_id || item.name || item.id); if (!rows.some((row) => String(row.provider) === key)) rows.push({ ...item, provider: key, connection_id: item.id || item.connection_id || null, name: item.name || item.provider_name || item.display_name || key }); });
  const list = rows.length ? `<div class="connector-list">${rows.map((item) => {
    const status = connectorStatus(item); const provider = item.provider || item.id; const target = item.connection_id || item.id || provider; const mode = item.mode || item.source_mode || item.adapter_mode || (String(item.status || "").includes("/") ? item.status : "manual"); const authorized = item.authorized ?? item.authorization_status;
    const action = `<div class="fitness-actions">${button("同步", "ghost", `data-health-sync="${esc(target)}"`)}${status === "failed" ? button("重试", "ghost", `data-health-retry="${esc(target)}"`) : ""}${item.connection_id && status !== "revoked" ? button("撤销授权", "ghost", `data-health-revoke="${esc(target)}"`) : ""}</div>`;
    const errorText = item.last_error && typeof item.last_error === "object" ? (item.last_error.message || item.last_error.code || "同步失败") : item.last_error;
    return `<article class="connector-row"><div class="connector-row-main"><div class="fitness-card-header"><h3>${esc(item.name || provider)}</h3>${connectorBadge(status)}</div><p class="fitness-meta">provider：${esc(provider)} · 模式：${esc(mode)}${authorized == null ? "" : ` · 授权：${authorized ? "已授权" : "未授权"}`}</p><p class="fitness-meta">最近同步：${esc(item.last_sync_at || item.synced_at || "暂无记录")}</p>${errorText ? `<p class="connector-error">${esc(errorText)}</p>` : ""}</div>${action}</article>`;
  }).join("")}</div>` : empty("还没有设备连接器", "当前可使用手动或 mock 数据；Apple Health、体脂秤等适配器接入后会显示在这里。");
  const providerOptions = rows.map((item) => { const optionValue = item.connection_id ? `connection:${item.connection_id}` : item.provider; return `<option value="${esc(optionValue)}">${esc(item.name || item.provider)}</option>`; }).join("");
  const importForm = card("导入健康数据", `<form id="health-sync-form" class="fitness-form" novalidate><div class="fitness-form-grid"><label class="fitness-field">数据来源<select name="provider" required>${providerOptions || "<option value=manual>手动</option>"}</select></label><label class="fitness-field">格式<select name="format"><option value="csv">CSV</option><option value="json">JSON</option></select></label></div><label class="fitness-field">选择 CSV/JSON 文件<input name="file" type="file" accept=".csv,.json,text/csv,application/json" required></label><p class="fitness-note">只保存必要的结构化数据和来源引用，不保存设备凭证。</p>${button("开始同步", "primary", "id=health-sync-submit")}</form>`);
  const records = data.records || [];
  const recent = records.length ? `<ul class="fitness-list">${records.slice(0, 5).map((item) => `<li><span><b>${esc(item.data_type || item.metric_type || "健康数据")}</b><br><small class="fitness-meta">${esc(item.recorded_at || item.timestamp || item.observed_at || "时间未知")} · ${esc(item.value ?? item.value_json ?? "-")} ${esc(item.unit || "")}</small></span></li>`).join("")}</ul>` : empty("还没有同步记录", "导入一份 CSV/JSON 或录入手动数据后，这里会显示最近数据。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>设备连接与数据同步</h1><p class="fitness-subtitle">明确区分 connected、manual/mock、adapter_pending 和 failed，当前页面不会声称未发送或未连接的设备已接入。</p></div></div>${card("连接状态", list)}${importForm}${card("最近健康数据", recent)}`;
  root.querySelectorAll("[data-health-sync]").forEach((element) => element.addEventListener("click", () => { const syncKey = idempotency("health-sync"); element.dataset.syncKey = syncKey; const select = document.querySelector("#health-sync-form select[name=provider]"); if (select && Array.from(select.options).some((option) => option.value === `connection:${element.dataset.healthSync}`)) select.value = `connection:${element.dataset.healthSync}`; document.querySelector("#health-sync-form")?.scrollIntoView({ behavior: "smooth", block: "center" }); setStatus("请选择 CSV/JSON 文件后开始同步"); }));
  root.querySelectorAll("[data-health-retry]").forEach((element) => element.addEventListener("click", () => { const form = document.querySelector("#health-sync-form"); const select = form?.querySelector("select[name=provider]"); if (select && Array.from(select.options).some((option) => option.value === `connection:${element.dataset.healthRetry}`)) select.value = `connection:${element.dataset.healthRetry}`; if (form) form.dataset.retryConnection = element.dataset.healthRetry; form?.scrollIntoView({ behavior: "smooth", block: "center" }); setStatus("请重新选择文件后重试同步"); }));
  root.querySelectorAll("[data-health-revoke]").forEach((element) => element.addEventListener("click", () => mutate(() => api.revokeHealthDataConnection(element.dataset.healthRevoke), "设备授权已撤销")));
  document.querySelector("#health-sync-form")?.addEventListener("submit", async (event) => {
    event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity() || state.busy) return; const file = form.elements.file.files?.[0]; if (!file) return;
    const submit = document.querySelector("#health-sync-submit"); setBusy(submit, true); setStatus("正在读取并同步文件…");
    try {
      const content = await file.text();
      const selected = formValue(form, "provider");
      const connectionId = selected.startsWith("connection:") ? selected.slice("connection:".length) : "";
      const payload = { format: formValue(form, "format"), content, source_ref: file.name, idempotency_key: idempotency("health-import") };
      const retryConnection = form.dataset.retryConnection || "";
      if (connectionId && retryConnection === connectionId) {
        const syncs = await api.healthDataSyncs(connectionId); const failed = (syncs?.data?.syncs || syncs?.syncs || []).find((item) => item.status === "failed");
        if (failed?.id != null) await api.retryHealthDataSync(failed.id, payload); else await api.syncHealthData(connectionId, payload);
      } else if (connectionId) await api.syncHealthData(connectionId, payload);
      else await api.importHealthData({ provider: selected || "manual", device_id: "manual", format: formValue(form, "format"), content, source_ref: file.name, idempotency_key: idempotency("health-import") });
      delete form.dataset.retryConnection; toast("健康数据同步完成"); await load("devices");
    } catch (error) { fail(error); } finally { setBusy(submit, false); }
  });
}

function renderChannels() {
  const items = connectorItems(state.channels?.items, ["channels", "items"]);
  const list = items.length ? `<div class="connector-list">${items.map((item) => {
    const id = item.channel || item.provider || item.channel_id || item.id; const status = connectorStatus(item); const mode = item.mode || item.source_mode || item.delivery_mode || "manual"; const enabled = item.enabled ?? item.active ?? !["paused", "revoked"].includes(status);
    const control = status === "paused" ? button("恢复", "ghost", `data-channel-resume="${esc(id)}"`) : button("暂停", "ghost", `data-channel-pause="${esc(id)}"`);
    const errorText = item.last_error && typeof item.last_error === "object" ? (item.last_error.message || item.last_error.code || "发送失败") : item.last_error;
    return `<article class="connector-row"><div class="connector-row-main"><div class="fitness-card-header"><h3>${esc(item.name || item.channel_name || item.provider || "通知渠道")}</h3>${connectorBadge(status)}</div><p class="fitness-meta">渠道：${esc(item.provider || item.channel || id || "未命名")} · 模式：${esc(mode)} · ${enabled ? "已启用" : "已停用"}</p><p class="fitness-meta">上次尝试：${esc(item.last_sent_at || item.last_attempt_at || "暂无记录")}</p>${errorText ? `<p class="connector-error">${esc(errorText)}</p>` : ""}</div><div class="fitness-actions">${control}${button("测试发送", "ghost", `data-channel-test="${esc(id)}"`)}</div></article>`;
  }).join("")}</div>` : empty("还没有通知渠道", "应用内提醒默认可用；邮件、短信、推送等外部渠道连接后会显示状态。");
  root.innerHTML = `<div class="fitness-title-row"><div><h1>通知渠道</h1><p class="fitness-subtitle">测试发送会明确显示真实发送还是 manual/mock；adapter_pending 渠道不会伪装成已发送。</p></div></div>${card("渠道状态", list)}${card("发送说明", `<p class="fitness-note">应用内渠道会直接显示在工作台。外部渠道只有在已授权且连接成功时才会尝试发送，其他情况会保留 mock/manual 结果。</p>`)}`;
  root.querySelectorAll("[data-channel-pause]").forEach((element) => element.addEventListener("click", () => mutate(() => api.pauseNotificationChannel(element.dataset.channelPause), "通知渠道已暂停")));
  root.querySelectorAll("[data-channel-resume]").forEach((element) => element.addEventListener("click", () => mutate(() => api.resumeNotificationChannel(element.dataset.channelResume), "通知渠道已恢复")));
  root.querySelectorAll("[data-channel-test]").forEach((element) => element.addEventListener("click", async () => {
    if (state.busy) return; const target = element.dataset.channelTest; setBusy(element, true); setStatus("正在测试通知渠道…");
    try {
      const result = connectorData(await api.testNotificationChannel(target, { idempotency_key: idempotency("channel-test") })); const mode = String(result.mode || result.delivery_mode || result.source_mode || (result.mock ? "mock" : "")).toLowerCase(); const status = String(result.status || result.delivery_status || result.result || (result.sent ? "sent" : "")).toLowerCase();
      if ((mode === "live" || mode === "connected") && ["sent", "delivered", "success", "succeeded"].some((value) => status.includes(value))) toast("真实发送已确认");
      else if (mode.includes("pending") || status.includes("pending")) toast("渠道适配器待接入，未发送", true);
      else toast("测试发送使用 manual/mock，未发送外部消息");
    } catch (error) { fail(error); } finally { setBusy(element, false); }
  }));
}

function renderReview() { const review = state.review; if (!review) { root.innerHTML = empty("还没有复盘数据", "完成几次训练或饮食打卡后，这里会显示趋势。"); return; } const training = review.training || {}; const nutrition = review.nutrition || {}; const body = review.body_metrics || {}; const percent = (v) => v == null ? "—" : `${Math.round(Number(v) * 100)}%`; const suggestions = review.suggestions || ["保持每周规律记录，观察趋势而不是单日变化。"]; const refs = review.citations || review.references || review.knowledge_citations || []; root.innerHTML = `<div class="fitness-title-row"><div><h1>周复盘</h1><p class="fitness-subtitle">${esc(review.period?.start_date || "最近 7 天")} 至 ${esc(review.period?.end_date || today)}</p></div></div><div class="fitness-stat-grid"><div class="fitness-stat"><b>${percent(training.completion_rate)}</b><span>训练完成率</span></div><div class="fitness-stat"><b>${percent(nutrition.achievement_rate)}</b><span>饮食达成率</span></div><div class="fitness-stat"><b>${esc(training.average_fatigue_rpe ?? "—")}</b><span>平均疲劳</span></div><div class="fitness-stat"><b>${esc(body.change?.weight_kg ?? "—")}</b><span>体重变化 kg</span></div></div>${card("身体指标趋势", body.series?.length ? `<div class="fitness-table-wrap"><table class="fitness-table"><thead><tr><th>日期</th><th>体重</th><th>体脂</th><th>腰围</th></tr></thead><tbody>${body.series.slice(-14).map((item) => `<tr><td>${esc(item.date)}</td><td>${esc(item.values?.weight_kg ?? "—")}</td><td>${esc(item.values?.body_fat_pct ?? "—")}</td><td>${esc(item.values?.waist_cm ?? "—")}</td></tr>`).join("")}</tbody></table></div>` : empty("暂无身体趋势", "连续记录几天后，这里会显示变化。"))}${card("下周建议", suggestions.length ? `<ul class="fitness-list">${suggestions.map((item) => `<li><span>${esc(typeof item === "string" ? item : item.text || item.title || JSON.stringify(item))}</span></li>`).join("")}</ul>` : empty("暂无建议", "完成一次训练或饮食打卡后再来看看。"))}${citationMarkup(refs)}${knowledgeSearchCard()}<p class="fitness-note">${esc(review.disclaimer || "内容用于记录和趋势复盘，不构成医疗诊断。")}</p>`; document.querySelector("#knowledge-search-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity() || state.knowledge.busy) return; state.knowledge.query = formValue(form, "knowledge_query"); state.knowledge.busy = true; render(); try { const response = await api.knowledgeSearch({ q: state.knowledge.query, topK: 6, threshold: 0.2 }); state.knowledge.results = response?.data?.results || response?.data?.items || response?.results || []; } catch (error) { state.knowledge.results = []; fail(error); } finally { state.knowledge.busy = false; render(); } }); }

function renderChat() { root.innerHTML = `<div class="fitness-title-row"><div><h1>和健身助手聊聊</h1><p class="fitness-subtitle">缺少计划或目标时，我会告诉你下一步需要什么。</p></div></div>${card("聊天入口", `<form id="chat-form" class="fitness-form"><textarea name="message" required placeholder="例如：帮我看看这周训练完成得怎么样"></textarea>${button("发送", "primary", "id=send-chat")}</form><div id="chat-output" class="fitness-card" hidden></div>`)}`; document.querySelector("#chat-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return; const send = document.querySelector("#send-chat"); setBusy(send, true); try { const response = await api.chat(formValue(form, "message")); const output = document.querySelector("#chat-output"); output.hidden = false; const reply = response?.data?.reply || response?.reply || response?.data?.message || JSON.stringify(response?.data || response); const refs = response?.data?.citations || response?.data?.references || response?.citations || []; output.innerHTML = `<div class="chat-reply">${esc(reply)}</div>${citationMarkup(refs) || ""}`; toast("已收到回复"); } catch (error) { fail(error); } finally { setBusy(send, false); } }); }

async function mutate(fn, message) { if (state.busy) return; state.busy = true; setStatus("正在保存…"); try { await fn(); toast(message); await load(state.view); } catch (error) { fail(error); } finally { state.busy = false; } }
async function mutateResult(fn, message) { if (state.busy) return null; state.busy = true; setStatus("正在处理…"); try { const result = await fn(); toast(message); return result; } catch (error) { fail(error); return null; } finally { state.busy = false; } }

document.querySelectorAll("[data-view]").forEach((tab) => tab.addEventListener("click", () => { document.querySelectorAll("[data-view]").forEach((item) => item.classList.toggle("is-active", item === tab)); load(tab.dataset.view); }));
document.querySelector("#fitness-refresh")?.addEventListener("click", () => load(state.view));
ensureSession().then(() => load("profile")).catch(fail);
