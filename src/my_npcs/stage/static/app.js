/**
 * O Circo Digital • Gibi Ao Vivo — Aplicação Frontend (Vanilla ES Module)
 * APIs DOM puras (somente textContent, zero innerHTML) para proteção rigorosa contra XSS.
 */

const STORAGE_KEYS = {
  userName: "digital_circus_user_name",
  viewMode: "digital_circus_view_mode",
  audioEnabled: "digital_circus_audio_enabled",
  audioClaim: "digital_circus_audio_claim",
  sidebarCollapsed: "digital_circus_sidebar_collapsed",
};

const MOBILE_SIDEBAR_MEDIA_QUERY = "(max-width: 980px)";
const CENSOR_BAR_GLYPHS = ["★#$%!", "🎪BEEP!", "@#★%!", "%★$#!"];

const AUDIO_CHANNEL_NAME = "digital_circus_audio_v1";
const BETWEEN_CLIPS_DELAY_MS = 350;
const SCENE_PLAYBACK_FALLBACK_MS = 6000;
const CLAIM_TIE_WINDOW_MS = 250;

const TAB_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `tab-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

const DEFAULT_ACCENT = "#9d4edd";
const GUEST_AVATAR_IMAGE = "/static/assets/guest.jpg";
const DEFAULT_GUEST_NAME = "Você";
const DEFAULT_QUICK_PROMPT =
  "Uma porta misteriosa e brilhante escrita SAÍDA acabou de aparecer no meio da tenda do circo e todo mundo ficou em choque!";

const FEMININE_NPC_IDS = new Set(["pomni", "ragatha", "gangle", "zooble"]);
const MASCULINE_NPC_IDS = new Set(["jax", "caine", "kinger"]);

const SCENE_PARTICIPANT_PRESETS = {
  classic: ["pomni", "jax", "ragatha"],
  chaos: ["pomni", "jax", "caine", "zooble"],
};

const SAFE_COLOR_RE =
  /^(#[0-9a-fA-F]{3,8}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\))$/;
const SAFE_IMAGE_PATH_RE = /^\/static\/[a-zA-Z0-9._/-]+$/;
const SAFE_AUDIO_URL_RE = /^\/api\/audio\/[a-zA-Z0-9_-]+$/;

const SPONTANEOUS_PACES = {
  lively: { min: 10, max: 20, turns: 4, delay: 1.8 },
  natural: { min: 15, max: 35, turns: 4, delay: 1.8 },
  chill: { min: 30, max: 60, turns: 4, delay: 1.8 },
};

// Shared single audio player so characters NEVER talk over each other
const stageAudio = new Audio();
stageAudio.preload = "auto";

// Cross-tab coordination channel so two open tabs NEVER speak simultaneously
let audioChannel = null;
if (typeof BroadcastChannel === "function") {
  try {
    audioChannel = new BroadcastChannel(AUDIO_CHANNEL_NAME);
  } catch {
    audioChannel = null;
  }
}

// ============================================================================
// Application State
// ============================================================================
const state = {
  viewMode: "gibi",
  sidebar: {
    desktopCollapsed: false,
    mobileOpen: false,
    isMobile: false,
  },
  npcs: [],
  npcMap: new Map(),
  sceneParticipants: new Set(),
  hasCustomParticipants: false,
  sceneRunning: false,
  activeSceneId: null,
  tts: {
    enabled: false,
    provider: "off",
    model: null,
    known: false,
  },
  voices: {
    loaded: false,
    loading: false,
    error: null,
    tts_provider: "off",
    tts_enabled: false,
    gemini_voices: [],
    macos_voices: [],
  },
  voiceModal: {
    npcId: null,
    lastTrigger: null,
    lastTriggerNpcId: null,
    previewSeq: 0,
    isPreviewing: false,
    isSaving: false,
    previewVoiceLabel: "",
  },
  audio: {
    enabled: true,
    unlocked: false,
    blockedByAutoplay: false,
    queue: [], // Ordered clips: { messageId, npcId, npcName, accent, audioUrl, manual, retriedOnDemand }
    current: null,
    autoQueuedIds: new Set(),
    playSeq: 0,
    activeSeq: -1,
    handledFailureSeq: -1,
    betweenClipsTimer: null,
    lastClaimTs: 0,
    lastClaimManual: false,
  },
  sceneAudioBatches: new Map(), // scene_id -> SceneAudioBatch
  directReplyBatch: null, // Active local composer batch for direct human messages
  panelsByMessageId: new Map(), // message_id -> PanelRecord
  allNpcPanels: [], // PanelRecord[]
  pendingAudioByMessageId: new Map(), // message_id -> { audioUrl, npcId, npcName, sceneId }
  spontaneous: {
    enabled: false,
    min_interval_seconds: 15,
    max_interval_seconds: 35,
    turns_per_burst: 4,
    turn_delay_seconds: 1.8,
    bursts_completed: 0,
    max_bursts: 5,
    reason: null,
    hasSyncedControls: false,
  },
  typingMap: new Map(), // npc_id -> { npc_id, npc_name, avatar_emoji, avatar_image, accent_color }
  renderedEventKeys: new Set(),
  panelCount: 0,
  eventSource: null,
  reconnectTimer: null,
  isUserNearBottom: true,
  isStartingScene: false,
  isSendingMessage: false,
  isResetting: false,
  isReflecting: false,
  isTogglingSpontaneous: false,
  openDiaryNpcId: null,
  diaryRequestSeq: 0,
  lastDiaryTrigger: null,
  lastResetTrigger: null,
};

// ============================================================================
// DOM References
// ============================================================================
const dom = {
  // Header & Workspace Sidebar
  workspace: document.getElementById("workspace"),
  sidebar: document.getElementById("director-sidebar"),
  sidebarBackdrop: document.getElementById("sidebar-backdrop"),
  sidebarToggleBtn: document.getElementById("sidebar-toggle-btn"),
  viewModeGibiBtn: document.getElementById("view-mode-gibi-btn"),
  viewModeChatBtn: document.getElementById("view-mode-chat-btn"),
  audioToggleBtn: document.getElementById("audio-toggle-btn"),
  audioToggleIcon: document.getElementById("audio-toggle-icon"),
  audioToggleLabel: document.getElementById("audio-toggle-label"),
  reflectNowBtn: document.getElementById("reflect-now-btn"),
  newEpisodeBtn: document.getElementById("new-episode-btn"),
  connectionPill: document.getElementById("connection-pill"),
  connectionLabel: document.getElementById("connection-label"),

  // Stage Audio Bar
  stageAudioBar: document.getElementById("stage-audio-bar"),
  audioUnlockBanner: document.getElementById("audio-unlock-banner"),
  audioPreparingBar: document.getElementById("audio-preparing-bar"),
  audioPreparingText: document.getElementById("audio-preparing-text"),
  audioPreparingFill: document.getElementById("audio-preparing-fill"),
  nowSpeakingBar: document.getElementById("now-speaking-bar"),
  nowSpeakingText: document.getElementById("now-speaking-text"),
  audioQueueBadge: document.getElementById("audio-queue-badge"),
  audioSkipBtn: document.getElementById("audio-skip-btn"),
  audioStopBtn: document.getElementById("audio-stop-btn"),

  // Cast
  refreshCastBtn: document.getElementById("refresh-cast-btn"),
  castList: document.getElementById("cast-list"),

  // Spontaneous Banter
  spontaneousPanel: document.getElementById("spontaneous-panel"),
  spontaneousStatusBadge: document.getElementById("spontaneous-status-badge"),
  spontaneousLiveBanner: document.getElementById("spontaneous-live-banner"),
  spontaneousLiveText: document.getElementById("spontaneous-live-text"),
  spontaneousBudgetText: document.getElementById("spontaneous-budget-text"),
  spontaneousBudgetBar: document.getElementById("spontaneous-budget-bar"),
  spontaneousPace: document.getElementById("spontaneous-pace"),
  spontaneousCap: document.getElementById("spontaneous-cap"),
  spontaneousToggleBtn: document.getElementById("spontaneous-toggle-btn"),
  spontaneousToggleIcon: document.getElementById("spontaneous-toggle-icon"),
  spontaneousToggleLabel: document.getElementById("spontaneous-toggle-label"),

  // Scene Director
  sceneStatusBadge: document.getElementById("scene-status-badge"),
  sceneForm: document.getElementById("scene-form"),
  sceneTopic: document.getElementById("scene-topic"),
  presetChips: document.getElementById("preset-chips"),
  sceneParticipants: document.getElementById("scene-participants"),
  participantsCount: document.getElementById("participants-count"),
  participantsShortcuts: document.getElementById("participants-shortcuts"),
  starterNpc: document.getElementById("starter-npc"),
  maxTurns: document.getElementById("max-turns"),
  maxTurnsValue: document.getElementById("max-turns-value"),
  startSceneBtn: document.getElementById("start-scene-btn"),
  startSceneLabel: document.getElementById("start-scene-label"),
  stopSceneBtn: document.getElementById("stop-scene-btn"),

  // Main Stage
  gibiMasthead: document.getElementById("gibi-masthead"),
  gibiIssueBadge: document.getElementById("gibi-issue-badge"),
  stageFeed: document.getElementById("stage-feed"),
  emptyState: document.getElementById("empty-state"),
  quickStartBtn: document.getElementById("quick-start-btn"),
  quickSpontaneousBtn: document.getElementById("quick-spontaneous-btn"),
  focusChatBtn: document.getElementById("focus-chat-btn"),
  messagesList: document.getElementById("messages-list"),
  typingContainer: document.getElementById("typing-container"),
  jumpLatestBtn: document.getElementById("jump-latest-btn"),

  // Composer
  chatForm: document.getElementById("chat-form"),
  userNameInput: document.getElementById("user-name"),
  targetNpcSelect: document.getElementById("target-npc"),
  chatInput: document.getElementById("chat-input"),
  sendBtn: document.getElementById("send-btn"),

  // Memory Diary Dialog
  diaryDialog: document.getElementById("diary-dialog"),
  diaryCloseX: document.getElementById("diary-close-x"),
  diaryAvatarSlot: document.getElementById("diary-avatar-slot"),
  diaryTitle: document.getElementById("diary-title"),
  diarySubtitle: document.getElementById("diary-subtitle"),
  diaryStoragePath: document.getElementById("diary-storage-path"),
  diaryBody: document.getElementById("diary-body"),
  diaryReflectBtn: document.getElementById("diary-reflect-btn"),
  diaryReflectLabel: document.getElementById("diary-reflect-label"),
  diaryClearBtn: document.getElementById("diary-clear-btn"),
  diaryCloseBtn: document.getElementById("diary-close-btn"),

  // Voice Picker & Audition Dialog
  voiceDialog: document.getElementById("voice-dialog"),
  voiceCloseX: document.getElementById("voice-close-x"),
  voiceAvatarSlot: document.getElementById("voice-avatar-slot"),
  voiceDialogTitle: document.getElementById("voice-dialog-title"),
  voiceDialogSubtitle: document.getElementById("voice-dialog-subtitle"),
  voiceActiveBadge: document.getElementById("voice-active-badge"),
  voiceProviderBar: document.getElementById("voice-provider-bar"),
  voiceProviderLabel: document.getElementById("voice-provider-label"),
  voiceReloadBtn: document.getElementById("voice-reload-btn"),
  voiceCatalogError: document.getElementById("voice-catalog-error"),
  voiceGeminiSelect: document.getElementById("voice-gemini-select"),
  voiceGeminiActiveTag: document.getElementById("voice-gemini-active-tag"),
  voiceGeminiVibe: document.getElementById("voice-gemini-vibe"),
  voiceStyleHint: document.getElementById("voice-style-hint"),
  voiceMacosDetails: document.getElementById("voice-macos-details"),
  voiceMacosSummaryLabel: document.getElementById("voice-macos-summary-label"),
  voiceMacosActiveTag: document.getElementById("voice-macos-active-tag"),
  voiceMacosSelect: document.getElementById("voice-macos-select"),
  voiceMacosVibe: document.getElementById("voice-macos-vibe"),
  voiceSampleInput: document.getElementById("voice-sample-input"),
  voiceResetSampleBtn: document.getElementById("voice-reset-sample-btn"),
  voicePreviewStatus: document.getElementById("voice-preview-status"),
  voicePreviewStatusText: document.getElementById("voice-preview-status-text"),
  voicePreviewStopBtn: document.getElementById("voice-preview-stop-btn"),
  voicePreviewBtn: document.getElementById("voice-preview-btn"),
  voicePreviewLabel: document.getElementById("voice-preview-label"),
  voiceSaveBtn: document.getElementById("voice-save-btn"),
  voiceSaveLabel: document.getElementById("voice-save-label"),
  voiceCloseBtn: document.getElementById("voice-close-btn"),

  // New Episode / Reset Dialog
  resetDialog: document.getElementById("reset-dialog"),
  resetCloseX: document.getElementById("reset-close-x"),
  resetForgetLearned: document.getElementById("reset-forget-learned"),
  resetDiaryWarning: document.getElementById("reset-diary-warning"),
  resetCancelBtn: document.getElementById("reset-cancel-btn"),
  resetConfirmBtn: document.getElementById("reset-confirm-btn"),
  resetConfirmLabel: document.getElementById("reset-confirm-label"),

  // Toast Region
  toastRegion: document.getElementById("toast-region"),
};

// ============================================================================
// Security & Formatting Helpers
// ============================================================================
function sanitizeColor(color) {
  if (typeof color === "string" && SAFE_COLOR_RE.test(color.trim())) {
    return color.trim();
  }
  return DEFAULT_ACCENT;
}

function sanitizeImageUrl(rawUrl) {
  if (typeof rawUrl !== "string") return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || trimmed.includes("..") || trimmed.startsWith("//")) {
    return null;
  }
  if (!SAFE_IMAGE_PATH_RE.test(trimmed)) {
    return null;
  }
  return trimmed;
}

function sanitizeAudioUrl(rawUrl) {
  if (typeof rawUrl !== "string") return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || !SAFE_AUDIO_URL_RE.test(trimmed)) {
    return null;
  }
  return trimmed;
}

function buildSafeDocsUrl(rawUrl, port) {
  try {
    const candidate = rawUrl || (port ? `http://127.0.0.1:${port}` : "");
    if (!candidate) return null;
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    return `${parsed.origin}/docs`;
  } catch {
    return null;
  }
}

function formatTime(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("pt-BR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatDateTime(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatMemoryCount(count) {
  const n = Number.isFinite(count) ? Math.max(0, Math.floor(count)) : 0;
  return `${n} ${n === 1 ? "memória" : "memórias"}`;
}

function formatDiaryTitle(npcId, npcName) {
  const normalizedId = typeof npcId === "string" ? npcId.toLowerCase() : "";
  if (FEMININE_NPC_IDS.has(normalizedId)) {
    return `Diário da ${npcName}`;
  }
  if (MASCULINE_NPC_IDS.has(normalizedId)) {
    return `Diário do ${npcName}`;
  }
  return `Diário de ${npcName}`;
}

function formatNpcWithArticle(npcId, npcName) {
  const normalizedId = typeof npcId === "string" ? npcId.toLowerCase() : "";
  if (FEMININE_NPC_IDS.has(normalizedId)) {
    return `a ${npcName}`;
  }
  if (MASCULINE_NPC_IDS.has(normalizedId)) {
    return `o ${npcName}`;
  }
  return npcName;
}

function getEffectiveTtsProvider() {
  if (state.voices.loaded && state.voices.tts_provider) {
    return state.voices.tts_provider;
  }
  return state.tts.provider || "gemini_tts";
}

function getActiveVoiceLabel(npc) {
  const voice = npc && npc.voice && typeof npc.voice === "object" ? npc.voice : null;
  if (!voice) return "";
  const provider = getEffectiveTtsProvider();
  if (provider === "macos") {
    return voice.macos_voice || voice.gemini_voice || "";
  }
  return voice.gemini_voice || voice.macos_voice || "";
}

function formatVoiceBadgeText(npc) {
  const voice = npc && npc.voice && typeof npc.voice === "object" ? npc.voice : null;
  const parts = [];
  if (voice && voice.gemini_voice) {
    parts.push(`Gemini: ${voice.gemini_voice}`);
  }
  if (voice && voice.macos_voice) {
    parts.push(`macOS: ${voice.macos_voice}`);
  }
  return parts.length > 0 ? `🎙️ ${parts.join(" • ")}` : "🎙️ Voz padrão";
}

function getDefaultSampleLine(npc) {
  if (npc && typeof npc.sample_line === "string" && npc.sample_line.trim()) {
    return npc.sample_line.trim();
  }
  const name = (npc && npc.name) || "personagem";
  return `Olá! Eu sou ${name} aqui no Circo Digital!`;
}

function localizeTargetDisplay(targetName) {
  if (typeof targetName !== "string") return "";
  const trimmed = targetName.trim();
  if (!trimmed) return "";
  const lower = trimmed.toLowerCase();
  if (lower === "everyone" || lower === "all") return "Todos";
  if (lower === "audience") return "Plateia";
  if (lower === "you") return DEFAULT_GUEST_NAME;
  return trimmed;
}

function localizeRecentRole(role) {
  const lower = typeof role === "string" ? role.toLowerCase() : "";
  if (lower === "user") return "você";
  if (lower === "assistant") return "personagem";
  if (lower === "system") return "sistema";
  return role || "fala";
}

function createPortraitNode({ imageUrl, emoji, alt }) {
  const safeSrc = sanitizeImageUrl(imageUrl);
  const fallbackEmoji = emoji || "🎭";

  const makeFallback = () => {
    const span = document.createElement("span");
    span.className = "portrait-fallback";
    span.setAttribute("aria-hidden", "true");
    span.textContent = fallbackEmoji;
    return span;
  };

  if (!safeSrc) {
    return makeFallback();
  }

  const img = document.createElement("img");
  img.className = "portrait-img";
  img.src = safeSrc;
  img.alt = alt || "";
  img.loading = "lazy";
  img.decoding = "async";
  img.addEventListener(
    "error",
    () => {
      if (img.parentNode) {
        img.replaceWith(makeFallback());
      }
    },
    { once: true }
  );
  return img;
}

function createEqualizerNode() {
  const eq = document.createElement("span");
  eq.className = "audio-eq";
  eq.setAttribute("aria-hidden", "true");
  eq.append(
    document.createElement("span"),
    document.createElement("span"),
    document.createElement("span"),
    document.createElement("span")
  );
  return eq;
}

function normalizeCensorSpans(text, censoredSpans) {
  const safeText = typeof text === "string" ? text : "";
  const codePoints = Array.from(safeText);
  if (
    codePoints.length === 0 ||
    !Array.isArray(censoredSpans) ||
    censoredSpans.length === 0
  ) {
    return { codePoints, spans: [] };
  }

  const valid = [];
  for (const span of censoredSpans) {
    if (!Array.isArray(span) || span.length < 2) continue;
    const start = span[0];
    const end = span[1];
    if (
      !Number.isInteger(start) ||
      !Number.isInteger(end) ||
      start < 0 ||
      start >= end ||
      end > codePoints.length
    ) {
      continue;
    }
    valid.push([start, end]);
  }

  if (valid.length === 0) {
    return { codePoints, spans: [] };
  }

  valid.sort((a, b) => a[0] - b[0] || b[1] - a[1]);

  const merged = [];
  for (const [start, end] of valid) {
    const prev = merged[merged.length - 1];
    if (prev && start < prev[1]) {
      prev[1] = Math.max(prev[1], end);
    } else {
      merged.push([start, end]);
    }
  }

  return { codePoints, spans: merged };
}

function renderMessageTextWithCensor(containerEl, text, censoredSpans) {
  const safeText = typeof text === "string" ? text : "";
  const { codePoints, spans } = normalizeCensorSpans(safeText, censoredSpans);

  if (spans.length === 0) {
    containerEl.textContent = safeText;
    return 0;
  }

  const fragment = document.createDocumentFragment();
  let cursor = 0;

  spans.forEach(([start, end], index) => {
    if (start > cursor) {
      fragment.appendChild(
        document.createTextNode(codePoints.slice(cursor, start).join(""))
      );
    }

    const bar = document.createElement("span");
    const variantIdx = index % CENSOR_BAR_GLYPHS.length;
    bar.className = `censor-bar censor-bar-v${variantIdx}`;
    bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", "palavrão censurado pelo Caine");
    bar.title = "🎪 Censurado pelo Caine!";
    bar.textContent = CENSOR_BAR_GLYPHS[variantIdx];
    fragment.appendChild(bar);

    cursor = end;
  });

  if (cursor < codePoints.length) {
    fragment.appendChild(
      document.createTextNode(codePoints.slice(cursor).join(""))
    );
  }

  containerEl.replaceChildren(fragment);
  return spans.length;
}

function pickComicSfx(text, isUser, censoredCount = 0) {
  if (isUser) {
    return { label: "ESTRELA!", tone: "star" };
  }
  if (Number(censoredCount) > 0) {
    return { label: "🎪 BEEP!", tone: "censor" };
  }
  const safeText = typeof text === "string" ? text : "";
  if (/\?!|!\?/.test(safeText)) {
    return { label: "EITA?!", tone: "gasp" };
  }
  if (
    /\b(ha(?:ha)+|he(?:he)+|hi(?:hi)+|ho(?:ho)+|ka(?:ka)+|k{3,}|rs(?:rs)+|lmao|lol)\b/i.test(
      safeText
    )
  ) {
    return { label: "HAHA!", tone: "laugh" };
  }
  if (/!/.test(safeText)) {
    return { label: "OPA!", tone: "whoa" };
  }
  if (/\?/.test(safeText)) {
    return { label: "UÉ?", tone: "huh" };
  }
  if (/\.\.\.|…/.test(safeText)) {
    return { label: "HMM...", tone: "hmm" };
  }
  return { label: "PLIM!", tone: "pop" };
}

function makeEventKey(evt) {
  if (!evt || typeof evt !== "object") return "";
  if (
    evt.type === "message" &&
    typeof evt.message_id === "string" &&
    evt.message_id.trim()
  ) {
    return `message|${evt.message_id.trim()}`;
  }
  const memoriesText = Array.isArray(evt.memories)
    ? evt.memories.join(";")
    : "";
  const parts = [
    evt.type || "unknown",
    evt.scene_id || "",
    evt.sender_id || evt.npc_id || evt.starter_npc_id || "",
    evt.timestamp || "",
    evt.text || evt.topic || evt.reason || memoriesText,
  ];
  return parts.join("|");
}

async function apiRequest(path, options = {}) {
  const response = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  let data = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await response.json().catch(() => null);
  }

  if (!response.ok) {
    const detail =
      (data && (data.detail || data.message || data.error)) ||
      `Erro na requisição (${response.status})`;
    throw new Error(
      typeof detail === "string" ? detail : JSON.stringify(detail)
    );
  }

  return data;
}

// ============================================================================
// Scene-Synchronized Audio Queue, Cross-Tab Lock & Mute Playback Engine
// ============================================================================
function normalizeId(value) {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function isTabVisible() {
  return (
    typeof document === "undefined" ||
    !document.visibilityState ||
    document.visibilityState === "visible"
  );
}

function broadcastAudioMessage(payload) {
  if (!payload || typeof payload !== "object") return;
  const message = {
    ...payload,
    tabId: TAB_ID,
  };
  if (audioChannel) {
    try {
      audioChannel.postMessage(message);
    } catch {
      // Ignore channel post errors (e.g., closed channel)
    }
  }
}

function claimCrossTabPlayback({ manual = false } = {}) {
  const claimTs = Date.now();
  state.audio.lastClaimTs = claimTs;
  state.audio.lastClaimManual = Boolean(manual);

  const payload = {
    type: "claim_playback",
    claimTs,
    manual: Boolean(manual),
  };
  broadcastAudioMessage(payload);

  // Fallback for environments where BroadcastChannel is unavailable
  try {
    window.localStorage.setItem(
      STORAGE_KEYS.audioClaim,
      JSON.stringify({
        tabId: TAB_ID,
        claimTs,
        manual: Boolean(manual),
        nonce: Math.random().toString(36).slice(2, 8),
      })
    );
  } catch {
    // Ignore storage errors
  }
}

function shouldYieldPlaybackClaim(incoming) {
  if (!incoming || typeof incoming !== "object") return true;
  const hasActiveLocalPlayback =
    state.audio.current !== null ||
    state.audio.queue.length > 0 ||
    state.audio.betweenClipsTimer !== null;
  if (!hasActiveLocalPlayback || state.audio.lastClaimTs === 0) {
    return true;
  }

  const incomingTs = Number(incoming.claimTs);
  if (!Number.isFinite(incomingTs) || incomingTs <= 0) {
    return true;
  }

  const incomingManual = Boolean(incoming.manual);
  if (incomingManual && !state.audio.lastClaimManual) {
    return true;
  }
  if (!incomingManual && state.audio.lastClaimManual) {
    // Only yield manual playback if the incoming claim is meaningfully newer
    return incomingTs - state.audio.lastClaimTs > CLAIM_TIE_WINDOW_MS;
  }

  const delta = incomingTs - state.audio.lastClaimTs;
  if (delta > CLAIM_TIE_WINDOW_MS) {
    return true;
  }
  if (Math.abs(delta) <= CLAIM_TIE_WINDOW_MS) {
    if (incomingTs > state.audio.lastClaimTs) return true;
    if (incomingTs === state.audio.lastClaimTs) {
      return String(incoming.tabId || "") > TAB_ID;
    }
    return false;
  }
  return false;
}

function handleCrossTabAudioMessage(data) {
  if (!data || typeof data !== "object") return;
  if (data.tabId === TAB_ID) return;

  if (data.type === "claim_playback") {
    if (shouldYieldPlaybackClaim(data)) {
      stopAudioPlayback({ clearQueue: true });
    }
    return;
  }

  if (data.type === "set_muted") {
    const nextEnabled = !Boolean(data.muted);
    if (state.audio.enabled !== nextEnabled) {
      setAudioEnabled(nextEnabled, {
        persist: false,
        broadcast: false,
        announce: false,
      });
    } else if (!nextEnabled) {
      stageAudio.muted = true;
      stageAudio.volume = 0;
      stopAudioPlayback({ clearQueue: true });
    }
  }
}

function initCrossTabAudioSync() {
  if (audioChannel) {
    audioChannel.addEventListener("message", (event) => {
      handleCrossTabAudioMessage(event.data);
    });
  }

  window.addEventListener("storage", (event) => {
    if (!event) return;
    if (event.key === STORAGE_KEYS.audioEnabled) {
      const nextEnabled = event.newValue !== "false";
      if (state.audio.enabled !== nextEnabled) {
        setAudioEnabled(nextEnabled, {
          persist: false,
          broadcast: false,
          announce: false,
        });
      } else if (!nextEnabled) {
        stageAudio.muted = true;
        stageAudio.volume = 0;
        stopAudioPlayback({ clearQueue: true });
      }
      return;
    }

    if (event.key === STORAGE_KEYS.audioClaim && event.newValue) {
      try {
        const parsed = JSON.parse(event.newValue);
        if (parsed && parsed.tabId && parsed.tabId !== TAB_ID) {
          handleCrossTabAudioMessage({
            type: "claim_playback",
            tabId: parsed.tabId,
            claimTs: parsed.claimTs,
            manual: parsed.manual,
          });
        }
      } catch {
        // Ignore malformed storage payload
      }
    }
  });
}

function loadSavedAudioPreference() {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEYS.audioEnabled);
    if (stored === "false") return false;
  } catch {
    // Ignore storage errors
  }
  return true;
}

function updateAudioToggleUI() {
  const enabled = state.audio.enabled;
  const serverOff = state.tts.known && !state.tts.enabled;

  dom.audioToggleBtn.classList.toggle("is-audio-on", enabled);
  dom.audioToggleBtn.classList.toggle("is-audio-off", !enabled);
  dom.audioToggleBtn.classList.toggle("is-tts-disabled", serverOff);
  dom.audioToggleBtn.setAttribute("aria-pressed", String(enabled));

  if (enabled) {
    dom.audioToggleIcon.textContent = "🔊";
    dom.audioToggleLabel.textContent = "Som Ligado";
    const label = serverOff
      ? "Som ligado no navegador (voz desativada no servidor)"
      : "Som automático ligado — clique para silenciar";
    dom.audioToggleBtn.title = label;
    dom.audioToggleBtn.setAttribute("aria-label", label);
  } else {
    dom.audioToggleIcon.textContent = "🔇";
    dom.audioToggleLabel.textContent = "Mudo";
    const label = "Mudo — clique para ligar o som";
    dom.audioToggleBtn.title = label;
    dom.audioToggleBtn.setAttribute("aria-label", label);
  }
}

function setAudioEnabled(
  enabled,
  { persist = true, broadcast = true, announce = false } = {}
) {
  const nextEnabled = Boolean(enabled);
  state.audio.enabled = nextEnabled;
  stageAudio.muted = !nextEnabled;
  stageAudio.volume = nextEnabled ? 1 : 0;

  if (!nextEnabled) {
    stopAudioPlayback({ clearQueue: true });
  } else if (state.audio.blockedByAutoplay) {
    state.audio.blockedByAutoplay = false;
  }

  if (persist) {
    try {
      window.localStorage.setItem(
        STORAGE_KEYS.audioEnabled,
        String(nextEnabled)
      );
    } catch {
      // Ignore storage quota / private-mode errors
    }
  }

  if (broadcast) {
    broadcastAudioMessage({
      type: "set_muted",
      muted: !nextEnabled,
    });
  }

  updateAudioToggleUI();
  updateStageAudioBar();

  if (announce) {
    showToast(
      nextEnabled ? "🔊 Áudio ativado" : "🔇 Áudio silenciado",
      "info",
      2400
    );
  }
}

function getOrCreateSceneBatch(sceneId, { expectedTurns = 0 } = {}) {
  const normalizedId = normalizeId(sceneId);
  if (!normalizedId) return null;

  let batch = state.sceneAudioBatches.get(normalizedId);
  if (!batch) {
    batch = {
      sceneId: normalizedId,
      messageOrder: [], // exact turn order from `message` events
      readyByMessageId: new Map(), // messageId -> { messageId, npcId, npcName, accent, audioUrl }
      failedIds: new Set(),
      expectedTurns: Number(expectedTurns) > 0 ? Number(expectedTurns) : 0,
      ended: false,
      autoPlayed: false,
      fallbackTimer: null,
      replayBtnEl: null,
    };
    state.sceneAudioBatches.set(normalizedId, batch);
  } else if (Number(expectedTurns) > 0 && batch.expectedTurns === 0) {
    batch.expectedTurns = Number(expectedTurns);
  }
  return batch;
}

function findSceneBatchForMessage(messageId) {
  const normalizedId = normalizeId(messageId);
  if (!normalizedId) return null;
  for (const batch of state.sceneAudioBatches.values()) {
    if (
      batch.messageOrder.includes(normalizedId) ||
      batch.readyByMessageId.has(normalizedId) ||
      batch.failedIds.has(normalizedId)
    ) {
      return batch;
    }
  }
  return null;
}

function isSceneBatchResolved(batch) {
  if (!batch || !batch.ended) return false;
  for (const id of batch.messageOrder) {
    if (!batch.readyByMessageId.has(id) && !batch.failedIds.has(id)) {
      return false;
    }
  }
  return true;
}

function buildScenePlaylist(batch) {
  if (!batch) return [];
  const playlist = [];
  for (const id of batch.messageOrder) {
    const clip = batch.readyByMessageId.get(id);
    if (clip && sanitizeAudioUrl(clip.audioUrl)) {
      playlist.push(clip);
    }
  }
  return playlist;
}

function getPreparingSceneBatch() {
  if (!state.tts.enabled || !state.audio.enabled || stageAudio.muted) {
    return null;
  }

  if (state.activeSceneId) {
    const activeBatch = state.sceneAudioBatches.get(state.activeSceneId);
    if (activeBatch && !isSceneBatchResolved(activeBatch) && !activeBatch.autoPlayed) {
      return activeBatch;
    }
  }

  let candidate = null;
  for (const batch of state.sceneAudioBatches.values()) {
    if (!batch.autoPlayed && !isSceneBatchResolved(batch)) {
      candidate = batch;
    }
  }
  return candidate;
}

function syncSceneReplayButton(batch) {
  if (!batch || !batch.replayBtnEl) return;

  const btn = batch.replayBtnEl;
  const readyPlaylist = buildScenePlaylist(batch);
  const readyCount = readyPlaylist.length;
  const resolved = isSceneBatchResolved(batch);

  if (resolved && readyCount === 0) {
    btn.classList.add("hidden");
    btn.disabled = true;
    return;
  }

  const shouldShow =
    readyCount > 0 || state.tts.enabled || !state.tts.known;
  btn.classList.toggle("hidden", !shouldShow);

  const canPlay = readyCount > 0 && (resolved || batch.autoPlayed);
  btn.disabled = !canPlay;
  btn.textContent = "▶️ Ouvir História Completa";
  btn.title = canPlay
    ? `Ouvir toda a história em ordem (${readyCount} ${readyCount === 1 ? "fala" : "falas"})`
    : "Aguardando todas as vozes da história ficarem prontas…";
  btn.setAttribute(
    "aria-label",
    canPlay
      ? "Ouvir história completa do início ao fim"
      : "Aguardando vozes da história"
  );
}

function maybeStartScenePlayback(batch, { force = false } = {}) {
  if (!batch || !batch.ended) {
    syncSceneReplayButton(batch);
    updateStageAudioBar();
    return false;
  }

  const resolved = isSceneBatchResolved(batch);
  if (!resolved && !force) {
    syncSceneReplayButton(batch);
    updateStageAudioBar();
    return false;
  }

  if (batch.fallbackTimer !== null) {
    window.clearTimeout(batch.fallbackTimer);
    batch.fallbackTimer = null;
  }

  if (force && !resolved) {
    for (const id of batch.messageOrder) {
      if (!batch.readyByMessageId.has(id)) {
        batch.failedIds.add(id);
      }
    }
  }

  const playlist = buildScenePlaylist(batch);
  syncSceneReplayButton(batch);
  updateStageAudioBar();

  if (playlist.length === 0) {
    batch.autoPlayed = true;
    updateStageAudioBar();
    return false;
  }

  if (
    !batch.autoPlayed &&
    state.audio.enabled &&
    !stageAudio.muted &&
    isTabVisible()
  ) {
    batch.autoPlayed = true;
    for (const clip of playlist) {
      state.audio.autoQueuedIds.add(clip.messageId);
    }
    syncSceneReplayButton(batch);
    updateStageAudioBar();
    playOrderedPlaylist(playlist, { manual: false });
    return true;
  }

  if (
    !batch.autoPlayed &&
    (!state.audio.enabled || stageAudio.muted || !isTabVisible())
  ) {
    batch.autoPlayed = true;
    syncSceneReplayButton(batch);
    updateStageAudioBar();
  }

  return false;
}

function replaySceneBatch(batch) {
  if (!batch) return;
  const playlist = buildScenePlaylist(batch);
  if (playlist.length === 0) {
    showToast("Nenhum áudio disponível para esta história ainda.", "info");
    return;
  }

  state.audio.unlocked = true;
  state.audio.blockedByAutoplay = false;

  if (!state.audio.enabled) {
    setAudioEnabled(true, {
      persist: true,
      broadcast: true,
      announce: false,
    });
  }

  playOrderedPlaylist(playlist, { manual: true });
}

function clearAllSceneBatches() {
  for (const batch of state.sceneAudioBatches.values()) {
    if (batch.fallbackTimer !== null) {
      window.clearTimeout(batch.fallbackTimer);
      batch.fallbackTimer = null;
    }
  }
  state.sceneAudioBatches.clear();
}

function createDirectReplyBatch() {
  return {
    messageOrder: [],
    readyByMessageId: new Map(),
    failedIds: new Set(),
    requestDone: false,
    flushed: false,
    fallbackTimer: null,
  };
}

function clearDirectReplyBatchTimer(batch) {
  if (batch && batch.fallbackTimer !== null) {
    window.clearTimeout(batch.fallbackTimer);
    batch.fallbackTimer = null;
  }
}

function isDirectReplyBatchResolved(batch) {
  if (!batch || !batch.requestDone) return false;
  for (const id of batch.messageOrder) {
    if (!batch.readyByMessageId.has(id) && !batch.failedIds.has(id)) {
      return false;
    }
  }
  return true;
}

function maybeFlushDirectReplyBatch(batch, { force = false } = {}) {
  if (!batch || batch.flushed || !batch.requestDone) return false;

  const resolved = isDirectReplyBatchResolved(batch);
  if (!resolved && !force) return false;

  clearDirectReplyBatchTimer(batch);
  batch.flushed = true;

  const playlist = [];
  for (const id of batch.messageOrder) {
    state.audio.autoQueuedIds.add(id);
    const clip = batch.readyByMessageId.get(id);
    if (clip && sanitizeAudioUrl(clip.audioUrl)) {
      playlist.push(clip);
    }
  }

  if (
    playlist.length > 0 &&
    state.audio.enabled &&
    !stageAudio.muted &&
    isTabVisible()
  ) {
    playOrderedPlaylist(playlist, { manual: false });
    return true;
  }

  return false;
}

function updateStageAudioBar() {
  const canPlayAudio = state.audio.enabled && !stageAudio.muted;
  const showUnlock =
    canPlayAudio &&
    state.audio.blockedByAutoplay &&
    state.audio.queue.length > 0;

  const preparingBatch = getPreparingSceneBatch();
  const showPreparing = Boolean(preparingBatch);

  const current = state.audio.current;
  const isBetweenClips =
    canPlayAudio &&
    current === null &&
    state.audio.betweenClipsTimer !== null &&
    state.audio.queue.length > 0;
  const showNowSpeaking = canPlayAudio && (Boolean(current) || isBetweenClips);

  dom.audioUnlockBanner.classList.toggle("hidden", !showUnlock);
  if (dom.audioPreparingBar) {
    dom.audioPreparingBar.classList.toggle("hidden", !showPreparing);
  }
  dom.nowSpeakingBar.classList.toggle("hidden", !showNowSpeaking);
  dom.stageAudioBar.classList.toggle(
    "hidden",
    !showUnlock && !showPreparing && !showNowSpeaking
  );

  if (preparingBatch && dom.audioPreparingText) {
    const readyCount = preparingBatch.readyByMessageId.size;
    const resolvedCount = readyCount + preparingBatch.failedIds.size;
    const total = preparingBatch.ended
      ? Math.max(preparingBatch.messageOrder.length, readyCount)
      : Math.max(
          preparingBatch.expectedTurns || 0,
          preparingBatch.messageOrder.length,
          readyCount
        );
    dom.audioPreparingText.textContent =
      total > 0
        ? `🎙️ Preparando as vozes da história (${readyCount} / ${total})...`
        : "🎙️ Preparando as vozes da história...";
    if (dom.audioPreparingFill) {
      const pct =
        total > 0 ? Math.min(100, Math.round((resolvedCount / total) * 100)) : 12;
      dom.audioPreparingFill.style.width = `${pct}%`;
    }
  }

  if (current) {
    const npcMeta = current.npcId ? state.npcMap.get(current.npcId) : null;
    const accent = sanitizeColor(
      current.accent || (npcMeta && npcMeta.accent_color)
    );
    dom.nowSpeakingBar.style.setProperty("--npc-accent", accent);
    dom.nowSpeakingText.textContent = `🔊 ${current.npcName} falando...`;

    const queuedCount = state.audio.queue.length;
    if (queuedCount > 0) {
      dom.audioQueueBadge.textContent = `+${queuedCount} na fila`;
      dom.audioQueueBadge.classList.remove("hidden");
    } else {
      dom.audioQueueBadge.textContent = "";
      dom.audioQueueBadge.classList.add("hidden");
    }
  } else if (isBetweenClips) {
    const nextUp = state.audio.queue[0];
    const npcMeta =
      nextUp && nextUp.npcId ? state.npcMap.get(nextUp.npcId) : null;
    const accent = sanitizeColor(
      (nextUp && nextUp.accent) || (npcMeta && npcMeta.accent_color)
    );
    dom.nowSpeakingBar.style.setProperty("--npc-accent", accent);
    dom.nowSpeakingText.textContent = nextUp
      ? `🎙️ A seguir: ${nextUp.npcName}...`
      : "🎙️ Próxima fala...";

    const queuedCount = state.audio.queue.length;
    dom.audioQueueBadge.textContent = `+${queuedCount} na fila`;
    dom.audioQueueBadge.classList.remove("hidden");
  }
}

function syncPanelAudioUI(panel) {
  if (!panel || !panel.audioBtnEl) return;

  const isPlaying = Boolean(
    state.audio.current && state.audio.current.messageId === panel.id
  );
  const isBusy =
    panel.audioLoading || (panel.audioPending && !panel.audioUrl);
  const canShowButton =
    isPlaying ||
    isBusy ||
    Boolean(panel.audioUrl) ||
    state.tts.enabled ||
    !state.tts.known;

  panel.rowEl.classList.toggle("is-speaking", isPlaying);
  if (panel.speakingWaveEl) {
    panel.speakingWaveEl.classList.toggle("hidden", !isPlaying);
  }

  const btn = panel.audioBtnEl;
  btn.classList.toggle("hidden", !canShowButton);

  if (isPlaying) {
    btn.disabled = false;
    btn.classList.remove("is-pending");
    btn.classList.add("is-playing");
    btn.setAttribute("aria-busy", "false");
    btn.setAttribute("aria-pressed", "true");
    btn.textContent = "⏸️ Pausar";
    btn.title = "Pausar a fala deste quadro";
    btn.setAttribute("aria-label", `Pausar fala de ${panel.npcName}`);
  } else if (isBusy) {
    btn.disabled = true;
    btn.classList.add("is-pending");
    btn.classList.remove("is-playing");
    btn.setAttribute("aria-busy", "true");
    btn.setAttribute("aria-pressed", "false");
    btn.textContent = "🎙️ Gerando voz...";
    btn.title = "Gerando a voz deste quadro…";
    btn.setAttribute("aria-label", `Gerando voz de ${panel.npcName}`);
  } else {
    btn.disabled = false;
    btn.classList.remove("is-pending", "is-playing");
    btn.setAttribute("aria-busy", "false");
    btn.setAttribute("aria-pressed", "false");
    btn.textContent = "🔊 Ouvir";
    btn.title = panel.audioError
      ? "Falha ao gerar voz automaticamente — clique para tentar ouvir novamente"
      : "Ouvir a fala deste quadro";
    btn.setAttribute("aria-label", `Ouvir fala de ${panel.npcName}`);
  }
}

function syncAllPanelAudioUI() {
  for (const panel of state.allNpcPanels) {
    syncPanelAudioUI(panel);
  }
}

function syncSpeakingHighlights() {
  const speakingNpcId = state.audio.current ? state.audio.current.npcId : null;

  // Highlight active speaking/thinking NPC cards in sidebar
  const cards = dom.castList.querySelectorAll(".npc-card");
  for (const card of cards) {
    const id = card.dataset.npcId;
    const isTyping = Boolean(id && state.typingMap.has(id));
    const isAudioSpeaking = Boolean(id && speakingNpcId && id === speakingNpcId);
    card.classList.toggle("is-speaking", isTyping || isAudioSpeaking);
    card.classList.toggle("is-audio-speaking", isAudioSpeaking);
  }

  syncAllPanelAudioUI();
  updateStageAudioBar();
  syncVoiceModalPlaybackUI();
}

function clearBetweenClipsTimer() {
  if (state.audio.betweenClipsTimer !== null) {
    window.clearTimeout(state.audio.betweenClipsTimer);
    state.audio.betweenClipsTimer = null;
  }
}

function scrollPanelIntoView(messageId) {
  const panel = findPanelRecord(messageId);
  if (
    panel &&
    panel.rowEl &&
    typeof panel.rowEl.scrollIntoView === "function"
  ) {
    try {
      panel.rowEl.scrollIntoView({
        behavior: "smooth",
        block: "nearest",
      });
    } catch {
      // Ignore environments where scrollIntoView options are unsupported
    }
  }
}

function stopAudioPlayback({ clearQueue = true } = {}) {
  state.audio.playSeq += 1;
  state.audio.activeSeq = -1;
  clearBetweenClipsTimer();
  state.audio.current = null;

  try {
    stageAudio.pause();
  } catch {
    // Ignore pause errors
  }
  try {
    stageAudio.currentTime = 0;
  } catch {
    // Ignore currentTime reset errors when no media is loaded
  }

  if (clearQueue) {
    state.audio.queue.length = 0;
    state.audio.blockedByAutoplay = false;
    state.audio.lastClaimTs = 0;
    state.audio.lastClaimManual = false;
  }

  syncSpeakingHighlights();
}

function skipCurrentAudio() {
  if (!state.audio.enabled || stageAudio.muted) return;
  state.audio.unlocked = true;
  state.audio.blockedByAutoplay = false;
  stopAudioPlayback({ clearQueue: false });
  drainAudioQueue();
}

function unlockAndResumeAudio() {
  state.audio.unlocked = true;
  if (!state.audio.blockedByAutoplay) return;
  state.audio.blockedByAutoplay = false;
  if (
    state.audio.enabled &&
    !stageAudio.muted &&
    state.audio.current === null &&
    state.audio.queue.length > 0
  ) {
    drainAudioQueue();
  } else {
    updateStageAudioBar();
  }
}

function playOrderedPlaylist(playlist, { manual = false } = {}) {
  if (!Array.isArray(playlist) || playlist.length === 0) return;

  if (manual && !state.audio.enabled) {
    setAudioEnabled(true, {
      persist: true,
      broadcast: true,
      announce: false,
    });
  }

  if (!state.audio.enabled || stageAudio.muted) return;

  const sanitized = [];
  for (const item of playlist) {
    const safeUrl = sanitizeAudioUrl(item && item.audioUrl);
    if (!safeUrl) continue;
    const npcMeta = item.npcId ? state.npcMap.get(item.npcId) : null;
    sanitized.push({
      messageId: item.messageId || safeUrl,
      npcId: item.npcId || "",
      npcName: item.npcName || (npcMeta && npcMeta.name) || "Personagem",
      accent: sanitizeColor(item.accent || (npcMeta && npcMeta.accent_color)),
      audioUrl: safeUrl,
      manual: Boolean(manual || item.manual),
      retriedOnDemand: false,
    });
  }

  if (sanitized.length === 0) return;

  stopAudioPlayback({ clearQueue: true });
  if (manual) {
    state.audio.unlocked = true;
    state.audio.blockedByAutoplay = false;
  }
  state.audio.queue = [...sanitized];
  drainAudioQueue();
}

function enqueueDirectAudioItem(item) {
  if (!state.audio.enabled || stageAudio.muted || !isTabVisible()) return;
  const safeUrl = sanitizeAudioUrl(item && item.audioUrl);
  if (!safeUrl) return;

  const dedupeId = (item && item.messageId) || safeUrl;
  if (state.audio.autoQueuedIds.has(dedupeId)) {
    return;
  }
  state.audio.autoQueuedIds.add(dedupeId);

  const npcMeta = item.npcId ? state.npcMap.get(item.npcId) : null;
  state.audio.queue.push({
    messageId: item.messageId || dedupeId,
    npcId: item.npcId || "",
    npcName: item.npcName || (npcMeta && npcMeta.name) || "Personagem",
    accent: sanitizeColor(item.accent || (npcMeta && npcMeta.accent_color)),
    audioUrl: safeUrl,
    manual: false,
    retriedOnDemand: false,
  });

  if (state.audio.current === null && state.audio.betweenClipsTimer === null) {
    drainAudioQueue();
  } else {
    updateStageAudioBar();
  }
}

function scheduleNextClipFromQueue() {
  clearBetweenClipsTimer();

  if (!state.audio.enabled || stageAudio.muted) {
    state.audio.lastClaimTs = 0;
    state.audio.lastClaimManual = false;
    syncSpeakingHighlights();
    return;
  }

  if (state.audio.queue.length === 0) {
    state.audio.lastClaimTs = 0;
    state.audio.lastClaimManual = false;
    syncSpeakingHighlights();
    return;
  }

  const scheduledSeq = state.audio.playSeq;
  state.audio.betweenClipsTimer = window.setTimeout(() => {
    state.audio.betweenClipsTimer = null;
    if (
      scheduledSeq !== state.audio.playSeq ||
      !state.audio.enabled ||
      stageAudio.muted
    ) {
      return;
    }
    drainAudioQueue();
  }, BETWEEN_CLIPS_DELAY_MS);

  syncSpeakingHighlights();
}

function drainAudioQueue() {
  clearBetweenClipsTimer();

  if (!state.audio.enabled || stageAudio.muted) {
    updateStageAudioBar();
    return;
  }
  if (state.audio.current !== null) {
    updateStageAudioBar();
    return;
  }
  if (state.audio.blockedByAutoplay) {
    updateStageAudioBar();
    return;
  }
  if (state.audio.queue.length === 0) {
    state.audio.lastClaimTs = 0;
    state.audio.lastClaimManual = false;
    syncSpeakingHighlights();
    return;
  }

  const nextItem = state.audio.queue.shift();
  startPlayingItem(nextItem);
}

function findPanelRecord(messageId) {
  if (!messageId) return null;
  return (
    state.panelsByMessageId.get(messageId) ||
    state.allNpcPanels.find((p) => p.id === messageId) ||
    null
  );
}

function handleAudioPlaybackFailure(seq) {
  if (seq !== state.audio.playSeq || seq !== state.audio.activeSeq) return;
  if (state.audio.handledFailureSeq === seq) return;
  state.audio.handledFailureSeq = seq;

  const failedItem = state.audio.current;
  if (!failedItem) return;

  const panel = findPanelRecord(failedItem.messageId);

  // If a manual replay hit an expired/404 clip, seamlessly regenerate via POST /api/tts/speak!
  if (
    failedItem.manual &&
    !failedItem.retriedOnDemand &&
    panel &&
    panel.npcId &&
    panel.text
  ) {
    panel.audioUrl = null;
    state.audio.current = null;
    state.audio.activeSeq = -1;
    requestAndPlayPanelSpeech(panel, {
      retriedOnDemand: true,
      preserveQueue: state.audio.queue.length > 0,
    });
    return;
  }

  state.audio.current = null;
  state.audio.activeSeq = -1;
  if (panel) {
    panel.audioError = true;
    panel.audioPending = false;
    panel.audioLoading = false;
  }

  if (failedItem.manual) {
    showToast("Não foi possível reproduzir o áudio deste quadro agora.", "error");
  }

  syncSpeakingHighlights();
  if (state.audio.enabled && !stageAudio.muted && state.audio.queue.length > 0) {
    scheduleNextClipFromQueue();
  } else {
    drainAudioQueue();
  }
}

function startPlayingItem(item) {
  clearBetweenClipsTimer();

  if (!state.audio.enabled || stageAudio.muted) {
    state.audio.current = null;
    state.audio.activeSeq = -1;
    try {
      stageAudio.pause();
    } catch {
      // Ignore pause error
    }
    syncSpeakingHighlights();
    return;
  }

  const safeUrl = sanitizeAudioUrl(item && item.audioUrl);
  if (!safeUrl) {
    drainAudioQueue();
    return;
  }

  // Always pause existing audio BEFORE swapping src so voices never overlap
  try {
    stageAudio.pause();
  } catch {
    // Ignore pause error
  }
  try {
    stageAudio.currentTime = 0;
  } catch {
    // Ignore currentTime reset errors
  }

  const seq = ++state.audio.playSeq;
  state.audio.activeSeq = seq;
  state.audio.current = {
    ...item,
    audioUrl: safeUrl,
  };

  claimCrossTabPlayback({ manual: Boolean(item.manual) });
  stageAudio.muted = !state.audio.enabled;
  stageAudio.volume = state.audio.enabled ? 1 : 0;
  stageAudio.src = safeUrl;
  syncSpeakingHighlights();
  scrollPanelIntoView(state.audio.current.messageId);

  if (!state.audio.enabled || stageAudio.muted) {
    state.audio.current = null;
    state.audio.activeSeq = -1;
    try {
      stageAudio.pause();
    } catch {
      // Ignore pause error
    }
    syncSpeakingHighlights();
    return;
  }

  let playPromise = null;
  try {
    playPromise = stageAudio.play();
  } catch (err) {
    handleAudioPlaybackFailure(seq, err);
    return;
  }

  if (playPromise && typeof playPromise.then === "function") {
    playPromise
      .then(() => {
        if (
          seq !== state.audio.playSeq ||
          !state.audio.enabled ||
          stageAudio.muted
        ) {
          try {
            stageAudio.pause();
          } catch {
            // Ignore pause error
          }
          return;
        }
        state.audio.unlocked = true;
        state.audio.blockedByAutoplay = false;
        updateStageAudioBar();
      })
      .catch((err) => {
        if (
          seq !== state.audio.playSeq ||
          !state.audio.enabled ||
          stageAudio.muted
        ) {
          return;
        }
        if (err && err.name === "NotAllowedError") {
          const pausedItem = state.audio.current;
          state.audio.current = null;
          state.audio.activeSeq = -1;
          state.audio.blockedByAutoplay = true;
          if (pausedItem) {
            state.audio.queue.unshift(pausedItem);
          }
          try {
            stageAudio.pause();
          } catch {
            // Ignore pause error
          }
          syncSpeakingHighlights();
          return;
        }
        if (err && err.name === "AbortError") {
          return;
        }
        handleAudioPlaybackFailure(seq);
      });
  }
}

async function requestAndPlayPanelSpeech(
  panel,
  { retriedOnDemand = false, preserveQueue = false } = {}
) {
  if (!panel || !panel.npcId || !panel.text) return;

  if (!state.audio.enabled) {
    setAudioEnabled(true, {
      persist: true,
      broadcast: true,
      announce: false,
    });
  }

  stopAudioPlayback({ clearQueue: !preserveQueue });
  const seq = ++state.audio.playSeq;

  panel.audioLoading = true;
  panel.audioError = false;
  syncPanelAudioUI(panel);

  try {
    const data = await apiRequest("/api/tts/speak", {
      method: "POST",
      body: JSON.stringify({
        npc_id: panel.npcId,
        text: panel.text,
      }),
    });

    const safeUrl = sanitizeAudioUrl(data && data.audio_url);
    if (!safeUrl) {
      throw new Error("Áudio inválido retornado pelo servidor.");
    }

    panel.audioUrl = safeUrl;
    panel.audioPending = false;
    panel.audioLoading = false;
    panel.audioError = false;

    if (panel.sceneId) {
      const batch = state.sceneAudioBatches.get(panel.sceneId);
      if (batch) {
        batch.readyByMessageId.set(panel.id, {
          messageId: panel.id,
          npcId: panel.npcId,
          npcName: panel.npcName,
          accent: panel.accent,
          audioUrl: safeUrl,
        });
        batch.failedIds.delete(panel.id);
        syncSceneReplayButton(batch);
      }
    }

    if (seq === state.audio.playSeq && state.audio.enabled && !stageAudio.muted) {
      startPlayingItem({
        messageId: panel.id,
        npcId: panel.npcId,
        npcName: panel.npcName,
        accent: panel.accent,
        audioUrl: safeUrl,
        manual: true,
        retriedOnDemand,
      });
    } else {
      syncPanelAudioUI(panel);
    }
  } catch (err) {
    panel.audioLoading = false;
    panel.audioError = true;
    syncPanelAudioUI(panel);
    showToast(`Não foi possível gerar a voz: ${err.message}`, "error");
    if (
      preserveQueue &&
      seq === state.audio.playSeq &&
      state.audio.enabled &&
      !stageAudio.muted &&
      state.audio.queue.length > 0
    ) {
      scheduleNextClipFromQueue();
    }
  }
}

function handlePanelAudioClick(panel) {
  if (!panel) return;
  state.audio.unlocked = true;
  state.audio.blockedByAutoplay = false;

  if (panel.audioLoading || (panel.audioPending && !panel.audioUrl)) {
    return;
  }

  // Clicking ⏸️ Pausar on the currently playing panel stops it cleanly
  if (state.audio.current && state.audio.current.messageId === panel.id) {
    stopAudioPlayback({ clearQueue: true });
    return;
  }

  // Explicit play click while muted automatically re-enables sound seamlessly
  if (!state.audio.enabled) {
    setAudioEnabled(true, {
      persist: true,
      broadcast: true,
      announce: false,
    });
  }

  // Interrupt current playback & clear pending queue, then play this panel
  if (panel.audioUrl) {
    stopAudioPlayback({ clearQueue: true });
    startPlayingItem({
      messageId: panel.id,
      npcId: panel.npcId,
      npcName: panel.npcName,
      accent: panel.accent,
      audioUrl: panel.audioUrl,
      manual: true,
      retriedOnDemand: false,
    });
  } else {
    requestAndPlayPanelSpeech(panel, { retriedOnDemand: false });
  }
}

stageAudio.addEventListener("ended", () => {
  if (
    !state.audio.current ||
    state.audio.activeSeq !== state.audio.playSeq
  ) {
    return;
  }
  state.audio.current = null;
  state.audio.activeSeq = -1;

  if (
    state.audio.enabled &&
    !stageAudio.muted &&
    state.audio.queue.length > 0
  ) {
    scheduleNextClipFromQueue();
  } else {
    state.audio.lastClaimTs = 0;
    state.audio.lastClaimManual = false;
    syncSpeakingHighlights();
  }
});

stageAudio.addEventListener("error", () => {
  if (
    !state.audio.current ||
    state.audio.activeSeq !== state.audio.playSeq
  ) {
    return;
  }
  handleAudioPlaybackFailure(state.audio.activeSeq);
});

// ============================================================================
// View Mode (Gibi Default vs Chat)
// ============================================================================
function setViewMode(mode, { persist = true } = {}) {
  const normalized = mode === "chat" ? "chat" : "gibi";
  state.viewMode = normalized;
  document.body.dataset.viewMode = normalized;

  const isGibi = normalized === "gibi";
  dom.viewModeGibiBtn.classList.toggle("is-active", isGibi);
  dom.viewModeGibiBtn.setAttribute("aria-pressed", String(isGibi));
  dom.viewModeChatBtn.classList.toggle("is-active", !isGibi);
  dom.viewModeChatBtn.setAttribute("aria-pressed", String(!isGibi));

  dom.jumpLatestBtn.textContent = isGibi
    ? "↓ Último quadro"
    : "↓ Novas mensagens";

  if (persist) {
    try {
      window.localStorage.setItem(STORAGE_KEYS.viewMode, normalized);
    } catch {
      // Ignore storage quota / private-mode errors
    }
  }
}

function updateIssueBadge() {
  if (!dom.gibiIssueBadge) return;
  const isLive = state.sceneRunning || state.spontaneous.enabled;
  if (dom.gibiMasthead) {
    dom.gibiMasthead.classList.toggle("is-live", isLive);
  }
  const suffix = state.spontaneous.enabled
    ? " • ⚡ AO VIVO"
    : state.sceneRunning
      ? " • NO AR"
      : " • AO VIVO";
  if (state.panelCount <= 0) {
    dom.gibiIssueBadge.textContent = `EDIÇÃO #01${suffix}`;
  } else {
    const unit = state.panelCount === 1 ? "QUADRO" : "QUADROS";
    dom.gibiIssueBadge.textContent = `EDIÇÃO #01 • ${state.panelCount} ${unit}`;
  }
}

// ============================================================================
// Toast Notifications
// ============================================================================
function showToast(message, variant = "info", durationMs = 4200) {
  const toast = document.createElement("div");
  toast.className = `toast toast-${variant}`;
  toast.setAttribute("role", variant === "error" ? "alert" : "status");

  const textSpan = document.createElement("span");
  textSpan.textContent = message;

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Fechar notificação");
  closeBtn.textContent = "×";
  closeBtn.addEventListener("click", () => toast.remove());

  toast.append(textSpan, closeBtn);
  dom.toastRegion.appendChild(toast);

  if (durationMs > 0) {
    window.setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, durationMs);
  }
}

// ============================================================================
// Connection Status Pill
// ============================================================================
function setConnectionStatus(status, label) {
  dom.connectionPill.classList.remove(
    "status-connected",
    "status-connecting",
    "status-reconnecting",
    "status-offline"
  );
  dom.connectionPill.classList.add(`status-${status}`);
  dom.connectionLabel.textContent = label;
}

// ============================================================================
// Scroll Management
// ============================================================================
function checkIsNearBottom() {
  const el = dom.stageFeed;
  const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
  return distanceFromBottom <= 140;
}

function scrollToLatest(force = false) {
  if (force || state.isUserNearBottom) {
    dom.stageFeed.scrollTop = dom.stageFeed.scrollHeight;
    dom.jumpLatestBtn.classList.add("hidden");
  } else {
    dom.jumpLatestBtn.classList.remove("hidden");
  }
}

function updateEmptyStateVisibility() {
  const hasMessages = dom.messagesList.childElementCount > 0;
  const hasTyping = state.typingMap.size > 0;
  dom.emptyState.classList.toggle("hidden", hasMessages || hasTyping);
}

// ============================================================================
// Cast Rendering & Selectors
// ============================================================================
function renderCast({ celebrateNpcId = null } = {}) {
  dom.castList.replaceChildren();

  if (state.npcs.length === 0) {
    const empty = document.createElement("div");
    empty.className = "cast-empty";
    empty.textContent =
      "Nenhum personagem encontrado ainda. Verifique se os servidores do elenco estão rodando!";
    dom.castList.appendChild(empty);
    return;
  }

  const speakingNpcId = state.audio.current ? state.audio.current.npcId : null;

  for (const npc of state.npcs) {
    const accent = sanitizeColor(npc.accent_color);
    const npcName = npc.name || npc.id;
    const learnedCount =
      typeof npc.learned_count === "number" &&
      Number.isFinite(npc.learned_count)
        ? Math.max(0, Math.floor(npc.learned_count))
        : 0;

    const isTyping = state.typingMap.has(npc.id);
    const isAudioSpeaking = Boolean(speakingNpcId && speakingNpcId === npc.id);

    const card = document.createElement("article");
    card.className = "npc-card";
    card.dataset.npcId = npc.id;
    card.style.setProperty("--npc-accent", accent);
    if (isTyping || isAudioSpeaking) {
      card.classList.add("is-speaking");
    }
    if (isAudioSpeaking) {
      card.classList.add("is-audio-speaking");
    }
    if (celebrateNpcId && celebrateNpcId === npc.id) {
      card.classList.add("just-learned");
    }

    // Top row: illustrated comic portrait thumbnail + name/title/status
    const top = document.createElement("div");
    top.className = "npc-card-top";

    const avatar = document.createElement("div");
    avatar.className = "npc-avatar";
    avatar.appendChild(
      createPortraitNode({
        imageUrl: npc.avatar_image,
        emoji: npc.avatar_emoji || "🎭",
        alt: `Retrato de ${npcName}`,
      })
    );

    const info = document.createElement("div");
    info.className = "npc-info";

    const nameRow = document.createElement("div");
    nameRow.className = "npc-name-row";

    const nameEl = document.createElement("span");
    nameEl.className = "npc-name";
    nameEl.textContent = npcName;

    const statusBadge = document.createElement("span");
    statusBadge.className = `npc-status ${npc.online ? "is-online" : "is-offline"}`;
    const dot = document.createElement("span");
    dot.className = "npc-status-dot";
    dot.setAttribute("aria-hidden", "true");
    const statusText = document.createElement("span");
    statusText.textContent = npc.online ? "Online" : "Offline";
    statusBadge.append(dot, statusText);

    nameRow.append(nameEl, statusBadge);

    const titleEl = document.createElement("p");
    titleEl.className = "npc-title";
    titleEl.textContent = npc.title || "Artista do Circo Digital";

    info.append(nameRow, titleEl);
    top.append(avatar, info);

    // Memory Diary & Voice Row: 🧠 N memórias + 🎙️ Voz + 📓 Diário
    const memoryRow = document.createElement("div");
    memoryRow.className = "npc-memory-row";

    const memoryPill = document.createElement("span");
    memoryPill.className = `memory-pill${learnedCount > 0 ? " has-memories" : ""}`;
    memoryPill.textContent = `🧠 ${formatMemoryCount(learnedCount)}`;

    const cardActions = document.createElement("div");
    cardActions.className = "npc-card-actions";

    const activeVoice = getActiveVoiceLabel(npc);
    const voiceBtn = document.createElement("button");
    voiceBtn.type = "button";
    voiceBtn.className = "voice-btn";
    voiceBtn.dataset.npcId = npc.id;
    voiceBtn.title = activeVoice
      ? `Voz atual: ${activeVoice}`
      : `Escolher e testar voz de ${npcName}`;
    voiceBtn.setAttribute(
      "aria-label",
      activeVoice
        ? `Configurar voz de ${npcName} (voz atual: ${activeVoice})`
        : `Configurar voz de ${npcName}`
    );
    voiceBtn.textContent = "🎙️ Voz";
    voiceBtn.addEventListener("click", (event) => {
      openVoiceModal(npc.id, event.currentTarget);
    });

    const diaryBtn = document.createElement("button");
    diaryBtn.type = "button";
    diaryBtn.className = "diary-btn";
    diaryBtn.setAttribute(
      "aria-label",
      `Abrir ${formatDiaryTitle(npc.id, npcName)}`
    );
    diaryBtn.textContent = "📓 Diário";
    diaryBtn.addEventListener("click", (event) => {
      openDiaryModal(npc.id, event.currentTarget);
    });

    cardActions.append(voiceBtn, diaryBtn);
    memoryRow.append(memoryPill, cardActions);

    // Bottom meta row: port, model, API docs link
    const metaRow = document.createElement("div");
    metaRow.className = "npc-meta-row";

    const badges = document.createElement("div");
    badges.className = "npc-badges";

    if (npc.port) {
      const portBadge = document.createElement("span");
      portBadge.className = "meta-badge";
      portBadge.textContent = `:${npc.port}`;
      badges.appendChild(portBadge);
    }

    if (npc.model || npc.llm_provider) {
      const modelBadge = document.createElement("span");
      modelBadge.className = "meta-badge";
      const modelLabel = npc.model || npc.llm_provider;
      modelBadge.textContent = modelLabel;
      modelBadge.title = modelLabel;
      badges.appendChild(modelBadge);
    }

    metaRow.appendChild(badges);

    const docsUrl = buildSafeDocsUrl(npc.url, npc.port);
    if (docsUrl) {
      const link = document.createElement("a");
      link.className = "docs-link";
      link.href = docsUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Docs API ↗";
      link.setAttribute(
        "aria-label",
        `Abrir documentação FastAPI de ${npcName}`
      );
      metaRow.appendChild(link);
    }

    card.append(top, memoryRow, metaRow);
    dom.castList.appendChild(card);
  }
}

function getDefaultParticipantIds(npcs = state.npcs) {
  if (!Array.isArray(npcs) || npcs.length === 0) return [];
  const onlineIds = npcs.filter((n) => n && n.online && n.id).map((n) => n.id);
  if (onlineIds.length > 0) return onlineIds;
  return npcs.filter((n) => n && n.id).map((n) => n.id);
}

function getSelectedParticipantIds() {
  return state.npcs
    .filter((npc) => npc && npc.id && state.sceneParticipants.has(npc.id))
    .map((npc) => npc.id);
}

function resolveSceneParticipantIds(
  selectedIds,
  starterNpcId,
  npcs = state.npcs
) {
  const orderedIds = Array.isArray(npcs)
    ? npcs.filter((n) => n && n.id).map((n) => n.id)
    : [];
  const selectedSet = new Set(
    Array.isArray(selectedIds)
      ? selectedIds.filter((id) => typeof id === "string" && id.trim())
      : []
  );

  let resolved =
    orderedIds.length > 0
      ? orderedIds.filter((id) => selectedSet.has(id))
      : Array.from(selectedSet);

  if (resolved.length === 0) {
    resolved = getDefaultParticipantIds(npcs);
  }

  const normalizedStarter = normalizeId(starterNpcId);
  if (normalizedStarter && !resolved.includes(normalizedStarter)) {
    resolved = [normalizedStarter, ...resolved];
  }

  return resolved;
}

function getPresetParticipantIds(presetKey) {
  if (presetKey === "all") {
    return getDefaultParticipantIds(state.npcs);
  }
  const desired = SCENE_PARTICIPANT_PRESETS[presetKey];
  if (!Array.isArray(desired)) {
    return getDefaultParticipantIds(state.npcs);
  }
  const available = desired.filter((id) => state.npcMap.has(id));
  if (available.length >= 2) {
    return available;
  }
  return getDefaultParticipantIds(state.npcs).slice(
    0,
    Math.min(desired.length, state.npcs.length)
  );
}

function matchesParticipantPreset(presetKey) {
  const expected = getPresetParticipantIds(presetKey);
  if (expected.length === 0 || expected.length !== state.sceneParticipants.size) {
    return false;
  }
  return expected.every((id) => state.sceneParticipants.has(id));
}

function syncSceneParticipantsFromCast() {
  if (state.npcs.length === 0) {
    state.sceneParticipants.clear();
    return;
  }

  if (!state.hasCustomParticipants) {
    state.sceneParticipants = new Set(getDefaultParticipantIds(state.npcs));
    return;
  }

  const valid = new Set();
  for (const id of state.sceneParticipants) {
    if (state.npcMap.has(id)) {
      valid.add(id);
    }
  }
  if (valid.size === 0) {
    state.sceneParticipants = new Set(getDefaultParticipantIds(state.npcs));
    state.hasCustomParticipants = false;
  } else {
    state.sceneParticipants = valid;
  }
}

function renderSceneParticipants() {
  if (!dom.sceneParticipants) return;
  dom.sceneParticipants.replaceChildren();

  const total = state.npcs.length;
  const selectedIds = getSelectedParticipantIds();
  const selectedCount = selectedIds.length;
  const needsMore = total >= 2 && selectedCount < 2;

  if (dom.participantsCount) {
    if (total === 0) {
      dom.participantsCount.textContent = "";
    } else if (needsMore) {
      dom.participantsCount.textContent = `${selectedCount}/${total} • mín. 2`;
    } else {
      dom.participantsCount.textContent = `${selectedCount}/${total}`;
    }
    dom.participantsCount.classList.toggle("is-warning", needsMore);
  }

  if (dom.participantsShortcuts) {
    const shortcutButtons = dom.participantsShortcuts.querySelectorAll(
      ".participant-shortcut"
    );
    for (const btn of shortcutButtons) {
      const preset = btn.dataset.preset;
      const isActive = Boolean(preset && matchesParticipantPreset(preset));
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
    }
  }

  for (const npc of state.npcs) {
    const isSelected = state.sceneParticipants.has(npc.id);
    const accent = sanitizeColor(npc.accent_color);
    const npcName = npc.name || npc.id;

    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = `participant-chip${isSelected ? " is-selected" : ""}${npc.online ? "" : " is-offline"}`;
    chip.dataset.npcId = npc.id;
    chip.style.setProperty("--npc-accent", accent);
    chip.setAttribute("aria-pressed", String(isSelected));
    chip.title = npc.online
      ? `${isSelected ? "Remover" : "Incluir"} ${npcName} na cena`
      : `${npcName} está offline — clique para ${isSelected ? "remover" : "incluir"}`;

    const dot = document.createElement("span");
    dot.className = "participant-dot";
    dot.setAttribute("aria-hidden", "true");

    const miniAvatar = document.createElement("span");
    miniAvatar.className = "participant-mini-avatar";
    miniAvatar.setAttribute("aria-hidden", "true");
    miniAvatar.appendChild(
      createPortraitNode({
        imageUrl: npc.avatar_image,
        emoji: npc.avatar_emoji || "🎭",
        alt: "",
      })
    );

    const nameSpan = document.createElement("span");
    nameSpan.className = "participant-name";
    nameSpan.textContent = npcName;

    chip.append(dot, miniAvatar, nameSpan);
    chip.addEventListener("click", () => {
      toggleSceneParticipant(npc.id);
    });
    dom.sceneParticipants.appendChild(chip);
  }
}

function toggleSceneParticipant(npcId) {
  if (!npcId || !state.npcMap.has(npcId)) return;
  if (state.sceneParticipants.has(npcId)) {
    state.sceneParticipants.delete(npcId);
  } else {
    state.sceneParticipants.add(npcId);
  }
  state.hasCustomParticipants = true;
  renderSceneParticipants();
  syncStarterNpcSelector();
}

function applyParticipantPreset(presetKey) {
  const nextIds = getPresetParticipantIds(presetKey);
  state.sceneParticipants = new Set(nextIds);
  state.hasCustomParticipants = presetKey !== "all";
  renderSceneParticipants();
  syncStarterNpcSelector();
}

function syncStarterNpcSelector() {
  if (state.npcs.length === 0) return;

  const previousStarter = dom.starterNpc.value;
  const selectedIds = getSelectedParticipantIds();
  const candidates =
    selectedIds.length > 0
      ? state.npcs.filter((npc) => state.sceneParticipants.has(npc.id))
      : state.npcs;

  dom.starterNpc.replaceChildren();
  for (const npc of candidates) {
    const opt = document.createElement("option");
    opt.value = npc.id;
    opt.textContent = `${npc.avatar_emoji || "🎭"} ${npc.name || npc.id}`;
    dom.starterNpc.appendChild(opt);
  }

  if (candidates.some((n) => n.id === previousStarter)) {
    dom.starterNpc.value = previousStarter;
  } else if (candidates.length > 0) {
    dom.starterNpc.value = candidates[0].id;
  }
}

function syncNpcSelectors() {
  if (state.npcs.length === 0) return;

  syncSceneParticipantsFromCast();
  renderSceneParticipants();
  syncStarterNpcSelector();

  const previousTarget = dom.targetNpcSelect.value || "all";
  dom.targetNpcSelect.replaceChildren();

  const allOpt = document.createElement("option");
  allOpt.value = "all";
  allOpt.textContent = "Todos";
  dom.targetNpcSelect.appendChild(allOpt);

  for (const npc of state.npcs) {
    const opt = document.createElement("option");
    opt.value = npc.id;
    opt.textContent = `${npc.avatar_emoji || "🎭"} ${npc.name || npc.id}`;
    dom.targetNpcSelect.appendChild(opt);
  }

  if (
    previousTarget === "all" ||
    state.npcs.some((n) => n.id === previousTarget)
  ) {
    dom.targetNpcSelect.value = previousTarget;
  }
}

function updateSceneControls() {
  const running = state.sceneRunning;

  dom.sceneStatusBadge.textContent = running ? "No Ar" : "Pronto";
  dom.sceneStatusBadge.classList.toggle("is-running", running);
  dom.sceneStatusBadge.classList.toggle("is-idle", !running);

  dom.startSceneBtn.disabled = running || state.isStartingScene;
  dom.startSceneBtn.setAttribute(
    "aria-busy",
    state.isStartingScene ? "true" : "false"
  );
  dom.startSceneLabel.textContent = state.isStartingScene
    ? "Começando…"
    : running
      ? "Cena no Ar"
      : "Começar Cena";

  dom.stopSceneBtn.disabled = !running;
  updateIssueBadge();
}

// ============================================================================
// Spontaneous Banter Control State & UI
// ============================================================================
function inferPaceKey(minSeconds, maxSeconds) {
  if (minSeconds <= 12 && maxSeconds <= 24) return "lively";
  if (minSeconds >= 25 || maxSeconds >= 50) return "chill";
  return "natural";
}

function getSelectedSpontaneousConfig() {
  const checked = dom.spontaneousPace.querySelector(
    'input[name="spontaneous_pace"]:checked'
  );
  const paceKey =
    checked && SPONTANEOUS_PACES[checked.value] ? checked.value : "natural";
  const preset = SPONTANEOUS_PACES[paceKey];
  const parsedCap = Number.parseInt(dom.spontaneousCap.value, 10);
  const maxBursts =
    Number.isFinite(parsedCap) && parsedCap > 0 ? parsedCap : 5;

  return {
    min_interval_seconds: preset.min,
    max_interval_seconds: preset.max,
    turns_per_burst: preset.turns,
    turn_delay_seconds: preset.delay,
    max_bursts: maxBursts,
  };
}

function syncSpontaneousControlsFromState() {
  const sp = state.spontaneous;
  const paceKey = inferPaceKey(
    sp.min_interval_seconds,
    sp.max_interval_seconds
  );
  const radio = dom.spontaneousPace.querySelector(
    `input[name="spontaneous_pace"][value="${paceKey}"]`
  );
  if (radio) {
    radio.checked = true;
  }

  const capStr = String(sp.max_bursts);
  if (
    Array.from(dom.spontaneousCap.options).some((opt) => opt.value === capStr)
  ) {
    dom.spontaneousCap.value = capStr;
  }
}

function updateSpontaneousUI() {
  const sp = state.spontaneous;
  const enabled = Boolean(sp.enabled);
  const completed = Math.max(0, Number(sp.bursts_completed) || 0);
  const maxBursts = Math.max(1, Number(sp.max_bursts) || 5);
  const pct = Math.min(100, Math.round((completed / maxBursts) * 100));
  const isCapped = !enabled && sp.reason === "budget_reached";

  dom.spontaneousPanel.classList.toggle("is-enabled", enabled);

  dom.spontaneousStatusBadge.textContent = enabled ? "Ouvindo" : "Desligado";
  dom.spontaneousStatusBadge.classList.toggle("is-running", enabled);
  dom.spontaneousStatusBadge.classList.toggle("is-idle", !enabled);

  if (enabled) {
    dom.spontaneousLiveBanner.classList.remove("hidden", "is-capped");
    dom.spontaneousLiveText.textContent =
      "🎪 Circo vivo — eles podem começar a falar a qualquer momento!";
  } else if (isCapped) {
    dom.spontaneousLiveBanner.classList.remove("hidden");
    dom.spontaneousLiveBanner.classList.add("is-capped");
    dom.spontaneousLiveText.textContent =
      "🎉 Limite de conversas atingido — clique em Deixar Conversarem! para outra rodada!";
  } else {
    dom.spontaneousLiveBanner.classList.add("hidden");
    dom.spontaneousLiveBanner.classList.remove("is-capped");
  }

  const unit = maxBursts === 1 ? "conversa" : "conversas";
  dom.spontaneousBudgetText.textContent = `${completed} / ${maxBursts} ${unit}`;
  dom.spontaneousBudgetBar.style.width = `${pct}%`;

  dom.spontaneousToggleBtn.disabled = state.isTogglingSpontaneous;
  dom.spontaneousToggleBtn.classList.toggle("is-active", enabled);
  dom.spontaneousToggleBtn.setAttribute("aria-pressed", String(enabled));
  dom.spontaneousToggleBtn.setAttribute(
    "aria-busy",
    state.isTogglingSpontaneous ? "true" : "false"
  );

  if (state.isTogglingSpontaneous) {
    dom.spontaneousToggleIcon.textContent = "⏳";
    dom.spontaneousToggleLabel.textContent = enabled
      ? "Pausando…"
      : "Ativando…";
  } else if (enabled) {
    dom.spontaneousToggleIcon.textContent = "⏸️";
    dom.spontaneousToggleLabel.textContent = "Pausar Espontâneo";
  } else {
    dom.spontaneousToggleIcon.textContent = "⚡";
    dom.spontaneousToggleLabel.textContent = "Deixar Conversarem!";
  }

  if (dom.quickSpontaneousBtn) {
    dom.quickSpontaneousBtn.disabled = state.isTogglingSpontaneous || enabled;
  }
  updateIssueBadge();
}

function applySpontaneousPayload(payload, { syncInputs = false } = {}) {
  if (!payload || typeof payload !== "object") return;
  const sp = state.spontaneous;

  if (typeof payload.enabled === "boolean") {
    sp.enabled = payload.enabled;
  }
  if (typeof payload.bursts_completed === "number") {
    sp.bursts_completed = payload.bursts_completed;
  }
  if (typeof payload.max_bursts === "number" && payload.max_bursts > 0) {
    sp.max_bursts = payload.max_bursts;
  }
  if (typeof payload.min_interval_seconds === "number") {
    sp.min_interval_seconds = payload.min_interval_seconds;
  }
  if (typeof payload.max_interval_seconds === "number") {
    sp.max_interval_seconds = payload.max_interval_seconds;
  }
  if (typeof payload.turns_per_burst === "number") {
    sp.turns_per_burst = payload.turns_per_burst;
  }
  if (typeof payload.turn_delay_seconds === "number") {
    sp.turn_delay_seconds = payload.turn_delay_seconds;
  }
  if (typeof payload.reason === "string") {
    sp.reason = payload.reason;
  } else if (sp.enabled) {
    sp.reason = "started";
  }

  if (syncInputs || !sp.hasSyncedControls) {
    syncSpontaneousControlsFromState();
    sp.hasSyncedControls = true;
  }

  updateSpontaneousUI();
}

// ============================================================================
// Stage Feed Rendering (Narrator Captions, Comic Panels, Diaries, Typing)
// ============================================================================
function appendDirectorBanner(
  titleText,
  detailText,
  kind = "episode",
  { sceneBatch = null } = {}
) {
  const banner = document.createElement("div");
  banner.className = `director-banner${kind === "ended" ? " is-ended" : ""}`;
  banner.dataset.bannerKind = kind;
  if (sceneBatch && sceneBatch.sceneId) {
    banner.dataset.sceneId = sceneBatch.sceneId;
  }

  const title = document.createElement("div");
  title.className = "director-banner-title";
  title.textContent = titleText;
  banner.appendChild(title);

  if (detailText) {
    const detail = document.createElement("div");
    detail.className = "director-banner-detail";
    detail.textContent = detailText;
    banner.appendChild(detail);
  }

  if (kind === "ended" && sceneBatch) {
    const replayBtn = document.createElement("button");
    replayBtn.type = "button";
    replayBtn.className = "scene-replay-btn";
    replayBtn.textContent = "▶️ Ouvir História Completa";
    replayBtn.disabled = true;
    replayBtn.addEventListener("click", () => {
      replaySceneBatch(sceneBatch);
    });
    sceneBatch.replayBtnEl = replayBtn;
    syncSceneReplayButton(sceneBatch);
    banner.appendChild(replayBtn);
  }

  dom.messagesList.appendChild(banner);
  updateEmptyStateVisibility();
  scrollToLatest();
}

function appendMemoryLearnedStrip(evt) {
  const memories = Array.isArray(evt.memories)
    ? evt.memories
        .map((m) => (typeof m === "string" ? m : m && m.text ? m.text : ""))
        .filter((m) => m.trim().length > 0)
    : [];

  if (memories.length === 0) return;

  const npcMeta = evt.npc_id ? state.npcMap.get(evt.npc_id) : null;
  const npcName =
    evt.npc_name || (npcMeta && npcMeta.name) || evt.npc_id || "Elenco";
  const accent = sanitizeColor(
    evt.accent_color || (npcMeta && npcMeta.accent_color)
  );
  const avatarImage =
    sanitizeImageUrl(evt.avatar_image) ||
    sanitizeImageUrl(npcMeta && npcMeta.avatar_image);
  const emoji = evt.avatar_emoji || (npcMeta && npcMeta.avatar_emoji) || "💭";

  const strip = document.createElement("aside");
  strip.className = "memory-learned-strip";
  strip.style.setProperty("--npc-accent", accent);
  strip.setAttribute("aria-label", `${npcName} anotou novas memórias`);

  const avatar = document.createElement("div");
  avatar.className = "memory-strip-avatar";
  avatar.appendChild(
    createPortraitNode({
      imageUrl: avatarImage,
      emoji,
      alt: `Retrato de ${npcName}`,
    })
  );

  const content = document.createElement("div");
  content.className = "memory-strip-content";

  const title = document.createElement("div");
  title.className = "memory-strip-title";
  title.textContent = `💭 ${npcName} anotou no diário:`;
  content.appendChild(title);

  const list = document.createElement("ul");
  list.className = "memory-strip-list";
  for (const item of memories) {
    const li = document.createElement("li");
    li.textContent = item;
    list.appendChild(li);
  }
  content.appendChild(list);

  strip.append(avatar, content);

  if (evt.npc_id) {
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "memory-strip-btn";
    const total =
      typeof evt.total_learned === "number" &&
      Number.isFinite(evt.total_learned)
        ? ` (${evt.total_learned})`
        : "";
    openBtn.textContent = `📓 Diário${total}`;
    openBtn.setAttribute(
      "aria-label",
      `Abrir ${formatDiaryTitle(evt.npc_id, npcName)}`
    );
    openBtn.addEventListener("click", (event) => {
      openDiaryModal(evt.npc_id, event.currentTarget);
    });
    strip.appendChild(openBtn);
  }

  dom.messagesList.appendChild(strip);
  updateEmptyStateVisibility();
  scrollToLatest();
}

function appendMessageBubble(evt, { isReplay = false } = {}) {
  const role = evt.sender_role || "npc";

  if (role === "director") {
    appendDirectorBanner("🎬 ENQUANTO ISSO…", evt.text || "", "director");
    return;
  }

  const npcMeta = state.npcMap.get(evt.sender_id);
  const isUser = role === "user";
  const accent = isUser
    ? "#d93844"
    : sanitizeColor(evt.accent_color || (npcMeta && npcMeta.accent_color));
  const emoji =
    evt.avatar_emoji ||
    (npcMeta && npcMeta.avatar_emoji) ||
    (isUser ? "🌟" : "🎭");
  const rawSenderName =
    evt.sender_name ||
    (npcMeta && npcMeta.name) ||
    (isUser ? DEFAULT_GUEST_NAME : "Personagem");
  const senderName =
    isUser && rawSenderName === "You" ? DEFAULT_GUEST_NAME : rawSenderName;
  const avatarImage =
    sanitizeImageUrl(evt.avatar_image) ||
    (isUser
      ? GUEST_AVATAR_IMAGE
      : sanitizeImageUrl(npcMeta && npcMeta.avatar_image));

  state.panelCount += 1;
  const panelNum = state.panelCount;
  updateIssueBadge();

  const serverMessageId = normalizeId(evt.message_id);
  const sceneId = normalizeId(evt.scene_id);
  const panelId = serverMessageId || `local-panel-${panelNum}`;

  const rawText = typeof evt.text === "string" ? evt.text : "";
  const censorSpans =
    !isUser && Array.isArray(evt.censored_spans) ? evt.censored_spans : [];
  const rawCensoredCount =
    !isUser &&
    typeof evt.censored_count === "number" &&
    Number.isFinite(evt.censored_count)
      ? Math.max(0, Math.floor(evt.censored_count))
      : 0;
  const validCensorSpanCount = !isUser
    ? normalizeCensorSpans(rawText, censorSpans).spans.length
    : 0;
  const effectiveCensoredCount = Math.max(
    rawCensoredCount,
    validCensorSpanCount
  );

  const row = document.createElement("article");
  row.className = `msg-row role-${isUser ? "user" : "npc"}`;
  if (effectiveCensoredCount > 0) {
    row.classList.add("is-censored");
  }
  row.style.setProperty("--npc-accent", accent);
  row.dataset.panelId = panelId;

  // Comic top accent strip (Gibi Mode)
  const accentStrip = document.createElement("div");
  accentStrip.className = "comic-accent-strip";
  accentStrip.setAttribute("aria-hidden", "true");

  // Comic panel bar: #Number + Nameplate + SFX sticker (Gibi Mode)
  const panelBar = document.createElement("div");
  panelBar.className = "comic-panel-bar";

  const ident = document.createElement("div");
  ident.className = "comic-panel-ident";

  const numBadge = document.createElement("span");
  numBadge.className = "comic-panel-num";
  numBadge.textContent = `#${panelNum}`;
  ident.appendChild(numBadge);

  const nameplate = document.createElement("span");
  nameplate.className = "comic-nameplate";
  const nameDot = document.createElement("span");
  nameDot.className = "comic-nameplate-dot";
  nameDot.setAttribute("aria-hidden", "true");
  const nameText = document.createElement("span");
  nameText.textContent = senderName;
  nameplate.append(nameDot, nameText);
  ident.appendChild(nameplate);

  if (isUser) {
    const guestTag = document.createElement("span");
    guestTag.className = "guest-star-tag";
    guestTag.textContent = "★ Estrela Convidada";
    ident.appendChild(guestTag);
  }

  const sfx = pickComicSfx(rawText, isUser, effectiveCensoredCount);
  const sfxBadge = document.createElement("span");
  sfxBadge.className = `comic-sfx sfx-${sfx.tone}`;
  sfxBadge.setAttribute("aria-hidden", "true");
  sfxBadge.textContent = sfx.label;

  panelBar.append(ident, sfxBadge);

  // Panel Body: Framed Portrait + Classic Comic Speech Bubble
  const panelBody = document.createElement("div");
  panelBody.className = "comic-panel-body";

  const avatar = document.createElement("div");
  avatar.className = "msg-avatar";
  avatar.appendChild(
    createPortraitNode({
      imageUrl: avatarImage,
      emoji,
      alt: `Retrato de ${senderName}`,
    })
  );

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";

  const targetDisplay = localizeTargetDisplay(evt.target_name);

  // Chat Mode header (hidden in Gibi Mode where nameplate sits above)
  const header = document.createElement("div");
  header.className = "msg-header";

  const senderEl = document.createElement("span");
  senderEl.className = "msg-sender";
  senderEl.textContent = senderName;
  header.appendChild(senderEl);

  if (targetDisplay) {
    const targetEl = document.createElement("span");
    targetEl.className = "msg-target";
    targetEl.textContent = `→ ${targetDisplay}`;
    header.appendChild(targetEl);
  }

  const body = document.createElement("p");
  body.className = "msg-body";
  renderMessageTextWithCensor(body, rawText, censorSpans);

  bubble.append(header, body);

  // Bouncing soundwave indicator inside the panel (shown while speaking aloud!)
  let speakingWaveEl = null;
  if (!isUser) {
    speakingWaveEl = document.createElement("div");
    speakingWaveEl.className = "panel-speaking-wave hidden";
    speakingWaveEl.setAttribute("aria-hidden", "true");
    const waveLabel = document.createElement("span");
    waveLabel.textContent = "Falando…";
    speakingWaveEl.append(createEqualizerNode(), waveLabel);
    bubble.appendChild(speakingWaveEl);
  }

  panelBody.append(avatar, bubble);

  // Subtle footer metadata + per-panel Play/Replay audio button
  const footer = document.createElement("div");
  footer.className = "msg-footer";

  const footerLeft = document.createElement("div");
  footerLeft.className = "msg-footer-left";

  let panelRecord = null;
  if (!isUser) {
    const pendingEarly = serverMessageId
      ? state.pendingAudioByMessageId.get(serverMessageId)
      : null;
    if (serverMessageId && pendingEarly) {
      state.pendingAudioByMessageId.delete(serverMessageId);
    }

    const initialAudioUrl =
      sanitizeAudioUrl(evt.audio_url) ||
      (pendingEarly && pendingEarly.audioUrl) ||
      null;
    const initialPending = Boolean(evt.audio_pending) && !initialAudioUrl;

    if (initialAudioUrl || initialPending) {
      state.tts.enabled = true;
      state.tts.known = true;
      updateAudioToggleUI();
    }

    const audioBtn = document.createElement("button");
    audioBtn.type = "button";
    audioBtn.className = "panel-audio-btn";

    panelRecord = {
      id: panelId,
      sceneId,
      hasServerMessageId: Boolean(serverMessageId),
      npcId: evt.sender_id || "",
      npcName: senderName,
      text: evt.text || "",
      accent,
      rowEl: row,
      audioBtnEl: audioBtn,
      speakingWaveEl,
      audioUrl: initialAudioUrl,
      audioPending: initialPending,
      audioLoading: false,
      audioError: false,
    };

    audioBtn.addEventListener("click", () => {
      handlePanelAudioClick(panelRecord);
    });

    footerLeft.appendChild(audioBtn);

    if (effectiveCensoredCount > 0) {
      const censorTag = document.createElement("span");
      censorTag.className = "censor-micro-tag";
      censorTag.title = "O Caine colocou um bipe de circo no áudio!";
      censorTag.textContent = "🎪 Caine censurou!";
      footerLeft.appendChild(censorTag);
    }

    state.allNpcPanels.push(panelRecord);
    if (serverMessageId) {
      state.panelsByMessageId.set(serverMessageId, panelRecord);
    }
    syncPanelAudioUI(panelRecord);
  }

  if (targetDisplay) {
    const footerTarget = document.createElement("span");
    footerTarget.className = "msg-footer-target";
    footerTarget.textContent = `para ${targetDisplay}`;
    footerLeft.appendChild(footerTarget);
  }

  if (footerLeft.childElementCount > 0) {
    footer.appendChild(footerLeft);
  }

  const footerMeta = document.createElement("span");
  footerMeta.className = "msg-footer-meta";

  if (typeof evt.latency_ms === "number" && Number.isFinite(evt.latency_ms)) {
    const latency = document.createElement("span");
    latency.className = "latency-pill";
    latency.textContent = `${Math.round(evt.latency_ms)} ms`;
    footerMeta.appendChild(latency);
  }

  const timeStr = formatTime(evt.timestamp);
  if (timeStr) {
    const timeEl = document.createElement("time");
    timeEl.dateTime = evt.timestamp;
    timeEl.textContent = timeStr;
    footerMeta.appendChild(timeEl);
  }

  if (footerMeta.childElementCount > 0) {
    footer.appendChild(footerMeta);
  }

  row.append(accentStrip, panelBar, panelBody);
  if (footer.childElementCount > 0) {
    row.appendChild(footer);
  }

  dom.messagesList.appendChild(row);
  updateEmptyStateVisibility();
  scrollToLatest();

  // Route NPC audio strictly through scene batching or direct-message ordering
  if (panelRecord) {
    const clip = panelRecord.audioUrl
      ? {
          messageId: panelRecord.id,
          npcId: panelRecord.npcId,
          npcName: panelRecord.npcName,
          accent: panelRecord.accent,
          audioUrl: panelRecord.audioUrl,
        }
      : null;

    if (sceneId) {
      // Inside a scene: NEVER enqueue for immediate auto-play!
      const batch = getOrCreateSceneBatch(sceneId);
      if (batch) {
        if (!batch.messageOrder.includes(panelRecord.id)) {
          batch.messageOrder.push(panelRecord.id);
        }
        if (clip) {
          batch.readyByMessageId.set(panelRecord.id, clip);
          batch.failedIds.delete(panelRecord.id);
        } else if (evt.audio_pending === false) {
          batch.failedIds.add(panelRecord.id);
        }
        if (!isReplay) {
          updateStageAudioBar();
          if (batch.ended) {
            maybeStartScenePlayback(batch);
          }
        } else {
          syncSceneReplayButton(batch);
        }
      }
    } else if (!isReplay) {
      // Direct human chat message (scene_id is null)
      if (state.isSendingMessage && state.directReplyBatch) {
        const directBatch = state.directReplyBatch;
        if (!directBatch.messageOrder.includes(panelRecord.id)) {
          directBatch.messageOrder.push(panelRecord.id);
        }
        if (clip) {
          directBatch.readyByMessageId.set(panelRecord.id, clip);
          directBatch.failedIds.delete(panelRecord.id);
        } else if (evt.audio_pending === false) {
          directBatch.failedIds.add(panelRecord.id);
        }
      } else if (
        clip &&
        state.audio.enabled &&
        !stageAudio.muted &&
        isTabVisible()
      ) {
        enqueueDirectAudioItem(clip);
      }
    }
  }
}

function renderTypingIndicators() {
  dom.typingContainer.replaceChildren();

  for (const info of state.typingMap.values()) {
    const accent = sanitizeColor(info.accent_color);
    const npcName = info.npc_name || info.npc_id;
    const row = document.createElement("div");
    row.className = "typing-row";
    row.style.setProperty("--npc-accent", accent);

    const avatar = document.createElement("div");
    avatar.className = "typing-avatar";
    avatar.appendChild(
      createPortraitNode({
        imageUrl: info.avatar_image,
        emoji: info.avatar_emoji || "🎭",
        alt: `${npcName} pensando`,
      })
    );

    const bubble = document.createElement("div");
    bubble.className = "typing-bubble";

    const text = document.createElement("span");
    text.className = "typing-text";
    text.textContent = `${npcName} está pensando`;

    const dots = document.createElement("span");
    dots.className = "typing-dots";
    dots.setAttribute("aria-hidden", "true");
    dots.append(
      document.createElement("span"),
      document.createElement("span"),
      document.createElement("span")
    );

    bubble.append(text, dots);
    row.append(avatar, bubble);
    dom.typingContainer.appendChild(row);
  }

  syncSpeakingHighlights();
  updateEmptyStateVisibility();
  if (state.typingMap.size > 0) {
    scrollToLatest();
  }
}

function clearAllTyping() {
  if (state.typingMap.size === 0) return;
  state.typingMap.clear();
  renderTypingIndicators();
}

function clearLocalStage() {
  stopAudioPlayback({ clearQueue: true });
  clearAllSceneBatches();
  if (state.directReplyBatch) {
    clearDirectReplyBatchTimer(state.directReplyBatch);
    state.directReplyBatch = null;
  }
  state.audio.autoQueuedIds.clear();
  state.panelsByMessageId.clear();
  state.allNpcPanels = [];
  state.pendingAudioByMessageId.clear();
  state.renderedEventKeys.clear();
  state.panelCount = 0;
  updateIssueBadge();
  dom.messagesList.replaceChildren();
  clearAllTyping();
  state.sceneRunning = false;
  state.activeSceneId = null;
  updateSceneControls();
  updateStageAudioBar();
  updateEmptyStateVisibility();
}

// ============================================================================
// Event Dispatcher (Shared by Transcript Replay & Live SSE)
// ============================================================================
function handleStageEvent(evt, { isReplay = false } = {}) {
  if (!evt || typeof evt !== "object") return;
  const type = evt.type;

  // Live-only transient events
  if (type === "typing") {
    if (isReplay) return;
    const npcId = evt.npc_id;
    if (!npcId) return;
    if (evt.is_typing) {
      const npcMeta = state.npcMap.get(npcId);
      state.typingMap.set(npcId, {
        npc_id: npcId,
        npc_name: evt.npc_name || (npcMeta && npcMeta.name) || npcId,
        avatar_emoji:
          evt.avatar_emoji || (npcMeta && npcMeta.avatar_emoji) || "🎭",
        avatar_image:
          sanitizeImageUrl(evt.avatar_image) ||
          sanitizeImageUrl(npcMeta && npcMeta.avatar_image),
        accent_color: evt.accent_color || (npcMeta && npcMeta.accent_color),
      });
    } else {
      state.typingMap.delete(npcId);
    }
    renderTypingIndicators();
    return;
  }

  if (type === "audio_ready") {
    const safeUrl = sanitizeAudioUrl(evt.audio_url);
    if (!safeUrl) return;

    if (!state.tts.enabled) {
      state.tts.enabled = true;
      state.tts.known = true;
      updateAudioToggleUI();
      syncAllPanelAudioUI();
    }

    const messageId = normalizeId(evt.message_id);
    const npcMeta = evt.npc_id ? state.npcMap.get(evt.npc_id) : null;
    const panel = messageId ? findPanelRecord(messageId) : null;
    const npcName =
      evt.npc_name ||
      (panel && panel.npcName) ||
      (npcMeta && npcMeta.name) ||
      evt.npc_id ||
      "Personagem";
    const accent = sanitizeColor(
      (panel && panel.accent) || (npcMeta && npcMeta.accent_color)
    );
    const sceneId =
      normalizeId(evt.scene_id) || (panel && panel.sceneId) || null;

    if (panel) {
      panel.audioUrl = safeUrl;
      panel.audioPending = false;
      panel.audioLoading = false;
      panel.audioError = false;
      syncPanelAudioUI(panel);
    } else if (messageId) {
      state.pendingAudioByMessageId.set(messageId, {
        audioUrl: safeUrl,
        npcId: evt.npc_id || "",
        npcName,
        sceneId,
      });
    }

    const clip = {
      messageId: messageId || safeUrl,
      npcId: evt.npc_id || (panel && panel.npcId) || "",
      npcName,
      accent,
      audioUrl: safeUrl,
    };

    const sceneBatch = sceneId
      ? getOrCreateSceneBatch(sceneId)
      : findSceneBatchForMessage(messageId);

    if (sceneBatch) {
      if (messageId) {
        sceneBatch.readyByMessageId.set(messageId, clip);
        sceneBatch.failedIds.delete(messageId);
      }
      syncSceneReplayButton(sceneBatch);
      updateStageAudioBar();
      if (!isReplay) {
        maybeStartScenePlayback(sceneBatch);
      }
      return;
    }

    // Direct message reply from local composer
    const directBatch = state.directReplyBatch;
    if (
      !isReplay &&
      directBatch &&
      messageId &&
      (state.isSendingMessage || directBatch.messageOrder.includes(messageId))
    ) {
      if (!directBatch.messageOrder.includes(messageId)) {
        directBatch.messageOrder.push(messageId);
      }
      directBatch.readyByMessageId.set(messageId, clip);
      directBatch.failedIds.delete(messageId);
      if (!directBatch.flushed) {
        maybeFlushDirectReplyBatch(directBatch);
      }
      return;
    }

    // Non-scene direct message from another tab or external API
    if (!isReplay && state.audio.enabled && !stageAudio.muted && isTabVisible()) {
      enqueueDirectAudioItem(clip);
    }
    return;
  }

  if (type === "audio_error") {
    const messageId = normalizeId(evt.message_id);
    const panel = messageId ? findPanelRecord(messageId) : null;
    if (messageId) {
      state.pendingAudioByMessageId.delete(messageId);
      if (panel) {
        panel.audioPending = false;
        panel.audioLoading = false;
        panel.audioError = true;
        syncPanelAudioUI(panel);
      }
    }

    const sceneId =
      normalizeId(evt.scene_id) || (panel && panel.sceneId) || null;
    const sceneBatch = sceneId
      ? getOrCreateSceneBatch(sceneId)
      : findSceneBatchForMessage(messageId);
    if (sceneBatch && messageId) {
      if (!sceneBatch.readyByMessageId.has(messageId)) {
        sceneBatch.failedIds.add(messageId);
      }
      syncSceneReplayButton(sceneBatch);
      updateStageAudioBar();
      if (!isReplay) {
        maybeStartScenePlayback(sceneBatch);
      }
      return;
    }

    const directBatch = state.directReplyBatch;
    if (
      !isReplay &&
      directBatch &&
      messageId &&
      (state.isSendingMessage || directBatch.messageOrder.includes(messageId))
    ) {
      if (!directBatch.readyByMessageId.has(messageId)) {
        directBatch.failedIds.add(messageId);
      }
      if (!directBatch.flushed) {
        maybeFlushDirectReplyBatch(directBatch);
      }
    }
    return;
  }

  if (type === "spontaneous_status") {
    if (isReplay) return;
    applySpontaneousPayload(evt, { syncInputs: Boolean(evt.enabled) });

    if (evt.reason === "started") {
      showToast(
        "⚡ Conversa Espontânea ligada — a turma do circo pode começar a falar a qualquer momento!",
        "success"
      );
    } else if (evt.reason === "stopped") {
      showToast("⏸️ Conversa Espontânea pausada.", "info");
    } else if (evt.reason === "budget_reached") {
      showToast(
        "🎉 Limite de conversas espontâneas atingido — clique em Deixar Conversarem! para outra rodada!",
        "info",
        5200
      );
    }
    return;
  }

  if (type === "memory_reset") {
    if (isReplay) return;
    clearLocalStage();
    loadNpcs({ silent: true });
    if (state.openDiaryNpcId && dom.diaryDialog.open) {
      loadDiary(state.openDiaryNpcId, { silentLoading: true });
    }
    showToast(
      evt.forgot_learned
        ? "🧹 Novo episódio iniciado e diários apagados!"
        : "✨ Novo episódio pronto no palco!",
      "success"
    );
    return;
  }

  if (type === "voice_updated") {
    if (isReplay) return;
    const npcId = normalizeId(evt.npc_id);
    if (!npcId) return;
    const npc = state.npcMap.get(npcId);
    if (npc && evt.voice && typeof evt.voice === "object") {
      npc.voice = { ...(npc.voice || {}), ...evt.voice };
      renderCast();
      if (
        dom.voiceDialog &&
        dom.voiceDialog.open &&
        state.voiceModal.npcId === npcId
      ) {
        renderVoiceModalHeader(npc);
      }
    } else {
      loadNpcs({ silent: true });
    }
    return;
  }

  if (type === "error") {
    if (!isReplay) {
      showToast(
        evt.message || "Aconteceu um imprevisto no palco.",
        "error",
        6000
      );
    }
    return;
  }

  // Deduplicate persistent events (scene_started, message, scene_ended, memory_learned)
  const key = makeEventKey(evt);
  if (key && state.renderedEventKeys.has(key)) {
    return;
  }
  if (key) {
    state.renderedEventKeys.add(key);
  }

  if (type === "scene_started") {
    const sceneId = normalizeId(evt.scene_id);
    if (sceneId) {
      const batch = getOrCreateSceneBatch(sceneId, {
        expectedTurns: Number(evt.max_turns) || 0,
      });
      if (batch && !isReplay) {
        batch.ended = false;
        batch.autoPlayed = false;
        if (Number(evt.max_turns) > 0) {
          batch.expectedTurns = Number(evt.max_turns);
        }
      }
    }
    if (!isReplay) {
      state.sceneRunning = true;
      state.activeSceneId = sceneId;
      updateSceneControls();
      updateStageAudioBar();
    }
    const starterMeta = state.npcMap.get(evt.starter_npc_id);
    const starterName =
      (starterMeta && starterMeta.name) || evt.starter_npc_id || "Elenco";
    let castSegment = "";
    if (
      Array.isArray(evt.participant_ids) &&
      evt.participant_ids.length > 0 &&
      (state.npcs.length === 0 || evt.participant_ids.length < state.npcs.length)
    ) {
      const names = evt.participant_ids.map((id) => {
        const meta = state.npcMap.get(id);
        return (meta && meta.name) || id;
      });
      castSegment = ` • ${names.join(", ")}`;
    }
    const turnsText = evt.max_turns
      ? ` • ${evt.max_turns} ${evt.max_turns === 1 ? "turno" : "turnos"}`
      : "";

    if (evt.spontaneous) {
      const topicDetail = evt.topic
        ? `“${evt.topic}” (${starterName} começou${castSegment}${turnsText})`
        : `${starterName} começou a falar${castSegment}${turnsText}`;
      appendDirectorBanner("⚡ DO NADA!", topicDetail, "spontaneous");
    } else {
      const topicDetail = evt.topic
        ? `“${evt.topic}” (${starterName} abre a cena${castSegment}${turnsText})`
        : `${starterName} abre a cena${castSegment}${turnsText}`;
      appendDirectorBanner("🎬 NOVO EPISÓDIO:", topicDetail, "episode");
    }
    return;
  }

  if (type === "message") {
    if (!isReplay && evt.sender_id && state.typingMap.has(evt.sender_id)) {
      state.typingMap.delete(evt.sender_id);
      renderTypingIndicators();
    }
    appendMessageBubble(evt, { isReplay });
    return;
  }

  if (type === "memory_learned") {
    appendMemoryLearnedStrip(evt);
    if (!isReplay) {
      if (evt.npc_id && state.npcMap.has(evt.npc_id)) {
        const npc = state.npcMap.get(evt.npc_id);
        if (
          typeof evt.total_learned === "number" &&
          Number.isFinite(evt.total_learned)
        ) {
          npc.learned_count = evt.total_learned;
        } else if (Array.isArray(evt.memories)) {
          npc.learned_count =
            (Number(npc.learned_count) || 0) + evt.memories.length;
        }
        renderCast({ celebrateNpcId: evt.npc_id });
      } else {
        loadNpcs({ silent: true });
      }

      if (
        state.openDiaryNpcId &&
        dom.diaryDialog.open &&
        state.openDiaryNpcId === evt.npc_id
      ) {
        loadDiary(state.openDiaryNpcId, { silentLoading: true });
      }

      const npcName = evt.npc_name || evt.npc_id || "Elenco";
      const addedCount = Array.isArray(evt.memories) ? evt.memories.length : 0;
      if (addedCount > 0) {
        showToast(
          `💭 ${npcName} guardou ${formatMemoryCount(addedCount)} no diário!`,
          "success"
        );
      }
    }
    return;
  }

  if (type === "scene_ended") {
    const sceneId = normalizeId(evt.scene_id);
    const batch = sceneId ? getOrCreateSceneBatch(sceneId) : null;
    if (batch) {
      batch.ended = true;
      if (isReplay) {
        batch.autoPlayed = true;
      }
    }

    if (!isReplay) {
      state.sceneRunning = false;
      state.activeSceneId = null;
      clearAllTyping();
      updateSceneControls();
    }
    const titleLabel =
      evt.reason === "stopped"
        ? "✨ CONTINUA NO PRÓXIMO QUADRO... (PAUSADO PELO DIRETOR)"
        : evt.reason === "error"
          ? "⚠️ CENA INTERROMPIDA"
          : "✨ CONTINUA NO PRÓXIMO QUADRO...";
    const turnsCount =
      typeof evt.turns_completed === "number"
        ? `${evt.turns_completed} ${evt.turns_completed === 1 ? "turno concluído" : "turnos concluídos"}`
        : "";
    appendDirectorBanner(titleLabel, turnsCount, "ended", {
      sceneBatch: batch,
    });

    if (batch) {
      if (!isReplay) {
        maybeStartScenePlayback(batch);
        if (!isSceneBatchResolved(batch) && batch.fallbackTimer === null) {
          batch.fallbackTimer = window.setTimeout(() => {
            batch.fallbackTimer = null;
            maybeStartScenePlayback(batch, { force: true });
          }, SCENE_PLAYBACK_FALLBACK_MS);
        }
      } else {
        syncSceneReplayButton(batch);
      }
    }
  }
}

// ============================================================================
// Data Fetching & SSE Connection
// ============================================================================
async function loadNpcs({ silent = false } = {}) {
  try {
    const data = await apiRequest("/api/npcs");
    state.npcs = Array.isArray(data.npcs) ? data.npcs : [];
    state.npcMap = new Map(state.npcs.map((n) => [n.id, n]));
    state.sceneRunning = Boolean(data.scene_running);
    state.activeSceneId = data.active_scene_id || null;

    if (data.tts && typeof data.tts === "object") {
      state.tts.known = true;
      state.tts.enabled = Boolean(data.tts.enabled);
      state.tts.provider =
        typeof data.tts.provider === "string" ? data.tts.provider : "off";
      state.tts.model =
        typeof data.tts.model === "string" ? data.tts.model : null;
      updateAudioToggleUI();
      syncAllPanelAudioUI();
      for (const batch of state.sceneAudioBatches.values()) {
        syncSceneReplayButton(batch);
      }
    }

    if (data.spontaneous) {
      applySpontaneousPayload(data.spontaneous, {
        syncInputs: !state.spontaneous.hasSyncedControls,
      });
    }

    renderCast();
    syncNpcSelectors();
    updateSceneControls();
    updateStageAudioBar();
  } catch (err) {
    if (!silent) {
      showToast(`Não foi possível carregar o elenco: ${err.message}`, "error");
    }
    if (state.npcs.length === 0) {
      renderCast();
    }
  }
}

async function loadTranscript() {
  try {
    const data = await apiRequest("/api/transcript");
    const events = Array.isArray(data.events) ? data.events : [];
    for (const evt of events) {
      handleStageEvent(evt, { isReplay: true });
    }
    updateStageAudioBar();
    scrollToLatest(true);
  } catch (err) {
    showToast(
      `Não foi possível carregar o histórico da cena: ${err.message}`,
      "error"
    );
  }
}

function connectEventStream() {
  if (state.reconnectTimer) {
    window.clearTimeout(state.reconnectTimer);
    state.reconnectTimer = null;
  }

  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }

  setConnectionStatus("connecting", "Conectando…");
  const es = new EventSource("/api/events");
  state.eventSource = es;

  es.onopen = () => {
    setConnectionStatus("connected", "Ao Vivo");
    loadNpcs({ silent: true });
  };

  const eventTypes = [
    "scene_started",
    "typing",
    "message",
    "audio_ready",
    "audio_error",
    "scene_ended",
    "error",
    "memory_reset",
    "memory_learned",
    "spontaneous_status",
    "voice_updated",
  ];

  for (const eventType of eventTypes) {
    es.addEventListener(eventType, (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (!payload.type) {
          payload.type = eventType;
        }
        handleStageEvent(payload, { isReplay: false });
      } catch {
        // Ignore malformed payloads safely
      }
    });
  }

  es.onerror = () => {
    if (es.readyState === EventSource.CONNECTING) {
      setConnectionStatus("reconnecting", "Reconectando…");
    } else {
      setConnectionStatus("offline", "Desconectado");
      es.close();
      state.eventSource = null;
      state.reconnectTimer = window.setTimeout(() => {
        connectEventStream();
      }, 3000);
    }
  };
}

// ============================================================================
// Memory Diary Modal
// ============================================================================
function renderDiaryHeader(npcId, data = null) {
  const npcMeta = state.npcMap.get(npcId);
  const npcName =
    (data && data.npc_name) || (npcMeta && npcMeta.name) || npcId || "Elenco";
  const accent = sanitizeColor(npcMeta && npcMeta.accent_color);
  const avatarImage = sanitizeImageUrl(npcMeta && npcMeta.avatar_image);
  const emoji = (npcMeta && npcMeta.avatar_emoji) || "📓";

  dom.diaryAvatarSlot.style.setProperty("--npc-accent", accent);
  dom.diaryAvatarSlot.replaceChildren(
    createPortraitNode({
      imageUrl: avatarImage,
      emoji,
      alt: `Retrato de ${npcName}`,
    })
  );

  dom.diaryTitle.textContent = formatDiaryTitle(npcId, npcName);
  dom.diarySubtitle.textContent =
    (npcMeta && npcMeta.title) ||
    "Tudo o que foi lembrado ao longo das histórias";

  if (
    data &&
    typeof data.storage_dir === "string" &&
    data.storage_dir.trim()
  ) {
    const cleanDir = data.storage_dir.trim().replace(/\/+$/, "");
    dom.diaryStoragePath.textContent = `${cleanDir}/learned.yaml`;
    dom.diaryStoragePath.classList.remove("hidden");
  } else {
    dom.diaryStoragePath.textContent = "";
    dom.diaryStoragePath.classList.add("hidden");
  }
}

function renderDiaryBody(npcId, data) {
  dom.diaryBody.replaceChildren();

  const learned = Array.isArray(data.learned_memories)
    ? data.learned_memories
    : [];
  const messages = Array.isArray(data.messages) ? data.messages : [];
  const msgCount =
    typeof data.message_count === "number"
      ? data.message_count
      : messages.length;
  const maxHistory =
    typeof data.max_history === "number" ? data.max_history : 20;
  const npcName = data.npc_name || npcId;

  // Summary bar
  const summary = document.createElement("div");
  summary.className = "diary-summary-bar";

  const learnedBadge = document.createElement("span");
  learnedBadge.textContent = `🧠 ${learned.length} ${learned.length === 1 ? "memória aprendida" : "memórias aprendidas"}`;

  const recentBadge = document.createElement("span");
  recentBadge.textContent = `💬 ${msgCount} / ${maxHistory} falas recentes`;

  summary.append(learnedBadge, recentBadge);
  dom.diaryBody.appendChild(summary);

  // Learned Over Time Section
  const heading = document.createElement("h3");
  heading.className = "diary-section-heading";
  heading.textContent = "📓 Memórias Aprendidas";
  dom.diaryBody.appendChild(heading);

  if (learned.length === 0) {
    const empty = document.createElement("div");
    empty.className = "diary-empty";

    const icon = document.createElement("div");
    icon.className = "diary-empty-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = "📓✨";

    const title = document.createElement("p");
    title.className = "diary-empty-title";
    title.textContent = "Página em Branco!";

    const copy = document.createElement("p");
    copy.className = "diary-empty-copy";
    copy.textContent = `${npcName} ainda não anotou nenhuma memória de longo prazo. Comece uma conversa divertida ou clique em "Lembrar Agora" abaixo para anotar o que aprendeu!`;

    empty.append(icon, title, copy);
    dom.diaryBody.appendChild(empty);
  } else {
    const list = document.createElement("ol");
    list.className = "diary-entries";

    learned.forEach((entry, index) => {
      const text =
        typeof entry === "string"
          ? entry
          : entry && typeof entry.text === "string"
            ? entry.text
            : "";
      if (!text.trim()) return;

      const li = document.createElement("li");
      li.className = "diary-entry";

      const num = document.createElement("span");
      num.className = "diary-entry-num";
      num.textContent = `#${index + 1}`;

      const main = document.createElement("div");
      main.className = "diary-entry-main";

      const p = document.createElement("p");
      p.className = "diary-entry-text";
      p.textContent = text;
      main.appendChild(p);

      const meta = document.createElement("div");
      meta.className = "diary-entry-meta";

      if (entry && typeof entry.source === "string" && entry.source.trim()) {
        const sourceTag = document.createElement("span");
        sourceTag.className = "diary-source-tag";
        sourceTag.textContent = entry.source.trim();
        meta.appendChild(sourceTag);
      }

      if (entry && entry.learned_at) {
        const formatted = formatDateTime(entry.learned_at);
        if (formatted) {
          const timeEl = document.createElement("time");
          timeEl.dateTime = entry.learned_at;
          timeEl.textContent = formatted;
          meta.appendChild(timeEl);
        }
      }

      if (meta.childElementCount > 0) {
        main.appendChild(meta);
      }

      li.append(num, main);
      list.appendChild(li);
    });

    dom.diaryBody.appendChild(list);
  }

  // Collapsible Recent Short-Term Context
  if (messages.length > 0) {
    const details = document.createElement("details");
    details.className = "diary-recent-details";

    const detailsSummary = document.createElement("summary");
    detailsSummary.textContent = `💬 Ver histórico recente da conversa (${messages.length})`;
    details.appendChild(detailsSummary);

    const recentList = document.createElement("ul");
    recentList.className = "diary-recent-list";

    for (const msg of messages) {
      const li = document.createElement("li");
      li.className = "diary-recent-item";

      const roleSpan = document.createElement("span");
      roleSpan.className = "diary-recent-role";
      roleSpan.textContent = localizeRecentRole(msg.role);

      const contentSpan = document.createElement("span");
      contentSpan.textContent = msg.content || "";

      li.append(roleSpan, contentSpan);
      recentList.appendChild(li);
    }

    details.appendChild(recentList);
    dom.diaryBody.appendChild(details);
  }
}

async function loadDiary(npcId, { silentLoading = false } = {}) {
  const seq = ++state.diaryRequestSeq;

  if (!silentLoading) {
    const loading = document.createElement("div");
    loading.className = "diary-loading";
    loading.textContent = "📖 Folheando as páginas do diário…";
    dom.diaryBody.replaceChildren(loading);
  }

  try {
    const data = await apiRequest(
      `/api/npcs/${encodeURIComponent(npcId)}/memory`
    );
    if (seq !== state.diaryRequestSeq || state.openDiaryNpcId !== npcId) {
      return;
    }
    renderDiaryHeader(npcId, data);
    renderDiaryBody(npcId, data);

    // Keep cast card count in sync if diary returned updated learned count
    if (state.npcMap.has(npcId) && Array.isArray(data.learned_memories)) {
      state.npcMap.get(npcId).learned_count = data.learned_memories.length;
      renderCast();
    }
  } catch (err) {
    if (seq !== state.diaryRequestSeq || state.openDiaryNpcId !== npcId) {
      return;
    }
    const errBox = document.createElement("div");
    errBox.className = "diary-error";

    const msg = document.createElement("p");
    msg.textContent = `Não foi possível abrir o diário: ${err.message}`;

    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-primary";
    retryBtn.textContent = "↻ Tentar Novamente";
    retryBtn.addEventListener("click", () => loadDiary(npcId));

    errBox.append(msg, retryBtn);
    dom.diaryBody.replaceChildren(errBox);
  }
}

function openDiaryModal(npcId, triggerEl = null) {
  state.openDiaryNpcId = npcId;
  state.lastDiaryTrigger = triggerEl || document.activeElement;
  renderDiaryHeader(npcId, null);

  if (!dom.diaryDialog.open) {
    dom.diaryDialog.showModal();
  }
  loadDiary(npcId);
}

function closeDiaryModal() {
  if (dom.diaryDialog.open) {
    dom.diaryDialog.close();
  }
}

// ============================================================================
// Live Voice Picker & Audition Modal
// ============================================================================
async function loadVoices({ force = false, silent = false } = {}) {
  if (state.voices.loading) return;
  if (state.voices.loaded && !force) return;

  state.voices.loading = true;
  state.voices.error = null;
  syncVoiceProviderBanner();

  try {
    const data = await apiRequest("/api/voices");
    state.voices.loaded = true;
    state.voices.error = null;
    state.voices.tts_provider =
      typeof data.tts_provider === "string" ? data.tts_provider : "off";
    state.voices.tts_enabled = Boolean(data.tts_enabled);
    state.voices.gemini_voices = Array.isArray(data.gemini_voices)
      ? data.gemini_voices
      : [];
    state.voices.macos_voices = Array.isArray(data.macos_voices)
      ? data.macos_voices
      : [];

    if (!state.tts.known) {
      state.tts.known = true;
      state.tts.enabled = state.voices.tts_enabled;
      state.tts.provider = state.voices.tts_provider;
      updateAudioToggleUI();
    }

    renderCast();

    if (dom.voiceDialog && dom.voiceDialog.open && state.voiceModal.npcId) {
      const npc = state.npcMap.get(state.voiceModal.npcId);
      if (npc) {
        const preservedGemini =
          dom.voiceGeminiSelect.value ||
          (npc.voice && npc.voice.gemini_voice) ||
          "";
        const preservedMacos =
          dom.voiceMacosSelect.value ||
          (npc.voice && npc.voice.macos_voice) ||
          "";
        populateVoiceSelect(
          dom.voiceGeminiSelect,
          state.voices.gemini_voices,
          preservedGemini
        );
        populateVoiceSelect(
          dom.voiceMacosSelect,
          state.voices.macos_voices,
          preservedMacos
        );
        if (dom.voiceMacosDetails && getEffectiveTtsProvider() === "macos") {
          dom.voiceMacosDetails.open = true;
        }
        syncVoiceProviderBanner();
        syncVoiceVibeNotes();
      }
    }
  } catch (err) {
    state.voices.error = err.message || "Falha ao carregar catálogo de vozes.";
    if (!silent) {
      showToast(
        `Não foi possível carregar as vozes disponíveis: ${state.voices.error}`,
        "error"
      );
    }
  } finally {
    state.voices.loading = false;
    syncVoiceProviderBanner();
  }
}

function populateVoiceSelect(selectEl, catalogVoices, selectedId) {
  if (!selectEl) return;
  selectEl.replaceChildren();

  const list = Array.isArray(catalogVoices) ? catalogVoices : [];
  const normalizedSelected =
    typeof selectedId === "string" ? selectedId.trim() : "";
  const hasSelected = list.some((v) => v && v.id === normalizedSelected);

  if (normalizedSelected && !hasSelected) {
    const currentOpt = document.createElement("option");
    currentOpt.value = normalizedSelected;
    currentOpt.textContent = `${normalizedSelected} (Atual)`;
    selectEl.appendChild(currentOpt);
  }

  for (const voice of list) {
    if (!voice || !voice.id) continue;
    const opt = document.createElement("option");
    opt.value = voice.id;
    const label = voice.label || voice.id;
    opt.textContent = voice.vibe ? `${label} — ${voice.vibe}` : label;
    selectEl.appendChild(opt);
  }

  if (selectEl.options.length === 0) {
    const fallbackOpt = document.createElement("option");
    fallbackOpt.value = "";
    fallbackOpt.textContent = "Nenhuma voz listada";
    selectEl.appendChild(fallbackOpt);
  }

  if (normalizedSelected) {
    selectEl.value = normalizedSelected;
  } else if (selectEl.options.length > 0) {
    selectEl.selectedIndex = 0;
  }
}

function renderVoiceModalHeader(npc) {
  if (!npc) return;
  const npcName = npc.name || npc.id || "Personagem";
  const accent = sanitizeColor(npc.accent_color);
  const avatarImage = sanitizeImageUrl(npc.avatar_image);
  const emoji = npc.avatar_emoji || "🎙️";

  dom.voiceAvatarSlot.style.setProperty("--npc-accent", accent);
  dom.voiceAvatarSlot.replaceChildren(
    createPortraitNode({
      imageUrl: avatarImage,
      emoji,
      alt: `Retrato de ${npcName}`,
    })
  );

  dom.voiceDialogTitle.textContent = `Estúdio de Voz — ${npcName}`;
  dom.voiceDialogSubtitle.textContent =
    npc.title || "Artista do Circo Digital";
  dom.voiceActiveBadge.textContent = formatVoiceBadgeText(npc);

  const voiceStyle =
    npc.voice && typeof npc.voice.style === "string"
      ? npc.voice.style.trim()
      : "";
  if (voiceStyle) {
    dom.voiceStyleHint.textContent = `🎭 Direção de interpretação: ${voiceStyle}`;
    dom.voiceStyleHint.classList.remove("hidden");
  } else {
    dom.voiceStyleHint.textContent = "";
    dom.voiceStyleHint.classList.add("hidden");
  }
}

function syncVoiceProviderBanner() {
  if (!dom.voiceProviderBar || !dom.voiceProviderLabel) return;

  const provider = getEffectiveTtsProvider();
  const ttsEnabled = state.voices.loaded
    ? state.voices.tts_enabled
    : state.tts.enabled;
  const isMacos = provider === "macos";
  const isGemini = provider === "gemini_tts";

  dom.voiceProviderBar.classList.toggle(
    "is-ready",
    Boolean(ttsEnabled && !state.voices.error)
  );
  dom.voiceProviderBar.classList.toggle(
    "is-off",
    Boolean(state.voices.loaded && !ttsEnabled)
  );

  if (state.voices.loading) {
    dom.voiceProviderLabel.textContent = "🎙️ Carregando catálogo de vozes…";
  } else if (state.voices.error) {
    dom.voiceProviderLabel.textContent = "⚠️ Catálogo de vozes indisponível";
  } else if (!ttsEnabled && (state.voices.loaded || state.tts.known)) {
    dom.voiceProviderLabel.textContent =
      "⚠️ Voz desativada no servidor — você ainda pode escolher e salvar preferências.";
  } else if (isMacos) {
    dom.voiceProviderLabel.textContent =
      "🍎 Motor ativo: Voz Local (macOS say)";
  } else {
    dom.voiceProviderLabel.textContent = "✨ Motor ativo: Gemini TTS";
  }

  if (dom.voiceReloadBtn) {
    dom.voiceReloadBtn.classList.toggle("hidden", !state.voices.error);
  }

  if (dom.voiceCatalogError) {
    if (state.voices.error) {
      dom.voiceCatalogError.textContent = `Não foi possível listar todas as vozes: ${state.voices.error}`;
      dom.voiceCatalogError.classList.remove("hidden");
    } else {
      dom.voiceCatalogError.textContent = "";
      dom.voiceCatalogError.classList.add("hidden");
    }
  }

  if (dom.voiceGeminiActiveTag) {
    dom.voiceGeminiActiveTag.classList.toggle(
      "hidden",
      !(ttsEnabled && isGemini)
    );
  }
  if (dom.voiceMacosActiveTag) {
    dom.voiceMacosActiveTag.classList.toggle(
      "hidden",
      !(ttsEnabled && isMacos)
    );
  }
}

function syncVoiceVibeNotes() {
  const selectedGemini = dom.voiceGeminiSelect ? dom.voiceGeminiSelect.value : "";
  const geminiEntry = state.voices.gemini_voices.find(
    (v) => v && v.id === selectedGemini
  );
  if (dom.voiceGeminiVibe) {
    dom.voiceGeminiVibe.textContent = geminiEntry && geminiEntry.vibe
      ? `✨ ${geminiEntry.label || geminiEntry.id}: ${geminiEntry.vibe}`
      : selectedGemini
        ? `✨ Voz selecionada: ${selectedGemini}`
        : "Selecione uma voz Gemini TTS para testar.";
  }

  const selectedMacos = dom.voiceMacosSelect ? dom.voiceMacosSelect.value : "";
  const macosEntry = state.voices.macos_voices.find(
    (v) => v && v.id === selectedMacos
  );
  if (dom.voiceMacosSummaryLabel) {
    dom.voiceMacosSummaryLabel.textContent = selectedMacos
      ? `🍎 Voz Local (macOS) — ${selectedMacos}`
      : "🍎 Voz Local (macOS)";
  }
  if (dom.voiceMacosVibe) {
    dom.voiceMacosVibe.textContent = macosEntry && macosEntry.vibe
      ? `🍎 ${macosEntry.label || macosEntry.id}: ${macosEntry.vibe}`
      : selectedMacos
        ? `🍎 Voz local selecionada: ${selectedMacos}`
        : "Usada automaticamente no modo local macOS.";
  }
}

function syncVoiceModalPlaybackUI() {
  if (!dom.voiceDialog) return;

  const isPreviewPlaying = Boolean(
    dom.voiceDialog.open &&
      state.audio.current &&
      state.audio.current.isPreview &&
      state.audio.current.npcId === state.voiceModal.npcId
  );

  if (dom.voicePreviewStatus) {
    dom.voicePreviewStatus.classList.toggle("hidden", !isPreviewPlaying);
  }
  if (isPreviewPlaying && dom.voicePreviewStatusText) {
    const label = state.voiceModal.previewVoiceLabel
      ? `Reproduzindo prévia (${state.voiceModal.previewVoiceLabel})…`
      : "Reproduzindo prévia…";
    dom.voicePreviewStatusText.textContent = label;
  }

  if (dom.voicePreviewBtn && dom.voicePreviewLabel) {
    const busy = state.voiceModal.isPreviewing;
    dom.voicePreviewBtn.disabled = busy || state.voiceModal.isSaving;
    dom.voicePreviewBtn.setAttribute("aria-busy", String(busy));
    dom.voicePreviewLabel.textContent = busy
      ? "🎙️ Gerando prévia…"
      : "🔊 Testar Voz";
  }

  if (dom.voiceSaveBtn && dom.voiceSaveLabel) {
    const saving = state.voiceModal.isSaving;
    dom.voiceSaveBtn.disabled = saving;
    dom.voiceSaveBtn.setAttribute("aria-busy", String(saving));
    dom.voiceSaveLabel.textContent = saving ? "💾 Salvando…" : "💾 Salvar Voz";
  }
}

function openVoiceModal(npcId, triggerEl = null) {
  const npc = state.npcMap.get(npcId);
  if (!npc || !dom.voiceDialog) return;

  state.voiceModal.npcId = npcId;
  state.voiceModal.lastTrigger = triggerEl || document.activeElement;
  state.voiceModal.lastTriggerNpcId = npcId;
  state.voiceModal.previewSeq += 1;
  state.voiceModal.isPreviewing = false;
  state.voiceModal.isSaving = false;
  state.voiceModal.previewVoiceLabel = "";

  const currentGemini =
    (npc.voice && npc.voice.gemini_voice) || "";
  const currentMacos =
    (npc.voice && npc.voice.macos_voice) || "";

  renderVoiceModalHeader(npc);
  populateVoiceSelect(
    dom.voiceGeminiSelect,
    state.voices.gemini_voices,
    currentGemini
  );
  populateVoiceSelect(
    dom.voiceMacosSelect,
    state.voices.macos_voices,
    currentMacos
  );
  dom.voiceSampleInput.value = getDefaultSampleLine(npc);

  if (dom.voiceMacosDetails) {
    dom.voiceMacosDetails.open = getEffectiveTtsProvider() === "macos";
  }

  syncVoiceProviderBanner();
  syncVoiceVibeNotes();
  syncVoiceModalPlaybackUI();

  if (!dom.voiceDialog.open) {
    dom.voiceDialog.showModal();
  }

  if (!state.voices.loaded && !state.voices.loading) {
    loadVoices({ silent: true });
  }
}

function closeVoiceModal() {
  if (dom.voiceDialog && dom.voiceDialog.open) {
    dom.voiceDialog.close();
  }
}

async function previewSelectedVoice() {
  const npcId = state.voiceModal.npcId;
  if (!npcId || state.voiceModal.isPreviewing) return;

  const text = dom.voiceSampleInput.value.trim();
  if (!text) {
    showToast("Digite uma frase de teste para ouvir a voz!", "error");
    dom.voiceSampleInput.focus();
    return;
  }

  const npc = state.npcMap.get(npcId);
  const npcName = (npc && npc.name) || npcId;
  const accent = sanitizeColor(npc && npc.accent_color);
  const geminiVoice = dom.voiceGeminiSelect.value || undefined;
  const macosVoice = dom.voiceMacosSelect.value || undefined;

  const seq = ++state.voiceModal.previewSeq;
  state.voiceModal.isPreviewing = true;
  state.voiceModal.previewVoiceLabel = "";

  // Always unlock & unmute inside the user click gesture and stop stage playback cleanly first
  state.audio.unlocked = true;
  state.audio.blockedByAutoplay = false;
  if (!state.audio.enabled) {
    setAudioEnabled(true, {
      persist: true,
      broadcast: true,
      announce: false,
    });
  }
  stopAudioPlayback({ clearQueue: true });
  syncVoiceModalPlaybackUI();

  try {
    const data = await apiRequest("/api/tts/preview", {
      method: "POST",
      body: JSON.stringify({
        npc_id: npcId,
        gemini_voice: geminiVoice,
        macos_voice: macosVoice,
        text,
      }),
    });

    if (
      seq !== state.voiceModal.previewSeq ||
      !dom.voiceDialog.open ||
      state.voiceModal.npcId !== npcId
    ) {
      return;
    }

    const safeUrl = sanitizeAudioUrl(data && data.audio_url);
    if (!safeUrl) {
      throw new Error("Áudio de prévia inválido retornado pelo servidor.");
    }

    state.voiceModal.previewVoiceLabel =
      (data && data.voice) ||
      (getEffectiveTtsProvider() === "macos" ? macosVoice : geminiVoice) ||
      "";

    startPlayingItem({
      messageId: `voice-preview-${npcId}-${seq}`,
      npcId,
      npcName: `${npcName} (Prévia)`,
      accent,
      audioUrl: safeUrl,
      manual: true,
      isPreview: true,
      retriedOnDemand: true,
    });
  } catch (err) {
    if (seq === state.voiceModal.previewSeq) {
      showToast(
        `Não foi possível gerar a prévia de voz: ${err.message}`,
        "error"
      );
    }
  } finally {
    if (seq === state.voiceModal.previewSeq) {
      state.voiceModal.isPreviewing = false;
      syncVoiceModalPlaybackUI();
    }
  }
}

async function saveSelectedVoice() {
  const npcId = state.voiceModal.npcId;
  if (!npcId || state.voiceModal.isSaving) return;

  const geminiVoice = dom.voiceGeminiSelect.value || undefined;
  const macosVoice = dom.voiceMacosSelect.value || undefined;

  state.voiceModal.isSaving = true;
  syncVoiceModalPlaybackUI();

  try {
    const data = await apiRequest(
      `/api/npcs/${encodeURIComponent(npcId)}/voice`,
      {
        method: "PATCH",
        body: JSON.stringify({
          gemini_voice: geminiVoice,
          macos_voice: macosVoice,
        }),
      }
    );

    const npc = state.npcMap.get(npcId);
    const npcName = (npc && npc.name) || npcId;
    if (npc) {
      const updatedVoice =
        data && data.voice && typeof data.voice === "object"
          ? data.voice
          : {
              ...(geminiVoice ? { gemini_voice: geminiVoice } : {}),
              ...(macosVoice ? { macos_voice: macosVoice } : {}),
            };
      npc.voice = { ...(npc.voice || {}), ...updatedVoice };
      renderCast();
    }

    showToast(
      `🎙️ Nova voz salva para ${formatNpcWithArticle(npcId, npcName)}!`,
      "success"
    );
    closeVoiceModal();
  } catch (err) {
    showToast(`Não foi possível salvar a voz: ${err.message}`, "error");
  } finally {
    state.voiceModal.isSaving = false;
    syncVoiceModalPlaybackUI();
  }
}

// ============================================================================
// New Episode / Reset Modal
// ============================================================================
function syncResetDialogState() {
  const forget = Boolean(dom.resetForgetLearned.checked);
  dom.resetDiaryWarning.classList.toggle("hidden", !forget);
  dom.resetConfirmLabel.textContent = forget
    ? "Limpar Tudo e Apagar Diários"
    : "Começar Novo Episódio";
  dom.resetConfirmBtn.classList.toggle("btn-danger-solid", forget);
  dom.resetConfirmBtn.classList.toggle("btn-primary", !forget);
}

function openResetDialog({ forgetLearned = false, triggerEl = null } = {}) {
  state.lastResetTrigger = triggerEl || document.activeElement;
  dom.resetForgetLearned.checked = Boolean(forgetLearned);
  syncResetDialogState();

  if (!dom.resetDialog.open) {
    dom.resetDialog.showModal();
  }
}

function closeResetDialog() {
  if (dom.resetDialog.open) {
    dom.resetDialog.close();
  }
}

// ============================================================================
// Responsive Controls Sidebar (Desktop Collapse/Expand & Mobile Slide-Over)
// ============================================================================
function loadSavedSidebarCollapsed() {
  try {
    return (
      window.localStorage.getItem(STORAGE_KEYS.sidebarCollapsed) === "true"
    );
  } catch {
    return false;
  }
}

function persistSidebarCollapsed(collapsed) {
  try {
    window.localStorage.setItem(
      STORAGE_KEYS.sidebarCollapsed,
      String(Boolean(collapsed))
    );
  } catch {
    // Ignore storage quota / private-mode errors
  }
}

function syncSidebarUI() {
  const isMobile = state.sidebar.isMobile;
  const isVisible = isMobile
    ? state.sidebar.mobileOpen
    : !state.sidebar.desktopCollapsed;

  if (dom.workspace) {
    dom.workspace.classList.toggle(
      "is-sidebar-collapsed",
      !isMobile && state.sidebar.desktopCollapsed
    );
  }

  if (dom.sidebar) {
    dom.sidebar.classList.toggle("is-open", isMobile && state.sidebar.mobileOpen);
    dom.sidebar.setAttribute("aria-hidden", String(!isVisible));
    if ("inert" in dom.sidebar) {
      dom.sidebar.inert = !isVisible;
    }
  }

  if (dom.sidebarBackdrop) {
    dom.sidebarBackdrop.classList.toggle(
      "is-open",
      isMobile && state.sidebar.mobileOpen
    );
  }

  if (dom.sidebarToggleBtn) {
    dom.sidebarToggleBtn.setAttribute("aria-expanded", String(isVisible));
    dom.sidebarToggleBtn.classList.toggle("is-active", isVisible);
    dom.sidebarToggleBtn.title = isVisible
      ? "Recolher painel de controles"
      : "Mostrar painel de controles";
  }
}

function toggleSidebar() {
  if (state.sidebar.isMobile) {
    state.sidebar.mobileOpen = !state.sidebar.mobileOpen;
  } else {
    state.sidebar.desktopCollapsed = !state.sidebar.desktopCollapsed;
    persistSidebarCollapsed(state.sidebar.desktopCollapsed);
  }
  syncSidebarUI();
}

function closeMobileSidebar() {
  if (!state.sidebar.isMobile || !state.sidebar.mobileOpen) {
    return false;
  }
  state.sidebar.mobileOpen = false;
  syncSidebarUI();
  return true;
}

function handleSidebarViewportChange(matches) {
  const nextIsMobile = Boolean(matches);
  if (nextIsMobile !== state.sidebar.isMobile) {
    state.sidebar.isMobile = nextIsMobile;
    state.sidebar.mobileOpen = false;
  }
  syncSidebarUI();
}

function initSidebarControls() {
  state.sidebar.desktopCollapsed = loadSavedSidebarCollapsed();
  state.sidebar.mobileOpen = false;

  const mql =
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(MOBILE_SIDEBAR_MEDIA_QUERY)
      : null;

  state.sidebar.isMobile = Boolean(mql && mql.matches);
  syncSidebarUI();

  if (mql) {
    const onViewportChange = (event) => {
      handleSidebarViewportChange(event.matches);
    };
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", onViewportChange);
    } else if (typeof mql.addListener === "function") {
      mql.addListener(onViewportChange);
    }
  }

  if (dom.sidebarToggleBtn) {
    dom.sidebarToggleBtn.addEventListener("click", () => {
      toggleSidebar();
    });
  }

  if (dom.sidebarBackdrop) {
    dom.sidebarBackdrop.addEventListener("click", () => {
      if (closeMobileSidebar() && dom.sidebarToggleBtn) {
        dom.sidebarToggleBtn.focus();
      }
    });
  }

  document.addEventListener("keydown", (event) => {
    if (
      event.key === "Escape" &&
      state.sidebar.isMobile &&
      state.sidebar.mobileOpen &&
      !(dom.diaryDialog && dom.diaryDialog.open) &&
      !(dom.voiceDialog && dom.voiceDialog.open) &&
      !(dom.resetDialog && dom.resetDialog.open)
    ) {
      closeMobileSidebar();
      if (dom.sidebarToggleBtn) {
        dom.sidebarToggleBtn.focus();
      }
    }
  });
}

// ============================================================================
// User Actions
// ============================================================================
function getSelectedPaceSeconds() {
  const checked = dom.sceneForm.querySelector('input[name="pace"]:checked');
  const parsed = checked ? Number.parseFloat(checked.value) : 1.2;
  return Number.isFinite(parsed) ? parsed : 1.2;
}

async function startScene(topicOverride = null) {
  if (state.isStartingScene || state.sceneRunning) return;

  const topic = (topicOverride ?? dom.sceneTopic.value).trim();
  if (!topic) {
    showToast(
      "Escolha uma ideia rápida ou digite um tema para a cena primeiro!",
      "error"
    );
    dom.sceneTopic.focus();
    return;
  }

  const selectedIds = getSelectedParticipantIds();
  if (state.npcs.length >= 2 && selectedIds.length < 2) {
    showToast(
      "Escolha pelo menos 2 personagens em “Quem participa” para começar a cena!",
      "error"
    );
    return;
  }

  const starterNpcId = dom.starterNpc.value || selectedIds[0] || "pomni";
  const participantIds = resolveSceneParticipantIds(
    selectedIds,
    starterNpcId,
    state.npcs
  );
  const maxTurns = Number.parseInt(dom.maxTurns.value, 10) || 6;
  const turnDelaySeconds = getSelectedPaceSeconds();

  state.isStartingScene = true;
  updateSceneControls();

  try {
    await apiRequest("/api/scenes/start", {
      method: "POST",
      body: JSON.stringify({
        topic,
        starter_npc_id: starterNpcId,
        participant_ids: participantIds,
        max_turns: maxTurns,
        turn_delay_seconds: turnDelaySeconds,
      }),
    });
    state.sceneRunning = true;
    closeMobileSidebar();
  } catch (err) {
    showToast(`Não foi possível começar a cena: ${err.message}`, "error");
  } finally {
    state.isStartingScene = false;
    updateSceneControls();
  }
}

async function stopScene() {
  if (!state.sceneRunning) return;
  dom.stopSceneBtn.disabled = true;

  try {
    await apiRequest("/api/scenes/stop", {
      method: "POST",
      body: JSON.stringify({}),
    });
  } catch (err) {
    showToast(`Não foi possível parar a cena: ${err.message}`, "error");
    updateSceneControls();
  }
}

async function startSpontaneous() {
  if (state.isTogglingSpontaneous || state.spontaneous.enabled) return;

  const cfg = getSelectedSpontaneousConfig();
  state.isTogglingSpontaneous = true;
  updateSpontaneousUI();

  try {
    const res = await apiRequest("/api/spontaneous/start", {
      method: "POST",
      body: JSON.stringify(cfg),
    });
    applySpontaneousPayload(
      res && typeof res === "object"
        ? { ...cfg, enabled: true, reason: "started", ...res }
        : { ...cfg, enabled: true, reason: "started" }
    );
    closeMobileSidebar();
  } catch (err) {
    showToast(
      `Não foi possível ativar a conversa espontânea: ${err.message}`,
      "error"
    );
  } finally {
    state.isTogglingSpontaneous = false;
    updateSpontaneousUI();
  }
}

async function stopSpontaneous() {
  if (state.isTogglingSpontaneous || !state.spontaneous.enabled) return;

  state.isTogglingSpontaneous = true;
  updateSpontaneousUI();

  try {
    const res = await apiRequest("/api/spontaneous/stop", {
      method: "POST",
      body: JSON.stringify({}),
    });
    applySpontaneousPayload(
      res && typeof res === "object"
        ? { enabled: false, reason: "stopped", ...res }
        : { enabled: false, reason: "stopped" }
    );
  } catch (err) {
    showToast(
      `Não foi possível pausar a conversa espontânea: ${err.message}`,
      "error"
    );
  } finally {
    state.isTogglingSpontaneous = false;
    updateSpontaneousUI();
  }
}

async function toggleSpontaneous() {
  if (state.spontaneous.enabled) {
    await stopSpontaneous();
  } else {
    await startSpontaneous();
  }
}

function updateReflectButtons() {
  const busy = state.isReflecting;
  dom.reflectNowBtn.disabled = busy;
  dom.reflectNowBtn.setAttribute("aria-busy", String(busy));
  const headerLabel = dom.reflectNowBtn.querySelector(".btn-label");
  if (headerLabel) {
    headerLabel.textContent = busy ? "Lembrando…" : "Lembrar Agora";
  }

  dom.diaryReflectBtn.disabled = busy;
  dom.diaryReflectBtn.setAttribute("aria-busy", String(busy));
  dom.diaryReflectLabel.textContent = busy ? "Lembrando…" : "Lembrar Agora";
}

async function reflectNow() {
  if (state.isReflecting) return;

  state.isReflecting = true;
  updateReflectButtons();

  try {
    const data = await apiRequest("/api/reflect", {
      method: "POST",
      body: JSON.stringify({}),
    });

    let totalAdded = 0;
    if (data && typeof data.total_added === "number") {
      totalAdded = data.total_added;
    } else {
      const results =
        data && Array.isArray(data.reflected)
          ? data.reflected
          : data && Array.isArray(data.results)
            ? data.results
            : [];
      for (const item of results) {
        if (!item || typeof item !== "object") continue;
        if (Array.isArray(item.memories)) {
          totalAdded += item.memories.length;
        } else if (Array.isArray(item.new_memories)) {
          totalAdded += item.new_memories.length;
        } else if (Array.isArray(item.added)) {
          totalAdded += item.added.length;
        } else if (typeof item.added === "number") {
          totalAdded += item.added;
        }
      }
    }

    if (totalAdded === 0) {
      showToast(
        "🧠 O elenco refletiu — nada de novo para anotar no diário por enquanto!",
        "info"
      );
    } else {
      const savedWord = totalAdded === 1 ? "salva" : "salvas";
      showToast(
        `🧠 Reflexão concluída — ${formatMemoryCount(totalAdded)} ${savedWord}!`,
        "success"
      );
    }

    await loadNpcs({ silent: true });
    if (state.openDiaryNpcId && dom.diaryDialog.open) {
      await loadDiary(state.openDiaryNpcId, { silentLoading: true });
    }
  } catch (err) {
    showToast(`Falha ao refletir memórias: ${err.message}`, "error");
  } finally {
    state.isReflecting = false;
    updateReflectButtons();
  }
}

async function sendUserMessage() {
  if (state.isSendingMessage) return;

  const message = dom.chatInput.value.trim();
  if (!message) {
    dom.chatInput.focus();
    return;
  }

  const sender = dom.userNameInput.value.trim() || DEFAULT_GUEST_NAME;
  const targetNpcId = dom.targetNpcSelect.value || "all";

  if (state.directReplyBatch) {
    clearDirectReplyBatchTimer(state.directReplyBatch);
  }
  const directBatch = createDirectReplyBatch();
  state.directReplyBatch = directBatch;

  state.isSendingMessage = true;
  dom.sendBtn.disabled = true;
  dom.sendBtn.setAttribute("aria-busy", "true");

  try {
    const data = await apiRequest("/api/message", {
      method: "POST",
      body: JSON.stringify({
        sender,
        target_npc_id: targetNpcId,
        message,
      }),
    });
    dom.chatInput.value = "";
    dom.chatInput.focus();

    // Hydrate ordered replies from HTTP response to eliminate HTTP vs SSE races
    const replies = data && Array.isArray(data.replies) ? data.replies : [];
    for (const reply of replies) {
      if (!reply || typeof reply !== "object") continue;
      if (normalizeId(reply.scene_id)) continue;

      const msgId = normalizeId(reply.message_id);
      if (!msgId) continue;

      if (!directBatch.messageOrder.includes(msgId)) {
        directBatch.messageOrder.push(msgId);
      }

      const safeUrl = sanitizeAudioUrl(reply.audio_url);
      if (safeUrl) {
        const npcMeta = reply.sender_id ? state.npcMap.get(reply.sender_id) : null;
        directBatch.readyByMessageId.set(msgId, {
          messageId: msgId,
          npcId: reply.sender_id || "",
          npcName:
            reply.sender_name || (npcMeta && npcMeta.name) || "Personagem",
          accent: sanitizeColor(
            reply.accent_color || (npcMeta && npcMeta.accent_color)
          ),
          audioUrl: safeUrl,
        });
        directBatch.failedIds.delete(msgId);

        const panel = findPanelRecord(msgId);
        if (panel && !panel.audioUrl) {
          panel.audioUrl = safeUrl;
          panel.audioPending = false;
          panel.audioLoading = false;
          panel.audioError = false;
          syncPanelAudioUI(panel);
        }
      } else if (reply.audio_pending === false) {
        directBatch.failedIds.add(msgId);
      }
    }
  } catch (err) {
    showToast(`Não foi possível enviar a mensagem: ${err.message}`, "error");
  } finally {
    state.isSendingMessage = false;
    dom.sendBtn.disabled = false;
    dom.sendBtn.setAttribute("aria-busy", "false");

    directBatch.requestDone = true;
    const flushed = maybeFlushDirectReplyBatch(directBatch);
    if (
      !flushed &&
      !directBatch.flushed &&
      directBatch.messageOrder.length > 0 &&
      directBatch.fallbackTimer === null
    ) {
      directBatch.fallbackTimer = window.setTimeout(() => {
        directBatch.fallbackTimer = null;
        maybeFlushDirectReplyBatch(directBatch, { force: true });
      }, SCENE_PLAYBACK_FALLBACK_MS);
    }
  }
}

async function confirmResetEpisode() {
  if (state.isResetting) return;

  const forgetLearned = Boolean(dom.resetForgetLearned.checked);
  state.isResetting = true;
  dom.resetConfirmBtn.disabled = true;
  dom.newEpisodeBtn.disabled = true;

  // Immediately stop active voice & clear pending audio queue on reset
  stopAudioPlayback({ clearQueue: true });

  try {
    await apiRequest("/api/reset", {
      method: "POST",
      body: JSON.stringify({ forget_learned: forgetLearned }),
    });
    closeResetDialog();
    // If SSE is temporarily offline, ensure local view still clears cleanly
    if (
      !state.eventSource ||
      state.eventSource.readyState !== EventSource.OPEN
    ) {
      clearLocalStage();
      showToast(
        forgetLearned
          ? "🧹 Novo episódio iniciado e diários apagados!"
          : "✨ Novo episódio pronto no palco!",
        "success"
      );
    }
    await loadNpcs({ silent: true });
  } catch (err) {
    showToast(
      `Não foi possível começar um novo episódio: ${err.message}`,
      "error"
    );
  } finally {
    state.isResetting = false;
    dom.resetConfirmBtn.disabled = false;
    dom.newEpisodeBtn.disabled = false;
  }
}

// ============================================================================
// Event Listeners & Initialization
// ============================================================================
function attachBackdropClose(dialogEl) {
  dialogEl.addEventListener("click", (event) => {
    if (event.target === dialogEl) {
      dialogEl.close();
    }
  });
}

function initAutoplayUnlockGestures() {
  const markUnlocked = () => {
    state.audio.unlocked = true;
  };

  document.addEventListener("pointerdown", markUnlocked, {
    capture: true,
    passive: true,
  });
  document.addEventListener("keydown", markUnlocked, {
    capture: true,
    passive: true,
  });

  // On any non-audio-control click while autoplay was blocked, smoothly resume within the click gesture
  document.addEventListener("click", (event) => {
    state.audio.unlocked = true;
    if (!state.audio.blockedByAutoplay || !state.audio.enabled) return;
    const target = event.target;
    if (
      target instanceof Element &&
      target.closest(
        "#audio-toggle-btn, #audio-stop-btn, #audio-skip-btn, #audio-unlock-banner, .panel-audio-btn, .scene-replay-btn, #voice-preview-btn, #voice-preview-stop-btn"
      )
    ) {
      return;
    }
    unlockAndResumeAudio();
  });
}

function initEventListeners() {
  // Restore view mode (defaulting to Gibi!)
  let savedMode = "gibi";
  try {
    savedMode = window.localStorage.getItem(STORAGE_KEYS.viewMode) || "gibi";
  } catch {
    savedMode = "gibi";
  }
  setViewMode(savedMode, { persist: false });

  // Restore audio auto-play preference (defaulting to ON!) & initialize cross-tab audio sync
  setAudioEnabled(loadSavedAudioPreference(), {
    persist: false,
    broadcast: false,
    announce: false,
  });
  initCrossTabAudioSync();
  initAutoplayUnlockGestures();

  dom.viewModeGibiBtn.addEventListener("click", () => setViewMode("gibi"));
  dom.viewModeChatBtn.addEventListener("click", () => setViewMode("chat"));

  // Header audio toggle & stage audio bar actions
  dom.audioToggleBtn.addEventListener("click", () => {
    state.audio.unlocked = true;
    setAudioEnabled(!state.audio.enabled, {
      persist: true,
      broadcast: true,
      announce: true,
    });
  });

  dom.audioUnlockBanner.addEventListener("click", () => {
    unlockAndResumeAudio();
  });

  dom.audioSkipBtn.addEventListener("click", () => {
    skipCurrentAudio();
  });

  dom.audioStopBtn.addEventListener("click", () => {
    stopAudioPlayback({ clearQueue: true });
  });

  // Responsive sidebar controls (desktop collapse/expand & mobile slide-over drawer)
  initSidebarControls();

  // Header & cast buttons
  dom.reflectNowBtn.addEventListener("click", reflectNow);
  dom.newEpisodeBtn.addEventListener("click", (event) => {
    openResetDialog({ forgetLearned: false, triggerEl: event.currentTarget });
  });
  dom.refreshCastBtn.addEventListener("click", () => {
    loadNpcs();
  });

  // Spontaneous Banter controls
  dom.spontaneousToggleBtn.addEventListener("click", toggleSpontaneous);
  dom.quickSpontaneousBtn.addEventListener("click", startSpontaneous);

  // Preset scene chips
  dom.presetChips.addEventListener("click", (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    const topic = chip.dataset.topic || "";
    dom.sceneTopic.value = topic;
    dom.sceneTopic.focus();
  });

  // Scene participant shortcuts (Todos / Trio Clássico / Caos do Caine)
  if (dom.participantsShortcuts) {
    dom.participantsShortcuts.addEventListener("click", (event) => {
      const btn = event.target.closest(".participant-shortcut");
      if (!btn || !btn.dataset.preset) return;
      applyParticipantPreset(btn.dataset.preset);
    });
  }

  // Turns slider live output
  dom.maxTurns.addEventListener("input", () => {
    dom.maxTurnsValue.textContent = dom.maxTurns.value;
  });

  // Scene form submit & stop
  dom.sceneForm.addEventListener("submit", (event) => {
    event.preventDefault();
    startScene();
  });

  dom.stopSceneBtn.addEventListener("click", stopScene);

  // Empty state quick actions
  dom.quickStartBtn.addEventListener("click", () => {
    dom.sceneTopic.value = DEFAULT_QUICK_PROMPT;
    startScene(DEFAULT_QUICK_PROMPT);
  });

  dom.focusChatBtn.addEventListener("click", () => {
    dom.chatInput.focus();
  });

  // Feed scroll tracking
  dom.stageFeed.addEventListener("scroll", () => {
    state.isUserNearBottom = checkIsNearBottom();
    if (state.isUserNearBottom) {
      dom.jumpLatestBtn.classList.add("hidden");
    }
  });

  dom.jumpLatestBtn.addEventListener("click", () => {
    state.isUserNearBottom = true;
    scrollToLatest(true);
  });

  // User display name persistence
  try {
    const savedName = window.localStorage.getItem(STORAGE_KEYS.userName);
    if (savedName && savedName !== "You") {
      dom.userNameInput.value = savedName;
    }
  } catch {
    // Ignore storage access errors
  }

  dom.userNameInput.addEventListener("input", () => {
    const cleaned = dom.userNameInput.value.trim();
    try {
      if (cleaned) {
        window.localStorage.setItem(STORAGE_KEYS.userName, cleaned);
      } else {
        window.localStorage.removeItem(STORAGE_KEYS.userName);
      }
    } catch {
      // Ignore storage access errors
    }
  });

  // Bottom chat composer submit
  dom.chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    sendUserMessage();
  });

  // Memory Diary Dialog events
  attachBackdropClose(dom.diaryDialog);
  dom.diaryCloseX.addEventListener("click", closeDiaryModal);
  dom.diaryCloseBtn.addEventListener("click", closeDiaryModal);
  dom.diaryReflectBtn.addEventListener("click", reflectNow);
  dom.diaryClearBtn.addEventListener("click", () => {
    closeDiaryModal();
    openResetDialog({
      forgetLearned: true,
      triggerEl: state.lastDiaryTrigger || dom.newEpisodeBtn,
    });
  });
  dom.diaryDialog.addEventListener("close", () => {
    state.openDiaryNpcId = null;
    if (
      state.lastDiaryTrigger &&
      typeof state.lastDiaryTrigger.focus === "function" &&
      state.lastDiaryTrigger.isConnected &&
      !dom.resetDialog.open
    ) {
      state.lastDiaryTrigger.focus();
    }
  });

  // Live Voice Picker & Audition Dialog events
  if (dom.voiceDialog) {
    attachBackdropClose(dom.voiceDialog);
    dom.voiceCloseX.addEventListener("click", closeVoiceModal);
    dom.voiceCloseBtn.addEventListener("click", closeVoiceModal);
    dom.voiceReloadBtn.addEventListener("click", () => {
      loadVoices({ force: true, silent: false });
    });
    dom.voiceGeminiSelect.addEventListener("change", syncVoiceVibeNotes);
    dom.voiceMacosSelect.addEventListener("change", syncVoiceVibeNotes);
    dom.voiceResetSampleBtn.addEventListener("click", () => {
      const npc = state.voiceModal.npcId
        ? state.npcMap.get(state.voiceModal.npcId)
        : null;
      if (npc) {
        dom.voiceSampleInput.value = getDefaultSampleLine(npc);
        dom.voiceSampleInput.focus();
      }
    });
    dom.voicePreviewBtn.addEventListener("click", previewSelectedVoice);
    dom.voicePreviewStopBtn.addEventListener("click", () => {
      stopAudioPlayback({ clearQueue: true });
    });
    dom.voiceSaveBtn.addEventListener("click", saveSelectedVoice);
    dom.voiceDialog.addEventListener("close", () => {
      const closedNpcId = state.voiceModal.lastTriggerNpcId;
      state.voiceModal.previewSeq += 1;
      state.voiceModal.isPreviewing = false;
      state.voiceModal.npcId = null;
      if (state.audio.current && state.audio.current.isPreview) {
        stopAudioPlayback({ clearQueue: true });
      }
      if (
        state.voiceModal.lastTrigger &&
        typeof state.voiceModal.lastTrigger.focus === "function" &&
        state.voiceModal.lastTrigger.isConnected
      ) {
        state.voiceModal.lastTrigger.focus();
      } else if (closedNpcId && dom.castList) {
        const refreshedBtn = Array.from(
          dom.castList.querySelectorAll(".voice-btn")
        ).find((btn) => btn.dataset.npcId === closedNpcId);
        if (refreshedBtn && typeof refreshedBtn.focus === "function") {
          refreshedBtn.focus();
        }
      }
    });
  }

  // Reset / New Episode Dialog events
  attachBackdropClose(dom.resetDialog);
  dom.resetCloseX.addEventListener("click", closeResetDialog);
  dom.resetCancelBtn.addEventListener("click", closeResetDialog);
  dom.resetForgetLearned.addEventListener("change", syncResetDialogState);
  dom.resetConfirmBtn.addEventListener("click", confirmResetEpisode);
  dom.resetDialog.addEventListener("close", () => {
    if (
      state.lastResetTrigger &&
      typeof state.lastResetTrigger.focus === "function" &&
      state.lastResetTrigger.isConnected
    ) {
      state.lastResetTrigger.focus();
    }
  });
}

async function bootstrap() {
  initEventListeners();
  updateIssueBadge();
  updateSpontaneousUI();
  updateAudioToggleUI();
  updateStageAudioBar();
  await loadNpcs();
  loadVoices({ silent: true });
  await loadTranscript();
  connectEventStream();

  // Periodic background health & spontaneous status refresh
  window.setInterval(() => {
    if (!document.hidden) {
      loadNpcs({ silent: true });
    }
  }, 15000);
}

bootstrap();
