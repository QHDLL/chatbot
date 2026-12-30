/**
 * 角色工坊 · Character Studio 前端交互引擎
 * 原生打通 AstrBot PluginView Bridge，支持零配置双向通信与实时透视
 */

// ==========================================
// 1. API 客户端桥接器 (兼容 AstrBot iframe 与独立调试)
// ==========================================
class StudioApiClient {
  constructor() {
    this.apiPrefix = "api/studio";
  }

  get bridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
  }

  _resolvePath(endpoint) {
    let clean = endpoint.replace(/^\//, "");
    if (clean.startsWith("api/plug/")) {
      clean = clean.replace("api/plug/", "");
    }
    if (!clean.startsWith("api/")) {
      clean = `api/studio/${clean}`;
    }
    return `/${clean}`;
  }

  async get(endpoint, params = {}) {
    const cleanEndpoint = endpoint.replace(/^\//, "");
    if (this.bridge?.apiGet) {
      try {
        return await this.bridge.apiGet(cleanEndpoint, params);
      } catch (err) {
        console.warn("Bridge apiGet failed, trying fetch fallback:", err);
      }
    }
    const path = this._resolvePath(endpoint);
    const url = new URL(path, window.location.origin);
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null) url.searchParams.append(k, v);
    });
    const token = localStorage.getItem("token") || localStorage.getItem("admin_token") || "";
    const headers = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const resp = await fetch(url.toString(), {
      credentials: "include",
      headers
    });
    return await resp.json();
  }

  async post(endpoint, data = {}) {
    const cleanEndpoint = endpoint.replace(/^\//, "");
    if (this.bridge?.apiPost) {
      try {
        return await this.bridge.apiPost(cleanEndpoint, data);
      } catch (err) {
        console.warn("Bridge apiPost failed, trying fetch fallback:", err);
      }
    }
    const path = this._resolvePath(endpoint);
    const token = localStorage.getItem("token") || localStorage.getItem("admin_token") || "";
    const headers = { "Content-Type": "application/json" };
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const resp = await fetch(path, {
      method: "POST",
      headers,
      credentials: "include",
      body: JSON.stringify(data),
    });
    return await resp.json();
  }

  async uploadFile(endpoint, file, extraData = {}) {
    const cleanEndpoint = endpoint.replace(/^\//, "");
    const formData = new FormData();
    formData.append("file", file);
    Object.entries(extraData).forEach(([k, v]) => formData.append(k, v));

    if (this.bridge?.upload) {
      try {
        return await this.bridge.upload(cleanEndpoint, file);
      } catch (err) {
        console.warn("Bridge upload failed, falling back to fetch:", err);
      }
    }
    const path = this._resolvePath(endpoint);
    const token = localStorage.getItem("token") || localStorage.getItem("admin_token") || "";
    const headers = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const resp = await fetch(path, {
      method: "POST",
      headers,
      body: formData,
    });
    return await resp.json();
  }
}

const api = new StudioApiClient();

// ==========================================
// 2. 全局状态管理器
// ==========================================
const state = {
  activeCharId: null,
  activeChar: null,
  characters: [],
  lines: [],
  currentLineCategory: "all",
  emojis: [],
  memories: [],
  mood: null,
  bindings: [],
  ollamaStatus: null,
  currentVisualImages: [],
  providers: [],
  activeProviderId: "",
  editingProviderId: null,
  providerDrafts: {},
  newProviderModels: [{ id: "", name: "" }],
  presetProviderModels: [],
};

// ==========================================
// 3. UI 辅助函数 (Toast、标签输入、模态框)
// ==========================================
function showToast(message, type = "success") {
  const container = document.getElementById("toast-container");
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.innerHTML = `${type === "success" ? "✅" : "⚠️"} ${message}`;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateX(20px)";
    setTimeout(() => toast.remove(), 250);
  }, 3200);
}

function initTagInput(containerId, initialTags = []) {
  const container = document.getElementById(containerId);
  if (!container) return;
  const input = container.querySelector(".tag-input");
  container.querySelectorAll(".tag-badge").forEach((el) => el.remove());

  const addTag = (text) => {
    const val = text.trim();
    if (!val) return;
    const badge = document.createElement("span");
    badge.className = "tag-badge";
    badge.innerHTML = `<span>${val}</span><span class="tag-remove">&times;</span>`;
    badge.querySelector(".tag-remove").onclick = () => badge.remove();
    container.insertBefore(badge, input);
  };

  initialTags.forEach((t) => addTag(t));

  input.onkeydown = (e) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      addTag(input.value);
      input.value = "";
    } else if (e.key === "Backspace" && !input.value) {
      const badges = container.querySelectorAll(".tag-badge");
      if (badges.length > 0) badges[badges.length - 1].remove();
    }
  };
}

function getTagValues(containerId) {
  const container = document.getElementById(containerId);
  if (!container) return [];
  const tags = [];
  container.querySelectorAll(".tag-badge span:first-child").forEach((el) => {
    tags.push(el.textContent.trim());
  });
  return tags;
}

function setupModal(modalId) {
  const modal = document.getElementById(modalId);
  if (!modal) return;
  document.querySelectorAll(`[data-close="${modalId}"]`).forEach((btn) => {
    btn.onclick = () => modal.classList.remove("show");
  });
  modal.onclick = (e) => {
    if (e.target === modal) modal.classList.remove("show");
  };
}

function openModal(modalId) {
  const modal = document.getElementById(modalId);
  if (modal) modal.classList.add("show");
}

function closeModal(modalId) {
  const modal = document.getElementById(modalId);
  if (modal) modal.classList.remove("show");
}

// ==========================================
// 4. 业务数据加载与渲染
// ==========================================
// NapCat (OneBot v11) 连接状态探针
async function probeNapCatStatus(notify = false) {
  const badgeText = document.getElementById("napcat-badge-text");
  const badgeDot = document.getElementById("napcat-badge-dot");
  if (!badgeText || !badgeDot) return;

  try {
    const res = await api.get("api/studio/napcat/status");
    if (res && res.connected) {
      badgeDot.className = "badge-dot dot-green";
      badgeText.textContent = `已连接 (QQ: ${res.self_id || "未知"})`;
      badgeText.title = `WebSocket已连通: ${res.ws_url} | 机器人QQ: ${res.self_id}`;
      if (notify) showToast(`NapCat QQ端已成功连接！Bot QQ: ${res.self_id}`);
    } else {
      badgeDot.className = "badge-dot dot-red";
      badgeText.textContent = `未连接 (等待中...)`;
      badgeText.title = `正在监听: ${res?.ws_url || "ws://localhost:3001"} (未检测到NapCat客户端反向连接)`;
      if (notify) showToast(`NapCat 未连接，请确保 NapCat 已启动并配置反向WS连接到本程序端口`, "warning");
    }
  } catch (err) {
    badgeDot.className = "badge-dot dot-red";
    badgeText.textContent = `探测失败`;
    if (notify) showToast(`探测 NapCat 状态异常: ${err.message || err}`, "error");
  }
}

// 角色驱动模型界面显示/隐藏联动控制 (纯本地模型时自动隐藏/取消降级配置)
function updateModelConfigVisibility() {
  const isCloud = document.getElementById("radio-provider-cloud")?.checked ?? true;
  const cloudSec = document.getElementById("section-char-cloud-config");
  const localSec = document.getElementById("section-char-local-config");
  const fbWrapper = document.getElementById("section-char-fallback-wrapper");
  const fbDetails = document.getElementById("section-char-fallback-details");
  const fbEnabled = document.getElementById("input-char-fallback-enabled")?.checked ?? true;

  if (cloudSec) cloudSec.style.display = isCloud ? "block" : "none";
  if (localSec) localSec.style.display = isCloud ? "none" : "block";
  if (fbWrapper) fbWrapper.style.display = isCloud ? "block" : "none";
  if (fbDetails) fbDetails.style.display = (isCloud && fbEnabled) ? "flex" : "none";
}

async function probeOllama(notify = false) {
  const badgeText = document.getElementById("ollama-badge-text");
  const badgeDot = document.querySelector("#ollama-probe-badge .badge-dot");
  const statStatus = document.getElementById("stat-ollama-status");
  const statDim = document.getElementById("stat-ollama-dim");
  const detailText = document.getElementById("ollama-probe-detail-text");
  const installedText = document.getElementById("ollama-installed-models-text");

  if (badgeText) badgeText.textContent = "探测中...";
  if (badgeDot) badgeDot.className = "badge-dot dot-yellow";
  if (detailText) detailText.textContent = "🔍 正在向本地 Ollama 发起连通性探针测试...";

  try {
    const res = await api.get("api/studio/ollama/status");
    const available = !!res.available;
    const hasModel = !!res.has_model;
    const dim = res.dimension || 1024;
    const embModel = res.embedding_model || "bge-m3:latest";
    const models = Array.isArray(res.models) ? res.models : [];

    // 同步输入框初始值
    if (res.host) {
      const hostInput = document.getElementById("input-ollama-host");
      if (hostInput && !hostInput.value) hostInput.value = res.host;
    }
    if (res.embedding_model) {
      const embInput = document.getElementById("input-embedding-model");
      if (embInput && !embInput.value) embInput.value = res.embedding_model;
    }
    if (res.chat_model) {
      const chatInput = document.getElementById("input-chat-model");
      if (chatInput && !chatInput.value) chatInput.value = res.chat_model;
    }

    // 动态填充模型 datalist 下拉选项 (记忆向量及本地/降级模型)
    const datalist = document.getElementById("datalist-ollama-models");
    const fbDatalist = document.getElementById("datalist-fallback-models");
    if (datalist && models.length > 0) {
      datalist.innerHTML = "";
      models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        datalist.appendChild(opt);
      });
    }
    if (fbDatalist && models.length > 0) {
      fbDatalist.innerHTML = "";
      models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        fbDatalist.appendChild(opt);
      });
    }

    if (available && hasModel) {
      if (badgeDot) badgeDot.className = "badge-dot dot-green";
      if (badgeText) badgeText.textContent = `🟢 ${embModel} (${dim}维)`;
      if (statStatus) statStatus.textContent = `🟢 正常连通 (${embModel})`;
      if (statDim) statDim.textContent = `特征向量维度：${dim} 维`;
      if (detailText) detailText.innerHTML = `<span style="color:var(--accent-emerald)">✓ Ollama 运行正常</span>，特征模型 <strong style="color:var(--accent-cyan)">${embModel}</strong> 响应测试通过（实测维度: ${dim}维）`;
      if (installedText) installedText.textContent = `已装模型(${models.length}): ${models.join(', ')}`;
      if (notify) showToast(`Ollama 联机正常！模型 ${embModel} 正常响应（${dim}维）。`);
    } else if (available) {
      if (badgeDot) badgeDot.className = "badge-dot dot-yellow";
      if (badgeText) badgeText.textContent = `🟡 在线 (未装 ${embModel})`;
      if (statStatus) statStatus.textContent = `🟡 未装 ${embModel}`;
      if (statDim) statDim.textContent = `建议执行 ollama pull ${embModel}`;
      if (detailText) detailText.innerHTML = `<span style="color:var(--accent-amber)">⚠️ Ollama 正在运行，但未检测到 ${embModel}</span>。已安装模型: ${models.join(', ') || '无'}`;
      if (installedText) installedText.textContent = `已装模型: ${models.join(', ') || '无'}`;
      if (notify) showToast(`Ollama 在线但未装 ${embModel}，请执行 ollama pull ${embModel}`, "warning");
    } else {
      if (badgeDot) badgeDot.className = "badge-dot dot-red";
      if (badgeText) badgeText.textContent = `🔴 离线 / 探测不到`;
      if (statStatus) statStatus.textContent = `🔴 离线`;
      if (statDim) statDim.textContent = `无法连接到本地 Ollama 11434 端口`;
      if (detailText) detailText.innerHTML = `<span style="color:var(--accent-rose)">✕ 无法连接到 Ollama 服务 (${res.host || "http://localhost:11434"})</span>：${res.message || "请检查 Ollama 是否已启动并在后台运行"}`;
      if (installedText) installedText.textContent = "";
      if (notify) showToast(res.message || "无法连接到 Ollama，请确认 Ollama 已启动", "error");
    }
  } catch (err) {
    console.error("probeOllama error:", err);
    if (badgeDot) badgeDot.className = "badge-dot dot-red";
    if (badgeText) badgeText.textContent = `🔴 探测失败`;
    if (detailText) detailText.innerHTML = `<span style="color:var(--accent-rose)">✕ 探针请求异常</span>: ${err.message || err}`;
    if (notify) showToast(`探测异常: ${err.message || err}`, "error");
  }
}

async function loadCharacters() {
  const chars = await api.get("api/studio/characters");
  state.characters = Array.isArray(chars) ? chars : [];
  document.getElementById("count-chars").textContent = state.characters.length;

  const select = document.getElementById("active-char-select");
  const bindSelect = document.getElementById("bind-char-select");
  select.innerHTML = "";
  if (bindSelect) bindSelect.innerHTML = "";

  state.characters.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = `${c.name} ${c.is_global_default ? "🌟[全局默认]" : ""}`;
    select.appendChild(opt);

    if (bindSelect) {
      const opt2 = document.createElement("option");
      opt2.value = c.id;
      opt2.textContent = c.name;
      bindSelect.appendChild(opt2);
    }
  });

  // 绑定顶栏当前角色下拉切换事件
  select.onchange = async (e) => {
    const newId = Number(e.target.value);
    if (newId) {
      await selectCharacter(newId);
      showToast(`已切换当前编辑角色为【${state.activeChar?.name || newId}】`);
    }
  };

  if (!state.activeCharId && state.characters.length > 0) {
    const defaultChar = state.characters.find((c) => c.is_global_default) || state.characters[0];
    state.activeCharId = defaultChar.id;
  }

  if (state.activeCharId) {
    select.value = state.activeCharId;
    await selectCharacter(state.activeCharId);
  }

  renderCharacterGrid();
}

async function selectCharacter(charId) {
  state.activeCharId = Number(charId);
  const detail = await api.get("api/studio/characters/detail", { id: charId });
  state.activeChar = detail;

  // 同步顶栏下拉选择框
  const topSelect = document.getElementById("active-char-select");
  if (topSelect && topSelect.value !== String(charId)) {
    topSelect.value = charId;
  }

  // 同步试机房沙盒初始气泡
  const pgContainer = document.getElementById("playground-messages");
  if (pgContainer) {
    pgContainer.innerHTML = `
      <div class="msg-bubble msg-bot">
        <div class="bubble-sender">${escapeHtml(detail.name)}</div>
        <div class="bubble-content">你好呀！我是${escapeHtml(detail.name)}。${escapeHtml(detail.description || '当前正在试机房待命中，快来跟我试聊吧！')}</div>
      </div>
    `;
  }

  // 填充人设表单
  document.getElementById("char-name-input").value = detail.name || "";
  document.getElementById("char-desc-input").value = detail.description || "";
  document.getElementById("char-persona-input").value = detail.persona_system || "";
  document.getElementById("input-max-sentence-len").value = detail.max_sentence_len || 25;

  // 🤖 填充大语言模型驱动与降级配置 (支持不同角色独立模型)
  const provider = detail.llm_provider || "cloud";
  const isCloud = provider === "cloud";
  const rCloud = document.getElementById("radio-provider-cloud");
  const rLocal = document.getElementById("radio-provider-local");
  if (rCloud) rCloud.checked = isCloud;
  if (rLocal) rLocal.checked = !isCloud;

  // 云端字段（与内嵌多服务商卡片同步）
  const providerIdEl = document.getElementById("input-char-provider-id");
  if (providerIdEl) providerIdEl.value = detail.llm_provider_id || "";
  const cloudUrlEl = document.getElementById("input-char-api-url");
  if (cloudUrlEl) cloudUrlEl.value = isCloud ? (detail.llm_api_url || "https://api.deepseek.com/v1") : "https://api.deepseek.com/v1";
  const cloudKeyEl = document.getElementById("input-char-api-key");
  if (cloudKeyEl) cloudKeyEl.value = detail.llm_api_key || "";
  const cloudModelEl = document.getElementById("input-char-model-name");
  if (cloudModelEl) cloudModelEl.value = isCloud ? (detail.llm_model || "deepseek-chat") : "deepseek-chat";
  if (typeof renderProviderList === "function") {
    renderProviderList();
  }
  const cloudTempEl = document.getElementById("input-char-temperature");
  if (cloudTempEl) cloudTempEl.value = isCloud ? (detail.llm_temperature ?? 0.7) : 0.7;
  const cloudTokensEl = document.getElementById("input-char-max-tokens");
  if (cloudTokensEl) cloudTokensEl.value = detail.llm_max_tokens ?? 2000;
  const cloudMultiEl = document.getElementById("input-char-is-multimodal");
  if (cloudMultiEl) cloudMultiEl.checked = !!(isCloud ? detail.llm_is_multimodal : 0);

  // 降级字段 (仅云端可用)
  const fbEnabledEl = document.getElementById("input-char-fallback-enabled");
  if (fbEnabledEl) fbEnabledEl.checked = detail.fallback_enabled !== 0;
  const fbHostEl = document.getElementById("input-char-fallback-host");
  if (fbHostEl) fbHostEl.value = detail.fallback_ollama_host || "http://localhost:11434";
  const fbModelEl = document.getElementById("input-char-fallback-model");
  if (fbModelEl) fbModelEl.value = detail.fallback_ollama_model || "deepseek-r1:8b";
  const fbMultiEl = document.getElementById("input-char-fallback-multimodal");
  if (fbMultiEl) fbMultiEl.checked = !!detail.fallback_is_multimodal;

  // 本地字段
  const localHostEl = document.getElementById("input-char-local-host");
  if (localHostEl) localHostEl.value = !isCloud ? (detail.llm_api_url || "http://localhost:11434") : "http://localhost:11434";
  const localModelEl = document.getElementById("input-char-local-model");
  if (localModelEl) localModelEl.value = !isCloud ? (detail.llm_model || "deepseek-r1:8b") : "deepseek-r1:8b";
  const localTempEl = document.getElementById("input-char-local-temperature");
  if (localTempEl) localTempEl.value = !isCloud ? (detail.llm_temperature ?? 0.7) : 0.7;
  const localMultiEl = document.getElementById("input-char-local-multimodal");
  if (localMultiEl) localMultiEl.checked = !isCloud ? !!detail.llm_is_multimodal : false;

  updateModelConfigVisibility();

  initTagInput("self-names-tags", detail.self_names || ["我"]);
  initTagInput("user-names-tags", detail.user_names || ["你"]);
  initTagInput("catchphrases-tags", detail.catchphrases || []);
  initTagInput("forbidden-words-tags", detail.forbidden_words || []);

  const sliders = detail.sliders || {};
  setSlider("tsundere", sliders.tsundere ?? 75);
  setSlider("lively", sliders.lively ?? 65);
  setSlider("sharp", sliders.sharp ?? 55);
  setSlider("life", sliders.life ?? 90);

  // 👑 主人专属差异化人设与滑块
  const enableMasterEl = document.getElementById("input-enable-master-persona");
  if (enableMasterEl) enableMasterEl.checked = detail.enable_master_persona !== 0;
  const masterPersonaEl = document.getElementById("char-master-persona-input");
  if (masterPersonaEl) masterPersonaEl.value = detail.master_persona_system || "";
  initTagInput("master-self-names-tags", detail.master_self_names || ["咱", "本鱼", "我"]);
  initTagInput("master-user-names-tags", detail.master_user_names || ["主人", "笨蛋主人"]);
  const mSliders = detail.master_sliders || {};
  setSlider("master-tsundere", mSliders.tsundere ?? 25);
  setSlider("master-lively", mSliders.lively ?? 85);
  setSlider("master-sharp", mSliders.sharp ?? 10);
  setSlider("master-life", mSliders.life ?? 90);

  // ⚡ 独立群聊触发与拟人化消息连发参数 (每个角色模版独立)
  const dispatchCharNameEl = document.getElementById("dispatch-char-name");
  if (dispatchCharNameEl) dispatchCharNameEl.textContent = detail.name || "未命名";

  const triggerModeEl = document.getElementById("cfg-trigger-mode");
  if (triggerModeEl) triggerModeEl.value = detail.group_trigger_mode || "both";

  const keywordsEl = document.getElementById("cfg-trigger-keywords");
  if (keywordsEl) {
    const kws = detail.group_trigger_keywords;
    keywordsEl.value = Array.isArray(kws) ? kws.join(", ") : (kws || "祀, 小葱, 小祀, 哈子小祀");
  }

  const memRoundsEl = document.getElementById("cfg-memory-rounds");
  if (memRoundsEl) memRoundsEl.value = detail.max_memory_rounds ?? 100;

  const throttleEl = document.getElementById("cfg-throttle");
  if (throttleEl) throttleEl.value = detail.reply_throttle_seconds ?? 5;

  const quoteReplyEl = document.getElementById("cfg-quote-reply");
  if (quoteReplyEl) quoteReplyEl.value = String(detail.group_quote_reply ?? 1);

  const friendBufferEl = document.getElementById("cfg-friend-buffer");
  if (friendBufferEl) friendBufferEl.value = detail.friend_buffer_seconds ?? 7;

  const timeGapThresholdEl = document.getElementById("cfg-time-gap-threshold");
  if (timeGapThresholdEl) timeGapThresholdEl.value = detail.time_gap_threshold_minutes ?? 30;

  const multiMsgEl = document.getElementById("cfg-enable-multi-msg");
  if (multiMsgEl) multiMsgEl.value = String(detail.enable_multi_message ?? 1);

  const splitCharsEl = document.getElementById("cfg-split-max-chars");
  if (splitCharsEl) splitCharsEl.value = detail.split_max_chars ?? 1;

  const maxSplitEl = document.getElementById("cfg-max-split-msg");
  if (maxSplitEl) maxSplitEl.value = detail.max_split_messages ?? 2;

  const splitDelayEl = document.getElementById("cfg-split-delay");
  if (splitDelayEl) splitDelayEl.value = detail.split_delay_seconds ?? 1;

  // 🎨 自身形象设置与立绘档案
  const visualDescEl = document.getElementById("input-char-visual-desc");
  if (visualDescEl) visualDescEl.value = detail.visual_description || "";
  state.currentEmojiReferenceImage = detail.emoji_reference_image || "";
  let vImgs = detail.visual_images || [];
  if (typeof vImgs === "string") {
    try { vImgs = JSON.parse(vImgs); } catch (e) { vImgs = []; }
  }
  state.currentVisualImages = Array.isArray(vImgs) ? [...vImgs] : [];
  updateEmojiRefPreview(state.currentEmojiReferenceImage);
  renderVisualGallery();

  // 加载当前角色的台词、表情包、记忆、情绪与避坑铁律
  await Promise.all([
    loadLines(),
    loadEmojis(),
    loadMemories(),
    loadMood(),
    loadCorrections(),
  ]);
  if (document.getElementById("tab-bilibili")?.classList.contains("active")) {
    loadBilibiliPanel();
  }
}

function updateEmojiRefPreview(url) {
  state.currentEmojiReferenceImage = url || "";
  const inputVal = document.getElementById("input-char-emoji-ref-val");
  const imgEl = document.getElementById("char-emoji-ref-preview");
  const placeholderEl = document.getElementById("char-emoji-ref-placeholder");
  const statusEl = document.getElementById("char-emoji-ref-status");
  const clearBtn = document.getElementById("btn-clear-char-emoji-ref");

  if (inputVal) inputVal.value = url || "";

  if (url) {
    if (imgEl) {
      imgEl.src = url;
      imgEl.style.display = "block";
      imgEl.style.opacity = "1";
    }
    if (placeholderEl) placeholderEl.style.display = "none";
    if (clearBtn) clearBtn.style.display = "inline-flex";
    if (statusEl) {
      statusEl.innerHTML = `<span style="color:var(--accent-purple); font-weight:700;">🎯 已绑定专属基准立绘</span> <a href="${escapeHtml(url)}" target="_blank" style="color:var(--accent-cyan); font-size:12px; margin-left:8px; text-decoration:none;">🔍 查看高清原图</a>`;
    }
  } else {
    // 检查是否有图库立绘兜底
    const fallback = state.currentVisualImages && state.currentVisualImages.length ? state.currentVisualImages[0] : null;
    if (fallback) {
      if (imgEl) {
        imgEl.src = fallback;
        imgEl.style.display = "block";
        imgEl.style.opacity = "0.75";
      }
      if (placeholderEl) placeholderEl.style.display = "none";
      if (clearBtn) clearBtn.style.display = "none";
      if (statusEl) {
        statusEl.innerHTML = `<span style="color:var(--text-secondary);">未单独上传专属基准（<strong style="color:var(--accent-cyan);">默认以图库第 1 张立绘为基准</strong>）</span> <a href="${escapeHtml(fallback)}" target="_blank" style="color:var(--accent-cyan); font-size:12px; margin-left:8px; text-decoration:none;">🔍 查看</a>`;
      }
    } else {
      if (imgEl) {
        imgEl.src = "";
        imgEl.style.display = "none";
        imgEl.style.opacity = "1";
      }
      if (placeholderEl) placeholderEl.style.display = "block";
      if (clearBtn) clearBtn.style.display = "none";
      if (statusEl) {
        statusEl.innerHTML = `<span style="color:var(--text-secondary);">尚未设置专属基准立绘 (可点击右上角上传或在下方图库设为基准)</span>`;
      }
    }
  }
}

window.setAsEmojiBenchmark = function(url) {
  if (!url) return;
  updateEmojiRefPreview(url);
  renderVisualGallery();
  showToast("已成功将此立绘设为表情包生成基准 🎯");
};

function renderVisualGallery() {
  const galleryEl = document.getElementById("char-visual-gallery");
  const emptyHintEl = document.getElementById("char-visual-empty-hint");
  const badgeEl = document.getElementById("char-visual-count-badge");
  if (!galleryEl) return;
  const list = state.currentVisualImages || [];
  if (badgeEl) badgeEl.textContent = `已载入 ${list.length} 张立绘`;
  if (!list.length) {
    galleryEl.innerHTML = "";
    if (emptyHintEl) emptyHintEl.style.display = "block";
    return;
  }
  if (emptyHintEl) emptyHintEl.style.display = "none";

  galleryEl.innerHTML = list.map((url, idx) => {
    const isBenchmark = (url === state.currentEmojiReferenceImage) || (!state.currentEmojiReferenceImage && idx === 0);
    return `
      <div class="visual-thumb-item ${isBenchmark ? 'benchmark-active' : ''}" style="position:relative; width:100px; height:120px; border-radius:8px; overflow:hidden; border:2px solid ${isBenchmark ? 'rgba(168, 85, 247, 0.9)' : 'rgba(255,255,255,0.1)'}; background:rgba(0,0,0,0.3); box-shadow:${isBenchmark ? '0 0 10px rgba(168,85,247,0.4)' : 'none'};">
        <img src="${escapeHtml(url)}" style="width:100%; height:100%; object-fit:cover; cursor:pointer;" onclick="window.open('${escapeHtml(url)}', '_blank')" onerror="this.alt='加载失败'">
        <button type="button" class="visual-thumb-remove" onclick="removeVisualImage(${idx})" title="移除此图片" style="position:absolute; top:2px; right:2px; width:20px; height:20px; border-radius:50%; background:rgba(0,0,0,0.7); color:#fff; border:none; cursor:pointer; font-size:12px; line-height:18px; padding:0;">×</button>
        ${isBenchmark ? `
          <div style="position:absolute; bottom:0; left:0; right:0; background:rgba(168,85,247,0.9); color:#fff; font-size:10px; font-weight:700; text-align:center; padding:3px 0;">
            🎯 现用基准
          </div>
        ` : `
          <button type="button" onclick="setAsEmojiBenchmark('${escapeHtml(url)}')" style="position:absolute; bottom:0; left:0; right:0; background:rgba(0,0,0,0.75); color:#c084fc; border:none; border-top:1px solid rgba(168,85,247,0.4); font-size:10.5px; font-weight:600; cursor:pointer; padding:3px 0; transition:all 0.2s;" onmouseover="this.style.background='rgba(168,85,247,0.9)'; this.style.color='#fff';" onmouseout="this.style.background='rgba(0,0,0,0.75)'; this.style.color='#c084fc';">
            🎯 设为基准
          </button>
        `}
      </div>
    `;
  }).join("");
}

window.removeVisualImage = function(index) {
  if (state.currentVisualImages && index >= 0 && index < state.currentVisualImages.length) {
    const removed = state.currentVisualImages.splice(index, 1)[0];
    if (removed && removed === state.currentEmojiReferenceImage) {
      updateEmojiRefPreview("");
    }
    renderVisualGallery();
    showToast("已移除立绘图片");
  }
};

function initVisualHandlers() {
  const fileInput = document.getElementById("input-char-visual-file");
  const triggerBtn = document.getElementById("btn-upload-char-visual");
  const addUrlBtn = document.getElementById("btn-add-char-visual-url");
  const urlInput = document.getElementById("input-char-visual-url");

  const emojiRefFileInput = document.getElementById("input-char-emoji-ref-file");
  const emojiRefUploadBtn = document.getElementById("btn-upload-char-emoji-ref");
  const emojiRefClearBtn = document.getElementById("btn-clear-char-emoji-ref");

  if (emojiRefUploadBtn && emojiRefFileInput) {
    emojiRefUploadBtn.onclick = () => emojiRefFileInput.click();
  }

  if (emojiRefFileInput) {
    emojiRefFileInput.onchange = async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      if (file.size > 15 * 1024 * 1024) {
        showToast(`图片 ${file.name} 超过 15MB 限制`, "error");
        return;
      }
      try {
        showToast(`正在上传专属基准立绘 ${file.name}...`, "info");
        const res = await api.uploadFile("api/studio/characters/upload_visual", file);
        if (res && res.url) {
          updateEmojiRefPreview(res.url);
          if (!state.currentVisualImages) state.currentVisualImages = [];
          if (!state.currentVisualImages.includes(res.url)) {
            state.currentVisualImages.push(res.url);
          }
          renderVisualGallery();
          showToast("已成功上传并设为表情包生成基准立绘！🎯");
        } else {
          showToast(`上传失败: ${res?.detail || "未知错误"}`, "error");
        }
      } catch (err) {
        showToast(`上传出错: ${err.message}`, "error");
      } finally {
        emojiRefFileInput.value = "";
      }
    };
  }

  if (emojiRefClearBtn) {
    emojiRefClearBtn.onclick = () => {
      updateEmojiRefPreview("");
      renderVisualGallery();
      showToast("已清除专属基准立绘，生图将取图库第 1 张为基准");
    };
  }

  if (triggerBtn && fileInput) {
    triggerBtn.onclick = () => fileInput.click();
  }

  if (fileInput) {
    fileInput.onchange = async (e) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;
      for (const file of files) {
        if (file.size > 15 * 1024 * 1024) {
          showToast(`图片 ${file.name} 超过 15MB 限制`, "error");
          continue;
        }
        try {
          showToast(`正在上传 ${file.name}...`, "info");
          const res = await api.uploadFile("api/studio/characters/upload_visual", file);
          if (res.url) {
            if (!state.currentVisualImages) state.currentVisualImages = [];
            state.currentVisualImages.push(res.url);
            showToast(`立绘 ${file.name} 上传成功 ✅`);
          } else {
            showToast(`上传失败: ${res.detail || "未知错误"}`, "error");
          }
        } catch (err) {
          showToast(`上传 ${file.name} 出错: ${err.message}`, "error");
        }
      }
      fileInput.value = "";
      renderVisualGallery();
      // 如果当前没有基准立绘，更新预览
      if (!state.currentEmojiReferenceImage) {
        updateEmojiRefPreview("");
      }
    };
  }

  if (addUrlBtn && urlInput) {
    addUrlBtn.onclick = () => {
      const url = urlInput.value.trim();
      if (!url) {
        showToast("请输入有效的图片 URL", "warning");
        return;
      }
      if (!state.currentVisualImages) state.currentVisualImages = [];
      state.currentVisualImages.push(url);
      urlInput.value = "";
      renderVisualGallery();
      if (!state.currentEmojiReferenceImage) {
        updateEmojiRefPreview("");
      }
      showToast("已添加立绘图片链接 ✅");
    };
  }
}

function setSlider(name, val) {
  const slider = document.getElementById(`slider-${name}`);
  const label = document.getElementById(`val-${name}`);
  if (slider && label) {
    slider.value = val;
    label.textContent = `${val}%`;
  }
}

function renderCharacterGrid() {
  const grid = document.getElementById("char-grid");
  grid.innerHTML = "";

  state.characters.forEach((c) => {
    const card = document.createElement("div");
    card.className = "character-card";
    card.innerHTML = `
      <div class="char-card-header">
        <div class="char-avatar-bubble">${c.avatar ? `<img src="${c.avatar}" style="width:100%;height:100%;border-radius:50%">` : "🐟"}</div>
        <div class="char-meta">
          <h3>${c.name} ${c.is_global_default ? '<span class="default-badge">🌟 全局默认</span>' : ""}</h3>
          <p>${c.description || "暂无简述"}</p>
        </div>
      </div>
      <div class="char-card-actions">
        <button class="btn btn-secondary btn-sm" onclick="editCharacter(${c.id})">✏️ 编辑</button>
        <button class="btn btn-accent btn-sm" onclick="openPlaygroundForChar(${c.id})">🧪 试聊</button>
        ${!c.is_global_default ? `<button class="btn btn-secondary btn-sm" onclick="setGlobalDefault(${c.id})">设为默认</button>` : ""}
        ${state.characters.length > 1 ? `<button class="btn btn-danger btn-sm" onclick="deleteCharacter(${c.id})">删除</button>` : ""}
      </div>
    `;
    grid.appendChild(card);
  });
}

window.openPlaygroundForChar = async (id) => {
  await selectCharacter(id);
  const pgTab = document.querySelector('.nav-tab[data-tab="tab-playground"]');
  if (pgTab) pgTab.click();
};

// --- 台词库逻辑 ---
async function loadLines() {
  if (!state.activeCharId) return;
  const [catLines, allLines] = await Promise.all([
    api.get("api/studio/lines", {
      character_id: state.activeCharId,
      category: state.currentLineCategory,
    }),
    api.get("api/studio/lines", {
      character_id: state.activeCharId,
      category: "all",
    }),
  ]);
  state.lines = Array.isArray(catLines) ? catLines : [];
  state.allLines = Array.isArray(allLines) ? allLines : [];
  document.getElementById("count-lines").textContent = state.allLines.length;
  renderLineCategoryPills();
  renderLines();
}

function renderLineCategoryPills() {
  const container = document.getElementById("lines-category-pills");
  if (!container) return;
  const standardCats = [
    { id: "all", label: "全部台词" },
    { id: "story", label: "📖 剧情原话" },
    { id: "daily", label: "日常闲聊" },
    { id: "tsundere", label: "傲娇炸毛" },
    { id: "work", label: "打工摸鱼" },
    { id: "late_night", label: "深夜瞌睡" },
    { id: "inner_voice", label: "内心独白" },
  ];
  // 提取用户已导入的自定义分类
  const usedCats = new Set((state.allLines || []).map((l) => l.category).filter(Boolean));
  const customPills = [];
  usedCats.forEach((cat) => {
    if (!standardCats.some((s) => s.id === cat)) {
      customPills.push({ id: cat, label: `🏷️ ${cat}` });
    }
  });

  container.innerHTML = "";
  [...standardCats, ...customPills].forEach((item) => {
    const btn = document.createElement("button");
    btn.className = `pill ${state.currentLineCategory === item.id ? "active" : ""}`;
    btn.dataset.cat = item.id;
    btn.textContent = item.label;
    btn.onclick = () => {
      container.querySelectorAll(".pill").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      state.currentLineCategory = item.id;
      loadLines();
    };
    container.appendChild(btn);
  });
}

function renderLines() {
  const container = document.getElementById("lines-list");
  container.innerHTML = "";
  if (state.lines.length === 0) {
    container.innerHTML = `<p class="empty-hint" style="text-align:center;padding:30px">当前分类暂无台词，可点击上方「批量多行文本粘贴」直接粘贴游戏剧情对话快速导入！</p>`;
    return;
  }
  const catNames = {
    story: "📖 剧情原话",
    plot: "🎬 剧情故事",
    battle: "⚔️ 战斗高光",
    daily: "☕ 日常闲聊",
    tsundere: "💢 傲娇炸毛",
    work: "💼 打工摸鱼",
    late_night: "🌙 深夜瞌睡",
    inner_voice: "💭 内心独白",
  };
  state.lines.forEach((line) => {
    const item = document.createElement("div");
    item.className = "line-item-card";
    const displayCat = catNames[line.category] || `🏷️ ${line.category}`;
    item.innerHTML = `
      <span class="line-cat-tag">${escapeHtml(displayCat)}</span>
      <span class="line-text">${escapeHtml(line.content)}</span>
      <button class="btn btn-danger btn-sm" onclick="deleteLine(${line.id})" title="删除此条台词">🗑️</button>
    `;
    container.appendChild(item);
  });
}

// --- 表情包逻辑 ---
async function loadEmojis() {
  if (!state.activeCharId) return;
  const emojis = await api.get("api/studio/emojis", { character_id: state.activeCharId });
  state.emojis = Array.isArray(emojis) ? emojis : [];
  document.getElementById("count-emojis").textContent = state.emojis.length;
  renderEmojis();
  loadEmojiGenConfig();
}

function renderEmojis() {
  const grid = document.getElementById("emojis-grid");
  grid.innerHTML = "";
  if (state.emojis.length === 0) {
    grid.innerHTML = `<p class="empty-hint" style="grid-column:1/-1;text-align:center;padding:40px">暂未上传表情包，点击右上角「📤 批量拖拽上传表情包」按钮即可批量上传！</p>`;
    return;
  }
  state.emojis.forEach((em) => {
    let src = em.file_path || "";
    if (src && !src.startsWith("http") && !src.startsWith("/")) {
      if (src.includes("data\\uploads\\") || src.includes("data/uploads/")) {
        const parts = src.replace(/\\/g, "/").split("/uploads/");
        src = "/uploads/" + parts[1];
      } else if (src.includes("data\\emojis\\") || src.includes("data/emojis/")) {
        const parts = src.replace(/\\/g, "/").split("/data/");
        src = "/data/" + parts[1];
      }
    }
    const card = document.createElement("div");
    card.className = "card";
    card.style.padding = "10px";
    card.style.textAlign = "center";
    card.innerHTML = `
      <div style="height:110px;display:flex;align-items:center;justify-content:center;overflow:hidden;border-radius:8px;background:rgba(0,0,0,0.2)">
        <img src="${src}" style="max-height:100%;max-width:100%;object-fit:contain" onerror="this.src='';this.alt='图片预览'">
      </div>
      <div style="margin-top:8px;display:flex;justify-content:space-between;align-items:center">
        <span class="line-cat-tag">${escapeHtml(em.mood_tag || 'neutral')}</span>
        <button class="btn btn-danger btn-sm" onclick="deleteEmoji(${em.id})" title="删除表情包">🗑️</button>
      </div>
    `;
    grid.appendChild(card);
  });
}

// --- 双擎认知记忆中心逻辑 ---
async function loadMemories() {
  if (!state.activeCharId) return;
  const memories = await api.get("api/studio/memories", { character_id: state.activeCharId });
  state.memories = Array.isArray(memories) ? memories : [];
  document.getElementById("count-memories").textContent = state.memories.length;

  const permCount = state.memories.filter((m) => m.is_permanent).length;
  document.getElementById("stat-perm-count").textContent = `${permCount} 条锁定`;

  renderMemories();
}

function renderMemories() {
  const container = document.getElementById("memory-list");
  container.innerHTML = "";
  if (state.memories.length === 0) {
    container.innerHTML = `<p class="empty-hint" style="text-align:center;padding:40px">暂无情境回忆切片。当与角色深度聊天后，系统将自动异步提炼并存入高维向量！也可以点击上方「+ 录入情境记忆」进行测试。</p>`;
    return;
  }

  state.memories.forEach((m) => {
    const card = document.createElement("div");
    card.className = "memory-card";
    card.innerHTML = `
      <div class="memory-header-row">
        <span class="memory-user-tag">👤 互动对象: <strong>${m.user_id}</strong> · 经过 ${m.delta_days || 0} 天</span>
        <div class="freshness-bar-wrap">
          <span>鲜活度:</span>
          <div class="freshness-bar">
            <div class="freshness-fill" style="width: ${m.freshness_percent || 100}%"></div>
          </div>
          <strong>${m.freshness_percent || 100}%</strong>
        </div>
      </div>
      <div class="memory-summary">
        ${m.is_permanent ? '<span class="default-badge" style="margin-right:6px">🔒 永久事实</span>' : ""}
        ${m.has_vector ? '<span class="tag-badge" style="font-size:10px;padding:1px 5px;margin-right:6px">1024维向量</span>' : ""}
        ${escapeHtml(m.summary)}
      </div>
      ${m.inner_thought ? `<div class="memory-thought">心声：${escapeHtml(m.inner_thought)}</div>` : ""}
      <div class="memory-actions-row">
        <button class="btn btn-secondary btn-sm" onclick="togglePermanentMemory(${m.id}, ${m.is_permanent ? 0 : 1})">
          ${m.is_permanent ? "🔓 解除永久" : "🔒 设为永久"}
        </button>
        <button class="btn btn-secondary btn-sm" onclick="reboundMemory(${m.id})">
          🔄 强制唤醒
        </button>
        <button class="btn btn-danger btn-sm" onclick="deleteMemory(${m.id})">
          🗑️ 精准遗忘
        </button>
      </div>
    `;
    container.appendChild(card);
  });
}

// --- 七维情绪与四道闸逻辑 ---
async function loadMood() {
  if (!state.activeCharId) return;
  const mood = await api.get("api/studio/mood", { character_id: state.activeCharId });
  state.mood = mood;

  // 渲染 7 根能量槽
  const container = document.getElementById("mood-bars-container");
  container.innerHTML = "";

  const moodItems = [
    { key: "happy", name: "开心 (Happy)", fill: "fill-happy" },
    { key: "wronged", name: "委屈 (Wronged)", fill: "fill-wronged" },
    { key: "tsundere", name: "傲娇 (Tsundere)", fill: "fill-tsundere" },
    { key: "lazy", name: "摸鱼 (Lazy)", fill: "fill-lazy" },
    { key: "touched", name: "感动 (Touched)", fill: "fill-touched" },
    { key: "shy", name: "害羞 (Shy)", fill: "fill-shy" },
    { key: "alert", name: "警惕 (Alert)", fill: "fill-alert" },
  ];

  moodItems.forEach((item) => {
    const val = Math.round(mood[item.key] || 0);
    const div = document.createElement("div");
    div.className = "mood-bar-item";
    div.innerHTML = `
      <div class="mood-bar-info">
        <span>${item.name}</span>
        <strong id="label-mood-${item.key}">${val} / 100</strong>
      </div>
      <div class="mood-progress-track">
        <div class="mood-progress-fill ${item.fill}" id="bar-mood-${item.key}" style="width: ${val}%"></div>
      </div>
      <input type="range" min="0" max="100" value="${val}" class="studio-slider mt-1" oninput="onMoodSliderChange('${item.key}', this.value)">
    `;
    container.appendChild(div);
  });

  // 四道闸参数 (全节点空值保护)
  const elStep = document.getElementById("slider-step-limit");
  if (elStep) elStep.value = mood.step_limit || 20;
  const valStep = document.getElementById("val-step-limit");
  if (valStep) valStep.textContent = `${mood.step_limit || 20} 分`;

  const elDead = document.getElementById("slider-deadband");
  if (elDead) elDead.value = mood.deadband || 3;
  const valDead = document.getElementById("val-deadband");
  if (valDead) valDead.textContent = `${mood.deadband || 3} 分`;

  const elDamp = document.getElementById("slider-extreme-damping");
  if (elDamp) elDamp.value = mood.extreme_damping || 0.6;
  const valDamp = document.getElementById("val-extreme-damping");
  if (valDamp) valDamp.textContent = `${mood.extreme_damping || 0.6}`;

  const elDecay = document.getElementById("slider-overnight-decay");
  if (elDecay) elDecay.value = Math.round((mood.overnight_decay || 0.25) * 100);
  const valDecay = document.getElementById("val-overnight-decay");
  if (valDecay) valDecay.textContent = `${Math.round((mood.overnight_decay || 0.25) * 100)}%`;
}

function onMoodSliderChange(key, val) {
  if (!state.mood) state.mood = {};
  state.mood[key] = Number(val);
  const bar = document.getElementById(`bar-mood-${key}`);
  const label = document.getElementById(`label-mood-${key}`);
  if (bar) bar.style.width = `${val}%`;
  if (label) label.textContent = `${val} / 100`;
}

// --- 群聊专属分配逻辑 ---
async function loadBindings() {
  const bindings = await api.get("api/studio/bindings");
  state.bindings = Array.isArray(bindings) ? bindings : [];
  document.getElementById("count-bindings").textContent = state.bindings.length;

  const tbody = document.querySelector("#bindings-table tbody");
  tbody.innerHTML = "";
  if (state.bindings.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:30px;color:var(--text-muted)">暂无专属绑定，所有会话均默认使用全局角色【${state.characters.find(c => c.is_global_default)?.name || "大肥鱼"}】</td></tr>`;
    return;
  }

  state.bindings.forEach((b) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${b.session_id}</strong></td>
      <td><span class="line-cat-tag">${b.session_type === "group" ? "QQ 群聊" : "私聊"}</span></td>
      <td>🎭 <strong>${b.character_name || "未知"}</strong></td>
      <td>${b.custom_nickname || "<span style='color:var(--text-muted)'>默认</span>"}</td>
      <td><span class="default-badge">生效中</span></td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteBinding(${b.id})">解除绑定</button></td>
    `;
    tbody.appendChild(tr);
  });
}

// ==========================================
// 5. 事件绑定与用户操作
// ==========================================
function setupEventListeners() {
  // 顶栏角色切换
  const activeCharSelect = document.getElementById("active-char-select");
  if (activeCharSelect) {
    activeCharSelect.onchange = (e) => {
      selectCharacter(e.target.value);
    };
  }

  // Tab 切换逻辑
  document.querySelectorAll(".nav-tab").forEach((tab) => {
    tab.onclick = () => {
      document.querySelectorAll(".nav-tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      const paneId = tab.dataset.tab;
      const targetPane = document.getElementById(paneId);
      if (targetPane) targetPane.classList.add("active");

      // 切换到特定 tab 时刷新数据
      if (paneId === "tab-emojis") loadVisionSettings();
      if (paneId === "tab-bindings") loadBindings();
      if (paneId === "tab-security") { loadSettings(); loadAccessList(); }
      if (paneId === "tab-bilibili") loadBilibiliPanel();
      if (paneId === "tab-cheatsheet") loadCheatsheet();
    };
  });

  const btnGotoDisp = document.getElementById("btn-goto-dispatch");
  if (btnGotoDisp) {
    btnGotoDisp.onclick = () => {
      const dispTab = document.querySelector('.nav-tab[data-tab="tab-dispatch"]');
      if (dispTab) dispTab.click();
    };
  }

  // 🎨 初始化形象立绘上传与链接添加交互
  initVisualHandlers();

  // 性格滑块联动显示 (包括通用滑块与主人专属滑块)
  ["tsundere", "lively", "sharp", "life", "master-tsundere", "master-lively", "master-sharp", "master-life"].forEach((name) => {
    const slider = document.getElementById(`slider-${name}`);
    const label = document.getElementById(`val-${name}`);
    if (slider && label) {
      slider.oninput = () => { label.textContent = `${slider.value}%`; };
    }
  });

  // 🤖 模型运行环境单选切换 & 优雅降级勾选联动
  const rCloud = document.getElementById("radio-provider-cloud");
  const rLocal = document.getElementById("radio-provider-local");
  if (rCloud) rCloud.onchange = updateModelConfigVisibility;
  if (rLocal) rLocal.onchange = updateModelConfigVisibility;
  const chkFb = document.getElementById("input-char-fallback-enabled");
  if (chkFb) chkFb.onchange = updateModelConfigVisibility;

  // 快捷填入云端厂商
  const btnDeepSeek = document.getElementById("btn-fill-deepseek");
  if (btnDeepSeek) {
    btnDeepSeek.onclick = () => {
      const urlEl = document.getElementById("input-char-api-url");
      const modelEl = document.getElementById("input-char-model-name");
      if (urlEl) urlEl.value = "https://api.deepseek.com";
      if (modelEl) modelEl.value = "deepseek-chat";
      showToast("已快捷填入 DeepSeek 官方配置 (deepseek-chat)");
    };
  }
  const btnSilicon = document.getElementById("btn-fill-siliconflow");
  if (btnSilicon) {
    btnSilicon.onclick = () => {
      const urlEl = document.getElementById("input-char-api-url");
      const modelEl = document.getElementById("input-char-model-name");
      if (urlEl) urlEl.value = "https://api.siliconflow.cn/v1";
      if (modelEl) modelEl.value = "deepseek-ai/DeepSeek-V3";
      showToast("已快捷填入 硅基流动 配置 (DeepSeek-V3)");
    };
  }
  const btnOpenAI = document.getElementById("btn-fill-openai");
  if (btnOpenAI) {
    btnOpenAI.onclick = () => {
      const urlEl = document.getElementById("input-char-api-url");
      const modelEl = document.getElementById("input-char-model-name");
      if (urlEl) urlEl.value = "https://api.openai.com/v1";
      if (modelEl) modelEl.value = "gpt-4o-mini";
      showToast("已快捷填入 OpenAI 官方配置 (gpt-4o-mini)");
    };
  }

  // 切换 API Key 显示隐藏
  const btnToggleKey = document.getElementById("btn-toggle-key-vis");
  if (btnToggleKey) {
    btnToggleKey.onclick = () => {
      const keyEl = document.getElementById("input-char-api-key");
      if (keyEl) {
        keyEl.type = keyEl.type === "password" ? "text" : "password";
      }
    };
  }

  // 立即测试模型连通性
  const btnTestModel = document.getElementById("btn-test-char-model");
  if (btnTestModel) {
    btnTestModel.onclick = async () => {
      const isCloud = document.getElementById("radio-provider-cloud")?.checked ?? true;
      const resultBox = document.getElementById("box-model-test-result");
      const badgeEl = document.getElementById("model-test-status-badge");
      const latencyEl = document.getElementById("model-test-latency");
      const contentEl = document.getElementById("model-test-content");

      const originalText = btnTestModel.innerHTML;
      btnTestModel.disabled = true;
      btnTestModel.innerHTML = "⏳ 连通性测试中...";

      const payload = {
        provider: isCloud ? "cloud" : "local",
        provider_id: isCloud ? (document.getElementById("input-char-provider-id")?.value || "") : "",
        api_url: isCloud ? (document.getElementById("input-char-api-url")?.value.trim() || "") : (document.getElementById("input-char-local-host")?.value.trim() || ""),
        api_key: isCloud ? (document.getElementById("input-char-api-key")?.value.trim() || "") : "",
        model: isCloud ? (document.getElementById("input-char-model-name")?.value.trim() || "") : (document.getElementById("input-char-local-model")?.value.trim() || ""),
        is_multimodal: isCloud ? (document.getElementById("input-char-is-multimodal")?.checked ?? false) : (document.getElementById("input-char-local-multimodal")?.checked ?? false),
        fallback_enabled: isCloud ? (document.getElementById("input-char-fallback-enabled")?.checked ?? false) : false,
        fallback_host: document.getElementById("input-char-fallback-host")?.value.trim() || "",
        fallback_model: document.getElementById("input-char-fallback-model")?.value.trim() || "",
      };

      if (resultBox && badgeEl && latencyEl && contentEl) {
        resultBox.style.display = "block";
        resultBox.style.background = "rgba(245, 158, 11, 0.08)";
        resultBox.style.border = "1px solid rgba(245, 158, 11, 0.4)";
        badgeEl.innerHTML = `<span class="badge-dot dot-yellow"></span> <span>正在向【${escapeHtml(payload.model || '大模型')}】发送握手连通性指令...</span>`;
        latencyEl.innerHTML = `<span style="color:var(--accent-amber);">⏳ 测试中...</span>`;
        contentEl.innerHTML = `<div style="color:var(--text-secondary);">已发送测试指令：<code>"你好！请用一句话证明你已成功连通并回答：1+1等于几？"</code><br>正在等待模型响应，请稍候...</div>`;
      }

      try {
        const res = await api.post("api/studio/model/test", payload);
        if (res && res.status === "success") {
          if (resultBox && badgeEl && latencyEl && contentEl) {
            resultBox.style.display = "block";
            resultBox.style.background = "rgba(16, 185, 129, 0.1)";
            resultBox.style.border = "1px solid rgba(16, 185, 129, 0.5)";
            badgeEl.innerHTML = `<span style="color:var(--accent-emerald);">✅ 联机握手测试成功！</span> <span style="font-size:12px; color:var(--text-secondary);">[${res.provider === 'cloud' ? '云端API' : '本地Ollama'} · ${escapeHtml(res.model)}]</span>`;
            latencyEl.innerHTML = `<span style="color:var(--accent-emerald);">⚡ 响应延迟: <strong>${res.latency_ms}</strong> ms</span>`;
            contentEl.innerHTML = `
              <div style="margin-bottom:6px; color:var(--text-secondary); font-size:12px;">💬 <strong>模型实际回复内容：</strong></div>
              <div style="color:var(--text-primary); font-size:14px; font-weight:500;">${escapeHtml(res.reply)}</div>
            `;
          }
          showToast(`✅ 【${res.model}】联机测试成功！回复: "${res.reply.slice(0, 35)}" (${res.latency_ms}ms)`);
        } else {
          const errMsg = res?.message || res?.detail || "模型未返回预期响应";
          if (resultBox && badgeEl && latencyEl && contentEl) {
            resultBox.style.display = "block";
            resultBox.style.background = "rgba(244, 63, 94, 0.1)";
            resultBox.style.border = "1px solid rgba(244, 63, 94, 0.5)";
            badgeEl.innerHTML = `<span style="color:var(--accent-rose);">❌ 连通性测试失败！</span> <span style="font-size:12px; color:var(--text-secondary);">[${escapeHtml(res?.model || payload.model || '未指定模型')}]</span>`;
            latencyEl.innerHTML = `<span style="color:var(--accent-rose);">耗时: ${res?.latency_ms || 0} ms</span>`;
            contentEl.innerHTML = `
              <div style="margin-bottom:6px; color:var(--accent-rose); font-weight:600;">⚠️ 报错详情与排查线索：</div>
              <div style="color:#fda4af; font-family:Consolas, monospace; font-size:12.5px; background:rgba(0,0,0,0.4); padding:8px 10px; border-radius:4px; margin-bottom:8px; word-break:break-all;">${escapeHtml(errMsg)}</div>
              <div style="font-size:12px; color:var(--text-secondary); line-height:1.6;">
                💡 <strong>排查建议：</strong><br>
                1. <strong>若是云端 API</strong>：请检查 API Key 密钥是否失效/欠费，或 Base URL 地址是否正确；<br>
                2. <strong>若是本地模型</strong>：请确认本地 Ollama (11434 端口) 是否已启动，且模型名称是否已下载安装。
              </div>
            `;
          }
          showToast(`❌ 测试失败: ${errMsg.slice(0, 50)}`, "error");
        }
      } catch (err) {
        const errMsg = err.message || String(err);
        if (resultBox && badgeEl && latencyEl && contentEl) {
          resultBox.style.display = "block";
          resultBox.style.background = "rgba(244, 63, 94, 0.1)";
          resultBox.style.border = "1px solid rgba(244, 63, 94, 0.5)";
          badgeEl.innerHTML = `<span style="color:var(--accent-rose);">❌ 请求发生异常</span>`;
          latencyEl.innerHTML = ``;
          contentEl.innerHTML = `<div style="color:#fda4af; font-family:Consolas, monospace; font-size:12.5px; background:rgba(0,0,0,0.4); padding:8px 10px; border-radius:4px;">${escapeHtml(errMsg)}</div>`;
        }
        showToast(`❌ 测试异常: ${errMsg}`, "error");
      } finally {
        btnTestModel.disabled = false;
        btnTestModel.innerHTML = originalText;
      }
    };
  }

  // NapCat 顶栏徽章点击即时探测
  const napcatBadge = document.getElementById("napcat-probe-badge");
  if (napcatBadge) {
    napcatBadge.onclick = () => probeNapCatStatus(true);
  }

  // 四道闸滑块联动显示 (带空值守护)
  const sStep = document.getElementById("slider-step-limit");
  if (sStep) sStep.oninput = (e) => {
    const el = document.getElementById("val-step-limit");
    if (el) el.textContent = `${e.target.value} 分`;
  };
  const sDead = document.getElementById("slider-deadband");
  if (sDead) sDead.oninput = (e) => {
    const el = document.getElementById("val-deadband");
    if (el) el.textContent = `${e.target.value} 分`;
  };
  const sDamp = document.getElementById("slider-extreme-damping");
  if (sDamp) sDamp.oninput = (e) => {
    const el = document.getElementById("val-extreme-damping");
    if (el) el.textContent = e.target.value;
  };
  const sDecay = document.getElementById("slider-overnight-decay");
  if (sDecay) sDecay.oninput = (e) => {
    const el = document.getElementById("val-overnight-decay");
    if (el) el.textContent = `${e.target.value}%`;
  };

  // 保存人设配置 (包含通用人设与👑主人专属差异化增量人设，以及🤖模型与优雅降级配置)
  const btnSavePersona = document.getElementById("btn-save-persona");
  if (btnSavePersona) btnSavePersona.onclick = async () => {
    try {
      if (!state.activeCharId) {
        if (state.characters && state.characters.length > 0) {
          state.activeCharId = state.characters[0].id;
        } else {
          showToast("未检测到有效角色，请先创建或选择一个角色！", "warning");
          return;
        }
      }
      const isCloud = document.getElementById("radio-provider-cloud")?.checked ?? true;
      const provider = isCloud ? "cloud" : "local";
      const llm_provider_id = isCloud ? (document.getElementById("input-char-provider-id")?.value || "") : "";
      let llm_api_url = "";
      let llm_api_key = "";
      let llm_model = "";
      let llm_temperature = 0.7;
      let llm_max_tokens = Number(document.getElementById("input-char-max-tokens")?.value) || 2000;
      let llm_is_multimodal = 0;
      let fallback_enabled = 0;
      let fallback_ollama_host = "";
      let fallback_ollama_model = "";
      let fallback_is_multimodal = 0;

      if (isCloud) {
        llm_api_url = document.getElementById("input-char-api-url")?.value?.trim() || "https://api.deepseek.com";
        llm_api_key = document.getElementById("input-char-api-key")?.value?.trim() || "";
        llm_model = document.getElementById("input-char-model-name")?.value?.trim() || "deepseek-chat";
        llm_temperature = parseFloat(document.getElementById("input-char-temperature")?.value) ?? 0.7;
        llm_is_multimodal = document.getElementById("input-char-is-multimodal")?.checked ? 1 : 0;
        fallback_enabled = document.getElementById("input-char-fallback-enabled")?.checked ? 1 : 0;
        fallback_ollama_host = document.getElementById("input-char-fallback-host")?.value?.trim() || "http://localhost:11434";
        fallback_ollama_model = document.getElementById("input-char-fallback-model")?.value?.trim() || "deepseek-r1:8b";
        fallback_is_multimodal = document.getElementById("input-char-fallback-multimodal")?.checked ? 1 : 0;
      } else {
        llm_api_url = document.getElementById("input-char-local-host")?.value?.trim() || "http://localhost:11434";
        llm_api_key = "";
        llm_model = document.getElementById("input-char-local-model")?.value?.trim() || "deepseek-r1:8b";
        llm_temperature = parseFloat(document.getElementById("input-char-local-temperature")?.value) ?? 0.7;
        llm_is_multimodal = document.getElementById("input-char-local-multimodal")?.checked ? 1 : 0;
        fallback_enabled = 0; // 本地模式自动取消降级
        fallback_ollama_host = "";
        fallback_ollama_model = "";
        fallback_is_multimodal = 0;
      }

      const charData = {
        id: state.activeCharId,
        name: document.getElementById("char-name-input")?.value?.trim() || (state.activeChar?.name || "角色"),
        description: document.getElementById("char-desc-input")?.value?.trim() || "",
        self_names: getTagValues("self-names-tags"),
        user_names: getTagValues("user-names-tags"),
        persona_system: document.getElementById("char-persona-input")?.value?.trim() || "",
        max_sentence_len: Number(document.getElementById("input-max-sentence-len")?.value) || 25,
        // 🎨 形象外貌特征与视觉立绘档案
        visual_description: document.getElementById("input-char-visual-desc")?.value?.trim() || "",
        visual_images: state.currentVisualImages || [],
        emoji_reference_image: document.getElementById("input-char-emoji-ref-val")?.value?.trim() || "",
        // 🤖 角色专属驱动大模型与优雅降级配置
        llm_provider: provider,
        llm_provider_id,
        llm_api_url,
        llm_api_key,
        llm_model,
        llm_temperature,
        llm_max_tokens,
        llm_is_multimodal,
        fallback_enabled,
        fallback_ollama_host,
        fallback_ollama_model,
        fallback_is_multimodal,
        sliders: {
          tsundere: Number(document.getElementById("slider-tsundere")?.value ?? 75),
          lively: Number(document.getElementById("slider-lively")?.value ?? 65),
          sharp: Number(document.getElementById("slider-sharp")?.value ?? 55),
          life: Number(document.getElementById("slider-life")?.value ?? 90),
        },
        catchphrases: getTagValues("catchphrases-tags"),
        forbidden_words: getTagValues("forbidden-words-tags"),
        // 👑 主人专属差异化人设与增量滑块
        enable_master_persona: document.getElementById("input-enable-master-persona")?.checked ?? true,
        master_persona_system: document.getElementById("char-master-persona-input")?.value?.trim() || "",
        master_self_names: getTagValues("master-self-names-tags"),
        master_user_names: getTagValues("master-user-names-tags"),
        master_sliders: {
          tsundere: Number(document.getElementById("slider-master-tsundere")?.value ?? 25),
          lively: Number(document.getElementById("slider-master-lively")?.value ?? 85),
          sharp: Number(document.getElementById("slider-master-sharp")?.value ?? 10),
          life: Number(document.getElementById("slider-master-life")?.value ?? 90),
        },
        // ⚡ 独立触发与连发配置
        group_trigger_mode: document.getElementById("cfg-trigger-mode")?.value || (state.activeChar?.group_trigger_mode || "both"),
        group_trigger_keywords: (() => {
          const val = document.getElementById("cfg-trigger-keywords")?.value;
          if (val !== undefined && val !== null) {
            const arr = val.replace(/，/g, ",").split(",").map(k => k.trim()).filter(Boolean);
            return arr.length > 0 ? arr : ["#ai"];
          }
          return state.activeChar?.group_trigger_keywords || ["#ai"];
        })(),
        max_memory_rounds: Number(document.getElementById("cfg-memory-rounds")?.value) || (state.activeChar?.max_memory_rounds ?? 100),
        reply_throttle_seconds: parseFloat(document.getElementById("cfg-throttle")?.value) ?? (state.activeChar?.reply_throttle_seconds ?? 5.0),
        group_quote_reply: Number(document.getElementById("cfg-quote-reply")?.value ?? (state.activeChar?.group_quote_reply ?? 1)),
        friend_buffer_seconds: parseFloat(document.getElementById("cfg-friend-buffer")?.value) ?? (state.activeChar?.friend_buffer_seconds ?? 7.0),
        time_gap_threshold_minutes: Number(document.getElementById("cfg-time-gap-threshold")?.value) ?? (state.activeChar?.time_gap_threshold_minutes ?? 30),
        enable_multi_message: Number(document.getElementById("cfg-enable-multi-msg")?.value ?? (state.activeChar?.enable_multi_message ?? 1)),
        split_max_chars: Number(document.getElementById("cfg-split-max-chars")?.value) || (state.activeChar?.split_max_chars ?? 1),
        max_split_messages: Number(document.getElementById("cfg-max-split-msg")?.value) || (state.activeChar?.max_split_messages ?? 2),
        split_delay_seconds: parseFloat(document.getElementById("cfg-split-delay")?.value) ?? (state.activeChar?.split_delay_seconds ?? 1.0),
      };
      const res = await api.post("api/studio/characters/save", charData);
      if (res.status === "success") {
        showToast(`✅ 【${charData.name}】人设与模型配置已成功保存！`);
        await loadCharacters();
      } else {
        showToast(res.message || "保存失败", "error");
      }
    } catch (err) {
      console.error("Save persona error:", err);
      showToast(`保存异常: ${err.message || err}`, "error");
    }
  };

  // ⚡ 独立触发与拟人化连发保存逻辑 (每个角色独立生效)
  async function saveDispatchSettings() {
    try {
      if (!state.activeCharId) {
        if (state.characters && state.characters.length > 0) {
          state.activeCharId = state.characters[0].id;
        } else {
          showToast("请先选择或创建一个角色模版！", "warning");
          return;
        }
      }
      const rawKws = document.getElementById("cfg-trigger-keywords")?.value || "";
      const kws = rawKws.replace(/，/g, ",").split(",").map(k => k.trim()).filter(Boolean);

      const payload = {
        ...(state.activeChar || {}),
        id: state.activeCharId,
        group_trigger_mode: document.getElementById("cfg-trigger-mode")?.value || "both",
        group_trigger_keywords: kws.length > 0 ? kws : ["#ai"],
        max_memory_rounds: Number(document.getElementById("cfg-memory-rounds")?.value) || 100,
        reply_throttle_seconds: parseFloat(document.getElementById("cfg-throttle")?.value) ?? 5.0,
        group_quote_reply: Number(document.getElementById("cfg-quote-reply")?.value ?? 1),
        friend_buffer_seconds: parseFloat(document.getElementById("cfg-friend-buffer")?.value) ?? 7.0,
        time_gap_threshold_minutes: Number(document.getElementById("cfg-time-gap-threshold")?.value) ?? 30,
        enable_multi_message: Number(document.getElementById("cfg-enable-multi-msg")?.value ?? 1),
        split_max_chars: Number(document.getElementById("cfg-split-max-chars")?.value) || 1,
        max_split_messages: Number(document.getElementById("cfg-max-split-msg")?.value) || 2,
        split_delay_seconds: parseFloat(document.getElementById("cfg-split-delay")?.value) ?? 1.0,
      };

      const res = await api.post("api/studio/characters/save", payload);
      if (res.status === "success") {
        state.activeChar = { ...state.activeChar, ...payload };
        showToast(`已成功保存【${state.activeChar.name || '当前角色'}】设置，正在重启服务...`, "info");
        await triggerRealServiceRestart(document.getElementById("btn-header-restart"));
        return;
      } else {
        showToast(res.message || "保存配置失败", "error");
      }
    } catch (err) {
      console.error("Save dispatch error:", err);
      showToast(`保存失败: ${err.message || err}`, "error");
    }
  }

  const btnSaveDisp = document.getElementById("btn-save-dispatch");
  if (btnSaveDisp) btnSaveDisp.onclick = () => saveDispatchSettings();
  const btnSaveDispTop = document.getElementById("btn-save-dispatch-top");
  if (btnSaveDispTop) btnSaveDispTop.onclick = () => saveDispatchSettings();

  // 💾 保存生物节律按钮绑定
  const btnSaveRhythm = document.getElementById("btn-save-rhythm");
  if (btnSaveRhythm) {
    btnSaveRhythm.onclick = async () => {
      try {
        const sleepStart = document.getElementById("input-sleep-start")?.value || "23:30";
        const sleepEnd = document.getElementById("input-sleep-end")?.value || "07:30";
        if (state.activeCharId) {
          await api.post("api/studio/characters/save", {
            ...(state.activeChar || {}),
            id: state.activeCharId,
            sleep_start: sleepStart,
            sleep_end: sleepEnd,
          });
        }
        await saveProactiveConfig();
        showToast("✅ 生物作息节律与就寝时段已成功保存！");
      } catch (err) {
        showToast(`保存失败: ${err.message || err}`, "error");
      }
    };
  }

  async function triggerRealServiceRestart(triggerBtn = null) {
    if (window.__isRestartingService) return;
    window.__isRestartingService = true;

    const headerBtn = document.getElementById("btn-header-restart");
    const targetBtn = triggerBtn || headerBtn;
    const origHtml = targetBtn ? targetBtn.innerHTML : "";
    if (targetBtn) {
      targetBtn.disabled = true;
      targetBtn.classList.add("restarting");
      targetBtn.innerHTML = `<span class="icon">🔄</span> 重启中...`;
    }

    let oldPid = null;
    try {
      showToast("正在重启后端服务进程，请稍候数秒...", "info");
      const res = await api.post("api/studio/service/restart");
      if (res && res.status === "success") {
        oldPid = res.old_pid || null;
      } else {
        throw new Error((res && res.message) || "重启请求被拒绝");
      }
    } catch (e) {
      // 若服务端在返回响应前已开始退出，也继续进入轮询等待重连
      console.warn("Restart request error (may already be restarting):", e);
    }

    // 轮询等待新进程启动就绪（通过 PID 变更或断连后恢复确认是真重启）
    let sawDisconnect = false;
    const maxAttempts = 30;
    for (let i = 0; i < maxAttempts; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const resp = await fetch(`/api/studio/napcat/status?_t=${Date.now()}`, { cache: "no-store" });
        if (resp.ok) {
          const data = await resp.json();
          const newPid = data && data.pid ? data.pid : null;
          if ((oldPid && newPid && newPid !== oldPid) || (sawDisconnect && data && data.status === "success")) {
            showToast("✅ 后端服务已完成重启，正在刷新页面...", "success");
            setTimeout(() => window.location.reload(), 600);
            return;
          }
        } else {
          sawDisconnect = true;
        }
      } catch (_) {
        sawDisconnect = true;
      }
    }

    window.__isRestartingService = false;
    if (targetBtn) {
      targetBtn.disabled = false;
      targetBtn.classList.remove("restarting");
      targetBtn.innerHTML = origHtml;
    }
    showToast("重启等待超时，请检查后台终端窗口是否正常运行后手动刷新页面。", "error");
  }

  const btnHeaderRestart = document.getElementById("btn-header-restart");
  if (btnHeaderRestart) {
    btnHeaderRestart.onclick = () => triggerRealServiceRestart(btnHeaderRestart);
  }

  // 保存情绪配置
  const btnSaveMood = document.getElementById("btn-save-mood");
  if (btnSaveMood) {
    btnSaveMood.onclick = async () => {
      try {
        if (!state.activeCharId) {
          if (state.characters && state.characters.length > 0) {
            state.activeCharId = state.characters[0].id;
          } else {
            showToast("未检测到有效角色，请先创建或选择一个角色！", "warning");
            return;
          }
        }
        if (!state.mood) {
          state.mood = { happy: 50, wronged: 10, tsundere: 30, lazy: 40, touched: 20, shy: 15, alert: 10 };
        }
        state.mood.character_id = state.activeCharId;
        state.mood.step_limit = Number(document.getElementById("slider-step-limit")?.value ?? 20);
        state.mood.deadband = Number(document.getElementById("slider-deadband")?.value ?? 3);
        state.mood.extreme_damping = Number(document.getElementById("slider-extreme-damping")?.value ?? 0.6);
        state.mood.overnight_decay = Number(document.getElementById("slider-overnight-decay")?.value ?? 25) / 100.0;
        const res = await api.post("api/studio/mood/update", state.mood);
        if (res.status === "success") {
          showToast("七维情绪能量与四道闸阻尼配置已保存！");
        } else {
          showToast(res.message || "保存失败", "error");
        }
      } catch (err) {
        console.error("Save mood error:", err);
        showToast(`保存失败: ${err.message || err}`, "error");
      }
    };
  }

  // 台词分类胶囊筛选
  document.querySelectorAll("#lines-category-pills .pill").forEach((pill) => {
    pill.onclick = () => {
      document.querySelectorAll("#lines-category-pills .pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.currentLineCategory = pill.dataset.cat;
      loadLines();
    };
  });

  // 批量导入弹窗分类下拉切换
  const batchCatSelect = document.getElementById("batch-line-cat");
  const batchCustomWrap = document.getElementById("batch-line-cat-custom-wrap");
  if (batchCatSelect && batchCustomWrap) {
    batchCatSelect.onchange = () => {
      batchCustomWrap.style.display = batchCatSelect.value === "custom" ? "block" : "none";
      if (batchCatSelect.value === "custom") {
        document.getElementById("batch-line-cat-custom")?.focus();
      }
    };
  }

  // 单条添加弹窗分类下拉切换
  const singleCatSelect = document.getElementById("single-line-cat");
  const singleCustomWrap = document.getElementById("single-line-cat-custom-wrap");
  if (singleCatSelect && singleCustomWrap) {
    singleCatSelect.onchange = () => {
      singleCustomWrap.style.display = singleCatSelect.value === "custom" ? "block" : "none";
      if (singleCatSelect.value === "custom") {
        document.getElementById("single-line-cat-custom")?.focus();
      }
    };
  }

  // 批量多行台词导入 (支持智能净化剧情说话人前缀与自定义分类)
  const btnBatchLines = document.getElementById("btn-batch-add-lines");
  if (btnBatchLines) {
    btnBatchLines.onclick = () => {
      const bCat = document.getElementById("batch-line-cat");
      if (bCat) bCat.value = "story";
      if (batchCustomWrap) batchCustomWrap.style.display = "none";
      const bArea = document.getElementById("batch-lines-textarea");
      if (bArea) bArea.value = "";
      openModal("modal-batch-lines");
    };
  }

  const btnSubmitBatch = document.getElementById("btn-submit-batch-lines");
  if (btnSubmitBatch) {
    btnSubmitBatch.onclick = async () => {
      let text = document.getElementById("batch-lines-textarea")?.value || "";
      let cat = document.getElementById("batch-line-cat")?.value || "story";
      if (cat === "custom") {
        cat = document.getElementById("batch-line-cat-custom")?.value.trim() || "story";
      }
      if (!text.trim()) {
        showToast("请粘贴至少一行台词", "error");
        return;
      }

    const cleanPrefix = document.getElementById("batch-clean-prefix")?.checked ?? true;
    if (cleanPrefix) {
      // 智能净化剧情前缀：去除开头的 "祀："、"祀:"、"【祀】"、"祀> " 等说话人标签
      text = text
        .split("\n")
        .map((l) => {
          let line = l.trim();
          line = line.replace(/^[【\[][^】\]]+[】\]][:：\s]*/, "");
          line = line.replace(/^[\u4e00-\u9fa5A-Za-z0-9_]{1,8}[:：]\s*/, "");
          return line.trim();
        })
        .filter(Boolean)
        .join("\n");
    }

    if (!text.trim()) {
      showToast("净化后无有效台词，请检查输入", "error");
      return;
    }

    const res = await api.post("api/studio/lines/batch_add", {
      character_id: state.activeCharId,
      category: cat,
      lines_text: text,
    });
    if (res.status === "success") {
      showToast(`成功批量导入 ${res.imported_count} 条台词！分类：【${cat === 'story' ? '📖 剧情原话' : cat}】`);
      closeModal("modal-batch-lines");
      const bArea = document.getElementById("batch-lines-textarea");
      if (bArea) bArea.value = "";
      loadLines();
    }
  };
}

  // ==========================================
  // TXT 剧情文档批量导入 (支持 ANSI/GBK/UTF-8 自动识别与多文档多分类)
  // ==========================================
  let loadedTxtFiles = [];

  async function readTextFileWithAutoEncoding(file) {
    const buffer = await file.arrayBuffer();
    try {
      const utf8Decoder = new TextDecoder("utf-8", { fatal: true });
      return utf8Decoder.decode(buffer);
    } catch (e) {
      try {
        const gbkDecoder = new TextDecoder("gb18030");
        return gbkDecoder.decode(buffer);
      } catch (e2) {
        return new TextDecoder("utf-8").decode(buffer);
      }
    }
  }

  function parseLinesFromText(text, cleanSpeaker, filterShort) {
    const rawLines = text.split(/\r?\n/);
    const result = [];
    for (let l of rawLines) {
      let line = l.trim();
      if (!line) continue;
      if (cleanSpeaker) {
        line = line.replace(/^[【\[][^】\]]+[】\]][:：\s]*/, "");
        line = line.replace(/^[\u4e00-\u9fa5A-Za-z0-9_]{1,12}[:：]\s*/, "");
        line = line.trim();
      }
      if (!line) continue;
      if (filterShort) {
        const strippedPunct = line.replace(/[^\w\u4e00-\u9fa5]/g, "");
        if (strippedPunct.length <= 1 && line.length <= 2) {
          continue;
        }
      }
      result.push(line);
    }
    return result;
  }

  function updateTxtImportPreview() {
    const useFilenameAsCat = document.getElementById("chk-use-filename-as-cat")?.checked ?? true;
    const cleanSpeaker = document.getElementById("chk-clean-txt-speaker")?.checked ?? true;
    const filterShort = document.getElementById("chk-filter-short-lines")?.checked ?? true;
    let defaultCat = document.getElementById("txt-import-cat")?.value || "story";
    if (defaultCat === "custom") {
      defaultCat = document.getElementById("txt-import-cat-custom")?.value.trim() || "story";
    }

    const pillsWrap = document.getElementById("txt-files-pills");
    const summaryWrap = document.getElementById("txt-files-summary-wrap");
    const countBadge = document.getElementById("txt-files-count-badge");
    const previewWrap = document.getElementById("txt-preview-wrap");
    const previewBox = document.getElementById("txt-preview-box");
    const previewTotalBadge = document.getElementById("txt-preview-total-badge");
    const submitBtn = document.getElementById("btn-submit-txt-import");

    if (!loadedTxtFiles.length) {
      if (summaryWrap) summaryWrap.style.display = "none";
      if (previewWrap) previewWrap.style.display = "none";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "🚀 确认导入 (0 句)";
      }
      return;
    }

    if (summaryWrap) summaryWrap.style.display = "block";
    if (previewWrap) previewWrap.style.display = "block";

    if (pillsWrap) pillsWrap.innerHTML = "";
    let totalValidLines = 0;
    const allParsedItems = [];

    loadedTxtFiles.forEach((f, idx) => {
      const parsed = parseLinesFromText(f.content, cleanSpeaker, filterShort);
      const catName = useFilenameAsCat ? f.name.replace(/\.[^/.]+$/, "") : defaultCat;

      parsed.forEach((line) => {
        allParsedItems.push({ category: catName, content: line });
      });
      totalValidLines += parsed.length;

      if (pillsWrap) {
        const pill = document.createElement("span");
        pill.className = "tag-badge";
        pill.style.cssText = "display:inline-flex; align-items:center; gap:6px; background:rgba(56,189,248,0.12); border:1px solid rgba(56,189,248,0.3); color:var(--text-primary); padding:4px 10px; border-radius:12px; font-size:12px;";
        pill.innerHTML = `<span>📄 <strong>${escapeHtml(f.name)}</strong> <span style="color:var(--accent-cyan); font-weight:600;">(${parsed.length}句)</span></span><span class="tag-remove" style="cursor:pointer; font-weight:bold; color:var(--accent-rose); margin-left:4px;" title="移除该文档">&times;</span>`;
        pill.querySelector(".tag-remove").onclick = () => {
          loadedTxtFiles.splice(idx, 1);
          updateTxtImportPreview();
        };
        pillsWrap.appendChild(pill);
      }
    });

    if (countBadge) countBadge.textContent = `已载入 ${loadedTxtFiles.length} 个文档，总计 ${totalValidLines} 句剧情台词`;
    if (previewTotalBadge) previewTotalBadge.textContent = `共计 ${totalValidLines} 句`;

    if (previewBox) {
      const previewItems = allParsedItems.slice(0, 20);
      if (previewItems.length === 0) {
        previewBox.innerHTML = `<span style="color:var(--text-muted);">暂无有效台词切片</span>`;
      } else {
        previewBox.innerHTML = previewItems
          .map((it, i) => `<div style="margin-bottom:5px; display:flex; gap:8px; align-items:baseline;">
            <span style="color:var(--text-muted); width:26px; text-align:right; flex-shrink:0;">${i + 1}.</span>
            <span style="background:rgba(168,85,247,0.15); color:var(--accent-purple); border-radius:4px; padding:1px 6px; font-size:11px; flex-shrink:0; font-weight:600;">${escapeHtml(it.category)}</span>
            <span style="color:var(--text-primary); word-break:break-all;">${escapeHtml(it.content)}</span>
          </div>`)
          .join("") + (allParsedItems.length > 20 ? `<div style="color:var(--text-muted); font-size:11.5px; margin-top:6px; text-align:center;">... 后面还有 ${allParsedItems.length - 20} 句剧情台词将一同导入 ...</div>` : "");
      }
    }

    if (submitBtn) {
      submitBtn.disabled = totalValidLines === 0;
      submitBtn.textContent = `🚀 确认导入 (共 ${totalValidLines} 句)`;
    }
  }

  async function handleTxtFilesSelect(fileList) {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList).filter((f) => f.name.toLowerCase().endsWith(".txt"));
    if (files.length === 0) {
      showToast("请选择扩展名为 .txt 的文本文件", "error");
      return;
    }

    showToast(`正在解析 ${files.length} 个 TXT 文档...`, "info");
    for (const f of files) {
      try {
        const text = await readTextFileWithAutoEncoding(f);
        const existingIdx = loadedTxtFiles.findIndex((item) => item.name === f.name);
        if (existingIdx >= 0) {
          loadedTxtFiles[existingIdx] = { name: f.name, content: text };
        } else {
          loadedTxtFiles.push({ name: f.name, content: text });
        }
      } catch (err) {
        console.error("读取 TXT 文件失败:", f.name, err);
        showToast(`读取文件 ${f.name} 失败: ${err.message}`, "error");
      }
    }

    updateTxtImportPreview();
  }

  // 绑定打开弹窗按钮
  const btnOpenTxtImport = document.getElementById("btn-open-txt-import-modal");
  if (btnOpenTxtImport) {
    btnOpenTxtImport.onclick = () => {
      openModal("modal-import-txt");
    };
  }

  // 拖拽与文件上传
  const txtDropZone = document.getElementById("txt-drop-zone");
  const inputTxtFiles = document.getElementById("input-txt-files");
  if (txtDropZone && inputTxtFiles) {
    txtDropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      txtDropZone.classList.add("dragover");
    });
    txtDropZone.addEventListener("dragleave", () => {
      txtDropZone.classList.remove("dragover");
    });
    txtDropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      txtDropZone.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files) {
        handleTxtFilesSelect(e.dataTransfer.files);
      }
    });
    inputTxtFiles.addEventListener("change", (e) => {
      if (e.target.files) {
        handleTxtFilesSelect(e.target.files);
        e.target.value = "";
      }
    });
  }

  // 清空已选文件
  const btnClearTxtFiles = document.getElementById("btn-clear-txt-files");
  if (btnClearTxtFiles) {
    btnClearTxtFiles.onclick = () => {
      loadedTxtFiles = [];
      updateTxtImportPreview();
    };
  }

  // 分类下拉变化
  const txtImportCat = document.getElementById("txt-import-cat");
  const txtImportCatCustomWrap = document.getElementById("txt-import-cat-custom-wrap");
  if (txtImportCat && txtImportCatCustomWrap) {
    txtImportCat.onchange = () => {
      txtImportCatCustomWrap.style.display = txtImportCat.value === "custom" ? "block" : "none";
      if (txtImportCat.value === "custom") {
        document.getElementById("txt-import-cat-custom")?.focus();
      }
      updateTxtImportPreview();
    };
  }
  document.getElementById("txt-import-cat-custom")?.addEventListener("input", updateTxtImportPreview);
  document.getElementById("chk-use-filename-as-cat")?.addEventListener("change", updateTxtImportPreview);
  document.getElementById("chk-clean-txt-speaker")?.addEventListener("change", updateTxtImportPreview);
  document.getElementById("chk-filter-short-lines")?.addEventListener("change", updateTxtImportPreview);

  // 确认导入按钮
  const btnSubmitTxtImport = document.getElementById("btn-submit-txt-import");
  if (btnSubmitTxtImport) {
    btnSubmitTxtImport.onclick = async () => {
      if (!state.activeCharId) {
        showToast("请先选择或创建一个角色", "error");
        return;
      }
      const useFilenameAsCat = document.getElementById("chk-use-filename-as-cat")?.checked ?? true;
      const cleanSpeaker = document.getElementById("chk-clean-txt-speaker")?.checked ?? true;
      const filterShort = document.getElementById("chk-filter-short-lines")?.checked ?? true;
      let defaultCat = document.getElementById("txt-import-cat")?.value || "story";
      if (defaultCat === "custom") {
        defaultCat = document.getElementById("txt-import-cat-custom")?.value.trim() || "story";
      }

      const allItems = [];
      loadedTxtFiles.forEach((f) => {
        const parsed = parseLinesFromText(f.content, cleanSpeaker, filterShort);
        const catName = useFilenameAsCat ? f.name.replace(/\.[^/.]+$/, "") : defaultCat;
        parsed.forEach((line) => {
          allItems.push({ category: catName, content: line });
        });
      });

      if (!allItems.length) {
        showToast("解析后无有效台词，请重新选择文件", "error");
        return;
      }

      btnSubmitTxtImport.disabled = true;
      btnSubmitTxtImport.textContent = "⏳ 正在批量写入数据库...";

      try {
        const res = await api.post("api/studio/lines/batch_add", {
          character_id: state.activeCharId,
          items: allItems,
        });
        if (res.status === "success") {
          showToast(`🎉 成功导入 ${res.imported_count} 条剧情台词！`);
          closeModal("modal-import-txt");
          loadedTxtFiles = [];
          updateTxtImportPreview();
          loadLines();
        } else {
          showToast(res.message || "导入失败", "error");
        }
      } catch (err) {
        showToast("导入请求失败: " + err.message, "error");
      } finally {
        btnSubmitTxtImport.disabled = false;
        btnSubmitTxtImport.textContent = "🚀 确认导入 (0 句)";
      }
    };
  }

  // 单条添加台词弹窗
  const btnAddSingleLine = document.getElementById("btn-add-single-line");
  if (btnAddSingleLine) btnAddSingleLine.onclick = openAddSingleLineModal;
  const btnSubmitSingleLine = document.getElementById("btn-submit-single-line");
  if (btnSubmitSingleLine) btnSubmitSingleLine.onclick = submitAddSingleLine;

  // 记忆录入弹窗
  const btnAddMemoryModal = document.getElementById("btn-add-memory-modal");
  if (btnAddMemoryModal) btnAddMemoryModal.onclick = () => openModal("modal-add-memory");
  const btnSubmitMemory = document.getElementById("btn-submit-memory");
  if (btnSubmitMemory) {
    btnSubmitMemory.onclick = async () => {
      const summary = document.getElementById("mem-summary-input")?.value.trim() || "";
      if (!summary) {
        showToast("记忆摘要不能为空", "error");
        return;
      }
      const res = await api.post("api/studio/memories/add", {
        character_id: state.activeCharId,
        user_id: document.getElementById("mem-user-input")?.value.trim() || "default_user",
        summary,
        inner_thought: document.getElementById("mem-thought-input")?.value.trim() || "",
        importance: Number(document.getElementById("mem-importance-input")?.value) || 1.0,
        is_permanent: document.getElementById("mem-permanent-input")?.checked ?? false,
      });
      if (res.status === "success") {
        showToast(`情境记忆已录入${res.has_vector ? "（已生成 1024 维特征向量）" : "（已进入关键词索引）"}！`);
        closeModal("modal-add-memory");
        const sInput = document.getElementById("mem-summary-input");
        if (sInput) sInput.value = "";
        const tInput = document.getElementById("mem-thought-input");
        if (tInput) tInput.value = "";
        loadMemories();
      }
    };
  }

  // 群聊专属绑定弹窗
  const btnAddBindingModal = document.getElementById("btn-add-binding-modal");
  if (btnAddBindingModal) btnAddBindingModal.onclick = () => openModal("modal-add-binding");
  const btnSubmitBinding = document.getElementById("btn-submit-binding");
  if (btnSubmitBinding) {
    btnSubmitBinding.onclick = async () => {
      const sessionId = document.getElementById("bind-session-id")?.value.trim() || "";
      const charId = document.getElementById("bind-char-select")?.value;
      const nickname = document.getElementById("bind-nickname")?.value.trim() || "";
      if (!sessionId) {
        showToast("请输入群号或会话ID", "error");
        return;
      }
      const res = await api.post("api/studio/bindings/save", {
        session_id: sessionId,
        session_type: "group",
        character_id: Number(charId),
        custom_nickname: nickname,
      });
      if (res.status === "success") {
        showToast("群聊专属绑定成功！");
        closeModal("modal-add-binding");
        const bInput = document.getElementById("bind-session-id");
        if (bInput) bInput.value = "";
        loadBindings();
      }
    };
  }

  // 导入酒馆卡弹窗与拖拽
  const btnImportCard = document.getElementById("btn-import-card");
  if (btnImportCard) btnImportCard.onclick = () => openModal("modal-import-card");
  setupCardDragDrop();

  // 在线试机房 (Playground)
  const btnOpenPg = document.getElementById("btn-open-playground");
  if (btnOpenPg) {
    btnOpenPg.onclick = () => {
      document.querySelector('.nav-tab[data-tab="tab-playground"]')?.click();
    };
  }
  const btnPgSend = document.getElementById("btn-playground-send");
  if (btnPgSend) btnPgSend.onclick = runPlaygroundChat;
  const pgInput = document.getElementById("playground-input");
  if (pgInput) {
    pgInput.onkeydown = (e) => {
      if (e.key === "Enter") runPlaygroundChat();
    };
  }

  // 顶栏与档案墙：新建角色
  const btnCreateChar = document.getElementById("btn-create-char");
  if (btnCreateChar) btnCreateChar.onclick = openCreateCharacterModal;
  const btnAddCharWall = document.getElementById("btn-add-char-wall");
  if (btnAddCharWall) btnAddCharWall.onclick = openCreateCharacterModal;
  const btnSubmitCreateChar = document.getElementById("btn-submit-create-char");
  if (btnSubmitCreateChar) btnSubmitCreateChar.onclick = submitCreateCharacter;

  // 确认对话框通用按钮
  const btnConfirmOk = document.getElementById("btn-confirm-dialog-ok");
  if (btnConfirmOk) {
    btnConfirmOk.onclick = () => {
      closeModal("modal-confirm-dialog");
      if (confirmResolve) confirmResolve(true);
    };
  }
  const btnConfirmCancel = document.getElementById("btn-confirm-dialog-cancel");
  if (btnConfirmCancel) {
    btnConfirmCancel.onclick = () => {
      closeModal("modal-confirm-dialog");
      if (confirmResolve) confirmResolve(false);
    };
  }
  const btnConfirmX = document.getElementById("btn-confirm-dialog-x");
  if (btnConfirmX) {
    btnConfirmX.onclick = () => {
      closeModal("modal-confirm-dialog");
      if (confirmResolve) confirmResolve(false);
    };
  }

  // 权限与名单中心事件
  const btnSaveMaster = document.getElementById("btn-save-master-settings");
  if (btnSaveMaster) btnSaveMaster.onclick = () => saveSettings(true);
  const swGroupWl = document.getElementById("switch-group-whitelist");
  if (swGroupWl) swGroupWl.onchange = () => saveSettings(true);
  const btnOpenWl = document.getElementById("btn-open-whitelist-modal");
  if (btnOpenWl) btnOpenWl.onclick = () => openModal("modal-add-whitelist");
  const btnSubmitWl = document.getElementById("btn-submit-whitelist");
  if (btnSubmitWl) btnSubmitWl.onclick = submitAddWhitelist;
  const btnOpenBl = document.getElementById("btn-open-blacklist-modal");
  if (btnOpenBl) btnOpenBl.onclick = () => openModal("modal-add-blacklist");
  const btnSubmitBl = document.getElementById("btn-submit-blacklist");
  if (btnSubmitBl) btnSubmitBl.onclick = submitAddBlacklist;

  // 快捷指令秘籍事件
  const btnRefreshCheat = document.getElementById("btn-refresh-cheatsheet");
  if (btnRefreshCheat) btnRefreshCheat.onclick = loadCheatsheet;
  document.querySelectorAll("#cheatsheet-category-pills .pill").forEach((pill) => {
    pill.onclick = () => {
      document.querySelectorAll("#cheatsheet-category-pills .pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      currentCommandCategory = pill.dataset.cat;
      renderCheatsheet();
    };
  });

  // Ollama 探针与配置开放事件
  const probeBadge = document.getElementById("ollama-probe-badge");
  if (probeBadge) probeBadge.onclick = () => probeOllama(true);
  const btnInspectOllama = document.getElementById("btn-inspect-ollama");
  if (btnInspectOllama) btnInspectOllama.onclick = () => probeOllama(true);
  const btnTestOllamaConfig = document.getElementById("btn-test-ollama-config");
  if (btnTestOllamaConfig) btnTestOllamaConfig.onclick = testOllamaCustomConfig;
  const btnSaveOllamaConfig = document.getElementById("btn-save-ollama-config");
  if (btnSaveOllamaConfig) btnSaveOllamaConfig.onclick = saveOllamaCustomConfig;

  // 避坑铁律事件
  const btnOpenCorr = document.getElementById("btn-open-correction-modal");
  if (btnOpenCorr) btnOpenCorr.onclick = () => openModal("modal-add-correction");
  const btnSubmitCorr = document.getElementById("btn-submit-correction");
  if (btnSubmitCorr) btnSubmitCorr.onclick = submitAddCorrection;

  // 快捷关键词事件
  const btnOpenKw = document.getElementById("btn-open-keyword-modal");
  if (btnOpenKw) btnOpenKw.onclick = () => openKeywordModal(null);
  const btnSubmitKw = document.getElementById("btn-submit-keyword");
  if (btnSubmitKw) btnSubmitKw.onclick = submitAddKeyword;

  // 主动搭讪与节律事件
  const btnSaveProactive = document.getElementById("btn-save-proactive-config");
  if (btnSaveProactive) btnSaveProactive.onclick = saveProactiveConfig;
  const btnTestProactive = document.getElementById("btn-test-proactive-ui");
  if (btnTestProactive) btnTestProactive.onclick = testProactiveMessage;

  // 视觉识图与表情包解析事件
  const visionBadge = document.getElementById("vision-probe-badge");
  if (visionBadge) {
    visionBadge.onclick = () => {
      const emojiTab = document.querySelector('.nav-tab[data-tab="tab-emojis"]');
      if (emojiTab) emojiTab.click();
      document.getElementById("select-vision-enabled")?.scrollIntoView({ behavior: "smooth" });
    };
  }

  const btnDetectVision = document.getElementById("btn-detect-vision-models");
  if (btnDetectVision) btnDetectVision.onclick = detectVisionModels;

  const btnSaveVision = document.getElementById("btn-save-vision-config");
  if (btnSaveVision) btnSaveVision.onclick = saveVisionSettings;

  const modeSelect = document.getElementById("select-vision-mode");
  if (modeSelect) {
    modeSelect.onchange = (e) => toggleCloudVisionSection(e.target.value);
  }

  const btnCopyPull = document.getElementById("btn-copy-pull-cmd");
  if (btnCopyPull) {
    btnCopyPull.onclick = () => copyCommandExample("ollama run qwen2.5-vl:7b");
  }

  // 测试识图弹窗事件
  const btnOpenVisionTest = document.getElementById("btn-open-vision-test");
  if (btnOpenVisionTest) {
    btnOpenVisionTest.onclick = () => {
      currentTestVisionBase64 = "";
      const previewBox = document.getElementById("vision-test-preview-box");
      const uploadPrompt = document.getElementById("vision-test-upload-prompt");
      const resultBox = document.getElementById("vision-test-result-box");
      const runBtn = document.getElementById("btn-run-vision-test");
      if (previewBox) previewBox.style.display = "none";
      if (uploadPrompt) uploadPrompt.style.display = "block";
      if (resultBox) resultBox.style.display = "none";
      if (runBtn) {
        runBtn.disabled = true;
        runBtn.textContent = "🚀 开始测试解析";
      }
      openModal("modal-test-vision");
    };
  }

  const dropzone = document.getElementById("vision-test-dropzone");
  const fileInput = document.getElementById("vision-test-file-input");
  if (dropzone && fileInput) {
    dropzone.onclick = () => fileInput.click();
    fileInput.onchange = (e) => {
      const file = e.target.files[0];
      if (file) handleTestImageFile(file);
    };
    dropzone.ondragover = (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "var(--accent-emerald)";
    };
    dropzone.ondragleave = (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "var(--accent-cyan)";
    };
    dropzone.ondrop = (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "var(--accent-cyan)";
      const file = e.dataTransfer.files[0];
      if (file) handleTestImageFile(file);
    };
  }

  const btnRunVisionTest = document.getElementById("btn-run-vision-test");
  if (btnRunVisionTest) {
    btnRunVisionTest.onclick = runVisionTest;
  }

  // --- 表情包批量上传与标注弹窗交互 ---
  let selectedEmojiFiles = [];

  function updateEmojiFilePreviews() {
    const previewContainer = document.getElementById("emoji-previews-container");
    const previewGrid = document.getElementById("emoji-preview-grid");
    const countEl = document.getElementById("emoji-file-count");
    const submitBtn = document.getElementById("btn-submit-upload-emoji");

    if (!previewContainer || !previewGrid || !submitBtn) return;

    if (selectedEmojiFiles.length === 0) {
      previewContainer.style.display = "none";
      previewGrid.innerHTML = "";
      if (countEl) countEl.textContent = "0";
      submitBtn.disabled = true;
      return;
    }

    previewContainer.style.display = "block";
    if (countEl) countEl.textContent = selectedEmojiFiles.length;
    submitBtn.disabled = false;
    previewGrid.innerHTML = "";

    selectedEmojiFiles.forEach((file, idx) => {
      const card = document.createElement("div");
      card.style.position = "relative";
      card.style.width = "76px";
      card.style.height = "76px";
      card.style.borderRadius = "6px";
      card.style.overflow = "hidden";
      card.style.background = "rgba(0,0,0,0.3)";
      card.style.border = "1px solid rgba(255,255,255,0.1)";

      const img = document.createElement("img");
      img.src = URL.createObjectURL(file);
      img.style.width = "100%";
      img.style.height = "100%";
      img.style.objectFit = "cover";

      const delBtn = document.createElement("button");
      delBtn.innerHTML = "&times;";
      delBtn.type = "button";
      delBtn.style.position = "absolute";
      delBtn.style.top = "2px";
      delBtn.style.right = "2px";
      delBtn.style.background = "rgba(0,0,0,0.7)";
      delBtn.style.color = "#fff";
      delBtn.style.border = "none";
      delBtn.style.borderRadius = "50%";
      delBtn.style.width = "18px";
      delBtn.style.height = "18px";
      delBtn.style.fontSize = "12px";
      delBtn.style.lineHeight = "16px";
      delBtn.style.cursor = "pointer";
      delBtn.onclick = (e) => {
        e.stopPropagation();
        selectedEmojiFiles.splice(idx, 1);
        updateEmojiFilePreviews();
      };

      card.appendChild(img);
      card.appendChild(delBtn);
      previewGrid.appendChild(card);
    });
  }

  function addEmojiFiles(fileList) {
    if (!fileList || fileList.length === 0) return;
    let added = 0;
    for (let i = 0; i < fileList.length; i++) {
      const f = fileList[i];
      if (f.type.startsWith("image/") || /\.(gif|png|jpe?g|webp)$/i.test(f.name)) {
        selectedEmojiFiles.push(f);
        added++;
      }
    }
    if (added > 0) {
      updateEmojiFilePreviews();
      openModal("modal-upload-emoji");
    } else {
      showToast("未检测到有效图片文件 (支持 GIF 动图 / PNG / JPG / WebP)", "warning");
    }
  }

  // 1. 顶栏按钮：打开批量上传弹窗
  const btnOpenEmojiModal = document.getElementById("btn-upload-emoji-modal");
  if (btnOpenEmojiModal) {
    btnOpenEmojiModal.onclick = () => {
      selectedEmojiFiles = [];
      updateEmojiFilePreviews();
      const statusEl = document.getElementById("emoji-upload-status");
      if (statusEl) statusEl.style.display = "none";
      openModal("modal-upload-emoji");
    };
  }

  // 2. Tab 4 页面常驻横幅拖拽与选择
  const tabEmojiDropzone = document.getElementById("tab-emojis-banner-dropzone");
  const tabEmojiInput = document.getElementById("input-tab-emojis-file");
  const btnTabBrowse = document.getElementById("btn-tab-browse-files");

  if (tabEmojiDropzone && tabEmojiInput) {
    tabEmojiDropzone.onclick = () => tabEmojiInput.click();
    if (btnTabBrowse) {
      btnTabBrowse.onclick = (e) => {
        e.stopPropagation();
        tabEmojiInput.click();
      };
    }
    tabEmojiInput.onclick = (e) => e.stopPropagation();
    tabEmojiInput.onchange = (e) => {
      if (e.target.files && e.target.files.length > 0) {
        addEmojiFiles(e.target.files);
      }
      tabEmojiInput.value = "";
    };

    tabEmojiDropzone.ondragover = (e) => {
      e.preventDefault();
      e.stopPropagation();
      tabEmojiDropzone.style.borderColor = "var(--accent-cyan)";
      tabEmojiDropzone.style.background = "rgba(56, 189, 248, 0.12)";
    };
    tabEmojiDropzone.ondragleave = (e) => {
      e.preventDefault();
      e.stopPropagation();
      tabEmojiDropzone.style.borderColor = "rgba(59, 130, 246, 0.45)";
      tabEmojiDropzone.style.background = "rgba(59, 130, 246, 0.03)";
    };
    tabEmojiDropzone.ondrop = (e) => {
      e.preventDefault();
      e.stopPropagation();
      tabEmojiDropzone.style.borderColor = "rgba(59, 130, 246, 0.45)";
      tabEmojiDropzone.style.background = "rgba(59, 130, 246, 0.03)";
      if (e.dataTransfer?.files) {
        addEmojiFiles(e.dataTransfer.files);
      }
    };
  }

  // 3. Tab 4 页面全景拖拽容错监听 (在表情包页面任何地方松开文件都能触发)
  const tabEmojisPane = document.getElementById("tab-emojis");
  if (tabEmojisPane) {
    tabEmojisPane.ondragover = (e) => {
      e.preventDefault();
    };
    tabEmojisPane.ondrop = (e) => {
      e.preventDefault();
      if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
        addEmojiFiles(e.dataTransfer.files);
      }
    };
  }

  // 4. 弹窗内的点击与拖拽上传区
  const emojiDropzone = document.getElementById("emoji-dropzone");
  const emojiFileInput = document.getElementById("input-emoji-files");
  const btnBrowseInner = document.getElementById("btn-browse-emoji-inner");

  if (emojiDropzone && emojiFileInput) {
    emojiDropzone.onclick = () => emojiFileInput.click();
    if (btnBrowseInner) {
      btnBrowseInner.onclick = (e) => {
        e.stopPropagation();
        emojiFileInput.click();
      };
    }
    emojiFileInput.onclick = (e) => e.stopPropagation();
    emojiFileInput.onchange = (e) => {
      if (e.target.files && e.target.files.length > 0) {
        addEmojiFiles(e.target.files);
      }
      emojiFileInput.value = "";
    };

    emojiDropzone.ondragover = (e) => {
      e.preventDefault();
      e.stopPropagation();
      emojiDropzone.style.borderColor = "var(--accent-cyan)";
      emojiDropzone.style.background = "rgba(56, 189, 248, 0.12)";
    };
    emojiDropzone.ondragleave = (e) => {
      e.preventDefault();
      e.stopPropagation();
      emojiDropzone.style.borderColor = "rgba(59, 130, 246, 0.4)";
      emojiDropzone.style.background = "rgba(59, 130, 246, 0.04)";
    };
    emojiDropzone.ondrop = (e) => {
      e.preventDefault();
      e.stopPropagation();
      emojiDropzone.style.borderColor = "rgba(59, 130, 246, 0.4)";
      emojiDropzone.style.background = "rgba(59, 130, 246, 0.04)";
      if (e.dataTransfer?.files) {
        addEmojiFiles(e.dataTransfer.files);
      }
    };
  }

  const btnClearEmojiFiles = document.getElementById("btn-clear-emoji-files");
  if (btnClearEmojiFiles) {
    btnClearEmojiFiles.onclick = () => {
      selectedEmojiFiles = [];
      updateEmojiFilePreviews();
    };
  }

  const btnSubmitEmoji = document.getElementById("btn-submit-upload-emoji");
  if (btnSubmitEmoji) {
    btnSubmitEmoji.onclick = async () => {
      if (!state.activeCharId) {
        showToast("请先在顶栏选择一个有效角色！", "warning");
        return;
      }
      if (selectedEmojiFiles.length === 0) {
        showToast("请先选择或拖拽表情包图片！", "warning");
        return;
      }

      const moodTag = document.getElementById("select-emoji-mood")?.value || "neutral";
      const rawKws = document.getElementById("input-emoji-keywords")?.value || "";
      const kws = rawKws.replace(/，/g, ",").split(",").map(k => k.trim()).filter(Boolean);
      const kwsJson = JSON.stringify(kws);

      const statusEl = document.getElementById("emoji-upload-status");
      btnSubmitEmoji.disabled = true;
      if (statusEl) {
        statusEl.style.display = "block";
        statusEl.textContent = `⏳ 正在批量上传 (0/${selectedEmojiFiles.length})...`;
      }

      let successCount = 0;
      let failCount = 0;

      for (let i = 0; i < selectedEmojiFiles.length; i++) {
        const file = selectedEmojiFiles[i];
        if (statusEl) {
          statusEl.textContent = `⏳ 正在上传 (${i + 1}/${selectedEmojiFiles.length}): ${file.name}...`;
        }
        try {
          const res = await api.uploadFile("api/studio/emojis/upload", file, {
            character_id: state.activeCharId,
            mood_tag: moodTag,
            trigger_keywords: kwsJson,
          });
          if (res && res.status === "success") {
            successCount++;
          } else {
            failCount++;
          }
        } catch (err) {
          console.error("Upload emoji error:", err);
          failCount++;
        }
      }

      btnSubmitEmoji.disabled = false;
      if (statusEl) statusEl.style.display = "none";

      if (successCount > 0) {
        showToast(`✅ 成功上传 ${successCount} 张表情包${failCount > 0 ? ` (失败 ${failCount} 张)` : ""}！`);
        await loadEmojis();
        closeModal("modal-upload-emoji");
      } else {
        showToast("表情包上传失败，请查看控制台日志！", "error");
      }
    };
  }

  // 模态框统一退出绑定
  [
    "modal-import-card",
    "modal-batch-lines",
    "modal-import-txt",
    "modal-add-memory",
    "modal-add-binding",
    "modal-create-character",
    "modal-add-single-line",
    "modal-confirm-dialog",
    "modal-add-whitelist",
    "modal-add-blacklist",
    "modal-add-correction",
    "modal-add-keyword",
    "modal-test-vision",
    "modal-upload-emoji",
    "modal-test-emoji-gen",
  ].forEach(setupModal);

  initEmojiGenHandlers();
}

// ==========================================
// 表情包 AI 动态生图配置与测试交互
// ==========================================
async function loadEmojiGenConfig() {
  try {
    const res = await api.get("api/studio/emojis/ai_config");
    if (res && res.config) {
      const c = res.config;
      const elEnabled = document.getElementById("input-emoji-gen-enabled");
      const elApiBase = document.getElementById("input-emoji-gen-api-base");
      const elApiKey = document.getElementById("input-emoji-gen-api-key");
      const elModel = document.getElementById("input-emoji-gen-model");
      const elCooldown = document.getElementById("input-emoji-gen-cooldown-rounds");
      const elPrefix = document.getElementById("input-emoji-gen-prompt-prefix");
      const elSuffix = document.getElementById("input-emoji-gen-prompt-suffix");

      if (elEnabled) elEnabled.checked = c.enabled !== false;
      if (elApiBase) elApiBase.value = c.api_base || "https://api.siliconflow.cn/v1";
      if (elApiKey) elApiKey.value = c.api_key || "";
      if (elModel) elModel.value = c.model || "black-forest-labs/FLUX.1-schnell";
      if (elCooldown) elCooldown.value = c.cooldown_rounds ?? c.repeat_threshold ?? 5;
      if (elPrefix) elPrefix.value = c.prompt_prefix || "";
      if (elSuffix) elSuffix.value = c.prompt_suffix || "";
    }
  } catch (err) {
    console.warn("加载表情包生图配置失败:", err);
  }
}

function initEmojiGenHandlers() {
  const btnSave = document.getElementById("btn-save-emoji-gen");
  if (btnSave) {
    btnSave.onclick = async () => {
      const payload = {
        enabled: document.getElementById("input-emoji-gen-enabled")?.checked ?? true,
        api_base: document.getElementById("input-emoji-gen-api-base")?.value || "https://api.siliconflow.cn/v1",
        api_key: document.getElementById("input-emoji-gen-api-key")?.value || "",
        model: document.getElementById("input-emoji-gen-model")?.value || "black-forest-labs/FLUX.1-schnell",
        cooldown_rounds: parseInt(document.getElementById("input-emoji-gen-cooldown-rounds")?.value || "5", 10),
        repeat_threshold: parseInt(document.getElementById("input-emoji-gen-cooldown-rounds")?.value || "5", 10),
        prompt_prefix: document.getElementById("input-emoji-gen-prompt-prefix")?.value || "",
        prompt_suffix: document.getElementById("input-emoji-gen-prompt-suffix")?.value || "",
      };
      try {
        btnSave.disabled = true;
        btnSave.textContent = "⏳ 保存中...";
        const res = await api.post("api/studio/emojis/ai_config", payload);
        if (res && res.status === "success") {
          showToast(res.message || "已成功保存表情包生图配置！");
        } else {
          showToast(res?.message || "保存配置失败", "error");
        }
      } catch (e) {
        showToast("保存配置发生异常: " + e.message, "error");
      } finally {
        btnSave.disabled = false;
        btnSave.textContent = "💾 保存生图配置";
      }
    };
  }

  const btnOpenTest = document.getElementById("btn-open-test-emoji-gen");
  if (btnOpenTest) {
    btnOpenTest.onclick = () => {
      const charNameInput = document.getElementById("test-gen-char-name");
      if (charNameInput) {
        charNameInput.value = state.activeChar?.name || "当前角色";
      }
      const resBox = document.getElementById("test-gen-result-box");
      if (resBox) resBox.style.display = "none";
      const img = document.getElementById("test-gen-img");
      if (img) img.style.display = "none";
      const hint = document.getElementById("test-gen-hint");
      if (hint) hint.style.display = "none";
      openModal("modal-test-emoji-gen");
    };
  }

  const btnSubmitTest = document.getElementById("btn-submit-test-emoji-gen");
  if (btnSubmitTest) {
    btnSubmitTest.onclick = async () => {
      const mood = document.getElementById("test-gen-mood")?.value || "happy";
      const dialogue = document.getElementById("test-gen-dialogue")?.value || "";
      const customPrompt = document.getElementById("test-gen-custom-prompt")?.value || "";

      const resBox = document.getElementById("test-gen-result-box");
      const statusEl = document.getElementById("test-gen-status");
      const imgEl = document.getElementById("test-gen-img");
      const hintEl = document.getElementById("test-gen-hint");

      if (resBox) resBox.style.display = "block";
      if (statusEl) {
        statusEl.style.display = "block";
        statusEl.style.color = "var(--accent-cyan)";
        statusEl.textContent = "⏳ 正在调用生图模型绘制中（通常约需 5~15 秒），请稍候...";
      }
      if (imgEl) imgEl.style.display = "none";
      if (hintEl) hintEl.style.display = "none";

      btnSubmitTest.disabled = true;
      btnSubmitTest.textContent = "🎨 正在生成...";

      try {
        const payload = {
          character_id: state.activeCharId || 2,
          mood_tag: mood,
          dialogue: dialogue,
          prompt: customPrompt || undefined,
        };
        const res = await api.post("api/studio/emojis/generate", payload);
        if (res && res.status === "success" && res.emoji) {
          if (statusEl) statusEl.style.display = "none";
          if (imgEl) {
            imgEl.src = res.emoji.file_path;
            imgEl.style.display = "block";
          }
          if (hintEl) hintEl.style.display = "block";
          showToast("✨ 表情包生成成功并已自动加入表情包库！");
          await loadEmojis();
        } else {
          throw new Error(res?.detail || res?.message || "生图接口返回错误");
        }
      } catch (err) {
        if (statusEl) {
          statusEl.style.display = "block";
          statusEl.style.color = "var(--accent-rose)";
          statusEl.textContent = `❌ 生成失败: ${err.message}`;
        }
        showToast("生成失败: " + err.message, "error");
      } finally {
        btnSubmitTest.disabled = false;
        btnSubmitTest.textContent = "🎨 立即生成";
      }
    };
  }
}

function handleTestImageFile(file) {
  if (!file.type.startsWith("image/")) {
    showToast("请选择有效的图片文件！", "error");
    return;
  }
  const reader = new FileReader();
  reader.onload = (e) => {
    const rawData = e.target.result;
    if (rawData.includes(",")) {
      currentTestVisionBase64 = rawData.split(",")[1];
    } else {
      currentTestVisionBase64 = rawData;
    }
    const previewImg = document.getElementById("vision-test-preview-img");
    const previewBox = document.getElementById("vision-test-preview-box");
    const uploadPrompt = document.getElementById("vision-test-upload-prompt");
    const imgInfo = document.getElementById("vision-test-img-info");
    const runBtn = document.getElementById("btn-run-vision-test");

    if (previewImg) previewImg.src = rawData;
    if (previewBox) previewBox.style.display = "block";
    if (uploadPrompt) uploadPrompt.style.display = "none";
    if (imgInfo) imgInfo.textContent = `${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
    if (runBtn) {
      runBtn.disabled = false;
      runBtn.textContent = "🚀 开始测试解析";
    }
  };
  reader.readAsDataURL(file);
}

async function runVisionTest() {
  if (!currentTestVisionBase64) {
    showToast("请先上传或选择一张测试图片！", "warning");
    return;
  }
  const runBtn = document.getElementById("btn-run-vision-test");
  const resultBox = document.getElementById("vision-test-result-box");
  const resultText = document.getElementById("vision-test-result-text");

  if (runBtn) {
    runBtn.disabled = true;
    runBtn.textContent = "⏳ 正在识别解析中...";
  }

  try {
    const res = await api.post("api/studio/vision/test", { base64: currentTestVisionBase64 });
    if (res && res.status === "success") {
      showToast("识图解析成功！");
      if (resultBox) resultBox.style.display = "block";
      if (resultText) resultText.textContent = res.description;
    } else {
      showToast(res.message || "识图解析失败", "error");
      if (resultBox) resultBox.style.display = "block";
      if (resultText) resultText.innerHTML = `<span style="color:var(--accent-rose)">${escapeHtml(res.message || "未能识别")}</span>`;
    }
  } catch (e) {
    showToast(`识图失败: ${e.message || e}`, "error");
  } finally {
    if (runBtn) {
      runBtn.disabled = false;
      runBtn.textContent = "🚀 重新测试解析";
    }
  }
}

// --- Ollama 自定义配置与探针 ---
async function testOllamaCustomConfig() {
  const host = document.getElementById("input-ollama-host")?.value?.trim() || "http://localhost:11434";
  const model = document.getElementById("input-embedding-model")?.value?.trim() || "bge-m3:latest";
  showToast("正在测试 Ollama 连通性...", "info");
  try {
    const res = await api.post("api/studio/ollama/status", { host, model });
    if (res.available && res.has_model) {
      showToast(`测试成功！Ollama 正常连通，模型 ${model} 实测维度 ${res.dimension || 1024} 维！`);
    } else if (res.available) {
      showToast(`Ollama 在线，但未检测到模型 ${model}。已安装: ${(res.models || []).join(', ') || '无'}`, "warning");
    } else {
      showToast(`连通失败: ${res.message || '无法连接'}`, "error");
    }
    probeOllama();
  } catch (e) {
    showToast(`连通测试失败: ${e.message || e}`, "error");
  }
}

async function saveOllamaCustomConfig() {
  const host = document.getElementById("input-ollama-host")?.value?.trim() || "http://localhost:11434";
  const embeddingModel = document.getElementById("input-embedding-model")?.value?.trim() || "bge-m3:latest";
  const chatModel = document.getElementById("input-chat-model")?.value?.trim() || "deepseek-r1:8b";
  if (!host) {
    showToast("Ollama 服务地址不能为空", "error");
    return;
  }
  if (!embeddingModel) {
    showToast("Embedding 向量模型不能为空", "error");
    return;
  }
  try {
    const res = await api.post("api/studio/ollama/save", {
      host,
      embedding_model: embeddingModel,
      chat_model: chatModel
    });
    if (res.status === "success") {
      showToast("✅ Ollama 语义向量引擎配置已成功保存！");
      await probeOllama(true);
    } else {
      showToast(res.message || "保存失败", "error");
    }
  } catch (e) {
    showToast(`保存失败: ${e.message || e}`, "error");
  }
}

// --- 视觉识图与表情包解析引擎逻辑 (Vision & Meme Interpreter) ---
let cachedVisionSettings = null;
let currentTestVisionBase64 = "";

async function loadVisionSettings() {
  try {
    const res = await api.get("api/studio/vision/settings");
    if (res && res.status === "success") {
      cachedVisionSettings = res.settings;
      renderVisionSettings(res);
    }
  } catch (e) {
    console.error("loadVisionSettings error:", e);
  }
}

function renderVisionSettings(data) {
  const settings = data.settings || {};
  const installedModels = data.installed_vision_models || [];

  const enabledSelect = document.getElementById("select-vision-enabled");
  if (enabledSelect) enabledSelect.value = settings.enabled ? "1" : "0";

  const modeSelect = document.getElementById("select-vision-mode");
  if (modeSelect) modeSelect.value = settings.mode || "auto";

  const ollamaModelInput = document.getElementById("input-vision-ollama-model");
  if (ollamaModelInput) {
    ollamaModelInput.value = settings.ollama_model || (installedModels.length ? installedModels[0] : "");
  }

  const apiBaseInput = document.getElementById("input-vision-api-base");
  if (apiBaseInput) apiBaseInput.value = settings.api_base || "https://api.siliconflow.cn/v1";

  const apiKeyInput = document.getElementById("input-vision-api-key");
  if (apiKeyInput) apiKeyInput.value = settings.api_key || "";

  const apiModelInput = document.getElementById("input-vision-api-model");
  if (apiModelInput) apiModelInput.value = settings.api_model || "Qwen/Qwen2.5-VL-72B-Instruct";

  const promptInput = document.getElementById("input-vision-prompt");
  if (promptInput) promptInput.value = settings.prompt || "";

  // 刷新 datalist
  const datalist = document.getElementById("datalist-vision-models");
  if (datalist && installedModels.length) {
    datalist.innerHTML = "";
    installedModels.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      datalist.appendChild(opt);
    });
  }

  // 切换云端 API 显示区域
  toggleCloudVisionSection(settings.mode || "auto");

  // 更新顶栏探针徽章状态
  updateVisionBadge(settings, installedModels);
}

function toggleCloudVisionSection(mode) {
  const section = document.getElementById("section-cloud-vision-api");
  if (!section) return;
  if (mode === "api" || mode === "auto") {
    section.style.display = "flex";
  } else {
    section.style.display = "none";
  }
}

function updateVisionBadge(settings, installedModels) {
  const badgeDot = document.getElementById("vision-badge-dot");
  const badgeText = document.getElementById("vision-badge-text");
  const statusText = document.getElementById("vision-live-status-text");

  const isEnabled = settings.enabled;
  const hasLocal = installedModels && installedModels.length > 0;
  const hasCloudKey = Boolean(settings.api_key && settings.api_key.trim());

  if (!isEnabled) {
    if (badgeDot) badgeDot.className = "badge-dot dot-gray";
    if (badgeText) badgeText.textContent = "已关闭";
    if (statusText) statusText.innerHTML = "⚪ 表情包视觉识图功能已关闭。";
    return;
  }

  if (hasLocal) {
    if (badgeDot) badgeDot.className = "badge-dot dot-green";
    if (badgeText) badgeText.textContent = "本地就绪";
    if (statusText) {
      statusText.innerHTML = `🟢 视觉引擎已就绪：本地 Ollama [${installedModels.join(", ")}]，表情包秒级解析。`;
    }
  } else if (hasCloudKey) {
    if (badgeDot) badgeDot.className = "badge-dot dot-green";
    if (badgeText) badgeText.textContent = "云端就绪";
    if (statusText) {
      statusText.innerHTML = `🟢 视觉引擎已就绪：云端 API (${escapeHtml(settings.api_model || "Qwen2.5-VL")})。`;
    }
  } else {
    if (badgeDot) badgeDot.className = "badge-dot dot-yellow";
    if (badgeText) badgeText.textContent = "待装模型";
    if (statusText) {
      statusText.innerHTML = `🟡 未检测到本地视觉模型。推荐在电脑终端运行: <code style="color:var(--accent-cyan);cursor:pointer;" onclick="copyCommandExample('ollama run qwen2.5-vl:7b')">ollama run qwen2.5-vl:7b</code> 或配置下方云端 API。`;
    }
  }
}

async function saveVisionSettings() {
  try {
    const data = {
      enabled: document.getElementById("select-vision-enabled")?.value === "1",
      mode: document.getElementById("select-vision-mode")?.value || "auto",
      ollama_model: document.getElementById("input-vision-ollama-model")?.value || "",
      api_base: document.getElementById("input-vision-api-base")?.value || "",
      api_key: document.getElementById("input-vision-api-key")?.value || "",
      api_model: document.getElementById("input-vision-api-model")?.value || "",
      prompt: document.getElementById("input-vision-prompt")?.value || "",
    };

    const res = await api.post("api/studio/vision/settings", data);
    if (res && res.status === "success") {
      showToast("多模态视觉识图配置已成功保存！");
      await loadVisionSettings();
    } else {
      showToast(res.message || "保存失败", "error");
    }
  } catch (e) {
    showToast(`保存失败: ${e.message || e}`, "error");
  }
}

async function detectVisionModels() {
  try {
    showToast("正在探测本地 Ollama 视觉模型...");
    const res = await api.get("api/studio/vision/detect");
    if (res && res.status === "success") {
      if (res.has_vision_model) {
        showToast(`检测到 ${res.vision_models.length} 个视觉模型: ${res.vision_models.join(", ")}`);
      } else {
        showToast("本地未安装视觉模型，推荐运行: ollama run qwen2.5-vl:7b", "warning");
      }
      await loadVisionSettings();
    }
  } catch (e) {
    showToast(`探测失败: ${e.message || e}`, "error");
  }
}

// --- 避坑铁律知识库 ---
async function loadCorrections() {
  const tbody = document.getElementById("corrections-tbody");
  if (!tbody) return;
  try {
    const list = await api.get("api/studio/corrections", { character_id: state.activeCharId || 0 });
    state.corrections = Array.isArray(list) ? list : [];
    renderCorrections();
  } catch (e) {
    console.error("loadCorrections error:", e);
  }
}

function renderCorrections() {
  const tbody = document.getElementById("corrections-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (!state.corrections || state.corrections.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-hint" style="text-align:center;padding:24px">暂无避坑铁律。可在 QQ 聊天中发送 <code style="color:var(--accent-cyan)">#纠正 &lt;意见&gt;</code> 或点击上方按钮录入！</td></tr>`;
    return;
  }
  state.corrections.forEach((c) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><span class="line-id-tag">#${c.id}</span></td>
      <td><span class="line-cat-tag">${escapeHtml(c.scene_trigger || "通用场景")}</span></td>
      <td><strong style="color:var(--accent-rose)">${escapeHtml(c.human_feedback)}</strong>${c.bad_reply ? `<div style="font-size:12px;color:var(--text-muted);margin-top:2px;">典型避坑错误：${escapeHtml(c.bad_reply)}</div>` : ''}</td>
      <td>${c.good_example ? `<span style="color:var(--accent-emerald)">${escapeHtml(c.good_example)}</span>` : '<span style="color:var(--text-muted)">—</span>'}</td>
      <td><span class="tab-count highlight">${c.hit_count || 0} 次</span></td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteCorrection(${c.id})">删除</button></td>
    `;
    tbody.appendChild(tr);
  });
}

window.deleteCorrection = async (id) => {
  const confirmed = await showConfirmModal("🛑 移除避坑铁律", `确定要删除编号为 #${id} 的避坑红线规则吗？`);
  if (!confirmed) return;
  const res = await api.post("api/studio/corrections/delete", { id });
  if (res.status === "success") {
    showToast("避坑铁律已成功删除！");
    loadCorrections();
  } else {
    showToast(res.message || "删除失败", "error");
  }
};

async function submitAddCorrection() {
  const feedback = document.getElementById("corr-human-feedback").value.trim();
  if (!feedback) {
    showToast("请输入具体的纠偏意见 / 红线禁令", "error");
    return;
  }
  const scene = document.getElementById("corr-scene-trigger").value.trim();
  const bad = document.getElementById("corr-bad-reply").value.trim();
  const good = document.getElementById("corr-good-example").value.trim();

  const res = await api.post("api/studio/corrections/add", {
    character_id: state.activeCharId || 0,
    human_feedback: feedback,
    scene_trigger: scene,
    bad_reply: bad,
    good_example: good,
  });

  if (res.status === "success") {
    showToast("已成功录入避坑铁律知识库！");
    closeModal("modal-add-correction");
    document.getElementById("corr-human-feedback").value = "";
    document.getElementById("corr-scene-trigger").value = "";
    document.getElementById("corr-bad-reply").value = "";
    document.getElementById("corr-good-example").value = "";
    loadCorrections();
  } else {
    showToast(res.message || "录入失败", "error");
  }
}

// --- 快捷关键词回复 ---
async function loadKeywords() {
  const tbody = document.getElementById("keywords-tbody");
  if (!tbody) return;
  try {
    const list = await api.get("api/studio/keywords");
    state.keywords = Array.isArray(list) ? list : [];
    renderKeywords();
  } catch (e) {
    console.error("loadKeywords error:", e);
  }
}

function renderKeywords() {
  const tbody = document.getElementById("keywords-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (!state.keywords || state.keywords.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-hint" style="text-align:center;padding:24px">暂无快捷关键词秒回规则，点击右上角「+ 添加关键词规则」添加</td></tr>`;
    return;
  }
  const modeLabels = { exact: "精确匹配", fuzzy: "模糊包含", regex: "正则匹配" };
  state.keywords.forEach((kw) => {
    const responses = Array.isArray(kw.responses) ? kw.responses : [kw.responses];
    const preview = responses.map((r) => `「${escapeHtml(r)}」`).join(" / ");
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong style="color:var(--accent-amber)">${escapeHtml(kw.keyword)}</strong></td>
      <td><span class="line-cat-tag">${modeLabels[kw.match_mode] || kw.match_mode}</span></td>
      <td><div style="max-height:48px;overflow-y:auto;line-height:1.4">${preview}</div></td>
      <td>${kw.enabled ? '<span style="color:var(--accent-emerald)">✓ 启用</span>' : '<span style="color:var(--text-muted)">✕ 禁用</span>'}</td>
      <td>
        <div style="display:flex; gap:6px; flex-wrap:nowrap;">
          <button class="btn btn-secondary btn-sm" onclick="editKeyword(${kw.id})">编辑</button>
          <button class="btn btn-danger btn-sm" onclick="deleteKeyword(${kw.id})">删除</button>
        </div>
      </td>
    `;
    tbody.appendChild(tr);
  });
}

function openKeywordModal(kw = null) {
  state.editingKeywordId = kw ? kw.id : null;
  const titleEl = document.getElementById("modal-keyword-title");
  if (titleEl) {
    titleEl.textContent = kw ? "✏️ 编辑快捷关键词自动回复" : "🔑 添加快捷关键词自动回复";
  }
  const kwInput = document.getElementById("kw-input-keyword");
  const modeInput = document.getElementById("kw-input-mode");
  const respInput = document.getElementById("kw-input-responses");
  const enabledInput = document.getElementById("kw-input-enabled");
  if (kwInput) kwInput.value = kw ? (kw.keyword || "") : "";
  if (modeInput) modeInput.value = kw ? (kw.match_mode || "exact") : "exact";
  if (respInput) {
    const resps = kw ? (Array.isArray(kw.responses) ? kw.responses : [kw.responses]) : [];
    respInput.value = resps.filter(Boolean).join("\n");
  }
  if (enabledInput) enabledInput.checked = kw ? !!kw.enabled : true;
  openModal("modal-add-keyword");
}

window.editKeyword = (id) => {
  const kw = (state.keywords || []).find((item) => item.id === id);
  if (!kw) {
    showToast("未找到该关键词规则", "error");
    return;
  }
  openKeywordModal(kw);
};

window.deleteKeyword = async (id) => {
  const confirmed = await showConfirmModal("🔑 删除关键词规则", `确定要删除该关键词规则吗？`);
  if (!confirmed) return;
  const res = await api.post("api/studio/keywords/delete", { id });
  if (res.status === "success") {
    showToast("关键词规则已删除！");
    loadKeywords();
  } else {
    showToast(res.message || "删除失败", "error");
  }
};

async function submitAddKeyword() {
  const keyword = document.getElementById("kw-input-keyword").value.trim();
  if (!keyword) {
    showToast("请输入触发关键词", "error");
    return;
  }
  const mode = document.getElementById("kw-input-mode").value;
  const responsesText = document.getElementById("kw-input-responses").value.trim();
  if (!responsesText) {
    showToast("请至少输入一条预设回复文案", "error");
    return;
  }
  const responses = responsesText.split("\n").map((s) => s.trim()).filter(Boolean);
  const enabled = document.getElementById("kw-input-enabled").checked;

  const payload = {
    keyword,
    match_mode: mode,
    responses,
    enabled,
  };
  if (state.editingKeywordId) {
    payload.id = state.editingKeywordId;
  }

  const res = await api.post("api/studio/keywords/save", payload);

  if (res.status === "success") {
    showToast(state.editingKeywordId ? "快捷关键词规则已更新！" : "快捷关键词规则已保存！");
    state.editingKeywordId = null;
    closeModal("modal-add-keyword");
    document.getElementById("kw-input-keyword").value = "";
    document.getElementById("kw-input-responses").value = "";
    loadKeywords();
  } else {
    showToast(res.detail || res.message || "保存失败", "error");
  }
}

// --- 主动搭讪与节律控制 ---
async function loadProactiveConfig() {
  try {
    const cfg = await api.get("api/studio/proactive/config");
    state.proactiveConfig = cfg;
    if (cfg) {
      const sw = document.getElementById("switch-proactive-enable");
      if (sw) sw.checked = !!cfg.enabled;
      const inpMax = document.getElementById("input-proactive-max");
      if (inpMax) inpMax.value = cfg.daily_max || 5;
      const inpWait = document.getElementById("input-proactive-wait");
      if (inpWait) inpWait.value = cfg.inactivity_hours || 2.0;
      const inpQStart = document.getElementById("input-proactive-quiet-start");
      if (inpQStart) inpQStart.value = cfg.quiet_start || "23:30";
      const inpQEnd = document.getElementById("input-proactive-quiet-end");
      if (inpQEnd) inpQEnd.value = cfg.quiet_end || "08:00";
    }
  } catch (e) {
    console.error("loadProactiveConfig error:", e);
  }
}

async function saveProactiveConfig() {
  try {
    const enabled = document.getElementById("switch-proactive-enable")?.checked ?? true;
    const daily_max = Number(document.getElementById("input-proactive-max")?.value) || 5;
    const inactivity_hours = Number(document.getElementById("input-proactive-wait")?.value) || 2.0;
    const quiet_start = document.getElementById("input-proactive-quiet-start")?.value || "23:30";
    const quiet_end = document.getElementById("input-proactive-quiet-end")?.value || "08:00";

    const res = await api.post("api/studio/proactive/save", {
      enabled,
      daily_max,
      inactivity_hours,
      quiet_start,
      quiet_end,
    });

    if (res.status === "success") {
      showToast("✅ 主动搭讪节律配置已成功保存！");
    } else {
      showToast(res.message || "保存失败", "error");
    }
  } catch (e) {
    showToast(`保存失败: ${e.message || e}`, "error");
  }
}

async function testProactiveMessage() {
  showToast("正在模拟生成主动搭讪文案...", "info");
  try {
    const res = await api.post("api/studio/proactive/test");
    if (res.status === "success") {
      showToast(`🎲 搭讪模拟: 「${res.sample_message}」`, "success");
    }
  } catch (e) {
    showToast(`测试失败: ${e.message || e}`, "error");
  }
}

// --- 酒馆卡拖拽处理 ---
function setupCardDragDrop() {
  const dropZone = document.getElementById("drop-zone-card");
  const fileInput = document.getElementById("file-card-input");

  dropZone.ondragover = (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  };
  dropZone.ondragleave = () => dropZone.classList.remove("dragover");
  dropZone.ondrop = async (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    const file = e.dataTransfer.files[0];
    if (file) handleCardFile(file);
  };
  fileInput.onchange = (e) => {
    const file = e.target.files[0];
    if (file) handleCardFile(file);
  };
}

async function handleCardFile(file) {
  showToast("正在解析酒馆角色卡...", "info");
  const res = await api.uploadFile("api/studio/card/import", file);
  if (res.status === "success" && res.character) {
    const char = res.character;
    closeModal("modal-import-card");
    showToast(res.message);

    // 填入人设界面并自动保存
    const saveRes = await api.post("api/studio/characters/save", char);
    if (saveRes.status === "success") {
      await loadCharacters();
      selectCharacter(saveRes.id);
      document.querySelector('.nav-tab[data-tab="tab-persona"]').click();
      showToast(`已成功录入新角色【${char.name}】！`);
    }
  } else {
    showToast(res.message || "解析酒馆角色卡失败", "error");
  }
}

// --- 试机房试聊透视 ---
async function runPlaygroundChat() {
  const input = document.getElementById("playground-input");
  const msg = input.value.trim();
  if (!msg || !state.activeCharId) return;
  input.value = "";

  const container = document.getElementById("playground-messages");
  // 插入用户气泡
  const userBubble = document.createElement("div");
  userBubble.className = "msg-bubble msg-user";
  userBubble.textContent = msg;
  container.appendChild(userBubble);
  container.scrollTop = container.scrollHeight;

  // 插入加载等待气泡
  const botBubble = document.createElement("div");
  botBubble.className = "msg-bubble msg-bot";
  botBubble.innerHTML = `<div class="bubble-sender">${state.activeChar?.name || "角色"}</div><div class="bubble-content" style="color:var(--text-muted)">💭 思考中 (打字机拟人模拟)...</div>`;
  container.appendChild(botBubble);
  container.scrollTop = container.scrollHeight;

  const res = await api.post("api/studio/playground/chat", {
    character_id: state.activeCharId,
    message: msg,
    user_id: "playground_user",
  });

  if (res.status === "success") {
    // 模拟拟人打字延迟后更新气泡
    const delay = res.simulated_delay_ms || 400;
    setTimeout(() => {
      botBubble.querySelector(".bubble-content").textContent = res.reply;
      container.scrollTop = container.scrollHeight;
    }, Math.min(delay, 1200));

    // 右侧透视仪实时渲染
    document.getElementById("inspect-typing-delay").textContent = `${delay} ms`;
    document.getElementById("inspect-thought").textContent = res.inner_thought || "*(无心理活动)*";

    const memBox = document.getElementById("inspect-matched-memories");
    memBox.innerHTML = "";
    if (res.matched_memories && res.matched_memories.length > 0) {
      res.matched_memories.forEach((m) => {
        const item = document.createElement("div");
        item.style.marginBottom = "8px";
        item.style.padding = "6px 8px";
        item.style.background = "rgba(255,255,255,0.04)";
        item.style.borderRadius = "4px";
        item.innerHTML = `
          <div><strong>${escapeHtml(m.summary)}</strong></div>
          <div style="font-size:11px;color:var(--text-muted);margin-top:2px">
            高维向量相似度: <strong style="color:var(--accent-cyan)">${m.semantic_sim}</strong> ·
            半衰期衰减: <strong>${m.time_factor}</strong> ·
            综合分: <strong style="color:var(--accent-emerald)">${m.final_score}</strong>
          </div>
        `;
        memBox.appendChild(item);
      });
    } else {
      memBox.innerHTML = `<p class="empty-hint">当前输入未触发历史回忆切片，未增加 Prompt 负担</p>`;
    }
  }
}

// --- 全局快捷操作函数 ---
window.editCharacter = (id) => {
  selectCharacter(id);
  document.querySelector('.nav-tab[data-tab="tab-persona"]').click();
};

window.setGlobalDefault = async (id) => {
  await api.post("api/studio/characters/set_default", { id });
  showToast("已设为全局默认角色！");
  loadCharacters();
};

let confirmResolve = null;
function showConfirmModal(title, msg, okText = "确认删除", isDanger = true) {
  return new Promise((resolve) => {
    confirmResolve = resolve;
    document.getElementById("confirm-dialog-title").textContent = title;
    document.getElementById("confirm-dialog-msg").textContent = msg;
    const okBtn = document.getElementById("btn-confirm-dialog-ok");
    okBtn.textContent = okText;
    okBtn.className = isDanger ? "btn btn-danger" : "btn btn-primary";
    openModal("modal-confirm-dialog");
  });
}

function openCreateCharacterModal() {
  document.getElementById("new-char-name").value = "";
  document.getElementById("new-char-desc").value = "";
  document.getElementById("new-char-self").value = "我";
  document.getElementById("new-char-user").value = "你";
  document.getElementById("new-char-preset").value = "lively";
  openModal("modal-create-character");
  setTimeout(() => {
    const input = document.getElementById("new-char-name");
    if (input) input.focus();
  }, 100);
}

async function submitCreateCharacter() {
  const name = document.getElementById("new-char-name").value.trim();
  if (!name) {
    showToast("请输入角色姓名", "error");
    return;
  }
  const desc = document.getElementById("new-char-desc").value.trim() || `新角色 ${name}`;
  const rawSelf = document.getElementById("new-char-self").value;
  const rawUser = document.getElementById("new-char-user").value;
  const selfNames = rawSelf.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  const userNames = rawUser.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  const preset = document.getElementById("new-char-preset").value;

  let sliders = { tsundere: 30, lively: 90, sharp: 30, life: 80 };
  if (preset === "tsundere") {
    sliders = { tsundere: 80, lively: 70, sharp: 65, life: 60 };
  } else if (preset === "chill") {
    sliders = { tsundere: 50, lively: 25, sharp: 70, life: 75 };
  } else if (preset === "gentle") {
    sliders = { tsundere: 10, lively: 60, sharp: 10, life: 85 };
  }

  const res = await api.post("api/studio/characters/save", {
    name,
    description: desc,
    self_names: selfNames.length ? selfNames : ["我"],
    user_names: userNames.length ? userNames : ["你"],
    persona_system: `你是${name}。${desc}。请时刻保持你的角色口吻、独特称呼与生动个性。`,
    max_sentence_len: 25,
    sliders,
  });

  if (res.status === "success") {
    closeModal("modal-create-character");
    showToast(`角色【${name}】创建成功！`);
    await loadCharacters();
    if (res.id) selectCharacter(res.id);
    const personaTab = document.querySelector('.nav-tab[data-tab="tab-persona"]');
    if (personaTab) personaTab.click();
  } else {
    showToast(res.message || "创建角色失败", "error");
  }
}

function openAddSingleLineModal() {
  const catSelect = document.getElementById("single-line-cat");
  const customWrap = document.getElementById("single-line-cat-custom-wrap");
  catSelect.value = state.currentLineCategory === "all" ? "story" : state.currentLineCategory;
  if (customWrap) customWrap.style.display = catSelect.value === "custom" ? "block" : "none";
  document.getElementById("single-line-text").value = "";
  openModal("modal-add-single-line");
  setTimeout(() => {
    const input = document.getElementById("single-line-text");
    if (input) input.focus();
  }, 100);
}

async function submitAddSingleLine() {
  const content = document.getElementById("single-line-text").value.trim();
  if (!content) {
    showToast("台词内容不能为空", "error");
    return;
  }
  let category = document.getElementById("single-line-cat").value;
  if (category === "custom") {
    category = document.getElementById("single-line-cat-custom").value.trim() || "story";
  }
  await api.post("api/studio/lines/add", {
    character_id: state.activeCharId,
    category,
    content,
  });
  closeModal("modal-add-single-line");
  showToast(`台词添加成功！分类：【${category === 'story' ? '📖 剧情原话' : category}】`);
  loadLines();
}

window.deleteCharacter = async (id) => {
  const confirmed = await showConfirmModal(
    "⚠️ 删除角色",
    "确定要删除该角色及其所有台词和表情包吗？此操作无法撤销。"
  );
  if (!confirmed) return;
  await api.post("api/studio/characters/delete", { id });
  showToast("角色已成功删除！");
  loadCharacters();
};

window.deleteLine = async (lineId) => {
  await api.post("api/studio/lines/delete", { id: lineId });
  showToast("台词已删除");
  loadLines();
};

window.deleteEmoji = async (emojiId) => {
  await api.post("api/studio/emojis/delete", { id: emojiId });
  showToast("表情包已删除");
  loadEmojis();
};

window.togglePermanentMemory = async (memId, isPerm) => {
  await api.post("api/studio/memories/toggle_permanent", { id: memId, is_permanent: isPerm });
  showToast(isPerm ? "已锁定为永久事实（永不褪色）！" : "已解除永久锁定");
  loadMemories();
};

window.reboundMemory = async (memId) => {
  await api.post("api/studio/memories/rebound", { id: memId });
  showToast("已手动唤醒记忆，鲜活度已刷新至满格！");
  loadMemories();
};

window.deleteMemory = async (memId) => {
  const confirmed = await showConfirmModal(
    "🧠 遗忘记忆",
    "确定要精准遗忘此条记忆吗？该事实将立即永久抹除。"
  );
  if (!confirmed) return;
  await api.post("api/studio/memories/delete", { id: memId });
  showToast("记忆切片已精准抹除！");
  loadMemories();
};

window.deleteBinding = async (bindingId) => {
  await api.post("api/studio/bindings/delete", { id: bindingId });
  showToast("已解除专属绑定！");
  loadBindings();
};

// --- 权限与名单中心逻辑 ---
async function loadSettings() {
  try {
    const res = await api.get("api/studio/settings");
    if (res) {
      const input = document.getElementById("input-master-qq");
      if (input) input.value = res.master_qq || "";
      const sw = document.getElementById("switch-group-whitelist");
      if (sw) sw.checked = !!res.group_whitelist_mode;
    }
  } catch (e) {
    console.error("loadSettings error:", e);
  }
}

async function saveSettings(showNotice = true) {
  try {
    const masterQq = document.getElementById("input-master-qq")?.value?.trim() || "";
    const groupWhitelistMode = document.getElementById("switch-group-whitelist")?.checked ?? true;
    const res = await api.post("api/studio/settings/save", {
      master_qq: masterQq,
      group_whitelist_mode: groupWhitelistMode,
    });
    if (res.status === "success") {
      if (showNotice) showToast(res.message || "设置已成功保存！");
    } else {
      showToast(res.message || "保存设置失败", "error");
    }
  } catch (e) {
    showToast(`保存设置失败: ${e.message || e}`, "error");
  }
}

async function loadAccessList() {
  try {
    const list = await api.get("api/studio/access/list");
    const items = Array.isArray(list) ? list : [];
    const whitelist = items.filter((x) => x.list_type === "whitelist");
    const blacklist = items.filter((x) => x.list_type === "blacklist");
    renderWhitelist(whitelist);
    renderBlacklist(blacklist);
  } catch (e) {
    console.error("loadAccessList error:", e);
  }
}

function renderWhitelist(items) {
  const tbody = document.getElementById("whitelist-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-hint" style="text-align:center;padding:24px">白名单暂无授权条目，点击上方「+ 添加白名单」赋予用户或群聊权限</td></tr>`;
    return;
  }
  items.forEach((item) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${escapeHtml(item.target_id)}</strong></td>
      <td><span class="line-cat-tag">${item.target_type === "group" ? "QQ 群聊" : "个人用户"}</span></td>
      <td>${escapeHtml(item.remark || "—")}</td>
      <td>${item.allow_chat ? '<span style="color:var(--accent-emerald)">✓ 允许</span>' : '<span style="color:var(--text-muted)">✕ 禁止</span>'}</td>
      <td>${item.allow_commands ? '<span style="color:var(--accent-cyan)">✓ 允许</span>' : '<span style="color:var(--text-muted)">✕ 禁止</span>'}</td>
      <td>${item.allow_proactive ? '<span style="color:var(--accent-amber)">✓ 允许</span>' : '<span style="color:var(--text-muted)">✕ 禁止</span>'}</td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteAccessRule('${item.target_id}')">删除</button></td>
    `;
    tbody.appendChild(tr);
  });
}

function renderBlacklist(items) {
  const tbody = document.getElementById("blacklist-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";
  if (items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-hint" style="text-align:center;padding:24px">黑名单暂无被拦截条目（如需屏蔽广告机或防止 Bot 互掐，可在此拉黑）</td></tr>`;
    return;
  }
  items.forEach((item) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong style="color:var(--accent-rose)">${escapeHtml(item.target_id)}</strong></td>
      <td><span class="line-cat-tag">${item.target_type === "group" ? "群聊封禁" : "个人/Bot"}</span></td>
      <td>${escapeHtml(item.remark || "违规拦截/静默忽略")}</td>
      <td><span style="font-size:12px;color:var(--text-muted)">${item.created_at || "—"}</span></td>
      <td><button class="btn btn-secondary btn-sm" onclick="deleteAccessRule('${item.target_id}')">解除拉黑</button></td>
    `;
    tbody.appendChild(tr);
  });
}

async function submitAddWhitelist() {
  const targetId = document.getElementById("wl-target-id").value.trim();
  if (!targetId) {
    showToast("请输入目标 QQ号 或 群号", "error");
    return;
  }
  const targetType = document.getElementById("wl-target-type").value;
  const remark = document.getElementById("wl-remark").value.trim();
  const allowChat = document.getElementById("wl-allow-chat").checked;
  const allowCommands = document.getElementById("wl-allow-commands").checked;
  const allowProactive = document.getElementById("wl-allow-proactive").checked;

  const res = await api.post("api/studio/access/save", {
    target_id: targetId,
    target_type: targetType,
    list_type: "whitelist",
    remark,
    allow_chat: allowChat,
    allow_commands: allowCommands,
    allow_proactive: allowProactive,
  });

  if (res.status === "success") {
    showToast(`已成功添加白名单【${targetId}】！`);
    closeModal("modal-add-whitelist");
    document.getElementById("wl-target-id").value = "";
    document.getElementById("wl-remark").value = "";
    loadAccessList();
  } else {
    showToast(res.message || "添加白名单失败", "error");
  }
}

async function submitAddBlacklist() {
  const targetId = document.getElementById("bl-target-id").value.trim();
  if (!targetId) {
    showToast("请输入目标 ID", "error");
    return;
  }
  const targetType = document.getElementById("bl-target-type").value;
  const remark = document.getElementById("bl-remark").value.trim();

  const res = await api.post("api/studio/access/save", {
    target_id: targetId,
    target_type: targetType,
    list_type: "blacklist",
    remark,
    allow_chat: false,
    allow_commands: false,
    allow_proactive: false,
  });

  if (res.status === "success") {
    showToast(`已成功拉黑【${targetId}】（静默忽略生效）！`);
    closeModal("modal-add-blacklist");
    document.getElementById("bl-target-id").value = "";
    document.getElementById("bl-remark").value = "";
    loadAccessList();
  } else {
    showToast(res.message || "拉黑失败", "error");
  }
}

window.deleteAccessRule = async (targetId) => {
  const confirmed = await showConfirmModal(
    "⚠️ 移除名单条目",
    `确定要从名单中移除「${targetId}」吗？`
  );
  if (!confirmed) return;
  const res = await api.post("api/studio/access/delete", { target_id: targetId });
  if (res.status === "success") {
    showToast("名单条目已移除！");
    loadAccessList();
  } else {
    showToast(res.message || "移除失败", "error");
  }
};

// --- 快捷指令秘籍逻辑 ---
let cachedCommands = [];
let currentCommandCategory = "all";

async function loadCheatsheet() {
  try {
    const cmds = await api.get("api/studio/commands/list");
    cachedCommands = Array.isArray(cmds) ? cmds : [];
    renderCheatsheet();
  } catch (e) {
    console.error("loadCheatsheet error:", e);
  }
}

function renderCheatsheet() {
  const grid = document.getElementById("cheatsheet-grid");
  if (!grid) return;
  grid.innerHTML = "";

  const filtered =
    currentCommandCategory === "all"
      ? cachedCommands
      : cachedCommands.filter((c) => c.category === currentCommandCategory);

  if (filtered.length === 0) {
    grid.innerHTML = `<p class="empty-hint" style="grid-column:1/-1;text-align:center;padding:40px">该分类下暂无指令</p>`;
    return;
  }

  filtered.forEach((cmd) => {
    const card = document.createElement("div");
    card.className = "cheat-card";

    let permBadge = '<span class="perm-badge perm-all">👥 全员</span>';
    if (cmd.perm === "master") {
      permBadge = '<span class="perm-badge perm-master">👑 主人特权</span>';
    } else if (cmd.perm === "whitelist") {
      permBadge = '<span class="perm-badge perm-whitelist">🔑 白名单</span>';
    }

    const aliasesText = cmd.alias && cmd.alias.length ? `别名: ${cmd.alias.join(" / ")}` : "";

    card.innerHTML = `
      <div>
        <div class="cheat-card-top">
          <span class="cheat-cmd-name">${escapeHtml(cmd.cmd)}</span>
          ${permBadge}
        </div>
        ${aliasesText ? `<div class="cheat-aliases">${escapeHtml(aliasesText)}</div>` : ""}
        <div class="cheat-desc">${escapeHtml(cmd.desc)}</div>
      </div>
      <div class="cheat-example-box">
        <span class="cheat-example-text" title="${escapeHtml(cmd.example)}">${escapeHtml(cmd.example)}</span>
        <button class="btn-copy-cmd" onclick="copyCommandExample('${escapeHtml(cmd.example)}')">一键复制</button>
      </div>
    `;
    grid.appendChild(card);
  });
}

window.copyCommandExample = (text) => {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(text)
      .then(() => {
        showToast(`已复制到剪贴板: ${text}`);
      })
      .catch(() => {
        fallbackCopy(text);
      });
  } else {
    fallbackCopy(text);
  }
};

function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  ta.remove();
  showToast(`已复制到剪贴板: ${text}`);
}

function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// ==========================================
// 6. 入口初始化
// ==========================================
async function initApp() {
  // 1. 若在 AstrBot iframe 容器中，等待 bridge 握手就绪
  if (window.AstrBotPluginView?.ready) {
    try {
      await Promise.race([
        window.AstrBotPluginView.ready(),
        new Promise((r) => setTimeout(r, 600)),
      ]);
    } catch (e) {
      console.warn("AstrBotPluginView ready wait:", e);
    }
  }

  // 2. 绑定 UI 事件与所有弹窗
  setupEventListeners();
  setupProviderEvents();

  // 3. 并行初始化各业务模块
  await Promise.allSettled([
    probeNapCatStatus(),
    probeOllama(),
    loadProviders(),
    loadVisionSettings(),
    loadCharacters(),
    loadSettings(),
    loadAccessList(),
    loadCorrections(),
    loadKeywords(),
    loadProactiveConfig(),
    loadCheatsheet(),
  ]);

  // 4. 实时轮询 NapCat (QQ端) 连通状态，每 3 秒刷新一次徽章
  setInterval(probeNapCatStatus, 3000);

  // 4. 若有 bridge，响应主题自适应
  if (window.AstrBotPluginView?.onContext) {
    window.AstrBotPluginView.onContext((ctx) => {
      if (ctx?.isDark !== undefined) {
        document.documentElement.setAttribute("data-theme", ctx.isDark ? "dark" : "light");
      }
    });
  }
}

document.addEventListener("DOMContentLoaded", initApp);



// ==========================================
// 7. 多服务商 API Key 与热切换管理 (Providers)
// ==========================================
const THIRD_PARTY_PROVIDER_PRESETS = [
  {
    id: "deepseek",
    name: "DeepSeek",
    base_url: "https://api.deepseek.com/v1",
    protocol: "openai_chat",
    models: [
      { id: "deepseek-chat", name: "DeepSeek-V3 (deepseek-chat)" },
      { id: "deepseek-reasoner", name: "DeepSeek-R1 (deepseek-reasoner)" },
    ],
  },
  {
    id: "openai",
    name: "OpenAI",
    base_url: "https://api.openai.com/v1",
    protocol: "openai_chat",
    models: [
      { id: "gpt-4o-mini", name: "GPT-4o mini" },
      { id: "gpt-4o", name: "GPT-4o" },
    ],
  },
  {
    id: "anthropic",
    name: "Anthropic (Claude)",
    base_url: "https://api.anthropic.com/v1",
    protocol: "anthropic",
    models: [
      { id: "claude-3-5-sonnet-20241022", name: "Claude 3.5 Sonnet" },
      { id: "claude-3-5-haiku-20241022", name: "Claude 3.5 Haiku" },
    ],
  },
  {
    id: "siliconflow",
    name: "硅基流动 (SiliconFlow)",
    base_url: "https://api.siliconflow.cn/v1",
    protocol: "openai_chat",
    models: [
      { id: "deepseek-ai/DeepSeek-V3", name: "DeepSeek-V3" },
      { id: "deepseek-ai/DeepSeek-R1", name: "DeepSeek-R1" },
      { id: "Qwen/Qwen2.5-72B-Instruct", name: "Qwen2.5-72B-Instruct" },
    ],
  },
  {
    id: "moonshot",
    name: "Kimi (Moonshot)",
    base_url: "https://api.moonshot.cn/v1",
    protocol: "openai_chat",
    models: [
      { id: "moonshot-v1-8k", name: "Moonshot v1 8K" },
      { id: "moonshot-v1-32k", name: "Moonshot v1 32K" },
    ],
  },
  {
    id: "zhipu",
    name: "智谱 GLM",
    base_url: "https://open.bigmodel.cn/api/paas/v4",
    protocol: "openai_chat",
    models: [
      { id: "glm-4-flash", name: "GLM-4-Flash" },
      { id: "glm-4-plus", name: "GLM-4-Plus" },
    ],
  },
  {
    id: "qwen",
    name: "通义千问 (DashScope)",
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    protocol: "openai_chat",
    models: [
      { id: "qwen-plus", name: "Qwen Plus" },
      { id: "qwen-max", name: "Qwen Max" },
      { id: "qwen-turbo", name: "Qwen Turbo" },
    ],
  },
  {
    id: "minimax-cn",
    name: "MiniMax (国内)",
    base_url: "https://api.minimaxi.com/v1",
    protocol: "openai_chat",
    models: [{ id: "MiniMax-Text-01", name: "MiniMax-Text-01" }],
  },
  {
    id: "volcengine",
    name: "火山方舟 (豆包)",
    base_url: "https://ark.cn-beijing.volces.com/api/v3",
    protocol: "openai_chat",
    models: [{ id: "doubao-1-5-pro-32k-250115", name: "Doubao 1.5 Pro" }],
  },
  {
    id: "google",
    name: "Google Gemini (OpenAI 兼容)",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    protocol: "openai_chat",
    models: [
      { id: "gemini-2.5-flash", name: "Gemini 2.5 Flash" },
      { id: "gemini-2.5-pro", name: "Gemini 2.5 Pro" },
    ],
  },
  {
    id: "openrouter",
    name: "OpenRouter",
    base_url: "https://openrouter.ai/api/v1",
    protocol: "openai_chat",
    models: [
      { id: "deepseek/deepseek-chat", name: "DeepSeek Chat" },
      { id: "anthropic/claude-3.5-sonnet", name: "Claude 3.5 Sonnet" },
    ],
  },
  {
    id: "groq",
    name: "Groq",
    base_url: "https://api.groq.com/openai/v1",
    protocol: "openai_chat",
    models: [{ id: "llama-3.3-70b-versatile", name: "Llama 3.3 70B" }],
  },
  {
    id: "mistral",
    name: "Mistral",
    base_url: "https://api.mistral.ai/v1",
    protocol: "openai_chat",
    models: [{ id: "mistral-large-latest", name: "Mistral Large" }],
  },
];

function getEffectiveCharProviderId() {
  const charPid = document.getElementById("input-char-provider-id")?.value?.trim() || state.activeChar?.llm_provider_id || "";
  if (charPid && charPid !== "global") return charPid;
  return state.activeProviderId || "";
}

function updateCharProviderSummary() {
  const summaryEl = document.getElementById("provider-active-summary");
  if (!summaryEl) return;
  const charName = state.activeChar?.name || "当前角色";
  const effectivePid = getEffectiveCharProviderId();
  const target = state.providers.find((p) => p.id === effectivePid);
  const activeModel = document.getElementById("input-char-model-name")?.value?.trim() || target?.default_model || "未设模型";
  if (target) {
    summaryEl.textContent = `【${charName}】当前使用：${target.name} · ${activeModel}`;
  } else {
    summaryEl.textContent = `【${charName}】当前使用：自定义 / 未绑定`;
  }
}

async function loadProviders() {
  try {
    const res = await api.get("api/studio/providers");
    if (!res || !Array.isArray(res.providers)) return;
    state.providers = res.providers;
    state.activeProviderId = res.active_provider_id || "";
    renderProviderList();
  } catch (err) {
    console.error("Failed to load providers:", err);
  }
}

function ensureProviderDraft(p) {
  if (!state.providerDrafts[p.id]) {
    state.providerDrafts[p.id] = {
      name: p.name,
      base_url: p.base_url,
      protocol: p.protocol || "openai_chat",
      api_key: "",
      default_model: p.default_model || "",
      models: (p.models || []).map((m) => ({
        id: m.id,
        name: m.name || m.id,
        is_multimodal: !!m.is_multimodal,
      })),
      showCustomSettings: true,
      testResult: null,
    };
  }
  return state.providerDrafts[p.id];
}

function renderProviderList() {
  const listEl = document.getElementById("provider-list");
  if (!listEl) return;

  updateCharProviderSummary();

  if (!state.providers.length) {
    listEl.innerHTML = `<div class="provider-card" style="color:var(--text-secondary);">暂无已配置的服务商，请在下方添加。</div>`;
    return;
  }

  const effectivePid = getEffectiveCharProviderId();
  const currentCharModel = document.getElementById("input-char-model-name")?.value?.trim() || state.activeChar?.llm_model || "";

  listEl.innerHTML = state.providers
    .map((p) => {
      const isCharActive = p.id === effectivePid;
      const isEditing = state.editingProviderId === p.id;
      const dotCls = p.has_key ? "dot-ok" : "dot-empty";
      const dotTitle = p.has_key ? `已配置密钥 (${p.api_key_masked})` : "未配置 API 密钥";
      const customBadge = p.is_builtin ? "" : `<span class="provider-tag-custom">自定义</span>`;
      const activeBadge = isCharActive ? `<span class="provider-tag-active">● 当前角色已启用</span>` : "";
      const useBtn = isCharActive
        ? ""
        : `<button type="button" class="provider-btn-use" onclick="window.activateProvider('${escapeHtml(p.id)}')">⚡ 切换使用</button>`;
      const delBtn = `<button type="button" class="provider-btn-del" onclick="window.deleteProvider('${escapeHtml(p.id)}')">删除</button>`;

      // 折叠态多模型快速热切换胶囊栏（支持多个模型共存并一键切换）
      const pModels = Array.isArray(p.models) ? p.models : [];
      let chipsHtml = "";
      if (!isEditing && pModels.length > 0) {
        chipsHtml = `
          <div class="provider-model-chips">
            ${pModels
              .map((m) => {
                const isThisModelActive = isCharActive && (currentCharModel === m.id || (!currentCharModel && p.default_model === m.id));
                return `
                  <button type="button" class="provider-model-chip ${isThisModelActive ? "active" : ""}"
                    onclick="window.activateProvider('${escapeHtml(p.id)}', '${escapeHtml(m.id)}')"
                    title="点击立即为当前角色热切换至 ${escapeHtml(p.name)} / ${escapeHtml(m.id)}${m.is_multimodal ? "（支持多模态识图）" : ""}">
                    ${isThisModelActive ? "✓ " : ""}${m.is_multimodal ? "👁 " : ""}${escapeHtml(m.name || m.id)}
                  </button>
                `;
              })
              .join("")}
          </div>
        `;
      }

      let editorHtml = "";
      if (isEditing) {
        const draft = ensureProviderDraft(p);
        const keyPlaceholder = p.has_key
          ? `已配置 (${p.api_key_masked}) —— 输入新值可替换`
          : "请输入 API 密钥 (sk-...)";
        const modelsRows = (draft.models || [])
          .map((m, idx) => {
            const isDef = m.id === draft.default_model;
            const isMulti = !!m.is_multimodal;
            return `
              <div class="provider-model-row">
                <input type="text" class="studio-input" value="${escapeHtml(m.id)}" placeholder="模型 ID（如 DeepSeek-V4.1-Flash）"
                  oninput="window.updateDraftModel('${escapeHtml(p.id)}', ${idx}, 'id', this.value)">
                <input type="text" class="studio-input" value="${escapeHtml(m.name || m.id)}" placeholder="显示名称"
                  oninput="window.updateDraftModel('${escapeHtml(p.id)}', ${idx}, 'name', this.value)">
                <button type="button" class="provider-model-multi-btn ${isMulti ? "is-multimodal" : ""}"
                  onclick="window.toggleDraftModelMultimodal('${escapeHtml(p.id)}', ${idx})"
                  title="点击切换该模型是否支持多模态识图（图片/表情包理解）">
                  ${isMulti ? "👁 多模态" : "👁 纯文本"}
                </button>
                <button type="button" class="provider-model-default-btn ${isDef ? "is-default" : ""}"
                  onclick="window.setDraftDefaultModel('${escapeHtml(p.id)}', ${idx})" title="设为首选默认模型">
                  ${isDef ? "★ 默认" : "☆ 设默认"}
                </button>
                <button type="button" class="provider-btn-del" onclick="window.removeDraftModel('${escapeHtml(p.id)}', ${idx})" title="删除模型">🗑️</button>
              </div>
            `;
          })
          .join("");

        let testBannerHtml = "";
        if (draft.testResult) {
          const ok = draft.testResult.status === "ok";
          testBannerHtml = `
            <div class="provider-test-banner ${ok ? "ok" : "err"}">
              ${
                ok
                  ? `✅ 连通成功！延迟 <strong>${draft.testResult.latency_ms} ms</strong> · 模型 <code>${escapeHtml(draft.testResult.model)}</code> · 回复：${escapeHtml(draft.testResult.reply)}`
                  : `❌ 连通失败 (${draft.testResult.latency_ms} ms)：${escapeHtml(draft.testResult.detail)}`
              }
            </div>
          `;
        }

        editorHtml = `
          <div class="provider-editor">
            <div class="provider-editor-title">
              <strong>${escapeHtml(p.name)}</strong>
              <span>${escapeHtml(p.id)}</span>
            </div>

            <div class="provider-form-group">
              <label>API 密钥</label>
              <input type="password" class="studio-input" id="edit-provider-key-${escapeHtml(p.id)}"
                value="${escapeHtml(draft.api_key)}" placeholder="${escapeHtml(keyPlaceholder)}" autocomplete="off"
                oninput="window.updateProviderDraftField('${escapeHtml(p.id)}', 'api_key', this.value)">
            </div>

            <button type="button" class="provider-collapse-toggle" onclick="window.toggleProviderCustomSection('${escapeHtml(p.id)}')">
              <span>${draft.showCustomSettings ? "⌄" : "›"}</span> 自定义设置
            </button>

            <div style="display:${draft.showCustomSettings ? "block" : "none"}; margin-top:8px;">
              <div class="provider-form-group">
                <label>显示名称</label>
                <input type="text" class="studio-input" value="${escapeHtml(draft.name)}"
                  oninput="window.updateProviderDraftField('${escapeHtml(p.id)}', 'name', this.value)">
              </div>
              <div class="provider-form-group">
                <label>API 地址</label>
                <input type="text" class="studio-input" value="${escapeHtml(draft.base_url)}" placeholder="https://api.example.com/v1"
                  oninput="window.updateProviderDraftField('${escapeHtml(p.id)}', 'base_url', this.value)">
              </div>
              <div class="provider-form-group">
                <label>API 协议</label>
                <select class="studio-select" style="width:100%;"
                  onchange="window.updateProviderDraftField('${escapeHtml(p.id)}', 'protocol', this.value)">
                  <option value="openai_chat" ${draft.protocol === "openai_chat" ? "selected" : ""}>OpenAI Chat Completions (/v1/chat/completions)</option>
                  <option value="openai_responses" ${draft.protocol === "openai_responses" ? "selected" : ""}>OpenAI Responses (/v1/responses)</option>
                  <option value="anthropic" ${draft.protocol === "anthropic" ? "selected" : ""}>Anthropic Messages (/v1/messages)</option>
                </select>
              </div>
            </div>

            <div class="provider-divider"></div>

            <div class="provider-models-header">
              <div>
                <div style="font-size:13.5px; font-weight:600; color:var(--text-primary);">模型目录</div>
                <div style="font-size:12px; color:var(--text-secondary);">已自定义模型目录（共 ${(draft.models || []).length} 个模型共存）</div>
              </div>
              <div class="provider-models-links">
                ${
                  p.is_builtin
                    ? `<button type="button" class="provider-link-btn" onclick="window.resetProviderModels('${escapeHtml(p.id)}')">恢复默认模型</button>`
                    : ""
                }
                <button type="button" class="provider-link-btn" onclick="window.fetchModelsForProvider('${escapeHtml(p.id)}')">获取可用模型</button>
              </div>
            </div>

            <div>${modelsRows || `<div style="font-size:12.5px; color:var(--text-secondary); padding:8px 0;">暂无模型，可点击下方「+ 添加模型」或右上角「获取可用模型」。</div>`}</div>

            <div style="margin-top:8px;">
              <button type="button" class="provider-btn-edit" onclick="window.addDraftModel('${escapeHtml(p.id)}')">+ 添加模型</button>
            </div>

            ${testBannerHtml}

            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; margin-top:14px; flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary" onclick="window.testProviderCard('${escapeHtml(p.id)}')">⚡ 测试连通性</button>
              <div style="display:flex; gap:10px; flex-wrap:wrap;">
                <button type="button" class="provider-btn-edit" onclick="window.toggleProviderEditor('${escapeHtml(p.id)}')">取消</button>
                <button type="button" class="btn btn-primary" onclick="window.saveProviderCard('${escapeHtml(p.id)}', false)">💾 保存</button>
                <button type="button" class="btn btn-success" onclick="window.saveProviderCard('${escapeHtml(p.id)}', true)">🚀 保存并给当前角色启用</button>
              </div>
            </div>
          </div>
        `;
      }

      return `
        <div class="provider-card ${isCharActive ? "is-active" : ""}">
          <div class="provider-card-header">
            <div class="provider-card-title-wrap">
              <span class="provider-card-name">${escapeHtml(p.name)}</span>
              ${customBadge}
              <span class="provider-status-dot ${dotCls}" title="${escapeHtml(dotTitle)}"></span>
              ${activeBadge}
              <span class="provider-card-meta">${escapeHtml(p.base_url)} · 共 ${pModels.length} 个模型</span>
            </div>
            <div class="provider-card-actions">
              ${useBtn}
              <button type="button" class="provider-btn-edit" onclick="window.toggleProviderEditor('${escapeHtml(p.id)}')">${isEditing ? "收起" : "编辑"}</button>
              ${delBtn}
            </div>
          </div>
          ${chipsHtml}
          ${editorHtml}
        </div>
      `;
    })
    .join("");
}

window.toggleProviderEditor = (pid) => {
  if (state.editingProviderId === pid) {
    state.editingProviderId = null;
  } else {
    delete state.providerDrafts[pid];
    state.editingProviderId = pid;
  }
  renderProviderList();
};

window.updateProviderDraftField = (pid, field, value) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  draft[field] = value;
};

window.toggleProviderCustomSection = (pid) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  draft.showCustomSettings = !draft.showCustomSettings;
  renderProviderList();
};

window.updateDraftModel = (pid, idx, key, value) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  if (draft.models[idx]) {
    const oldId = draft.models[idx].id;
    draft.models[idx][key] = value.trim();
    if (key === "id" && draft.default_model === oldId) {
      draft.default_model = value.trim();
    }
  }
};

window.setDraftDefaultModel = (pid, idx) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  if (draft.models[idx]?.id) {
    draft.default_model = draft.models[idx].id;
    renderProviderList();
  }
};

window.toggleDraftModelMultimodal = (pid, idx) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  if (draft.models[idx]) {
    draft.models[idx].is_multimodal = !draft.models[idx].is_multimodal;
    renderProviderList();
  }
};

window.addDraftModel = (pid) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  draft.models.push({ id: "", name: "", is_multimodal: false });
  renderProviderList();
};

window.removeDraftModel = (pid, idx) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  const removed = draft.models.splice(idx, 1)[0];
  if (removed && removed.id === draft.default_model) {
    draft.default_model = draft.models[0]?.id || "";
  }
  renderProviderList();
};

window.saveProviderCard = async (pid, activateAfter = false) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  const cleanModels = (draft.models || []).filter((m) => m.id && m.id.trim());
  const payload = {
    id: pid,
    name: (draft.name || "").trim() || p.name,
    base_url: (draft.base_url || "").trim(),
    protocol: draft.protocol || "openai_chat",
    models: cleanModels,
    default_model: draft.default_model || cleanModels[0]?.id || "",
  };
  if (draft.api_key && draft.api_key.trim()) {
    payload.api_key = draft.api_key.trim();
  }

  try {
    const res = await api.post("api/studio/providers/save", payload);
    if (res?.detail) {
      showToast(`保存失败: ${res.detail}`, "error");
      return;
    }
    if (activateAfter) {
      await window.activateProvider(pid, payload.default_model);
    } else {
      showToast(res?.message || "服务商配置已保存！");
      delete state.providerDrafts[pid];
      await loadProviders();
    }
  } catch (err) {
    showToast(`保存失败: ${err.message || err}`, "error");
  }
};

window.activateProvider = async (pid, explicitModel = "") => {
  const charId = state.activeCharId;
  const p = state.providers.find((x) => x.id === pid);
  const chosenModel = explicitModel || state.providerDrafts[pid]?.default_model || p?.default_model || "";

  try {
    let res;
    if (charId) {
      res = await api.post("api/studio/providers/bind_character", {
        character_id: charId,
        provider_id: pid,
        model: chosenModel,
      });
    } else {
      res = await api.post("api/studio/providers/activate", { id: pid, default_model: chosenModel });
    }
    if (res?.detail) {
      showToast(`切换失败: ${res.detail}`, "error");
      return;
    }
    if (res?.character) {
      state.activeChar = res.character;
      const pidEl = document.getElementById("input-char-provider-id");
      if (pidEl) pidEl.value = res.character.llm_provider_id || pid;
      const urlEl = document.getElementById("input-char-api-url");
      if (urlEl) urlEl.value = res.character.llm_api_url || p?.base_url || "";
      const modelEl = document.getElementById("input-char-model-name");
      if (modelEl) modelEl.value = res.character.llm_model || chosenModel;
    }
    delete state.providerDrafts[pid];
    showToast(res?.message || "已为当前角色热切换服务商！");
    await loadProviders();
  } catch (err) {
    showToast(`切换失败: ${err.message || err}`, "error");
  }
};

window.deleteProvider = async (pid) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!confirm(`确定删除模型服务商【${p?.name || pid}】吗？`)) return;
  try {
    const res = await api.post("api/studio/providers/delete", { id: pid });
    if (res?.detail) {
      showToast(`删除失败: ${res.detail}`, "error");
      return;
    }
    if (state.editingProviderId === pid) state.editingProviderId = null;
    if (state.activeChar?.llm_provider_id === pid) {
      state.activeChar.llm_provider_id = "global";
      const pidEl = document.getElementById("input-char-provider-id");
      if (pidEl) pidEl.value = "global";
    }
    delete state.providerDrafts[pid];
    showToast(res?.message || "已删除服务商");
    await loadProviders();
  } catch (err) {
    showToast(`删除失败: ${err.message || err}`, "error");
  }
};

window.resetProviderModels = async (pid) => {
  try {
    const res = await api.post("api/studio/providers/reset_models", { id: pid });
    if (res?.detail) {
      showToast(res.detail, "error");
      return;
    }
    delete state.providerDrafts[pid];
    showToast("已恢复默认模型目录");
    await loadProviders();
  } catch (err) {
    showToast(`恢复失败: ${err.message || err}`, "error");
  }
};

window.fetchModelsForProvider = async (pid) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  showToast("正在拉取服务商可用模型列表...");
  try {
    const res = await api.post("api/studio/providers/fetch_models", {
      id: pid,
      base_url: draft.base_url,
      api_key: draft.api_key,
      protocol: draft.protocol,
    });
    if (res?.detail) {
      showToast(`拉取失败: ${res.detail}`, "error");
      return;
    }
    const fetched = Array.isArray(res.models) ? res.models : [];
    if (!fetched.length) {
      showToast("接口连通但未返回可用模型", "warning");
      return;
    }
    draft.models = fetched.slice(0, 50);
    if (!draft.default_model || !draft.models.some((m) => m.id === draft.default_model)) {
      draft.default_model = draft.models[0].id;
    }
    renderProviderList();
    showToast(`成功拉取 ${fetched.length} 个可用模型（已展示前 ${draft.models.length} 个），请点击保存！`);
  } catch (err) {
    showToast(`拉取失败: ${err.message || err}`, "error");
  }
};

window.testProviderCard = async (pid) => {
  const p = state.providers.find((x) => x.id === pid);
  if (!p) return;
  const draft = ensureProviderDraft(p);
  const testModel = draft.default_model || draft.models[0]?.id || "";
  if (!testModel) {
    showToast("请先至少填写一个模型 ID", "warning");
    return;
  }
  showToast(`正在测试 ${draft.name} (${testModel}) 连通性...`);
  try {
    const res = await api.post("api/studio/providers/test", {
      id: pid,
      base_url: draft.base_url,
      api_key: draft.api_key,
      protocol: draft.protocol,
      model: testModel,
    });
    draft.testResult = res;
    renderProviderList();
  } catch (err) {
    draft.testResult = { status: "error", latency_ms: 0, detail: String(err) };
    renderProviderList();
  }
};

function renderNewProviderModels() {
  const listEl = document.getElementById("new-provider-models-list");
  if (!listEl) return;
  if (!Array.isArray(state.newProviderModels) || state.newProviderModels.length === 0) {
    state.newProviderModels = [{ id: "", name: "", is_multimodal: false }];
  }
  listEl.innerHTML = state.newProviderModels
    .map(
      (m, idx) => `
        <div class="provider-model-row">
          <input type="text" class="studio-input" value="${escapeHtml(m.id)}" placeholder="模型 ID（如 DeepSeek-V4.1-Flash）"
            oninput="window.updateNewProviderModel(${idx}, 'id', this.value)">
          <input type="text" class="studio-input" value="${escapeHtml(m.name)}" placeholder="显示名称（留空同 ID）"
            oninput="window.updateNewProviderModel(${idx}, 'name', this.value)">
          <button type="button" class="provider-model-multi-btn ${m.is_multimodal ? "is-multimodal" : ""}"
            onclick="window.toggleNewProviderModelMultimodal(${idx})"
            title="点击切换该模型是否支持多模态识图（图片/表情包理解）">
            ${m.is_multimodal ? "👁 多模态" : "👁 纯文本"}
          </button>
          <button type="button" class="provider-btn-del" onclick="window.removeNewProviderModel(${idx})" title="删除此模型">🗑️</button>
        </div>
      `
    )
    .join("");
}

window.toggleNewProviderModelMultimodal = (idx) => {
  if (state.newProviderModels[idx]) {
    state.newProviderModels[idx].is_multimodal = !state.newProviderModels[idx].is_multimodal;
    renderNewProviderModels();
  }
};

window.updateNewProviderModel = (idx, key, val) => {
  if (state.newProviderModels[idx]) {
    state.newProviderModels[idx][key] = val.trim();
  }
};

window.removeNewProviderModel = (idx) => {
  state.newProviderModels.splice(idx, 1);
  if (state.newProviderModels.length === 0) {
    state.newProviderModels.push({ id: "", name: "" });
  }
  renderNewProviderModels();
};

function renderPresetProviderModels() {
  const listEl = document.getElementById("preset-provider-models-list");
  if (!listEl) return;
  const models = state.presetProviderModels || [];
  if (!models.length) {
    listEl.innerHTML = `<div style="border:1px dashed rgba(255,255,255,0.14); border-radius:10px; padding:12px; text-align:center; font-size:12.5px; color:var(--text-secondary);">暂无模型，可点击下方「+ 添加模型」或右上角「获取可用模型」。</div>`;
    return;
  }
  listEl.innerHTML = models
    .map(
      (m, idx) => `
        <div class="provider-model-row">
          <input type="text" class="studio-input" value="${escapeHtml(m.id)}" placeholder="模型 ID"
            oninput="window.updatePresetProviderModel(${idx}, 'id', this.value)">
          <input type="text" class="studio-input" value="${escapeHtml(m.name)}" placeholder="显示名称（留空同 ID）"
            oninput="window.updatePresetProviderModel(${idx}, 'name', this.value)">
          <button type="button" class="provider-btn-del" onclick="window.removePresetProviderModel(${idx})" title="删除此模型">🗑️</button>
        </div>
      `
    )
    .join("");
}

window.updatePresetProviderModel = (idx, key, val) => {
  if (state.presetProviderModels[idx]) {
    state.presetProviderModels[idx][key] = val.trim();
  }
};

window.removePresetProviderModel = (idx) => {
  state.presetProviderModels.splice(idx, 1);
  renderPresetProviderModels();
};

function loadSelectedPresetIntoForm() {
  const sel = document.getElementById("preset-provider-select");
  if (!sel) return;
  const preset = THIRD_PARTY_PROVIDER_PRESETS.find((x) => x.id === sel.value) || THIRD_PARTY_PROVIDER_PRESETS[0];
  if (!preset) return;
  const urlEl = document.getElementById("preset-provider-url");
  if (urlEl) {
    urlEl.value = "";
    urlEl.placeholder = `提供商默认 (${preset.base_url})`;
  }
  state.presetProviderModels = (preset.models || []).map((m) => ({ id: m.id, name: m.name || m.id }));
  renderPresetProviderModels();
}

function setupProviderEvents() {
  renderNewProviderModels();

  const btnAddNewModel = document.getElementById("btn-add-new-provider-model");
  if (btnAddNewModel) {
    btnAddNewModel.onclick = () => {
      state.newProviderModels.push({ id: "", name: "" });
      renderNewProviderModels();
    };
  }

  const btnRefresh = document.getElementById("btn-refresh-providers");
  if (btnRefresh) btnRefresh.onclick = () => loadProviders();

  // 底部双 Tab 切换（第三方模型提供商 / 自定义模型 API）
  const btnPreset = document.getElementById("btn-add-tab-preset");
  const btnCustom = document.getElementById("btn-add-tab-custom");
  const panePreset = document.getElementById("add-provider-preset-pane");
  const paneCustom = document.getElementById("add-provider-custom-pane");

  const switchAddMode = (mode) => {
    if (btnPreset) btnPreset.classList.toggle("active", mode === "preset");
    if (btnCustom) btnCustom.classList.toggle("active", mode === "custom");
    if (panePreset) panePreset.style.display = mode === "preset" ? "block" : "none";
    if (paneCustom) paneCustom.style.display = mode === "custom" ? "block" : "none";
  };
  if (btnPreset) btnPreset.onclick = () => switchAddMode("preset");
  if (btnCustom) btnCustom.onclick = () => switchAddMode("custom");

  // 初始化「第三方模型提供商」下拉目录（对齐截图交互）
  const presetSel = document.getElementById("preset-provider-select");
  if (presetSel) {
    presetSel.innerHTML = THIRD_PARTY_PROVIDER_PRESETS.map(
      (item) => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.id)} — ${escapeHtml(item.name)}</option>`
    ).join("");
    presetSel.onchange = () => loadSelectedPresetIntoForm();
    loadSelectedPresetIntoForm();
  }

  const btnPresetToggle = document.getElementById("btn-preset-custom-toggle");
  const presetCustomSec = document.getElementById("preset-custom-section");
  const presetArrow = document.getElementById("preset-custom-arrow");
  if (btnPresetToggle && presetCustomSec) {
    btnPresetToggle.onclick = () => {
      const visible = presetCustomSec.style.display !== "none";
      presetCustomSec.style.display = visible ? "none" : "block";
      if (presetArrow) presetArrow.textContent = visible ? "›" : "⌄";
    };
  }

  const btnAddPresetModel = document.getElementById("btn-add-preset-model");
  if (btnAddPresetModel) {
    btnAddPresetModel.onclick = () => {
      state.presetProviderModels.push({ id: "", name: "" });
      renderPresetProviderModels();
    };
  }

  const btnFetchPresetModels = document.getElementById("btn-fetch-preset-models");
  if (btnFetchPresetModels) {
    btnFetchPresetModels.onclick = async () => {
      const preset = THIRD_PARTY_PROVIDER_PRESETS.find((x) => x.id === presetSel?.value);
      if (!preset) return;
      const base_url = document.getElementById("preset-provider-url")?.value?.trim() || preset.base_url;
      const api_key = document.getElementById("preset-provider-key")?.value?.trim() || "";
      showToast(`正在从 ${preset.name} 拉取可用模型...`);
      try {
        const res = await api.post("api/studio/providers/fetch_models", {
          base_url,
          api_key,
          protocol: preset.protocol,
        });
        if (res?.detail) {
          showToast(`拉取失败: ${res.detail}`, "error");
          return;
        }
        if (res.models && res.models.length > 0) {
          state.presetProviderModels = res.models.slice(0, 50).map((m) => ({ id: m.id, name: m.name || m.id }));
          renderPresetProviderModels();
          showToast(`成功拉取 ${res.models.length} 个可用模型！`);
        } else {
          showToast("未返回模型列表", "warning");
        }
      } catch (err) {
        showToast(`拉取失败: ${err.message || err}`, "error");
      }
    };
  }

  const btnResetPreset = document.getElementById("btn-reset-preset-form");
  if (btnResetPreset) {
    btnResetPreset.onclick = () => {
      const keyEl = document.getElementById("preset-provider-key");
      if (keyEl) keyEl.value = "";
      loadSelectedPresetIntoForm();
    };
  }

  const btnSavePreset = document.getElementById("btn-save-preset-provider");
  if (btnSavePreset) {
    btnSavePreset.onclick = async () => {
      const preset = THIRD_PARTY_PROVIDER_PRESETS.find((x) => x.id === presetSel?.value);
      if (!preset) return;
      const base_url = document.getElementById("preset-provider-url")?.value?.trim() || preset.base_url;
      const api_key = document.getElementById("preset-provider-key")?.value?.trim() || "";
      const models = (state.presetProviderModels || [])
        .filter((m) => m.id && m.id.trim())
        .map((m) => ({ id: m.id.trim(), name: (m.name || m.id).trim() }));
      const default_model = models[0]?.id || "";

      try {
        const res = await api.post("api/studio/providers/save", {
          id: preset.id,
          name: preset.name,
          base_url,
          protocol: preset.protocol,
          api_key,
          models,
          default_model,
        });
        if (res?.detail) {
          showToast(`保存失败: ${res.detail}`, "error");
          return;
        }
        showToast(res?.message || `已添加提供商【${preset.name}】`);
        const keyEl = document.getElementById("preset-provider-key");
        if (keyEl) keyEl.value = "";
        await loadProviders();
      } catch (err) {
        showToast(`保存失败: ${err.message || err}`, "error");
      }
    };
  }

  // 新建表单：拉取可用模型
  const btnFetchNew = document.getElementById("btn-fetch-new-provider-models");
  if (btnFetchNew) {
    btnFetchNew.onclick = async () => {
      const base_url = document.getElementById("new-provider-url")?.value?.trim() || "";
      const api_key = document.getElementById("new-provider-key")?.value?.trim() || "";
      const protocol = document.getElementById("new-provider-protocol")?.value || "openai_chat";
      if (!base_url) {
        showToast("请先填写 API 地址", "warning");
        return;
      }
      showToast("正在拉取可用模型...");
      try {
        const res = await api.post("api/studio/providers/fetch_models", { base_url, api_key, protocol });
        if (res?.detail) {
          showToast(`拉取失败: ${res.detail}`, "error");
          return;
        }
        if (res.models && res.models.length > 0) {
          state.newProviderModels = res.models.slice(0, 50).map((m) => ({ id: m.id, name: m.name || m.id }));
          renderNewProviderModels();
          showToast(`成功拉取 ${res.models.length} 个可用模型并填入模型目录！`);
        } else {
          showToast("未返回模型列表，请手动点击「+ 添加模型」填写", "warning");
        }
      } catch (err) {
        showToast(`拉取失败: ${err.message || err}`, "error");
      }
    };
  }

  // 新建表单：保存添加服务商
  const btnAddSubmit = document.getElementById("btn-add-provider-submit");
  if (btnAddSubmit) {
    btnAddSubmit.onclick = async () => {
      const id = document.getElementById("new-provider-id")?.value?.trim().toLowerCase() || "";
      const name = document.getElementById("new-provider-name")?.value?.trim() || "";
      const base_url = document.getElementById("new-provider-url")?.value?.trim() || "";
      const protocol = document.getElementById("new-provider-protocol")?.value || "openai_chat";
      const api_key = document.getElementById("new-provider-key")?.value?.trim() || "";
      const models = (state.newProviderModels || [])
        .filter((m) => m.id && m.id.trim())
        .map((m) => ({ id: m.id.trim(), name: (m.name || m.id).trim() }));
      const default_model = models[0]?.id || "";

      if (!id || !/^[a-z][a-z0-9_-]{1,47}$/.test(id)) {
        showToast("Provider ID 须以小写字母开头，仅含小写字母/数字/下划线/连字符", "warning");
        return;
      }
      if (!name || !base_url) {
        showToast("请填写显示名称和 API 地址", "warning");
        return;
      }

      try {
        const res = await api.post("api/studio/providers/save", {
          id,
          name,
          base_url,
          protocol,
          api_key,
          models,
          default_model,
        });
        if (res?.detail) {
          showToast(`添加失败: ${res.detail}`, "error");
          return;
        }
        showToast(res?.message || `已添加服务商【${name}】（含 ${models.length} 个模型）`);
        ["new-provider-id", "new-provider-name", "new-provider-url", "new-provider-key"].forEach(
          (elId) => {
            const el = document.getElementById(elId);
            if (el) el.value = "";
          }
        );
        state.newProviderModels = [{ id: "", name: "" }];
        renderNewProviderModels();
        state.editingProviderId = id;
        await loadProviders();
      } catch (err) {
        showToast(`添加失败: ${err.message || err}`, "error");
      }
    };
  }

  // 清理已废弃的旧下拉监听占位
}

// ==========================================
// 8. 自动刷哔哩哔哩（B站）面板交互逻辑
// ==========================================
let biliQrTimer = null;
let biliCurrentSubtab = "logs";
let biliSelectedTids = [];
let biliCustomTags = [];

function renderBiliCustomTags() {
  const wrap = document.getElementById("bili-custom-tags-wrap");
  if (!wrap) return;
  if (!biliCustomTags.length) {
    wrap.innerHTML = `<span style="font-size:12.5px; color:var(--text-secondary);">暂未添加自定义感兴趣标签（请在下方输入并回车添加；不填时默认不过滤标签）</span>`;
    return;
  }
  wrap.innerHTML = "";
  biliCustomTags.forEach((tag, idx) => {
    const pill = document.createElement("span");
    pill.className = "bili-custom-tag-pill";
    const label = document.createElement("span");
    label.textContent = `# ${tag}`;
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.title = "移除标签";
    rmBtn.textContent = "×";
    rmBtn.onclick = () => {
      biliCustomTags.splice(idx, 1);
      renderBiliCustomTags();
    };
    pill.appendChild(label);
    pill.appendChild(rmBtn);
    wrap.appendChild(pill);
  });
}

function addBiliCustomTagsFromInput() {
  const input = document.getElementById("bili-tag-input");
  if (!input) return;
  const raw = input.value.trim();
  if (!raw) return;
  const items = raw.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
  let added = 0;
  items.forEach((t) => {
    if (!biliCustomTags.includes(t)) {
      biliCustomTags.push(t);
      added += 1;
    }
  });
  input.value = "";
  if (added > 0) renderBiliCustomTags();
}

async function biliFetch(method, endpoint, body = null) {
  const path = api._resolvePath(endpoint);
  const token = localStorage.getItem("token") || localStorage.getItem("admin_token") || "";
  const headers = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const opts = { method, headers, credentials: "include" };
  if (body !== null) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.message || `HTTP ${resp.status}`);
  }
  return data;
}

function stopBiliQrPolling() {
  if (biliQrTimer) {
    clearInterval(biliQrTimer);
    biliQrTimer = null;
  }
  const box = document.getElementById("bili-qr-box");
  if (box) box.style.display = "none";
}

function renderBiliPartitions(partitions, selectedTids) {
  const wrap = document.getElementById("bili-partition-chips");
  if (!wrap) return;
  biliSelectedTids = (selectedTids || []).map((x) => Number(x));
  wrap.innerHTML = "";
  (partitions || []).forEach((p) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "provider-model-chip" + (biliSelectedTids.includes(Number(p.tid)) ? " active" : "");
    chip.textContent = p.name;
    chip.onclick = () => {
      const tid = Number(p.tid);
      if (biliSelectedTids.includes(tid)) {
        biliSelectedTids = biliSelectedTids.filter((x) => x !== tid);
        chip.classList.remove("active");
      } else {
        biliSelectedTids.push(tid);
        chip.classList.add("active");
      }
    };
    wrap.appendChild(chip);
  });
}

function renderBiliQuota(usage, runtime) {
  const limit = Number(usage.daily_token_limit || 0);
  const used = Number(usage.total_tokens || 0);
  const pct = limit > 0 ? Math.min(100, Number(usage.usage_percent || 0)) : 0;
  const exhausted = Boolean(usage.quota_exhausted) || (limit > 0 && used >= limit);

  const badge = document.getElementById("bili-quota-badge");
  const bar = document.getElementById("bili-token-bar");
  const nums = document.getElementById("bili-quota-numbers");
  const alertPill = document.getElementById("bili-runtime-alert");

  if (bar) {
    bar.style.width = `${pct}%`;
    bar.classList.remove("warn", "danger");
    if (exhausted) bar.classList.add("danger");
    else if (pct >= 75) bar.classList.add("warn");
  }
  if (badge) {
    badge.className = "bili-status-pill" + (exhausted ? " pill-danger" : pct >= 75 ? " pill-warn" : "");
    badge.textContent = exhausted
      ? "🔴 今日已停刷（已被收手机）"
      : limit === 0
      ? "🟢 无限额模式"
      : pct >= 75
      ? "🟡 额度即将见底"
      : "🟢 额度充足";
  }
  if (nums) {
    nums.textContent = limit > 0
      ? `今日已消耗 ${used.toLocaleString()} / ${limit.toLocaleString()} Tokens（剩余 ${Math.max(0, limit - used).toLocaleString()}，${pct}%）`
      : `今日已消耗 ${used.toLocaleString()} Tokens（未设上限）`;
  }
  if (alertPill) {
    if (runtime?.auth_invalid) {
      alertPill.style.display = "inline-block";
      alertPill.className = "bili-status-pill pill-danger";
      alertPill.textContent = "⚠️ 小号登录失效，请重新扫码";
    } else if (runtime?.in_risk_backoff) {
      alertPill.style.display = "inline-block";
      alertPill.className = "bili-status-pill pill-warn";
      alertPill.textContent = `⚠️ 风控冷却中（约 ${Math.ceil((runtime.risk_backoff_remain_seconds || 0) / 60)} 分钟）`;
    } else if (runtime?.last_error) {
      alertPill.style.display = "inline-block";
      alertPill.className = "bili-status-pill pill-warn";
      alertPill.textContent = `⚠️ ${runtime.last_error.slice(0, 42)}`;
    } else {
      alertPill.style.display = "none";
    }
  }

  const setTxt = (id, v) => {
    const el = document.getElementById(id);
    if (el) el.textContent = String(v);
  };
  setTxt("bili-stat-videos", usage.videos_browsed || 0);
  setTxt("bili-stat-comments", usage.today_comments || 0);
  setTxt("bili-stat-replies", usage.today_stranger_replies || 0);
  setTxt("bili-stat-io", `${(usage.prompt_tokens || 0).toLocaleString()} / ${(usage.completion_tokens || 0).toLocaleString()}`);
}

function formatMoodDelta(deltaObj) {
  if (!deltaObj || typeof deltaObj !== "object") return "";
  const map = { happy: "开心", wronged: "委屈", tsundere: "傲娇", lazy: "摸鱼", touched: "感动", shy: "害羞", alert: "警惕" };
  const parts = Object.entries(deltaObj)
    .filter(([, v]) => Number(v) !== 0)
    .map(([k, v]) => `${map[k] || k}${Number(v) > 0 ? "+" : ""}${v}`);
  return parts.length ? `💓 情绪变化：${parts.join(" / ")}` : "";
}

function formatBiliTime(isoStr) {
  if (!isoStr) return "";
  try {
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return String(isoStr);
    const pad = (n) => String(n).padStart(2, "0");
    return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}:${pad(dt.getSeconds())}`;
  } catch {
    return String(isoStr);
  }
}

async function loadBilibiliLists() {
  if (!state.activeCharId) return;
  const [logsRes, interRes] = await Promise.all([
    biliFetch("GET", `api/studio/bilibili/logs/${state.activeCharId}?limit=40`),
    biliFetch("GET", `api/studio/bilibili/interactions/${state.activeCharId}?limit=40`),
  ]);

  const logsWrap = document.getElementById("bili-logs-list");
  if (logsWrap) {
    const logs = logsRes.logs || [];
    if (!logs.length) {
      logsWrap.innerHTML = `<div style="color:var(--text-secondary); font-size:13px; padding:12px;">暂无刷站见闻记录，点击右上角「⚡ 立即刷一次」体验吧。</div>`;
    } else {
      logsWrap.innerHTML = logs.map((it) => {
        const statusMap = {
          posted: "✅ 已发表评论",
          dry_run: "🧪 演练模拟评论",
          skipped: "👀 仅浏览未评论",
          cooldown: "⏳ 评论冷却中未发",
          limit_reached: "🚫 今日评论已达上限",
          failed: "❌ 评论失败",
        };
        const badge = statusMap[it.comment_status] || it.comment_status;
        const srcTag = it.source_type === "master_at" ? "👑 主人@视频" : "📺 自主刷到";
        const moodStr = formatMoodDelta(it.mood_delta);
        const timeStr = formatBiliTime(it.created_at);
        const videoUrl = it.url || (it.bvid ? `https://www.bilibili.com/video/${it.bvid}` : (it.aid ? `https://www.bilibili.com/video/av${it.aid}` : ""));
        return `
          <div class="bili-item-card">
            <div class="bili-item-head">
              <div>
                <a class="bili-item-title" href="${escapeHtml(videoUrl || "#")}" target="_blank" rel="noopener">${escapeHtml(it.title || it.bvid)}</a>
                <div class="bili-item-meta">${srcTag} · 🕒 ${escapeHtml(timeStr || "-")} · UP: ${escapeHtml(it.author || "-")} · 兴趣分: <strong>${it.interest_score}/10</strong> · ${badge} ${moodStr ? "· " + escapeHtml(moodStr) : ""}</div>
                ${videoUrl ? `<div class="bili-item-meta">🔗 链接：<a href="${escapeHtml(videoUrl)}" target="_blank" rel="noopener" style="color:#7dd3fc; word-break:break-all;">${escapeHtml(videoUrl)}</a></div>` : ""}
              </div>
              <button class="btn btn-secondary btn-sm" onclick="window.deleteBiliLog(${it.id})">删除</button>
            </div>
            ${it.summary && it.summary !== it.reaction ? `<div class="bili-item-body">📝 见闻总结：${escapeHtml(it.summary)}</div>` : ""}
            <div class="bili-item-body">💭 观后感：${escapeHtml(it.reaction || "")}</div>
            ${it.comment_text ? `<div class="bili-item-comment">💬 评论内容：${escapeHtml(it.comment_text)}</div>` : ""}
          </div>
        `;
      }).join("");
    }
  }

  const interWrap = document.getElementById("bili-interactions-list");
  if (interWrap) {
    const list = interRes.interactions || [];
    if (!list.length) {
      interWrap.innerHTML = `<div style="color:var(--text-secondary); font-size:13px; padding:12px;">暂无评论回复或主人 @ 互动记录。</div>`;
    } else {
      interWrap.innerHTML = list.map((it) => {
        const who = it.is_master ? `👑 主人 (${escapeHtml(it.sender_name || it.sender_uid)})` : `👤 ${escapeHtml(it.sender_name || it.sender_uid)}`;
        const typeLabel = it.msg_type === "at_me" ? "@我来看视频" : "回复了我的评论";
        const statusMap = { replied: "✅ 已回复", dry_run: "🧪 演练回复", ignored: "⏭️ 已忽略", failed: "❌ 回复失败" };
        const moodStr = formatMoodDelta(it.mood_delta);
        const timeStr = formatBiliTime(it.created_at);
        const videoUrl = it.bvid ? `https://www.bilibili.com/video/${it.bvid}` : (it.aid ? `https://www.bilibili.com/video/av${it.aid}` : "");
        return `
          <div class="bili-item-card">
            <div class="bili-item-head">
              <div>
                <div style="font-size:13.5px; font-weight:600;">${who} · ${typeLabel} ·《${escapeHtml(it.video_title || ("av" + it.aid))}》</div>
                <div class="bili-item-meta">🕒 ${escapeHtml(timeStr || "-")} · ${statusMap[it.status] || it.status} ${it.memory_written ? "· 🧠 已沉淀主人记忆" : ""} ${moodStr ? "· " + escapeHtml(moodStr) : ""}</div>
                ${videoUrl ? `<div class="bili-item-meta">🔗 链接：<a href="${escapeHtml(videoUrl)}" target="_blank" rel="noopener" style="color:#7dd3fc; word-break:break-all;">${escapeHtml(videoUrl)}</a></div>` : ""}
              </div>
              <button class="btn btn-secondary btn-sm" onclick="window.deleteBiliInteraction(${it.id})">删除</button>
            </div>
            <div class="bili-item-body">📥 对方说：${escapeHtml(it.incoming_content || "")}</div>
            ${it.reply_content ? `<div class="bili-item-comment">📤 角色回复：${escapeHtml(it.reply_content)}</div>` : ""}
          </div>
        `;
      }).join("");
    }
  }
}

async function loadBilibiliPanel() {
  if (!state.activeCharId) return;
  try {
    const res = await biliFetch("GET", `api/studio/bilibili/config/${state.activeCharId}`);
    const cfg = res.config || {};
    renderBiliQuota(res.usage || {}, res.runtime || {});
    renderBiliPartitions(res.partitions || [], cfg.preferred_tids || []);

    const botStatus = document.getElementById("bili-bot-status");
    if (botStatus) {
      botStatus.textContent = cfg.has_cookie
        ? `🟢 已登录：${cfg.bot_name || "B站小号"} (UID: ${cfg.bot_uid || "未知"})`
        : "⚪ 未登录小号（可扫码登录或手动填 Cookie）";
    }

    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v ?? ""; };
    const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = Boolean(v); };

    setVal("bili-sessdata", "");
    setVal("bili-jct", "");
    setVal("bili-master-uid", cfg.master_bili_uid || "");
    setVal("bili-master-name", cfg.master_bili_name || "");
    setVal("bili-master-callname", cfg.bili_master_callname || "");
    setChk("bili-enabled", cfg.enabled);
    setChk("bili-dry-run", cfg.dry_run);
    setChk("bili-at-master", cfg.at_master_on_comment);
    setChk("bili-reply-others", cfg.reply_others_enabled);
    setChk("bili-reply-master-at", cfg.reply_master_at_enabled);
    setChk("bili-respect-sleep", cfg.respect_sleep);
    setChk("bili-inject-prompt", cfg.inject_to_prompt);
    setChk("bili-qq-sync", cfg.qq_sync_share_enabled);
    setChk("bili-notify-qq-exhausted", cfg.notify_qq_on_quota_exhausted);
    setChk("bili-strict-tag-filter", cfg.strict_tag_filter ?? 1);

    setVal("bili-daily-token-limit", cfg.daily_token_limit ?? 30000);
    setVal("bili-quota-mode", cfg.quota_persona_mode || "phone_taken");
    setVal("bili-quota-custom", cfg.quota_persona_custom || "");
    const customWrap = document.getElementById("bili-quota-custom-wrap");
    if (customWrap) customWrap.style.display = (cfg.quota_persona_mode === "custom") ? "block" : "none";

    const sources = cfg.sources || ["popular"];
    document.querySelectorAll(".bili-source-cb").forEach((cb) => {
      cb.checked = sources.includes(cb.value);
    });

    biliCustomTags = Array.isArray(cfg.interest_keywords) ? [...cfg.interest_keywords] : [];
    renderBiliCustomTags();
    setVal("bili-follow-uids", (cfg.follow_uids || []).join(", "));
    setVal("bili-interval", cfg.interval_minutes ?? 60);
    setVal("bili-jitter", cfg.jitter_minutes ?? 15);
    setVal("bili-poll-sec", cfg.poll_interval_seconds ?? 180);
    setVal("bili-max-videos", cfg.max_videos_per_run ?? 3);
    setVal("bili-max-age-days", cfg.max_video_age_days ?? 7);
    setVal("bili-min-score", cfg.comment_min_score ?? 8);
    setVal("bili-daily-comments", cfg.daily_comment_limit ?? 5);
    setVal("bili-comment-cooldown", cfg.comment_cooldown_minutes ?? 45);
    setVal("bili-daily-replies", cfg.daily_reply_limit ?? 15);
    setVal("bili-llm-max-tokens", cfg.llm_max_tokens ?? 2000);
    setVal("bili-max-turns", cfg.max_thread_turns_per_user ?? 2);

    await loadBilibiliLists();
  } catch (err) {
    showToast(`加载 B 站配置失败: ${err.message}`, "error");
  }
}

function initBilibiliHandlers() {
  const splitList = (raw) =>
    String(raw || "").split(/[,，\n]/).map((s) => s.trim()).filter(Boolean);

  const modeSel = document.getElementById("bili-quota-mode");
  if (modeSel) {
    modeSel.onchange = () => {
      const wrap = document.getElementById("bili-quota-custom-wrap");
      if (wrap) wrap.style.display = modeSel.value === "custom" ? "block" : "none";
    };
  }

  const btnAddTag = document.getElementById("btn-bili-add-tag");
  if (btnAddTag) btnAddTag.onclick = addBiliCustomTagsFromInput;
  const tagInput = document.getElementById("bili-tag-input");
  if (tagInput) {
    tagInput.onkeydown = (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        addBiliCustomTagsFromInput();
      }
    };
  }

  const btnSave = document.getElementById("btn-bili-save");
  if (btnSave) {
    btnSave.onclick = async () => {
      if (!state.activeCharId) return;
      // 保存前若输入框里还有未按回车的标签，自动一并加入
      addBiliCustomTagsFromInput();
      const sources = Array.from(document.querySelectorAll(".bili-source-cb"))
        .filter((cb) => cb.checked)
        .map((cb) => cb.value);
      const payload = {
        enabled: document.getElementById("bili-enabled")?.checked ? 1 : 0,
        dry_run: document.getElementById("bili-dry-run")?.checked ? 1 : 0,
        at_master_on_comment: document.getElementById("bili-at-master")?.checked ? 1 : 0,
        reply_others_enabled: document.getElementById("bili-reply-others")?.checked ? 1 : 0,
        reply_master_at_enabled: document.getElementById("bili-reply-master-at")?.checked ? 1 : 0,
        respect_sleep: document.getElementById("bili-respect-sleep")?.checked ? 1 : 0,
        inject_to_prompt: document.getElementById("bili-inject-prompt")?.checked ? 1 : 0,
        qq_sync_share_enabled: document.getElementById("bili-qq-sync")?.checked ? 1 : 0,
        notify_qq_on_quota_exhausted: document.getElementById("bili-notify-qq-exhausted")?.checked ? 1 : 0,
        strict_tag_filter: document.getElementById("bili-strict-tag-filter")?.checked ? 1 : 0,
        max_video_age_days: Number(document.getElementById("bili-max-age-days")?.value || 0),
        master_bili_uid: document.getElementById("bili-master-uid")?.value?.trim() || "",
        master_bili_name: document.getElementById("bili-master-name")?.value?.trim() || "",
        bili_master_callname: document.getElementById("bili-master-callname")?.value?.trim() || "",
        daily_token_limit: Number(document.getElementById("bili-daily-token-limit")?.value || 0),
        quota_persona_mode: document.getElementById("bili-quota-mode")?.value || "phone_taken",
        quota_persona_custom: document.getElementById("bili-quota-custom")?.value?.trim() || "",
        sources: sources.length ? sources : ["popular"],
        preferred_tids: biliSelectedTids,
        interest_keywords: [...biliCustomTags],
        follow_uids: splitList(document.getElementById("bili-follow-uids")?.value),
        interval_minutes: Number(document.getElementById("bili-interval")?.value || 60),
        jitter_minutes: Number(document.getElementById("bili-jitter")?.value || 15),
        poll_interval_seconds: Number(document.getElementById("bili-poll-sec")?.value || 180),
        max_videos_per_run: Number(document.getElementById("bili-max-videos")?.value || 3),
        comment_min_score: Number(document.getElementById("bili-min-score")?.value || 8),
        daily_comment_limit: Number(document.getElementById("bili-daily-comments")?.value || 5),
        comment_cooldown_minutes: Number(document.getElementById("bili-comment-cooldown")?.value || 45),
        daily_reply_limit: Number(document.getElementById("bili-daily-replies")?.value || 15),
        llm_max_tokens: Number(document.getElementById("bili-llm-max-tokens")?.value ?? 2000),
        max_thread_turns_per_user: Number(document.getElementById("bili-max-turns")?.value || 2),
      };
      const sess = document.getElementById("bili-sessdata")?.value?.trim();
      const jct = document.getElementById("bili-jct")?.value?.trim();
      if (sess) payload.cookie_sessdata = sess;
      if (jct) payload.cookie_bili_jct = jct;
      try {
        await biliFetch("PUT", `api/studio/bilibili/config/${state.activeCharId}`, payload);
        showToast("✅ 已保存自动刷 B 站配置！");
        await loadBilibiliPanel();
      } catch (err) {
        showToast(`保存失败: ${err.message}`, "error");
      }
    };
  }

  const btnRefresh = document.getElementById("btn-bili-refresh");
  if (btnRefresh) btnRefresh.onclick = () => loadBilibiliPanel();

  const btnResetQuota = document.getElementById("btn-bili-reset-quota");
  if (btnResetQuota) {
    btnResetQuota.onclick = async () => {
      if (!state.activeCharId) return;
      try {
        const res = await biliFetch("POST", `api/studio/bilibili/quota/reset/${state.activeCharId}`);
        showToast(res.message || "已重置今日额度");
        await loadBilibiliPanel();
      } catch (err) {
        showToast(`重置失败: ${err.message}`, "error");
      }
    };
  }

  const btnResolve = document.getElementById("btn-bili-resolve-master");
  if (btnResolve) {
    btnResolve.onclick = async () => {
      const uid = document.getElementById("bili-master-uid")?.value?.trim() || "";
      if (!uid) { showToast("请先输入主人 B 站数字 UID", "warning"); return; }
      try {
        const res = await biliFetch("POST", "api/studio/bilibili/resolve-master", { uid, char_id: state.activeCharId });
        if (res.user?.name) {
          const nameInput = document.getElementById("bili-master-name");
          if (nameInput) nameInput.value = res.user.name;
          showToast(`已识别大号：${res.user.name}`);
        }
      } catch (err) {
        showToast(`解析失败: ${err.message}`, "error");
      }
    };
  }

  const btnQrOpen = document.getElementById("btn-bili-qr-open");
  if (btnQrOpen) {
    btnQrOpen.onclick = async () => {
      if (!state.activeCharId) return;
      stopBiliQrPolling();
      try {
        const res = await biliFetch("POST", "api/studio/bilibili/qrcode/generate");
        const qrUrl = res.url;
        const qrKey = res.qrcode_key;
        const box = document.getElementById("bili-qr-box");
        const img = document.getElementById("bili-qr-img");
        const tip = document.getElementById("bili-qr-tip");
        if (img) img.src = `https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=${encodeURIComponent(qrUrl)}`;
        if (tip) tip.textContent = "请打开手机 B 站 App 扫码登录小号...";
        if (box) box.style.display = "block";

        biliQrTimer = setInterval(async () => {
          try {
            const p = await biliFetch("GET", `api/studio/bilibili/qrcode/poll?qrcode_key=${encodeURIComponent(qrKey)}&char_id=${state.activeCharId}`);
            if (tip) tip.textContent = p.message || "等待扫码...";
            if (p.status === "success") {
              stopBiliQrPolling();
              showToast(p.message || "扫码登录成功！");
              await loadBilibiliPanel();
            } else if (p.status === "expired" || p.status === "error") {
              stopBiliQrPolling();
              showToast(p.message || "二维码已失效", "warning");
            }
          } catch (e) {
            stopBiliQrPolling();
          }
        }, 2500);
      } catch (err) {
        showToast(`生成二维码失败: ${err.message}`, "error");
      }
    };
  }

  const btnQrCancel = document.getElementById("btn-bili-qr-cancel");
  if (btnQrCancel) btnQrCancel.onclick = stopBiliQrPolling;

  const btnClearCookie = document.getElementById("btn-bili-clear-cookie");
  if (btnClearCookie) {
    btnClearCookie.onclick = async () => {
      if (!state.activeCharId) return;
      try {
        await biliFetch("PUT", `api/studio/bilibili/config/${state.activeCharId}`, { clear_cookie: true });
        showToast("已退出并清空 B 站小号凭证");
        await loadBilibiliPanel();
      } catch (err) {
        showToast(`操作失败: ${err.message}`, "error");
      }
    };
  }

  const btnSurf = document.getElementById("btn-bili-run-surf");
  if (btnSurf) {
    btnSurf.onclick = async () => {
      if (!state.activeCharId) return;
      btnSurf.disabled = true;
      btnSurf.textContent = "⏳ 正在刷B站...";
      try {
        const res = await biliFetch("POST", `api/studio/bilibili/run-surf/${state.activeCharId}`);
        showToast(res.message || "刷站完成", res.ok ? "success" : "warning");
        await loadBilibiliPanel();
      } catch (err) {
        showToast(`刷站失败: ${err.message}`, "error");
      } finally {
        btnSurf.disabled = false;
        btnSurf.textContent = "⚡ 立即刷一次";
      }
    };
  }

  const btnPoll = document.getElementById("btn-bili-run-poll");
  if (btnPoll) {
    btnPoll.onclick = async () => {
      if (!state.activeCharId) return;
      btnPoll.disabled = true;
      btnPoll.textContent = "⏳ 正在检查...";
      try {
        const res = await biliFetch("POST", `api/studio/bilibili/run-poll/${state.activeCharId}`);
        showToast(res.message || "消息检查完成", res.ok ? "success" : "warning");
        await loadBilibiliPanel();
      } catch (err) {
        showToast(`检查失败: ${err.message}`, "error");
      } finally {
        btnPoll.disabled = false;
        btnPoll.textContent = "📬 立即查回复/@";
      }
    };
  }

  const subLogs = document.getElementById("bili-subtab-logs");
  const subInter = document.getElementById("bili-subtab-interactions");
  if (subLogs && subInter) {
    subLogs.onclick = () => {
      biliCurrentSubtab = "logs";
      subLogs.classList.add("active");
      subInter.classList.remove("active");
      document.getElementById("bili-logs-list").style.display = "flex";
      document.getElementById("bili-interactions-list").style.display = "none";
    };
    subInter.onclick = () => {
      biliCurrentSubtab = "interactions";
      subInter.classList.add("active");
      subLogs.classList.remove("active");
      document.getElementById("bili-logs-list").style.display = "none";
      document.getElementById("bili-interactions-list").style.display = "flex";
    };
  }

  const btnClearList = document.getElementById("btn-bili-clear-list");
  if (btnClearList) {
    btnClearList.onclick = async () => {
      if (!state.activeCharId) return;
      const ep = biliCurrentSubtab === "logs"
        ? `api/studio/bilibili/logs/clear/${state.activeCharId}`
        : `api/studio/bilibili/interactions/clear/${state.activeCharId}`;
      try {
        await biliFetch("DELETE", ep);
        showToast("已清空列表");
        await loadBilibiliLists();
      } catch (err) {
        showToast(`清空失败: ${err.message}`, "error");
      }
    };
  }

  window.deleteBiliLog = async (id) => {
    try {
      await biliFetch("DELETE", `api/studio/bilibili/logs/${id}`);
      await loadBilibiliLists();
    } catch (err) {
      showToast(`删除失败: ${err.message}`, "error");
    }
  };
  window.deleteBiliInteraction = async (id) => {
    try {
      await biliFetch("DELETE", `api/studio/bilibili/interactions/${id}`);
      await loadBilibiliLists();
    } catch (err) {
      showToast(`删除失败: ${err.message}`, "error");
    }
  };
}

document.addEventListener("DOMContentLoaded", initBilibiliHandlers);
