import { initSchedules } from "./schedules.js?v=__APP_VERSION__";
import { $, h, DEBUG, VERSION, toast } from "./core.js?v=__APP_VERSION__";
import { api } from "./api.js?v=__APP_VERSION__";
import { currentUserId, ensureSession } from "./identity.js?v=__APP_VERSION__";
import { store } from "./store.js?v=__APP_VERSION__";
import { initThread } from "./thread.js?v=__APP_VERSION__";
import { initComposer, focusComposer, prefillComposer } from "./composer.js?v=__APP_VERSION__";
import { initDrawer, loadProfile, resetDrawer } from "./drawer.js?v=__APP_VERSION__";
import {
  sendComposer,
  askMemory,
  restoreTranscript,
  showHero,
  resetThread,
  loadProactive,
  noteProfileEdited,
} from "./flows.js?v=__APP_VERSION__";

let health = null;
let lastUserId = currentUserId();

function badge(text, cls = "") {
  return h("span", { class: `badge${cls ? ` ${cls}` : ""}` }, [h("span", { class: "dot", "aria-hidden": "true" }), text]);
}

function renderDebugBadges() {
  if (!DEBUG) return;
  const box = $("debugBadges");
  box.replaceChildren();
  if (!health) {
    box.append(badge("服务离线", "is-off"), badge(`ui ${VERSION}`), badge(`user ${currentUserId()}`));
    return;
  }
  const fast = health.fast || (health.routing && health.routing.fast) || {};
  const strong = health.strong || (health.routing && health.routing.strong) || {};
  const reliability = health.llm_status || {};
  const modelLabel = reliability.mode === "live_verified"
    ? "真实模型已验证"
    : reliability.mode === "mock_fallback"
      ? "真实模型不可用，已降级 mock"
      : reliability.mode === "mock"
        ? "mock 模式"
        : "真实调用未验证";
  box.append(
    badge(
      `模型 ${modelLabel} · fast ${fast.provider || "?"}/${fast.model || "?"} · strong ${strong.provider || "?"}/${strong.model || "?"}`,
      reliability.mode === "live_verified" ? "is-live" : reliability.mode === "mock_fallback" || reliability.mode === "mock" ? "is-mock" : ""
    ),
    badge(`api ${health.version || "?"} · ui ${VERSION}`),
    badge(`user ${currentUserId()}`)
  );
}

function renderLlmStatus(status) {
  const node = $("llmStatus");
  if (!node) return;
  const mode = status && status.mode;
  const visible = mode === "mock" || mode === "mock_fallback";
  node.hidden = !visible;
  node.textContent = visible ? (status.message || "当前使用 mock 回退，真实模型尚未成功调用。") : "";
}

async function loadHealth() {
  try {
    health = await api.health();
  } catch {
    health = null;
  }
  renderDebugBadges();
  renderLlmStatus(health && health.llm_status);
}

window.addEventListener("llm-status", (event) => {
  const status = event.detail || {};
  if (health) health.llm_status = status;
  renderLlmStatus(status);
  renderDebugBadges();
});

function startConversation() {
  if (!restoreTranscript()) showHero();
  loadProactive();
}

function onUserChange() {
  const uid = currentUserId();
  if (uid === lastUserId) return;
  lastUserId = uid;
  store.reload();
  resetThread();
  resetDrawer();
  startConversation();
  renderDebugBadges();
  toast("已切换账号，档案和对话记录随之切换");
}

function onClearLocal() {
  store.clear();
  resetThread();
  showHero();
  toast("已清除这台设备上的对话记录");
  focusComposer();
}

async function boot() {
  if (DEBUG) document.body.classList.add("is-debug");
  initThread();
  initSchedules();
  initComposer({ onSubmit: sendComposer });
  initDrawer({ onUserChange, onProfileEdited: noteProfileEdited, onClearLocal });
  $("btnMemory").addEventListener("click", () => askMemory());

  try {
    await ensureSession();
  } catch {
    /* requests retry the session themselves */
  }
  onUserChange();
  const healthReady = loadHealth();
  loadProfile();
  await Promise.race([healthReady, new Promise((resolve) => window.setTimeout(resolve, 1500))]);
  startConversation();
  const prompt = new URLSearchParams(window.location.search).get("prompt");
  if (prompt) prefillComposer(prompt, "确认内容后发送");
  if (window.matchMedia("(pointer: fine)").matches) focusComposer();
}

boot();
