(() => {
  "use strict";

  const tokenMeta = document.querySelector('meta[name="elora-token"]');
  const token = tokenMeta ? tokenMeta.content : "";

  const coreDot = document.getElementById("core-dot");
  const statusPill = document.getElementById("status-pill");
  const globalBanner = document.getElementById("global-banner");
  const globalBannerText = document.getElementById("global-banner-text");
  const globalBannerClose = document.getElementById("global-banner-close");
  const stopServerBtn = document.getElementById("stop-server-btn");
  const deckShell = document.querySelector(".deck-shell");
  const historyToggleBtn = document.getElementById("history-toggle-btn");
  const historyNewBtn = document.getElementById("history-new-btn");
  const historyList = document.getElementById("history-list");
  const armChip = document.querySelector(".arm-chip");
  const topbarView = document.getElementById("topbar-view");
  const screenStage = document.getElementById("screen-stage");
  const VIEW_LABELS = { deck: "Presence", hands: "Senses", brain: "Mind", shipyard: "Forge", timeline: "Life Log", machine: "System" };
  const viewTabs = Array.from(document.querySelectorAll(".view-tab"));
  const views = {
    deck: document.getElementById("view-deck"),
    hands: document.getElementById("view-hands"),
    brain: document.getElementById("view-brain"),
    shipyard: document.getElementById("view-shipyard"),
    timeline: document.getElementById("view-timeline"),
    machine: document.getElementById("view-machine"),
  };
  const projectPill = document.getElementById("project-pill");
  const cmdkBtn = document.getElementById("cmdk-btn");
  const pauseDaemonBtn = document.getElementById("pause-daemon-btn");
  const cmdkBackdrop = document.getElementById("cmdk-backdrop");
  const cmdkInput = document.getElementById("cmdk-input");
  const cmdkList = document.getElementById("cmdk-list");
  const cancelStreamBtn = document.getElementById("cancel-stream-btn");
  const attachBtn = document.getElementById("attach-btn");
  const fileAttachInput = document.getElementById("file-attach-input");
  const attachmentBar = document.getElementById("attachment-bar");
  const attachmentNameEl = document.getElementById("attachment-name");
  const attachmentClearBtn = document.getElementById("attachment-clear-btn");
  const clearCooldownsBtn = document.getElementById("clear-cooldowns-btn");
  const keysMatrix = document.getElementById("keys-matrix");
  const shipyardRefreshBtn = document.getElementById("shipyard-refresh-btn");
  const approvalsSummary = document.getElementById("approvals-summary");
  const approvalsList = document.getElementById("approvals-list");
  const buildsList = document.getElementById("builds-list");
  const extensionsList = document.getElementById("extensions-list");
  const timelineRefreshBtn = document.getElementById("timeline-refresh-btn");
  const eventFilters = document.getElementById("event-filters");
  const eventsList = document.getElementById("events-list");
  const scheduleForm = document.getElementById("schedule-form");
  const scheduleTitleInput = document.getElementById("schedule-title-input");
  const scheduleIntervalSelect = document.getElementById("schedule-interval-select");
  const schedulesList = document.getElementById("schedules-list");
  const connectorsList = document.getElementById("connectors-list");
  const backupCreateBtn = document.getElementById("backup-create-btn");
  const backupsList = document.getElementById("backups-list");
  const micLevelBtn = document.getElementById("mic-level-btn");
  const micMeterFill = document.getElementById("mic-meter-fill");
  const micMeterRole = document.getElementById("mic-meter-role");
  const micLevelText = document.getElementById("mic-level-text");
  const ttsVoiceSelect = document.getElementById("tts-voice-select");
  const ttsRateRange = document.getElementById("tts-rate-range");
  const ttsRateVal = document.getElementById("tts-rate-val");
  const ttsSaveBtn = document.getElementById("tts-save-btn");

  // Deck controls
  const laneSelect = document.getElementById("lane-select");
  const targetSelect = document.getElementById("target-select");
  const agentModeBox = document.getElementById("agent-mode");
  const noMemoryBox = document.getElementById("no-memory");
  const newChatBtn = document.getElementById("new-chat-btn");
  const heroEl = document.getElementById("hero");
  const messagesEl = document.getElementById("messages");
  const thinkingEl = document.getElementById("thinking");
  const thinkingLabel = document.getElementById("thinking-label");
  const traceText = document.getElementById("trace-text");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("prompt-input");
  const sendBtn = document.getElementById("send-btn");
  const voiceReplyBox = document.getElementById("voice-reply");
  const micSelect = document.getElementById("mic-select");
  const listenBtn = document.getElementById("listen-btn");

  // Eyes & Hands controls
  const captureBtn = document.getElementById("capture-btn");
  const armHands = document.getElementById("arm-hands");
  const armLabel = document.getElementById("arm-label");
  const screenMeta = document.getElementById("screen-meta");
  const screenEmpty = document.getElementById("screen-empty");
  const screenImg = document.getElementById("screen-img");
  const actionLog = document.getElementById("action-log");
  const appInput = document.getElementById("app-input");
  const launchBtn = document.getElementById("launch-btn");
  const typeInput = document.getElementById("type-input");
  const typeBtn = document.getElementById("type-btn");
  const typeEnter = document.getElementById("type-enter");
  const windowsRefreshBtn = document.getElementById("windows-refresh-btn");
  const windowsList = document.getElementById("windows-list");

  // Brain & Machine
  const brainRefreshBtn = document.getElementById("brain-refresh-btn");
  const brainSummary = document.getElementById("brain-summary");
  const brainGrid = document.getElementById("brain-grid");
  const machineRefreshBtn = document.getElementById("machine-refresh-btn");
  const anatomyList = document.getElementById("anatomy-list");
  const resourceStats = document.getElementById("resource-stats");
  const defenseBadges = document.getElementById("defense-badges");
  const defenseFindings = document.getElementById("defense-findings");
  const defenseRefreshBtn = document.getElementById("defense-refresh-btn");
  const procsBody = document.getElementById("procs-body");
  const portsBody = document.getElementById("ports-body");
  const opsRefreshBtn = document.getElementById("ops-refresh-btn");
  const opsSummary = document.getElementById("ops-summary");
  const opsBadges = document.getElementById("ops-badges");
  const opsGoals = document.getElementById("ops-goals");
  const opsActions = document.getElementById("ops-actions");
  const goalForm = document.getElementById("goal-form");
  const goalInput = document.getElementById("goal-input");
  const memoryRefreshBtn = document.getElementById("memory-refresh-btn");
  const memorySummary = document.getElementById("memory-summary");
  const memorySearchForm = document.getElementById("memory-search-form");
  const memorySearchInput = document.getElementById("memory-search-input");
  const memoryAddForm = document.getElementById("memory-add-form");
  const memoryTopicInput = document.getElementById("memory-topic-input");
  const memoryContentInput = document.getElementById("memory-content-input");
  const memoryResults = document.getElementById("memory-results");

  let sessionId = "";
  let busy = false;
  let stopped = false;
  let haltArmed = false;
  let haltTimer = null;
  let statusLanes = {};
  let captureWidth = 0;
  let captureHeight = 0;
  let lastBlobUrl = "";
  let routeTimer = null;
  let bannerTimer = null;
  let activeStreamCtrl = null;
  let pendingAttachment = null;
  let activeEventKind = "all";
  let daemonPaused = false;
  let cmdkIndex = 0;

  function showBanner(msg, isErr) {
    if (!globalBanner) return;
    if (globalBannerText) globalBannerText.textContent = msg;
    else globalBanner.textContent = msg;
    globalBanner.classList.remove("is-hidden", "is-leaving");
    globalBanner.classList.toggle("is-err", Boolean(isErr));
    globalBanner.classList.add("is-entering");
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        globalBanner.classList.remove("is-entering");
      });
    });
    clearTimeout(bannerTimer);
    bannerTimer = setTimeout(() => {
      dismissBanner();
    }, isErr ? 8000 : 4500);
  }
  function dismissBanner() {
    if (!globalBanner || globalBanner.classList.contains("is-hidden")) return;
    clearTimeout(bannerTimer);
    globalBanner.classList.add("is-leaving");
    setTimeout(() => {
      globalBanner.classList.add("is-hidden");
      globalBanner.classList.remove("is-leaving");
    }, 150);
  }
  if (globalBannerClose) {
    globalBannerClose.addEventListener("click", dismissBanner);
  }

  function handleAuthStatus(status) {
    if (status === 403) {
      showBanner("Session expired (server restarted) — press F5 to reconnect this tab.", true);
      setStatus("Refresh (F5)", "err");
      return true;
    }
    return false;
  }

  async function loadSessions() {
    if (!historyList) return;
    try {
      const resp = await authFetch("/api/sessions", { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const data = await resp.json();
      const sessions = Array.isArray(data.sessions) ? data.sessions : [];
      clearEl(historyList);
      if (sessions.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No saved chats yet.";
        historyList.appendChild(p);
        return;
      }
      for (const s of sessions) {
        const row = document.createElement("div");
        row.className = "history-item";
        if (s.id === sessionId) row.classList.add("is-active");
        const openBtn = document.createElement("button");
        openBtn.type = "button";
        openBtn.className = "history-open";
        const title = document.createElement("span");
        title.className = "history-title";
        title.textContent = s.title || "Untitled chat";
        const meta = document.createElement("span");
        meta.className = "history-meta";
        meta.textContent = `${s.lane || "fast"} · ${s.turns || 0} turn${s.turns === 1 ? "" : "s"}`;
        openBtn.appendChild(title);
        openBtn.appendChild(meta);
        openBtn.addEventListener("click", () => openSession(s.id));

        const archBtn = document.createElement("button");
        archBtn.type = "button";
        archBtn.className = "history-archive";
        archBtn.title = "Archive chat";
        archBtn.setAttribute("aria-label", "Archive chat");
        const archIcon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        archIcon.setAttribute("class", "icon icon-archive");
        archIcon.setAttribute("viewBox", "0 0 24 24");
        archIcon.setAttribute("aria-hidden", "true");
        archIcon.setAttribute("focusable", "false");
        const archPath = document.createElementNS("http://www.w3.org/2000/svg", "path");
        archPath.setAttribute("d", "M4 7h16M10 7V4.5h4V7M6.5 7l1 12.5h9l1-12.5M10 11v5M14 11v5");
        archIcon.appendChild(archPath);
        archBtn.appendChild(archIcon);
        let archTimer = null;
        archBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          if (archBtn.dataset.confirming === "1") {
            if (archTimer) clearTimeout(archTimer);
            archBtn.dataset.confirming = "0";
            archBtn.classList.remove("btn-confirm");
            archBtn.setAttribute("aria-label", "Archive chat");
            archBtn.title = "Archive chat";
            archiveSession(s.id);
            return;
          }
          archBtn.dataset.confirming = "1";
          archBtn.classList.add("btn-confirm");
          archBtn.setAttribute("aria-label", "Confirm archive chat");
          archBtn.title = "Click again to archive";
          archTimer = setTimeout(() => {
            archBtn.dataset.confirming = "0";
            archBtn.classList.remove("btn-confirm");
            archBtn.setAttribute("aria-label", "Archive chat");
            archBtn.title = "Archive chat";
          }, 4000);
        });
        row.appendChild(openBtn);
        row.appendChild(archBtn);
        historyList.appendChild(row);
      }
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  async function openSession(sid) {
    if (busy || stopped) return;
    try {
      const resp = await authFetch(`/api/sessions/${encodeURIComponent(sid)}`, { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const data = await resp.json();
      const sess = data.session;
      if (!sess) return;
      sessionId = sess.id || sid;
      if (sess.lane && statusLanes[sess.lane]) {
        laneSelect.value = sess.lane;
        populateTargets(sess.lane, "");
      }
      clearEl(messagesEl);
      for (const m of sess.messages || []) {
        if (m.role === "user") {
          appendMessage("user", m.content || "", "You");
        } else if (m.role === "assistant") {
          const lat = typeof m.latency_ms === "number" ? `${m.latency_ms}ms` : "";
          const meta = [m.provider, m.model, lat].filter(Boolean).join(" · ");
          appendMessage("assistant", m.content || "", meta);
        }
      }
      syncHero();
      const msgCount = (sess.messages || []).length;
      const turnsLabel = msgCount % 2 === 0 ? `${msgCount / 2} turns` : `${msgCount} msgs`;
      lastRouteWhisper = `Loaded saved chat (${turnsLabel})`;
      syncPresenceState();
      loadSessions();
    } catch (_err) {
      showBanner("Failed to open saved chat.", true);
    }
  }

  function armConfirm(btn, normalLabel, confirmLabel, onConfirm) {
    let timer = null;
    btn.addEventListener("click", async () => {
      if (btn.dataset.confirming === "1") {
        if (timer) clearTimeout(timer);
        btn.dataset.confirming = "0";
        btn.classList.remove("btn-confirm");
        btn.textContent = normalLabel;
        await onConfirm();
        return;
      }
      btn.dataset.confirming = "1";
      btn.classList.add("btn-confirm");
      btn.textContent = confirmLabel;
      timer = setTimeout(() => {
        btn.dataset.confirming = "0";
        btn.classList.remove("btn-confirm");
        btn.textContent = normalLabel;
      }, 4000);
    });
  }

  const fmtNum = new Intl.NumberFormat();

  async function authFetch(url, options) {
    const resp = await fetch(url, options);
    handleAuthStatus(resp.status);
    return resp;
  }

  async function apiJson(url, options) {
    const resp = await fetch(url, options);
    if (handleAuthStatus(resp.status)) return { ok: false, authFailed: true, status: resp.status, data: {} };
    let data = {};
    try {
      data = await resp.json();
    } catch (_err) {
      data = {};
    }
    return { ok: resp.ok && data.ok !== false, authFailed: false, status: resp.status, data };
  }

  async function archiveSession(sid) {
    try {
      const res = await apiJson("/api/sessions/archive", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ session_id: sid }),
      });
      if (res.authFailed) return;
      if (!res.ok) {
        showBanner(`Could not archive chat: ${res.data.error_code || res.status}. Try refreshing History.`, true);
        return;
      }
      if (sid === sessionId) {
        sessionId = "";
        clearEl(messagesEl);
        syncHero();
      }
      loadSessions();
      showBanner("Chat moved to archive.", false);
    } catch (_err) {
      showBanner("Failed to archive chat. Check that the ELORA server is running.", true);
    }
  }

  function apiHeaders(includeJson) {
    const h = { "X-Elora-Client": "ui", "X-Elora-Token": token };
    if (includeJson) h["Content-Type"] = "application/json";
    return h;
  }

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function setStatus(text, kind) {
    statusPill.textContent = text;
    statusPill.className = "pill";
    coreDot.className = "status-dot";
    if (kind === "ok") statusPill.classList.add("is-ok");
    if (kind === "warn") {
      statusPill.classList.add("is-warn");
      coreDot.classList.add("is-warn");
    }
    if (kind === "err") {
      statusPill.classList.add("is-err");
      coreDot.classList.add("is-err");
    }
  }

  const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

  function syncTabOrientation() {
    const tablist = document.querySelector(".view-tabs");
    if (!tablist) return;
    tablist.setAttribute("aria-orientation", window.innerWidth <= 900 ? "horizontal" : "vertical");
  }
  syncTabOrientation();
  window.addEventListener("resize", syncTabOrientation);

  function switchView(name) {
    if (!views[name]) return;
    for (const tab of viewTabs) {
      const on = tab.dataset.view === name;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
    }
    for (const [k, el] of Object.entries(views)) {
      el.classList.toggle("is-active", k === name);
    }
    if (topbarView) topbarView.textContent = VIEW_LABELS[name] || name;
    try {
      if (window.location.hash !== `#${name}`) {
        window.history.replaceState(null, "", `#${name}`);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
    if (name === "brain") {
      renderBrain();
      loadKeys();
      loadEvolution();
    }
    if (name === "shipyard") {
      loadShipyard();
      loadApprovals();
    }
    if (name === "timeline") {
      loadEvents(activeEventKind);
      loadSchedules();
      loadConnectors();
      loadBackups();
    }
    if (name === "machine") {
      loadObservatory();
      loadDefense();
      loadOps();
      loadMemory();
      loadVoiceStudio();
      loadTraining();
      loadEvolution();
    }
    if (name === "hands") loadWindows();
  }

  const deckPanelEl = document.querySelector(".deck-panel");

  function syncHero() {
    const hasMessages = messagesEl.children.length > 0;
    if (deckPanelEl) deckPanelEl.classList.toggle("is-chatting", hasMessages);
    if (heroEl) heroEl.classList.toggle("is-hidden", hasMessages);
  }

  function logAction(text) {
    const stamp = timeFmt.format(new Date());
    actionLog.textContent = `[${stamp}] ${text}`;
  }

  function populateTargets(laneName, keepValue) {
    const prev = keepValue !== undefined ? keepValue : targetSelect.value;
    clearEl(targetSelect);
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "Auto (failover)";
    targetSelect.appendChild(autoOpt);

    const targets = statusLanes[laneName] || [];
    for (const t of targets) {
      if (!t.enabled) continue;
      const opt = document.createElement("option");
      const id = `${t.provider}:${t.model}`;
      opt.value = id;
      opt.textContent = `${t.provider} · ${t.model}${t.cooling_down ? " (cooldown)" : ""}`;
      targetSelect.appendChild(opt);
    }
    const stillValid = Array.from(targetSelect.options).some((o) => o.value === prev);
    targetSelect.value = stillValid ? prev : "";
  }

  // Safe DOM-only inline markdown formatter (**bold**, *italic*, `code`, https links)
  function appendInline(parent, text) {
    const parts = String(text || "").split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\(https?:\/\/[^\s)]+\))/g);
    for (const part of parts) {
      if (!part) continue;
      if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        const code = document.createElement("code");
        code.className = "md-inline-code";
        code.textContent = part.slice(1, -1);
        parent.appendChild(code);
      } else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        const strong = document.createElement("strong");
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
        const em = document.createElement("em");
        em.textContent = part.slice(1, -1);
        parent.appendChild(em);
      } else if (part.startsWith("[") && part.includes("](http")) {
        const m = /^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(part);
        if (m) {
          const a = document.createElement("a");
          a.href = m[2];
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = m[1];
          parent.appendChild(a);
        } else {
          parent.appendChild(document.createTextNode(part));
        }
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    }
  }

  function renderMarkdownSafe(text) {
    const root = document.createElement("div");
    root.className = "md-body";
    const segments = String(text || "").split(/```/);
    for (let i = 0; i < segments.length; i += 1) {
      const seg = segments[i];
      if (i % 2 === 1) {
        const nl = seg.indexOf("\n");
        const lang = nl >= 0 ? seg.slice(0, nl).trim() || "code" : "code";
        const body = nl >= 0 ? seg.slice(nl + 1) : seg;
        const wrap = document.createElement("div");
        wrap.className = "md-code-wrap";
        const bar = document.createElement("div");
        bar.className = "md-code-bar";
        const label = document.createElement("span");
        label.textContent = lang;
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "md-copy-btn";
        copyBtn.textContent = "Copy";
        copyBtn.addEventListener("click", () => {
          navigator.clipboard.writeText(body).then(() => {
            copyBtn.textContent = "Copied";
            setTimeout(() => { copyBtn.textContent = "Copy"; }, 1200);
          }).catch((e) => console.warn("ELORA UI:", e));
        });
        bar.appendChild(label);
        bar.appendChild(copyBtn);
        const pre = document.createElement("pre");
        pre.textContent = body;
        wrap.appendChild(bar);
        wrap.appendChild(pre);
        root.appendChild(wrap);
      } else {
        const lines = seg.split("\n");
        let listEl = null;
        let listTag = "";
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) {
            listEl = null;
            listTag = "";
            continue;
          }
          if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
            if (!listEl || listTag !== "ul") {
              listEl = document.createElement("ul");
              listTag = "ul";
              root.appendChild(listEl);
            }
            const li = document.createElement("li");
            appendInline(li, trimmed.slice(2));
            listEl.appendChild(li);
          } else if (/^\d+\.\s+/.test(trimmed)) {
            if (!listEl || listTag !== "ol") {
              listEl = document.createElement("ol");
              listTag = "ol";
              root.appendChild(listEl);
            }
            const li = document.createElement("li");
            appendInline(li, trimmed.replace(/^\d+\.\s+/, ""));
            listEl.appendChild(li);
          } else if (/^#{1,4}\s+/.test(trimmed)) {
            listEl = null;
            listTag = "";
            const h = document.createElement("p");
            h.className = "md-heading";
            appendInline(h, trimmed.replace(/^#{1,4}\s+/, ""));
            root.appendChild(h);
          } else {
            listEl = null;
            listTag = "";
            const p = document.createElement("p");
            appendInline(p, line);
            root.appendChild(p);
          }
        }
      }
    }
    return root;
  }

  function createToolRowEl(tc, isOpen) {
    const row = document.createElement("details");
    row.className = `tool-trace-item${tc.ok ? "" : " is-fail"}`;
    if (isOpen) row.open = true;
    const sum = document.createElement("summary");
    const cap = document.createElement("span");
    cap.className = "tool-trace-cap";
    cap.textContent = String(tc.capability || "tool");
    const st = document.createElement("span");
    st.className = "tool-trace-status";
    st.textContent = `${tc.ok ? "ok" : (tc.status || "err")} ${tc.elapsed_ms ?? 0}ms`;
    sum.appendChild(cap);
    sum.appendChild(st);
    const detail = document.createElement("div");
    detail.className = "tool-trace-detail";
    const parts = [];
    if (tc.args) parts.push(`args: ${JSON.stringify(tc.args).slice(0, 220)}`);
    if (tc.summary) parts.push(`out: ${String(tc.summary).slice(0, 220)}`);
    else if (tc.error) parts.push(`err: ${String(tc.error).slice(0, 220)}`);
    detail.textContent = parts.length ? parts.join("\n") : "No additional details.";
    row.appendChild(sum);
    row.appendChild(detail);
    return row;
  }

  function appendMessage(role, text, meta, toolCalls) {
    const card = document.createElement("div");
    card.className = `msg msg-${role}`;
    if (meta) {
      const m = document.createElement("span");
      m.className = "msg-meta";
      m.textContent = meta;
      card.appendChild(m);
    }
    if (Array.isArray(toolCalls) && toolCalls.length > 0) {
      const list = document.createElement("div");
      list.className = "tool-trace-list";
      for (const tc of toolCalls) {
        list.appendChild(createToolRowEl(tc, false));
      }
      card.appendChild(list);
    }
    if (role === "assistant") {
      card.appendChild(renderMarkdownSafe(text));
    } else {
      const body = document.createElement("div");
      body.textContent = text;
      card.appendChild(body);
    }
    const nearBottom = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 120;
    messagesEl.appendChild(card);
    syncHero();
    if (nearBottom || role === "user") {
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }
    return card;
  }

  async function refreshStatus() {
    try {
      const resp = await authFetch("/api/status", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) {
        if (!handleAuthStatus(resp.status)) setStatus(`Status ${resp.status}`, "err");
        return;
      }
      const data = await resp.json();
      if (!data.ok) {
        setStatus("Unavailable", "err");
        return;
      }
      statusLanes = data.lanes || {};
      const laneNames = Object.keys(statusLanes);
      const prevLane = laneSelect.value;
      clearEl(laneSelect);
      for (const name of laneNames) {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        laneSelect.appendChild(opt);
      }
      laneSelect.value = laneNames.includes(prevLane) ? prevLane : (laneNames[0] || "fast");
      populateTargets(laneSelect.value);

      let liveCount = 0;
      for (const arr of Object.values(statusLanes)) {
        if (Array.isArray(arr)) liveCount += arr.filter((t) => t && t.enabled).length;
      }
      setStatus(`${liveCount} live · cd:${data.cooldowns}`, liveCount > 0 ? "ok" : "warn");
      renderBrain();
    } catch (_err) {
      setStatus("Offline", "err");
    }
  }

  function renderBrain() {
    clearEl(brainGrid);
    let healthy = 0;
    let degraded = 0;
    let total = 0;
    for (const [lane, targets] of Object.entries(statusLanes)) {
      for (const t of targets || []) {
        total += 1;
        const pct = t.health && typeof t.health.total === "number" && t.health.total > 0 ? Math.round((t.health.ok_rate || 0) * 100) : null;
        if (t.enabled && !t.cooling_down && (pct === null || pct >= 50)) healthy += 1;
        else if (t.enabled) degraded += 1;
        const card = document.createElement("button");
        card.type = "button";
        card.className = "model-card";
        card.disabled = !t.enabled;

        const top = document.createElement("div");
        top.className = "model-card-top";
        const lt = document.createElement("span");
        lt.className = "lane-tag";
        lt.textContent = t.supports_tools ? `${lane} · tools` : lane;
        const badge = document.createElement("span");
        badge.className = "state-badge";
        if (!t.enabled) {
          badge.classList.add("state-off");
          badge.textContent = "OFF";
        } else if (t.cooling_down) {
          badge.classList.add("state-cool");
          badge.textContent = "COOLDOWN";
        } else {
          badge.classList.add("state-live");
          badge.textContent = "LIVE";
        }
        top.appendChild(lt);
        top.appendChild(badge);

        const prov = document.createElement("div");
        prov.className = "model-provider";
        prov.textContent = t.provider;
        const slug = document.createElement("div");
        slug.className = "model-slug";
        slug.textContent = t.model;

        const healthEl = document.createElement("div");
        healthEl.className = "model-health";
        if (t.health && typeof t.health.total === "number" && t.health.total > 0) {
          const pct = Math.round((t.health.ok_rate || 0) * 100);
          const avg = typeof t.health.avg_ms === "number" ? ` · ${(t.health.avg_ms / 1000).toFixed(1)}s` : "";
          healthEl.textContent = `Ledger: ${pct}% (${t.health.ok}/${t.health.total})${avg}`;
          if (pct >= 70) healthEl.classList.add("is-good");
          else if (pct < 50) healthEl.classList.add("is-bad");
          if (pct < 50 && t.enabled && !t.cooling_down) {
            badge.classList.remove("state-live");
            badge.classList.add("state-cool");
            badge.textContent = "DEGRADED";
          }
          const meter = document.createElement("progress");
          meter.className = `route-meter${pct >= 70 ? " is-good" : pct < 50 ? " is-bad" : ""}`;
          meter.max = 100;
          meter.value = pct;
          meter.setAttribute("aria-label", `${t.model} reliability ${pct}%`);
          card.appendChild(top);
          card.appendChild(prov);
          card.appendChild(slug);
          card.appendChild(meter);
          card.appendChild(healthEl);
        } else {
          healthEl.textContent = "Ledger: no calls yet";
          card.appendChild(top);
          card.appendChild(prov);
          card.appendChild(slug);
          card.appendChild(healthEl);
        }
        card.addEventListener("click", () => {
          laneSelect.value = lane;
          populateTargets(lane, `${t.provider}:${t.model}`);
          switchView("deck");
          input.focus();
        });
        brainGrid.appendChild(card);
      }
    }
    if (!brainGrid.firstChild) {
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = "No lanes reported yet. Press Refresh to ask the router again.";
      brainGrid.appendChild(p);
    }
    brainSummary.textContent = `${healthy} healthy · ${degraded} degraded / ${total} configured models — click any card to pin it in Presence.`;
  }

  async function sendMessage(text) {
    if (busy || stopped) return;
    busy = true;
    sendBtn.disabled = true;
    sendBtn.setAttribute("aria-busy", "true");
    const started = performance.now();
    thinkingEl.classList.remove("is-hidden");
    thinkingLabel.textContent = targetSelect.value ? `Calling ${targetSelect.value}… 0.0s` : `Routing ${laneSelect.value}… 0.0s`;
    routeTimer = setInterval(() => {
      const s = ((performance.now() - started) / 1000).toFixed(1);
      thinkingLabel.textContent = targetSelect.value ? `Calling ${targetSelect.value}… ${s}s` : `Routing ${laneSelect.value}… ${s}s`;
    }, 100);

    appendMessage("user", pendingAttachment ? `${text}\n\n[Attached: ${pendingAttachment.name}]` : text, noMemoryBox.checked ? "You · Stealth" : "You");
    isThinking = true;
    syncPresenceState();
    setStatus("Routing…", "warn");
    activeStreamCtrl = new AbortController();
    let liveTurnCard = null;
    let liveToolList = null;

    try {
      const useTools = Boolean(agentModeBox && agentModeBox.checked);
      const payload = {
        message: text,
        lane: laneSelect.value,
        no_memory: Boolean(noMemoryBox.checked),
        agent_mode: useTools,
      };
      if (pendingAttachment) payload.attachment_text = pendingAttachment.text;
      if (sessionId && !noMemoryBox.checked) payload.session_id = sessionId;
      if (targetSelect.value) {
        payload.target = targetSelect.value;
        payload.pin_target = true;
      }

      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify(payload),
        signal: activeStreamCtrl.signal,
      });
      if (handleAuthStatus(resp.status)) return;
      if (!resp.ok || !resp.body) {
        const errData = await resp.json().catch(() => ({}));
        setStatus(errData.error_code || `http_${resp.status}`, "err");
        appendMessage("system", `Request failed: ${errData.error_code || resp.status}`, "");
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let data = null;
      const liveTools = [];
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";
        for (const ln of lines) {
          if (!ln.trim()) continue;
          let ev = null;
          try { ev = JSON.parse(ln); } catch (_e) { continue; }
          if (ev.event === "status") {
            thinkingLabel.textContent = `${ev.stage || "working"} (${ev.lane || laneSelect.value})…`;
          } else if (ev.event === "tool" && ev.tool) {
            liveTools.push(ev.tool);
            thinkingLabel.textContent = `Ran ${ev.tool.capability} (${ev.tool.ok ? "ok" : "err"})…`;
            triggerCoreKick();
            if (!liveTurnCard) {
              liveTurnCard = document.createElement("div");
              liveTurnCard.className = "msg msg-assistant is-streaming";
              const lm = document.createElement("span");
              lm.className = "msg-meta";
              lm.textContent = "Working";
              liveTurnCard.appendChild(lm);
              liveToolList = document.createElement("div");
              liveToolList.className = "tool-trace-list";
              liveTurnCard.appendChild(liveToolList);
              messagesEl.appendChild(liveTurnCard);
              syncHero();
            }
            if (liveToolList) {
              liveToolList.appendChild(createToolRowEl(ev.tool, true));
              messagesEl.scrollTop = messagesEl.scrollHeight;
            }
          } else if (ev.event === "done" || ev.event === "error") {
            data = ev;
          }
        }
      }
      if (!data) {
        if (liveTurnCard && liveTurnCard.parentNode) liveTurnCard.parentNode.removeChild(liveTurnCard);
        setStatus("Cancelled", "warn");
        return;
      }
      if (data.session_id && !noMemoryBox.checked) sessionId = data.session_id;
      pendingAttachment = null;
      if (attachmentBar) attachmentBar.classList.add("is-hidden");

      const fb = Array.isArray(data.fallback_from) ? data.fallback_from : [];
      const prov = data.provider || "none";
      const mod = data.model || "none";
      const lat = typeof data.latency_ms === "number" ? `${data.latency_ms}ms` : "-";
      const tcalls = Array.isArray(data.tool_calls) && data.tool_calls.length ? data.tool_calls : liveTools;
      const toolSuffix = tcalls.length > 0 ? ` · ${tcalls.length} tool${tcalls.length === 1 ? "" : "s"}` : "";
      const scoreSuffix = typeof data.score === "number" ? ` · ${data.score}/10` : "";
      const chain = fb.length > 0 ? `${fb.join(" → ")} → ${prov}:${mod} (${lat})${toolSuffix}${scoreSuffix}` : `${prov}:${mod} (${lat})${toolSuffix}${scoreSuffix}`;

      if (data.ok) {
        lastRouteWhisper = chain;
        setStatus(`${prov} · ${lat}`, fb.length > 0 ? "warn" : "ok");
        if (liveTurnCard) {
          liveTurnCard.classList.remove("is-streaming");
          const lm = liveTurnCard.querySelector(".msg-meta");
          if (lm) lm.textContent = `${prov} · ${mod} · ${lat}${toolSuffix}${scoreSuffix}`;
          if (liveToolList) {
            for (const dEl of Array.from(liveToolList.querySelectorAll("details"))) dEl.open = false;
          }
          liveTurnCard.appendChild(renderMarkdownSafe(data.text || ""));
          messagesEl.scrollTop = messagesEl.scrollHeight;
        } else {
          appendMessage("assistant", data.text || "", `${prov} · ${mod} · ${lat}${toolSuffix}${scoreSuffix}`, tcalls);
        }
        if (voiceReplyBox && voiceReplyBox.checked && data.text) speakText(data.text);
        if (!noMemoryBox.checked) loadSessions();
        refreshStatus();
      } else {
        if (liveTurnCard && liveTurnCard.parentNode) liveTurnCard.parentNode.removeChild(liveTurnCard);
        const err = data.error_code || data.outcome || "error";
        lastRouteWhisper = `${chain} · ${err}`;
        setStatus(err, "err");
        appendMessage("system", data.text || `Request failed: ${err}. Try another lane or pin a different model in Brain, then send again.`, chain, tcalls);
        refreshStatus();
      }
    } catch (err) {
      if (liveTurnCard && liveTurnCard.parentNode) liveTurnCard.parentNode.removeChild(liveTurnCard);
      if (err && err.name === "AbortError") {
        lastRouteWhisper = "Cancelled by user";
        setStatus("Cancelled", "warn");
        appendMessage("system", "Generation cancelled.", "");
      } else {
        lastRouteWhisper = "Network error communicating with server";
        setStatus("Error", "err");
        appendMessage("system", "Network error communicating with the ELORA server. Check that it is still running, then try again.", "");
      }
    } finally {
      activeStreamCtrl = null;
      clearInterval(routeTimer);
      routeTimer = null;
      busy = false;
      isThinking = false;
      syncPresenceState();
      thinkingEl.classList.add("is-hidden");
      if (!stopped) {
        sendBtn.disabled = false;
        sendBtn.removeAttribute("aria-busy");
        input.style.height = "";
        input.focus();
      }
    }
  }

  function speakText(text) {
    const clean = String(text || "").slice(0, 2000);
    if (!clean.trim()) return;
    isSpeakingLocal = true;
    syncPresenceState();
    authFetch("/api/voice/speak", {
      method: "POST",
      headers: apiHeaders(true),
      body: JSON.stringify({ text: clean, use_profile: true }),
    })
      .then((resp) => resp.json())
      .then((data) => {
        if (!data.ok) showBanner(`Voice failed: ${data.error || data.error_code || "tts"}`, true);
      })
      .catch((e) => console.warn("ELORA UI:", e))
      .finally(() => {
        isSpeakingLocal = false;
        syncPresenceState();
      });
  }

  async function loadVoiceStatus() {
    if (!micSelect && !listenBtn) return;
    try {
      const resp = await authFetch("/api/voice/status", { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const data = await resp.json();
      if (!data.ok) return;
      const devices = Array.isArray(data.input_devices) ? data.input_devices : [];
      if (micSelect) {
        clearEl(micSelect);
        const auto = document.createElement("option");
        auto.value = "";
        auto.textContent = "System default";
        micSelect.appendChild(auto);
        for (const d of devices) {
          const opt = document.createElement("option");
          opt.value = d;
          opt.textContent = d;
          micSelect.appendChild(opt);
        }
        const pref = data.preferred_input_device || "";
        micSelect.value = devices.includes(pref) ? pref : "";
      }
      if (listenBtn) {
        listenBtn.disabled = !data.stt;
        listenBtn.title = data.stt ? "Listen to the selected microphone" : "No microphone input detected on this PC";
      }
      if (voiceReplyBox && !data.tts) {
        voiceReplyBox.checked = false;
        voiceReplyBox.disabled = true;
      }
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  async function listenOnce() {
    if (!listenBtn || busy || stopped) return;
    listenBtn.disabled = true;
    listenBtn.classList.add("is-listening");
    isListeningLocal = true;
    syncPresenceState();
    showBanner("Listening… speak now.", false);
    try {
      const resp = await authFetch("/api/voice/listen", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ timeout: 6 }),
      });
      if (handleAuthStatus(resp.status)) return;
      const data = await resp.json();
      if (data.ok && data.heard) {
        showBanner(`Heard: ${data.heard}`, false);
        input.value = data.heard;
        form.requestSubmit();
      } else {
        const isSilence = data.error_code === "no_speech";
        const msg = data.error || (isSilence ? "No speech recognized." : "Voice input failed.");
        showBanner(isSilence ? `Mic (${data.device || "default"}): no speech heard.` : `Listen: ${msg}`, !isSilence);
      }
    } catch (_err) {
      showBanner("Listen failed.", true);
    } finally {
      listenBtn.classList.remove("is-listening");
      listenBtn.disabled = false;
      isListeningLocal = false;
      syncPresenceState();
    }
  }

  async function captureScreen() {
    captureBtn.disabled = true;
    logAction("Capturing primary screen…");
    try {
      const resp = await authFetch("/api/screen", {
        method: "POST",
        headers: apiHeaders(true),
        body: "{}",
      });
      const meta = await resp.json();
      if (!resp.ok || !meta.ok) {
        logAction(`Capture failed: ${meta.error_code || resp.status}`);
        return;
      }
      captureWidth = meta.width || 0;
      captureHeight = meta.height || 0;
      const imgResp = await authFetch("/api/screen/latest", { method: "GET", headers: apiHeaders(false) });
      if (!imgResp.ok) {
        logAction(`Image load failed: ${imgResp.status}`);
        return;
      }
      const blob = await imgResp.blob();
      if (lastBlobUrl) URL.revokeObjectURL(lastBlobUrl);
      lastBlobUrl = URL.createObjectURL(blob);
      screenImg.src = lastBlobUrl;
      if (captureWidth > 0 && captureHeight > 0) {
        screenImg.width = captureWidth;
        screenImg.height = captureHeight;
      }
      screenImg.classList.remove("is-hidden");
      screenEmpty.classList.add("is-hidden");
      const kb = Math.round((meta.bytes || 0) / 1024);
      screenMeta.textContent = `${captureWidth}×${captureHeight} · ${kb} KB · click image when Armed to click your PC.`;
      logAction(`Captured ${captureWidth}×${captureHeight} (${kb} KB).`);
    } catch (_err) {
      logAction("Capture error.");
    } finally {
      captureBtn.disabled = false;
    }
  }

  async function runAction(kind, args) {
    if (!armHands.checked) {
      const msg = `Hands are Locked — flip Locked → Armed in Senses to run ${kind}.`;
      logAction(msg);
      showBanner(msg, false);
      if (armChip) {
        armChip.classList.remove("needs-attention");
        requestAnimationFrame(() => armChip.classList.add("needs-attention"));
      }
      return;
    }
    logAction(`Running ${kind}…`);
    try {
      const resp = await authFetch("/api/action", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ armed: true, kind, args }),
      });
      if (handleAuthStatus(resp.status)) return;
      const data = await resp.json();
      if (data.ok) {
        logAction(`OK · ${kind} ${JSON.stringify(args)}`);
        if (kind === "apps.open" || kind === "apps.focus") {
          setTimeout(loadWindows, 700);
        }
      } else {
        logAction(`Failed · ${kind}: ${data.error_code || resp.status}`);
      }
    } catch (_err) {
      logAction(`Error running ${kind}.`);
    }
  }

  async function loadWindows() {
    clearEl(windowsList);
    try {
      const res = await apiJson("/api/windows", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed) return;
      const data = res.data;
      const wins = Array.isArray(data.windows) ? data.windows : [];
      if (wins.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No titled desktop windows detected.";
        windowsList.appendChild(p);
        return;
      }
      for (const w of wins) {
        const row = document.createElement("div");
        row.className = "win-row";
        const info = document.createElement("div");
        info.className = "win-info";
        const t = document.createElement("div");
        t.className = "win-title";
        t.textContent = w.title;
        const s = document.createElement("div");
        s.className = "win-sub";
        s.textContent = `${w.process} · PID ${w.pid}`;
        info.appendChild(t);
        info.appendChild(s);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn-subtle";
        btn.textContent = "Focus";
        btn.addEventListener("click", () => runAction("apps.focus", { pid: Number(w.pid) }));
        row.appendChild(info);
        row.appendChild(btn);
        windowsList.appendChild(row);
      }
    } catch (_err) {
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = "Failed to query open windows.";
      windowsList.appendChild(p);
    }
  }

  async function loadObservatory() {
    try {
      const res = await apiJson("/api/observatory", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed) return;
      const d = res.data;
      if (!d.ok) return;

      clearEl(anatomyList);
      for (const a of d.anatomy || []) {
        const c = document.createElement("div");
        c.className = "anatomy-card";
        const n = document.createElement("div");
        n.className = "anatomy-name";
        const dot = document.createElement("span");
        dot.className = `status-dot${a.status === "open" ? " state-dot-open" : ""}`;
        n.appendChild(dot);
        n.appendChild(document.createTextNode(a.name));
        const det = document.createElement("div");
        det.className = "anatomy-detail";
        det.textContent = a.detail;
        c.appendChild(n);
        c.appendChild(det);
        anatomyList.appendChild(c);
      }

      clearEl(resourceStats);
      const cFree = d.disks && d.disks["C:"] && typeof d.disks["C:"].free_gb === "number" ? `${d.disks["C:"].free_gb} GB` : "—";
      const dFree = d.disks && d.disks["D:"] && typeof d.disks["D:"].free_gb === "number" ? `${d.disks["D:"].free_gb} GB` : "—";
      const ramFree = d.ram && typeof d.ram.free_mb === "number" ? `${fmtNum.format(Math.round(d.ram.free_mb))} MB` : "—";
      const stats = [
        ["Free RAM", ramFree],
        ["C: Free", cFree],
        ["D: Free", dFree],
      ];
      for (const [k, v] of stats) {
        const box = document.createElement("div");
        box.className = "stat-box";
        const l = document.createElement("div");
        l.className = "stat-label";
        l.textContent = k;
        const val = document.createElement("div");
        val.className = "stat-val";
        val.textContent = v;
        box.appendChild(l);
        box.appendChild(val);
        resourceStats.appendChild(box);
      }

      clearEl(defenseBadges);
      const def = document.createElement("span");
      def.className = `state-badge ${d.defender.realtime ? "state-live" : "state-cool"}`;
      if (d.defender.realtime === null || typeof d.defender.realtime === "undefined") {
        def.textContent = "Defender: unknown";
      } else {
        def.textContent = d.defender.realtime ? "Defender: ON" : "Defender: OFF";
      }
      defenseBadges.appendChild(def);
      for (const f of d.firewall || []) {
        const fb = document.createElement("span");
        fb.className = `state-badge ${f.enabled ? "state-live" : "state-cool"}`;
        fb.textContent = `FW ${f.name}: ${f.enabled ? "ON" : "OFF"}`;
        defenseBadges.appendChild(fb);
      }
      if (d.probe_error) {
        const pe = document.createElement("span");
        pe.className = "state-badge state-cool";
        pe.textContent = `System probe failed (${d.probe_error}) — processes, ports and firewall are unavailable.`;
        defenseBadges.appendChild(pe);
      }

      clearEl(procsBody);
      if ((d.processes || []).length === 0) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "muted-note";
        td.textContent = d.probe_error ? "No process data — the system probe failed. Press Scan PC to retry." : "No processes reported.";
        tr.appendChild(td);
        procsBody.appendChild(tr);
      }
      for (const p of d.processes || []) {
        const tr = document.createElement("tr");
        for (const val of [p.name, String(p.pid), `${fmtNum.format(Math.round(p.ram_mb || 0))} MB`, `${p.cpu_s}s`]) {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        }
        procsBody.appendChild(tr);
      }

      clearEl(portsBody);
      if ((d.listeners || []).length === 0) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "muted-note";
        td.textContent = d.probe_error ? "No listener data — the system probe failed. Press Scan PC to retry." : "No listening ports reported.";
        tr.appendChild(td);
        portsBody.appendChild(tr);
      }
      for (const l of d.listeners || []) {
        const tr = document.createElement("tr");
        for (const val of [String(l.port), l.addr, l.process, String(l.pid)]) {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        }
        portsBody.appendChild(tr);
      }
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  async function loadDefense() {
    if (!defenseFindings) return;
    try {
      const resp = await authFetch("/api/defense", { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const d = await resp.json();
      if (!d.ok) return;
      clearEl(defenseFindings);
      if (d.healthy) {
        const p = document.createElement("p");
        p.className = "muted-note";
        const checkNames = (d.checks || []).join(", ");
        p.textContent = `Shield clear — ${(d.checks || []).length} checks passed${checkNames ? ` (${checkNames})` : ""}.`;
        defenseFindings.appendChild(p);
      } else {
        for (const f of d.findings || []) {
          const row = document.createElement("div");
          row.className = "defense-finding";
          const badge = document.createElement("span");
          badge.className = `state-badge ${f.severity === "high" ? "state-cool" : "state-off"}`;
          badge.textContent = String(f.severity || "info").toUpperCase();
          const text = document.createElement("span");
          text.className = "defense-text";
          text.textContent = `${f.key}: ${f.message}`;
          row.appendChild(badge);
          row.appendChild(text);
          defenseFindings.appendChild(row);
        }
      }
      for (const n of d.notes || []) {
        const p = document.createElement("div");
        p.className = "defense-note";
        p.textContent = `⚠ ${n}`;
        defenseFindings.appendChild(p);
      }
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  async function loadOps() {
    if (!opsGoals || !opsActions || !opsBadges) return;
    try {
      const resp = await authFetch("/api/ops", { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const d = await resp.json();
      if (!d.ok) return;

      clearEl(opsBadges);
      const dm = d.daemon || {};
      const wk = d.wake || {};
      const auth = d.authority || {};
      const badgeDefs = [
        [dm.alive ? `Daemon: PID ${dm.pid} (${dm.cycles || 0} cyc · ${dm.age_s ?? "?"}s ago)` : "Daemon: offline", dm.alive ? "state-live" : "state-cool"],
        [wk.alive ? `Wake mic: ${(wk.state || {}).device || "default"}` : "Wake: offline", wk.alive ? "state-live" : "state-off"],
        [auth.unrestricted ? "Authority: UNRESTRICTED" : (auth.granted ? "Authority: FULL" : "Authority: default-deny"), auth.unrestricted ? "state-cool" : "state-live"],
        [`Lessons: ${Object.keys(d.lessons || {}).length}`, "state-live"],
      ];
      for (const [label, cls] of badgeDefs) {
        const b = document.createElement("span");
        b.className = `state-badge ${cls}`;
        b.textContent = label;
        opsBadges.appendChild(b);
      }
      if (opsSummary) {
        opsSummary.textContent = `Queue: ${(d.goals || []).length} recent · Actions logged: ${(d.actions || []).length} · Wake detections: ${(wk.state || {}).detections ?? 0}`;
      }

      clearEl(opsGoals);
      if ((d.goals || []).length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No goals queued yet.";
        opsGoals.appendChild(p);
      } else {
        for (const g of (d.goals || []).slice(0, 10)) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          const metaSpan = document.createElement("span");
          metaSpan.textContent = `${g.status} · ${g.origin || "manual"} · ${g.lane || "coding"}`;
          top.appendChild(metaSpan);
          if (typeof g.score === "number") {
            const sp = document.createElement("span");
            sp.className = `score-pill${g.score < 5 ? " is-low" : ""}`;
            sp.textContent = `${g.score}/10`;
            top.appendChild(sp);
          }
          const title = document.createElement("div");
          title.className = "ops-row-title";
          title.textContent = g.title || g.id;
          row.appendChild(top);
          row.appendChild(title);
          opsGoals.appendChild(row);
        }
      }

      clearEl(opsActions);
      if ((d.actions || []).length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No tool executions logged yet.";
        opsActions.appendChild(p);
      } else {
        for (const a of (d.actions || []).slice(0, 10)) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          const statusParts = [a.capability || "action"];
          if (typeof a.returncode === "number") statusParts.push(`rc=${a.returncode}`);
          else if (typeof a.ok === "boolean") statusParts.push(a.ok ? "ok" : (a.error_code || "err"));
          if (typeof a.elapsed_ms === "number") statusParts.push(`${fmtNum.format(a.elapsed_ms)}ms`);
          if (typeof a.ts === "number") statusParts.push(timeFmt.format(new Date(a.ts * 1000)));
          top.textContent = statusParts.join(" · ");
          const title = document.createElement("div");
          title.className = "ops-row-title";
          if (a.command || a.code || a.url) {
            title.textContent = a.command || a.code || a.url;
          } else if (a.capability === "desktop.ui_tree") {
            const countPart = typeof a.count === "number" ? ` · ${fmtNum.format(a.count)} ${a.count === 1 ? "control" : "controls"}` : "";
            title.textContent = `${a.title || (a.pid ? `PID ${a.pid}` : "Foreground window")}${countPart}`;
          } else if (a.name || a.target || a.key) {
            const bits = [a.name || a.target || a.key];
            if (a.method) bits.push(a.method);
            if (typeof a.x === "number" && typeof a.y === "number") bits.push(`(${a.x}, ${a.y})`);
            title.textContent = bits.join(" · ");
          } else if (typeof a.chars === "number") {
            title.textContent = `Typed ${fmtNum.format(a.chars)} chars${a.enter ? " + Enter" : ""}`;
          } else {
            title.textContent = a.error_code || (a.ok ? "Completed" : "Failed");
          }
          row.appendChild(top);
          row.appendChild(title);
          opsActions.appendChild(row);
        }
      }
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  async function loadMemory(query) {
    if (!memoryResults) return;
    const q = query !== undefined ? String(query).trim() : (memorySearchInput ? memorySearchInput.value.trim() : "");
    try {
      const url = q ? `/api/memory?q=${encodeURIComponent(q)}` : "/api/memory";
      const resp = await authFetch(url, { method: "GET", headers: apiHeaders(false) });
      if (handleAuthStatus(resp.status) || !resp.ok) return;
      const d = await resp.json();
      if (!d.ok) return;
      const notes = Array.isArray(d.notes) ? d.notes : [];
      const lessons = d.lessons && typeof d.lessons === "object" ? Object.entries(d.lessons) : [];
      const hits = Array.isArray(d.hits) ? d.hits : [];
      if (memorySummary) {
        memorySummary.textContent = q
          ? `Search "${q}": ${hits.length} ranked hit(s) across ${notes.length} notes and ${lessons.length} lessons.`
          : `${notes.length} note(s) · ${lessons.length} consolidated lesson(s) — BM25 search ready.`;
      }
      clearEl(memoryResults);

      if (q) {
        const col = document.createElement("div");
        const h = document.createElement("h3");
        h.className = "control-title";
        h.textContent = "Search results";
        col.appendChild(h);
        if (hits.length === 0) {
          const p = document.createElement("p");
          p.className = "muted-note";
          p.textContent = "No matching notes, decisions, or lessons.";
          col.appendChild(p);
        } else {
          for (const hit of hits) {
            const row = document.createElement("div");
            row.className = "ops-row";
            const top = document.createElement("div");
            top.className = "ops-row-top";
            top.textContent = `${hit.kind} · ${hit.title} · score=${hit.score ?? 0}`;
            const body = document.createElement("div");
            body.className = "ops-row-title";
            body.textContent = hit.snippet || "";
            row.appendChild(top);
            row.appendChild(body);
            col.appendChild(row);
          }
        }
        memoryResults.appendChild(col);
        return;
      }

      const notesCol = document.createElement("div");
      const nh = document.createElement("h3");
      nh.className = "control-title";
      nh.textContent = "Saved notes";
      notesCol.appendChild(nh);
      if (notes.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No notes saved yet — add one above.";
        notesCol.appendChild(p);
      } else {
        for (const n of notes) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          const slugEl = document.createElement("span");
          slugEl.textContent = `${n.slug}.md · ${fmtNum.format(n.size_bytes || 0)} B`;
          const del = document.createElement("button");
          del.type = "button";
          del.className = "btn-quiet mem-delete-btn";
          del.textContent = "Delete";
          armConfirm(del, "Delete", "Confirm?", async () => {
            try {
              const res = await apiJson("/api/memory/delete", {
                method: "POST",
                headers: apiHeaders(true),
                body: JSON.stringify({ slug: n.slug }),
              });
              if (res.authFailed) return;
              if (!res.ok) {
                showBanner(`Could not delete ${n.slug}.md: ${res.data.error_code || res.status}`, true);
                return;
              }
              showBanner(`Deleted memory note: ${n.slug}.md`, false);
              loadMemory("");
              loadObservatory();
            } catch (_err) {
              showBanner(`Failed to delete ${n.slug}.md. Check server connection.`, true);
            }
          });
          top.appendChild(slugEl);
          top.appendChild(del);
          const title = document.createElement("div");
          title.className = "ops-row-title";
          title.textContent = n.snippet || n.title;
          row.appendChild(top);
          row.appendChild(title);
          notesCol.appendChild(row);
        }
      }

      const lessonsCol = document.createElement("div");
      const lh = document.createElement("h3");
      lh.className = "control-title";
      lh.textContent = "Consolidated lessons";
      lessonsCol.appendChild(lh);
      if (lessons.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No lessons consolidated yet.";
        lessonsCol.appendChild(p);
      } else {
        for (const [origin, info] of lessons) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          top.textContent = `${origin} · ${info.done || 0}/${info.total || 0} done (${Math.round((info.success_rate || 0) * 100)}%)`;
          const body = document.createElement("div");
          body.className = "ops-row-title";
          appendInline(body, info.fix || info.common_error || info.latest_summary || "—");
          row.appendChild(top);
          row.appendChild(body);
          lessonsCol.appendChild(row);
        }
      }
      memoryResults.appendChild(notesCol);
      memoryResults.appendChild(lessonsCol);
    } catch (_err) { console.warn("ELORA UI warning:", _err); }
  }

  // Event wiring
  for (const tab of viewTabs) {
    tab.addEventListener("click", () => switchView(tab.dataset.view));
    tab.addEventListener("keydown", (e) => {
      const i = viewTabs.indexOf(tab);
      let next = -1;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (i + 1) % viewTabs.length;
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (i - 1 + viewTabs.length) % viewTabs.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = viewTabs.length - 1;
      if (next < 0) return;
      e.preventDefault();
      viewTabs[next].focus();
      switchView(viewTabs[next].dataset.view);
    });
  }

  for (const st of Array.from(document.querySelectorAll(".starter"))) {
    st.addEventListener("click", () => {
      if (st.dataset.viewJump) {
        switchView(st.dataset.viewJump);
        return;
      }
      if (st.dataset.lane) {
        laneSelect.value = st.dataset.lane;
        populateTargets(st.dataset.lane, "");
      }
      if (st.dataset.prompt) sendMessage(st.dataset.prompt);
    });
  }

  laneSelect.addEventListener("change", () => populateTargets(laneSelect.value, ""));

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    sendMessage(text);
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  function resetChat() {
    if (busy || stopped) return;
    sessionId = "";
    clearEl(messagesEl);
    syncHero();
    lastRouteWhisper = "Standby, new chat.";
    syncPresenceState();
    refreshStatus();
    loadSessions();
  }

  newChatBtn.addEventListener("click", resetChat);
  if (historyNewBtn) historyNewBtn.addEventListener("click", resetChat);
  if (historyToggleBtn && deckShell) {
    historyToggleBtn.setAttribute("aria-expanded", String(!deckShell.classList.contains("history-collapsed")));
    historyToggleBtn.addEventListener("click", () => {
      deckShell.classList.toggle("history-collapsed");
      historyToggleBtn.setAttribute("aria-expanded", String(!deckShell.classList.contains("history-collapsed")));
    });
  }

  armHands.addEventListener("change", () => {
    armLabel.textContent = armHands.checked ? "Armed" : "Locked";
    if (armChip) armChip.classList.toggle("is-armed", armHands.checked);
    if (screenStage) screenStage.classList.toggle("is-armed", armHands.checked);
    logAction(armHands.checked ? "Hands ARMED — actions will control this PC." : "Hands LOCKED — safe mode.");
  });

  captureBtn.addEventListener("click", captureScreen);

  screenImg.addEventListener("click", (e) => {
    if (!captureWidth || !captureHeight) return;
    const rect = screenImg.getBoundingClientRect();
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    const x = Math.max(0, Math.round(rx * captureWidth));
    const y = Math.max(0, Math.round(ry * captureHeight));
    runAction("desktop.click", { x, y, button: "left" });
  });

  launchBtn.addEventListener("click", () => {
    const val = appInput.value.trim();
    if (val) runAction("apps.open", { target: val });
  });

  for (const btn of Array.from(document.querySelectorAll("[data-app]"))) {
    btn.addEventListener("click", () => {
      appInput.value = btn.dataset.app;
      runAction("apps.open", { target: btn.dataset.app });
    });
  }

  typeBtn.addEventListener("click", () => {
    const val = typeInput.value;
    if (val) runAction("desktop.type", { text: val, enter: Boolean(typeEnter.checked) });
  });

  for (const btn of Array.from(document.querySelectorAll("[data-key]"))) {
    btn.addEventListener("click", () => runAction("desktop.key", { key: btn.dataset.key }));
  }

  if (micSelect) {
    micSelect.addEventListener("change", async () => {
      try {
        const resp = await authFetch("/api/voice/device", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ device: micSelect.value }),
        });
        if (handleAuthStatus(resp.status)) return;
        const data = await resp.json();
        if (data.ok) {
          const label = data.preferred_input_device || "system default";
          showBanner(`Input device: ${label}`, false);
        } else {
          showBanner(`Could not set input device: ${data.error || data.error_code || resp.status}`, true);
          loadVoiceStatus();
        }
      } catch (_err) {
        showBanner("Failed to change input device.", true);
      }
    });
  }

  if (listenBtn) listenBtn.addEventListener("click", listenOnce);

  windowsRefreshBtn.addEventListener("click", loadWindows);
  brainRefreshBtn.addEventListener("click", refreshStatus);
  machineRefreshBtn.addEventListener("click", () => {
    loadObservatory();
    loadDefense();
    loadOps();
    loadMemory();
  });
  if (defenseRefreshBtn) defenseRefreshBtn.addEventListener("click", loadDefense);
  if (opsRefreshBtn) opsRefreshBtn.addEventListener("click", loadOps);
  if (memoryRefreshBtn) memoryRefreshBtn.addEventListener("click", () => loadMemory());
  if (memorySearchForm) {
    memorySearchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      loadMemory(memorySearchInput ? memorySearchInput.value : "");
    });
  }
  if (memoryAddForm && memoryTopicInput && memoryContentInput) {
    memoryAddForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const topic = memoryTopicInput.value.trim();
      const content = memoryContentInput.value.trim();
      if (!topic || !content) return;
      try {
        const resp = await authFetch("/api/memory", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ topic, content }),
        });
        if (handleAuthStatus(resp.status)) return;
        const data = await resp.json();
        if (data.ok) {
          memoryTopicInput.value = "";
          memoryContentInput.value = "";
          showBanner(`Saved memory note: ${data.note.slug}.md`, false);
          loadMemory("");
          loadObservatory();
        } else {
          showBanner(`Memory save failed: ${data.error || data.error_code || resp.status}`, true);
        }
      } catch (_err) {
        showBanner("Failed to save memory note.", true);
      }
    });
  }
  if (goalForm && goalInput) {
    goalForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = goalInput.value.trim();
      if (!title) return;
      try {
        const resp = await authFetch("/api/goals", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ title, lane: laneSelect ? laneSelect.value : "coding" }),
        });
        if (handleAuthStatus(resp.status)) return;
        const data = await resp.json();
        if (data.ok) {
          goalInput.value = "";
          showBanner(`Queued goal: ${title}`, false);
          loadOps();
        } else {
          showBanner(`Could not queue goal: ${data.error_code || resp.status}`, true);
        }
      } catch (_err) {
        showBanner("Failed to queue goal.", true);
      }
    });
  }

  stopServerBtn.addEventListener("click", async () => {
    if (stopped) return;
    if (!haltArmed) {
      haltArmed = true;
      stopServerBtn.textContent = "Confirm?";
      stopServerBtn.classList.add("is-confirming");
      haltTimer = setTimeout(() => {
        haltArmed = false;
        stopServerBtn.textContent = "Halt";
        stopServerBtn.classList.remove("is-confirming");
      }, 3000);
      return;
    }
    clearTimeout(haltTimer);
    stopped = true;
    stopServerBtn.disabled = true;
    stopServerBtn.classList.remove("is-confirming");
    setStatus("Halting…", "err");
    try {
      await authFetch("/api/shutdown", { method: "POST", headers: apiHeaders(true), body: "{}" });
    } catch (_err) { console.warn("ELORA UI error:", _err); }
    setStatus("Stopped", "err");
  });

  const mobileMq = window.matchMedia("(max-width: 900px)");
  const syncMobileHistory = (mq) => {
    if (!deckShell || !historyToggleBtn) return;
    if (mq.matches) {
      deckShell.classList.add("history-collapsed");
      historyToggleBtn.setAttribute("aria-expanded", "false");
    }
  };
  syncMobileHistory(mobileMq);
  if (typeof mobileMq.addEventListener === "function") {
    mobileMq.addEventListener("change", syncMobileHistory);
  }

  syncHero();
  refreshStatus();
  loadSessions();
  loadVoiceStatus();

  // ----- Command Centre Wave 3 loaders & controls -----

  async function loadProject() {
    if (!projectPill) return;
    try {
      const resp = await authFetch("/api/project", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      const p = d.project || {};
      if (p.branch) {
        projectPill.textContent = `${p.name} · ${p.branch}${p.dirty_count ? ` · ${p.dirty_count} dirty` : ""}`;
        projectPill.classList.remove("is-hidden");
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadDaemonPause() {
    if (!pauseDaemonBtn) return;
    try {
      const resp = await authFetch("/api/daemon/pause", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      daemonPaused = Boolean(d.paused);
      pauseDaemonBtn.textContent = daemonPaused ? "Resume" : "Pause";
      pauseDaemonBtn.title = daemonPaused ? "Daemon is paused — click to resume" : "Pause background daemon";
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function toggleDaemonPause() {
    try {
      const resp = await authFetch("/api/daemon/pause", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ paused: !daemonPaused }),
      });
      if (!resp.ok) return;
      const d = await resp.json();
      daemonPaused = Boolean(d.paused);
      if (pauseDaemonBtn) pauseDaemonBtn.textContent = daemonPaused ? "Resume" : "Pause";
      showBanner(daemonPaused ? "Daemon paused — queued goals will wait." : "Daemon resumed.", false);
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadKeys() {
    if (!keysMatrix) return;
    try {
      const resp = await authFetch("/api/keys", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(keysMatrix);
      for (const k of d.keys || []) {
        const b = document.createElement("span");
        b.className = `state-badge ${k.present ? "state-live" : "state-cool"}`;
        b.textContent = `${k.env}: ${k.status}`;
        keysMatrix.appendChild(b);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function clearCooldowns() {
    try {
      const resp = await authFetch("/api/cooldowns/clear", { method: "POST", headers: apiHeaders(true), body: "{}" });
      if (!resp.ok) return;
      const d = await resp.json();
      showBanner(`Cleared ${d.cleared || 0} route cooldown(s).`, false);
      refreshStatus();
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadApprovals() {
    if (!approvalsList) return;
    try {
      const resp = await authFetch("/api/approvals", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      const items = d.approvals || [];
      if (approvalsSummary) {
        approvalsSummary.textContent = `${d.pending || 0} pending / ${items.length} total approval request(s).`;
      }
      clearEl(approvalsList);
      if (items.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No approval requests.";
        approvalsList.appendChild(p);
        return;
      }
      for (const ap of items) {
        const row = document.createElement("div");
        row.className = "ops-row";
        const top = document.createElement("div");
        top.className = "ops-row-top";
        top.textContent = `${ap.status} · ${ap.kind} · risk=${ap.risk}`;
        const title = document.createElement("div");
        title.className = "ops-row-title";
        title.textContent = ap.summary;
        row.appendChild(top);
        row.appendChild(title);
        if (ap.status === "pending") {
          const acts = document.createElement("div");
          acts.className = "ops-row-actions";
          for (const dec of ["approve", "deny"]) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-subtle";
            btn.textContent = dec === "approve" ? "Approve" : "Deny";
            btn.addEventListener("click", async () => {
              try {
                const res = await apiJson("/api/approvals/decide", {
                  method: "POST",
                  headers: apiHeaders(true),
                  body: JSON.stringify({ id: ap.id, decision: dec }),
                });
                if (res.authFailed) return;
                if (!res.ok) {
                  showBanner(`Could not ${dec} approval: ${res.data.error_code || res.status}`, true);
                  return;
                }
                showBanner(`Approval ${dec}d.`, false);
                loadApprovals();
              } catch (_err) {
                showBanner(`Approval ${dec} failed. Check server connection.`, true);
              }
            });
            acts.appendChild(btn);
          }
          row.appendChild(acts);
        }
        approvalsList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function shipyardAct(action, name) {
    try {
      const res = await apiJson("/api/shipyard/action", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ action, name }),
      });
      if (res.authFailed) return;
      showBanner(`${action} ${name}: ${res.ok ? "ok" : (res.data.error || res.data.error_code || res.status)}`, !res.ok);
      loadShipyard();
    } catch (_e) {
      showBanner(`Forge ${action} failed. Check server connection.`, true);
    }
  }

  async function loadShipyard() {
    if (!buildsList || !extensionsList) return;
    try {
      const res = await apiJson("/api/shipyard", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed || !res.ok) return;
      const d = res.data;
      clearEl(buildsList);
      const builds = d.builds || [];
      if (builds.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No builds generated yet.";
        buildsList.appendChild(p);
      } else {
        for (const b of builds) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          top.textContent = `${b.name} · ${b.ok ? "tests pass" : "failed"} · ${(b.files || []).length} files`;
          row.appendChild(top);
          const acts = document.createElement("div");
          acts.className = "ops-row-actions";
          for (const [act, label] of [["pack", "Pack"], ["deploy", "Deploy"], ["rollback", "Rollback"]]) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-quiet";
            btn.textContent = label;
            if (act === "deploy" || act === "rollback") {
              armConfirm(btn, label, `Confirm ${label}?`, () => shipyardAct(act, b.name));
            } else {
              btn.addEventListener("click", () => shipyardAct(act, b.name));
            }
            acts.appendChild(btn);
          }
          row.appendChild(acts);
          buildsList.appendChild(row);
        }
      }
      clearEl(extensionsList);
      const exts = d.extensions || [];
      if (exts.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No extension candidates staged yet.";
        extensionsList.appendChild(p);
      } else {
        for (const ex of exts) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          top.textContent = `${ex.name} · ${ex.status} · risk=${ex.risk || "low"}`;
          row.appendChild(top);
          const acts = document.createElement("div");
          acts.className = "ops-row-actions";
          for (const [act, label] of [["extension_test", "Test"], ["extension_integrate", "Integrate"], ["extension_rollback", "Rollback"]]) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-quiet";
            btn.textContent = label;
            if (act === "extension_integrate" || act === "extension_rollback") {
              armConfirm(btn, label, `Confirm ${label}?`, () => shipyardAct(act, ex.name));
            } else {
              btn.addEventListener("click", () => shipyardAct(act, ex.name));
            }
            acts.appendChild(btn);
          }
          row.appendChild(acts);
          extensionsList.appendChild(row);
        }
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadEvents(kind) {
    if (!eventsList) return;
    activeEventKind = kind || activeEventKind || "all";
    try {
      const resp = await authFetch(`/api/events?kind=${encodeURIComponent(activeEventKind)}&limit=60`, {
        method: "GET",
        headers: apiHeaders(false),
      });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(eventsList);
      const items = d.events || [];
      if (items.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No events recorded for this filter.";
        eventsList.appendChild(p);
        return;
      }
      for (const ev of items) {
        const row = document.createElement("div");
        row.className = "ops-row";
        const top = document.createElement("div");
        top.className = "ops-row-top";
        const when = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString([], { hour12: false }) : "-";
        top.textContent = `${when} · ${ev.kind} · ${ev.title}`;
        row.appendChild(top);
        if (ev.detail) {
          const det = document.createElement("div");
          det.className = "ops-row-title";
          det.textContent = ev.detail;
          row.appendChild(det);
        }
        eventsList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadSchedules() {
    if (!schedulesList) return;
    try {
      const resp = await authFetch("/api/schedules", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(schedulesList);
      const items = d.schedules || [];
      if (items.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No schedules configured.";
        schedulesList.appendChild(p);
        return;
      }
      for (const s of items) {
        const row = document.createElement("div");
        row.className = "ops-row";
        const top = document.createElement("div");
        top.className = "ops-row-top";
        top.textContent = `${s.enabled ? "ACTIVE" : "PAUSED"} · every ${Math.round((s.interval_s || 0) / 60)}m · runs=${s.runs || 0}`;
        const title = document.createElement("div");
        title.className = "ops-row-title";
        title.textContent = s.title;
        const acts = document.createElement("div");
        acts.className = "ops-row-actions";
        const tog = document.createElement("button");
        tog.type = "button";
        tog.className = "btn-quiet";
        tog.textContent = s.enabled ? "Pause" : "Resume";
        tog.addEventListener("click", async () => {
          try {
            const res = await apiJson("/api/schedules/toggle", {
              method: "POST",
              headers: apiHeaders(true),
              body: JSON.stringify({ id: s.id, enabled: !s.enabled }),
            });
            if (res.authFailed) return;
            if (!res.ok) {
              showBanner(`Could not toggle schedule: ${res.data.error_code || res.status}`, true);
              return;
            }
            loadSchedules();
          } catch (_err) {
            showBanner("Failed to toggle schedule. Check server connection.", true);
          }
        });
        const del = document.createElement("button");
        del.type = "button";
        del.className = "btn-quiet";
        del.textContent = "Delete";
        armConfirm(del, "Delete", "Confirm?", async () => {
          try {
            const res = await apiJson("/api/schedules/delete", {
              method: "POST",
              headers: apiHeaders(true),
              body: JSON.stringify({ id: s.id }),
            });
            if (res.authFailed) return;
            if (!res.ok) {
              showBanner(`Could not delete schedule: ${res.data.error_code || res.status}`, true);
              return;
            }
            showBanner("Schedule deleted.", false);
            loadSchedules();
          } catch (_err) {
            showBanner("Failed to delete schedule. Check server connection.", true);
          }
        });
        acts.appendChild(tog);
        acts.appendChild(del);
        row.appendChild(top);
        row.appendChild(title);
        row.appendChild(acts);
        schedulesList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadConnectors() {
    if (!connectorsList) return;
    try {
      const resp = await authFetch("/api/connectors", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(connectorsList);
      for (const c of d.connectors || []) {
        const row = document.createElement("div");
        row.className = "ops-row";
        const top = document.createElement("div");
        top.className = "ops-row-top";
        top.textContent = `${c.name} · ${c.status}`;
        const det = document.createElement("div");
        det.className = "ops-row-title";
        det.textContent = c.detail;
        row.appendChild(top);
        row.appendChild(det);
        connectorsList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function loadBackups() {
    if (!backupsList) return;
    try {
      const resp = await authFetch("/api/backups", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(backupsList);
      const items = d.backups || [];
      if (items.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No backups yet.";
        backupsList.appendChild(p);
        return;
      }
      for (const b of items.slice(0, 6)) {
        const row = document.createElement("div");
        row.className = "ops-row";
        const top = document.createElement("div");
        top.className = "ops-row-top";
        top.textContent = `${b.name} · ${fmtNum.format(Math.round((b.size_bytes || 0) / 1024))} KB`;
        row.appendChild(top);
        backupsList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function populateTtsVoices() {
    if (!ttsVoiceSelect) return;
    try {
      const resp = await authFetch("/api/voice/status", { method: "GET", headers: apiHeaders(false) });
      if (!resp.ok) return;
      const d = await resp.json();
      clearEl(ttsVoiceSelect);
      const def = document.createElement("option");
      def.value = "";
      def.textContent = "System default";
      ttsVoiceSelect.appendChild(def);
      for (const v of d.voices || []) {
        const o = document.createElement("option");
        o.value = v;
        o.textContent = v;
        ttsVoiceSelect.appendChild(o);
      }
      if (d.tts_voice) ttsVoiceSelect.value = d.tts_voice;
      if (ttsRateRange && typeof d.tts_rate === "number") {
        ttsRateRange.value = String(d.tts_rate);
        if (ttsRateVal) ttsRateVal.textContent = String(d.tts_rate);
      }
    } catch (_e) { console.warn("ELORA UI error:", _e); }
  }

  async function testMicLevel() {
    if (!micLevelBtn || !micLevelText || !micMeterFill) return;
    micLevelBtn.disabled = true;
    micLevelText.textContent = "Sampling microphone for 1s…";
    try {
      const resp = await authFetch("/api/voice/level", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ duration: 1.0, device: micSelect ? micSelect.value : "" }),
      });
      const d = await resp.json();
      if (!d.ok) {
        micLevelText.textContent = `Mic probe failed: ${d.error || "unavailable"}`;
        return;
      }
      const pct = Math.min(100, Math.round((d.peak || 0) * 100));
      const meterFrac = typeof d.db === "number" && Number.isFinite(d.db)
        ? Math.max(0, Math.min(1, (d.db + 60) / 60))
        : Math.max(0, Math.min(1, pct / 100));
      micMeterFill.style.transform = `scaleX(${meterFrac})`;
      if (micMeterRole) {
        micMeterRole.setAttribute("aria-valuenow", String(Math.round(meterFrac * 100)));
        micMeterRole.setAttribute("aria-valuetext", typeof d.db === "number" ? `${d.db} dBFS` : `${pct}%`);
      }
      micLevelText.textContent = `${d.device} — peak ${pct}% (${d.db} dBFS) · ${d.heard_audio ? "audio detected" : "silent"}`;
    } catch (_e) {
      micLevelText.textContent = "Mic probe failed.";
    } finally {
      micLevelBtn.disabled = false;
    }
  }

  // Wire new Command Centre listeners
  if (cancelStreamBtn) {
    cancelStreamBtn.addEventListener("click", () => {
      if (activeStreamCtrl) activeStreamCtrl.abort();
    });
  }
  if (attachBtn && fileAttachInput) {
    attachBtn.addEventListener("click", () => fileAttachInput.click());
    fileAttachInput.addEventListener("change", () => {
      const file = fileAttachInput.files && fileAttachInput.files[0];
      if (!file) return;
      if (file.size > 64 * 1024) {
        showBanner("Attachment too large (max 64 KB text file).", true);
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        pendingAttachment = { name: file.name, text: String(reader.result || "") };
        if (attachmentNameEl) attachmentNameEl.textContent = `Attached: ${file.name} (${file.size} B)`;
        if (attachmentBar) attachmentBar.classList.remove("is-hidden");
      };
      reader.readAsText(file);
    });
  }
  if (attachmentClearBtn) {
    attachmentClearBtn.addEventListener("click", () => {
      pendingAttachment = null;
      if (fileAttachInput) fileAttachInput.value = "";
      if (attachmentBar) attachmentBar.classList.add("is-hidden");
    });
  }
  if (pauseDaemonBtn) pauseDaemonBtn.addEventListener("click", toggleDaemonPause);
  if (clearCooldownsBtn) clearCooldownsBtn.addEventListener("click", clearCooldowns);
  if (shipyardRefreshBtn) shipyardRefreshBtn.addEventListener("click", () => { loadShipyard(); loadApprovals(); });
  if (timelineRefreshBtn) timelineRefreshBtn.addEventListener("click", () => { loadEvents(activeEventKind); loadSchedules(); loadConnectors(); loadBackups(); });
  if (eventFilters) {
    for (const btn of Array.from(eventFilters.querySelectorAll("[data-ev-kind]"))) {
      btn.addEventListener("click", () => {
        for (const b of Array.from(eventFilters.querySelectorAll("[data-ev-kind]"))) b.classList.remove("is-selected");
        btn.classList.add("is-selected");
        loadEvents(btn.dataset.evKind || "all");
      });
    }
  }
  if (scheduleForm && scheduleTitleInput && scheduleIntervalSelect) {
    scheduleForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = scheduleTitleInput.value.trim();
      if (!title) return;
      try {
        const res = await apiJson("/api/schedules", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ title, interval_s: Number(scheduleIntervalSelect.value || 3600), lane: laneSelect ? laneSelect.value : "coding" }),
        });
        if (res.authFailed) return;
        if (res.ok) {
          scheduleTitleInput.value = "";
          showBanner(`Schedule added: ${title}`, false);
          loadSchedules();
        } else {
          showBanner(`Could not add schedule: ${res.data.error_code || res.status}`, true);
        }
      } catch (_err) {
        showBanner("Failed to add schedule. Check server connection.", true);
      }
    });
  }
  if (backupCreateBtn) {
    backupCreateBtn.addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/backup", { method: "POST", headers: apiHeaders(true), body: "{}" });
        if (res.authFailed) return;
        if (res.ok) {
          showBanner(`Backup created: ${res.data.name} (${res.data.files} files)`, false);
          loadBackups();
        } else {
          showBanner(`Backup failed: ${res.data.error_code || res.status}`, true);
        }
      } catch (_err) {
        showBanner("Backup failed. Check server connection.", true);
      }
    });
  }
  if (micLevelBtn) micLevelBtn.addEventListener("click", testMicLevel);
  if (ttsRateRange && ttsRateVal) {
    ttsRateRange.addEventListener("input", () => { ttsRateVal.textContent = ttsRateRange.value; });
  }
  if (ttsSaveBtn) {
    ttsSaveBtn.addEventListener("click", async () => {
      const voice = ttsVoiceSelect ? ttsVoiceSelect.value : "";
      const rate = ttsRateRange ? Number(ttsRateRange.value) : 0;
      try {
        const res = await apiJson("/api/voice/tts", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ voice, rate }),
        });
        if (res.authFailed) return;
        if (!res.ok) {
          showBanner(`Could not save TTS settings: ${res.data.error_code || res.status}`, true);
          return;
        }
        speakText("ELORA voice settings updated.");
        showBanner(`Saved TTS voice: ${voice || "default"} (rate ${rate})`, false);
      } catch (_err) {
        showBanner("Failed to save TTS settings. Check server connection.", true);
      }
    });
  }

  // Eyes & Hands UI Automation Elements Inspector
  const uiaScanBtn = document.getElementById("uia-scan-btn");
  const uiaTitleInput = document.getElementById("uia-title-input");
  const uiaTypeSelect = document.getElementById("uia-type-select");
  const uiaList = document.getElementById("uia-list");

  async function scanUiTree() {
    if (!uiaList) return;
    if (uiaScanBtn) uiaScanBtn.disabled = true;
    clearEl(uiaList);
    const loading = document.createElement("p");
    loading.className = "muted-note";
    loading.textContent = "Scanning UI Automation tree…";
    uiaList.appendChild(loading);
    try {
      const args = { max_elements: 40 };
      const tVal = uiaTitleInput ? uiaTitleInput.value.trim() : "";
      const ctVal = uiaTypeSelect ? uiaTypeSelect.value : "";
      if (tVal) args.title = tVal;
      if (ctVal) args.control_type = ctVal;
      const res = await apiJson("/api/action", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ kind: "desktop.ui_tree", args }),
      });
      if (res.authFailed) return;
      clearEl(uiaList);
      if (!res.ok) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = `UI scan failed: ${res.data.error_code || res.status}. Focus a standard desktop window and retry.`;
        uiaList.appendChild(p);
        return;
      }
      const elements = res.data.elements || [];
      if (elements.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No exposed UI Automation controls found (Electron or custom-drawn apps may need screenshot clicks).";
        uiaList.appendChild(p);
        return;
      }
      const win = res.data.window || {};
      logAction(`UI tree: ${elements.length} controls in ${win.process || "window"}${res.data.truncated ? " (truncated)" : ""}.`);
      for (const el of elements) {
        const row = document.createElement("div");
        row.className = "uia-row";
        const info = document.createElement("div");
        info.className = "uia-row-info";
        const nm = document.createElement("div");
        nm.className = "uia-row-name";
        nm.textContent = el.name || el.automation_id || "(unnamed)";
        const meta = document.createElement("div");
        meta.className = "uia-row-meta";
        const r = el.rect || {};
        meta.textContent = `${el.control_type || "Control"} · (${r.cx ?? "?"}, ${r.cy ?? "?"})`;
        info.appendChild(nm);
        info.appendChild(meta);
        const acts = document.createElement("div");
        acts.className = "uia-row-actions";
        if (el.name || el.automation_id) {
          const actBtn = document.createElement("button");
          actBtn.type = "button";
          actBtn.className = "btn-quiet";
          actBtn.textContent = "Invoke";
          actBtn.addEventListener("click", () => {
            const clickArgs = {
              name: el.name || el.automation_id,
              control_type: el.control_type || undefined,
              prefer_invoke: true,
              auto_focus: true,
            };
            if (win.pid) clickArgs.pid = win.pid;
            runAction("desktop.click_element", clickArgs);
          });
          acts.appendChild(actBtn);
        }
        row.appendChild(info);
        row.appendChild(acts);
        uiaList.appendChild(row);
      }
    } catch (_err) {
      clearEl(uiaList);
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = "UI scan failed due to network error. Check that the ELORA server is running.";
      uiaList.appendChild(p);
    } finally {
      if (uiaScanBtn) uiaScanBtn.disabled = false;
    }
  }
  const coordXInput = document.getElementById("coord-x");
  const coordYInput = document.getElementById("coord-y");
  const coordClickBtn = document.getElementById("coord-click-btn");
  const coordClickForm = document.getElementById("coord-click-form");
  if (coordClickForm && coordXInput && coordYInput) {
    coordClickForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const x = Number.parseInt(coordXInput.value, 10);
      const y = Number.parseInt(coordYInput.value, 10);
      if (!Number.isFinite(x) || !Number.isFinite(y)) {
        logAction("Enter numeric X and Y coordinates first.");
        return;
      }
      runAction("desktop.click", { x, y, button: "left" });
    });
  }

  if (uiaScanBtn) uiaScanBtn.addEventListener("click", scanUiTree);

  // Auto-grow composer prompt input
  if (input) {
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = `${Math.min(160, input.scrollHeight)}px`;
    });
  }

  // Global Ctrl+K Command Palette (accessible listbox, focus trap, return focus)
  let cmdkReturnFocus = null;
  const COMMANDS = [
    { label: "Go to Presence (Living Core & Channel)", hint: "view chat deck", run: () => switchView("deck") },
    { label: "Go to Senses (Live Screen & UI Tree)", hint: "view hands eyes", run: () => switchView("hands") },
    { label: "Go to Mind (Routes & Keys)", hint: "view brain models", run: () => switchView("brain") },
    { label: "Go to Forge (Builds & Approvals)", hint: "view shipyard", run: () => switchView("shipyard") },
    { label: "Go to Life Log (Events & Schedules)", hint: "view timeline", run: () => switchView("timeline") },
    { label: "Go to System (Host, Ops, Voice & Vault)", hint: "view machine", run: () => switchView("machine") },
    { label: "Open Custom Voice Studio", hint: "voice studio", run: () => { switchView("machine"); const el = document.getElementById("voice-console-panel"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); } },
    { label: "Open Autonomous Self-Training Lab", hint: "training lab", run: () => { switchView("machine"); const el = document.getElementById("training-panel"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); } },
    { label: "Capture live screen", hint: "action", run: () => { switchView("hands"); captureScreen(); } },
    { label: "Scan UI Automation elements", hint: "hands", run: () => { switchView("hands"); scanUiTree(); } },
    { label: "Scan PC & Audit shield", hint: "action", run: () => { switchView("machine"); loadObservatory(); loadDefense(); } },
    { label: "Pause / Resume background daemon", hint: "daemon", run: () => toggleDaemonPause() },
    { label: "Clear route cooldowns", hint: "router", run: () => clearCooldowns() },
    { label: "Create memory & state backup", hint: "backup", run: () => { switchView("timeline"); if (backupCreateBtn) backupCreateBtn.click(); } },
    { label: "Test microphone input level", hint: "voice", run: () => { switchView("machine"); testMicLevel(); } },
    { label: "Toggle Tools mode", hint: "presence", run: () => { if (agentModeBox) agentModeBox.checked = !agentModeBox.checked; } },
    { label: "Toggle Speak replies", hint: "presence", run: () => { if (voiceReplyBox) voiceReplyBox.checked = !voiceReplyBox.checked; } },
    { label: "Toggle Stealth mode", hint: "presence", run: () => { if (noMemoryBox) noMemoryBox.checked = !noMemoryBox.checked; } },
    { label: "Reset chat thread", hint: "presence", run: () => { switchView("deck"); resetChat(); } },
  ];

  function getCmdkMatches() {
    const q = cmdkInput ? cmdkInput.value.trim().toLowerCase() : "";
    return COMMANDS.filter((c) => !q || c.label.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q));
  }

  function setCmdkActive(idx) {
    if (!cmdkList || !cmdkInput) return;
    const buttons = Array.from(cmdkList.querySelectorAll(".cmdk-item"));
    if (buttons.length === 0) return;
    cmdkIndex = Math.max(0, Math.min(buttons.length - 1, idx));
    buttons.forEach((b, i) => {
      const on = i === cmdkIndex;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    cmdkInput.setAttribute("aria-activedescendant", `cmdk-opt-${cmdkIndex}`);
  }

  function renderCmdk() {
    if (!cmdkList || !cmdkInput) return;
    cmdkList.setAttribute("role", "listbox");
    const matches = getCmdkMatches();
    if (cmdkIndex >= matches.length) cmdkIndex = 0;
    clearEl(cmdkList);
    if (matches.length === 0) {
      const empty = document.createElement("p");
      empty.className = "cmdk-empty";
      empty.textContent = "No matching commands.";
      cmdkList.appendChild(empty);
      cmdkInput.removeAttribute("aria-activedescendant");
      return;
    }
    matches.forEach((cmd, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.id = `cmdk-opt-${idx}`;
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", idx === cmdkIndex ? "true" : "false");
      btn.className = `cmdk-item${idx === cmdkIndex ? " is-active" : ""}`;
      const lbl = document.createElement("span");
      lbl.textContent = cmd.label;
      const hint = document.createElement("span");
      hint.className = "cmdk-item-hint";
      hint.textContent = cmd.hint;
      btn.appendChild(lbl);
      btn.appendChild(hint);
      btn.addEventListener("mouseenter", () => setCmdkActive(idx));
      btn.addEventListener("click", () => {
        closeCmdk();
        cmd.run();
      });
      cmdkList.appendChild(btn);
    });
    cmdkInput.setAttribute("aria-activedescendant", `cmdk-opt-${cmdkIndex}`);
    const activeEl = cmdkList.children[cmdkIndex];
    if (activeEl && typeof activeEl.scrollIntoView === "function") {
      activeEl.scrollIntoView({ block: "nearest" });
    }
  }

  function openCmdk() {
    if (!cmdkBackdrop || !cmdkInput) return;
    cmdkReturnFocus = document.activeElement;
    cmdkBackdrop.classList.remove("is-hidden");
    cmdkInput.setAttribute("aria-expanded", "true");
    cmdkInput.value = "";
    cmdkIndex = 0;
    renderCmdk();
    cmdkInput.focus();
  }

  function closeCmdk() {
    if (cmdkBackdrop) cmdkBackdrop.classList.add("is-hidden");
    if (cmdkInput) cmdkInput.setAttribute("aria-expanded", "false");
    if (cmdkReturnFocus && typeof cmdkReturnFocus.focus === "function") {
      cmdkReturnFocus.focus();
      cmdkReturnFocus = null;
    }
  }

  if (cmdkBtn) cmdkBtn.addEventListener("click", openCmdk);
  if (cmdkBackdrop) {
    cmdkBackdrop.addEventListener("click", (e) => {
      if (e.target === cmdkBackdrop) closeCmdk();
    });
    cmdkBackdrop.addEventListener("keydown", (e) => {
      if (e.key !== "Tab") return;
      const focusable = Array.from(cmdkBackdrop.querySelectorAll("input, button")).filter((el) => !el.disabled);
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    });
  }
  if (cmdkInput) {
    cmdkInput.addEventListener("input", () => { cmdkIndex = 0; renderCmdk(); });
    cmdkInput.addEventListener("keydown", (e) => {
      const matches = getCmdkMatches();
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setCmdkActive((cmdkIndex + 1) % Math.max(1, matches.length));
        const activeEl = cmdkList && cmdkList.children[cmdkIndex];
        if (activeEl && typeof activeEl.scrollIntoView === "function") activeEl.scrollIntoView({ block: "nearest" });
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setCmdkActive((cmdkIndex - 1 + Math.max(1, matches.length)) % Math.max(1, matches.length));
        const activeEl = cmdkList && cmdkList.children[cmdkIndex];
        if (activeEl && typeof activeEl.scrollIntoView === "function") activeEl.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter") {
        e.preventDefault();
        const chosen = matches[cmdkIndex];
        if (chosen) {
          closeCmdk();
          chosen.run();
        }
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeCmdk();
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (cmdkBackdrop && !cmdkBackdrop.classList.contains("is-hidden")) closeCmdk();
      else openCmdk();
    } else if (e.key === "Escape" && cmdkBackdrop && !cmdkBackdrop.classList.contains("is-hidden")) {
      closeCmdk();
    }
  });

  // Presence Stage: Manga × NERV Anime Companion, single-winner state machine, adaptive /api/pulse
  const presenceOrb = document.getElementById("presence-orb");
  const presenceMiniDial = document.getElementById("presence-mini-dial");
  const presenceStateEl = document.getElementById("presence-state");
  const stateStampEl = document.getElementById("state-stamp");
  const stateStampTextEl = document.getElementById("state-stamp-text");
  const coreSfxPop = document.getElementById("core-sfx-pop");
  const moodWaveBtn = document.getElementById("mood-wave-btn");
  const moodVoiceBtn = document.getElementById("mood-voice-btn");
  const moodSfxBtn = document.getElementById("mood-sfx-btn");
  const routeTraceEl = document.getElementById("route-trace");
  const whisperApprovalsLink = document.getElementById("whisper-approvals-link");
  const controlsPopover = document.getElementById("controls-popover");
  const vitalAutonomy = document.getElementById("vital-autonomy");
  const vitalAutonomyNote = document.getElementById("vital-autonomy-note");
  const vitalTraining = document.getElementById("vital-training");
  const vitalTrainingNote = document.getElementById("vital-training-note");
  const vitalVoice = document.getElementById("vital-voice");
  const vitalVoiceNote = document.getElementById("vital-voice-note");
  const vitalBody = document.getElementById("vital-body");
  const vitalBodyNote = document.getElementById("vital-body-note");

  // Anime SVG gaze/tilt targets
  const eyePupilsEl = document.querySelector("#presence-orb .eye-pupils");
  const eloraHeadEl = document.querySelector("#presence-orb .elora-head");
  const miniPupilsEl = document.querySelector("#presence-mini-dial .mini-pupils");

  const PRESENCE_STATES = ["offline", "armed", "listening", "speaking", "thinking", "training", "alert", "idle"];
  const STAMP_LABELS = {
    idle: "待機 STANDBY",
    thinking: "思考 THINKING",
    listening: "聴取 LISTENING",
    speaking: "音声 SPEAKING",
    training: "進化 TRAINING",
    alert: "警報 ALERT",
    armed: "武装 ARMED",
    offline: "休眠 OFFLINE",
  };
  const PLAYFUL_SFX_WORDS = ["PING!", "HEY!", "READY!", "NICE!", "OK!", "WINK!"];
  const prefersReducedMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let lastPulse = null;
  let pulseOk = false;
  let pulseFailCount = 0;
  let pulseTimer = null;
  let lastDaemonCycles = null;
  const lastVitalText = new Map();
  let isThinking = false;
  let isListeningLocal = false;
  let isSpeakingLocal = false;
  let coreHovered = false;
  let coreFocused = false;
  let lastRouteWhisper = "";
  let currentWhisperText = "";
  let whisperSwapTimer = null;
  let coreKickTimer = null;
  let coreHopTimer = null;
  let winkTimer = null;
  let sfxPopTimer = null;
  let blinkTimer = null;
  let clickCycleIdx = 0;
  let prevRenderedState = "";

  // Opt-in synthesized NERV-style Web Audio chirps (OFF by default, lazy AudioContext!)
  let sfxEnabled = false;
  let sfxAudioCtx = null;

  function playSfx(kind) {
    if (!sfxEnabled) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!sfxAudioCtx) sfxAudioCtx = new AC();
      if (sfxAudioCtx.state === "suspended") sfxAudioCtx.resume().catch(() => {});
      const now = sfxAudioCtx.currentTime;
      const osc = sfxAudioCtx.createOscillator();
      const gain = sfxAudioCtx.createGain();
      osc.connect(gain);
      gain.connect(sfxAudioCtx.destination);
      if (kind === "confirm") {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(520, now);
        osc.frequency.exponentialRampToValueAtTime(880, now + 0.08);
        gain.gain.setValueAtTime(0.06, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.13);
        osc.start(now);
        osc.stop(now + 0.135);
      } else if (kind === "alert") {
        osc.type = "square";
        osc.frequency.setValueAtTime(660, now);
        osc.frequency.setValueAtTime(440, now + 0.055);
        gain.gain.setValueAtTime(0.04, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
        osc.start(now);
        osc.stop(now + 0.125);
      } else if (kind === "cut") {
        osc.type = "sawtooth";
        osc.frequency.setValueAtTime(480, now);
        osc.frequency.exponentialRampToValueAtTime(160, now + 0.09);
        gain.gain.setValueAtTime(0.04, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.1);
        osc.start(now);
        osc.stop(now + 0.105);
      } else if (kind === "select") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(740, now);
        osc.frequency.exponentialRampToValueAtTime(980, now + 0.05);
        gain.gain.setValueAtTime(0.045, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.085);
        osc.start(now);
        osc.stop(now + 0.09);
      } else {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(600, now);
        gain.gain.setValueAtTime(0.04, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.06);
        osc.start(now);
        osc.stop(now + 0.065);
      }
    } catch (_e) { /* audio optional */ }
  }

  function popSfxWord(word, tone) {
    if (!coreSfxPop) return;
    clearTimeout(sfxPopTimer);
    coreSfxPop.classList.remove("is-popping", "is-mint", "is-crimson");
    if (tone === "mint") coreSfxPop.classList.add("is-mint");
    if (tone === "crimson") coreSfxPop.classList.add("is-crimson");
    coreSfxPop.textContent = String(word);
    void coreSfxPop.offsetWidth;
    coreSfxPop.classList.add("is-popping");
    sfxPopTimer = setTimeout(() => {
      coreSfxPop.classList.remove("is-popping");
    }, 780);
  }

  function triggerCoreHop() {
    const targets = [presenceOrb, presenceMiniDial].filter(Boolean);
    if (!targets.length) return;
    clearTimeout(coreHopTimer);
    for (const el of targets) {
      el.classList.remove("is-hopping");
      void el.offsetWidth;
      el.classList.add("is-hopping");
      el.addEventListener("animationend", () => el.classList.remove("is-hopping"), { once: true });
    }
    coreHopTimer = setTimeout(() => {
      for (const el of targets) el.classList.remove("is-hopping");
    }, 460);
  }

  function triggerWink(ms) {
    if (!presenceOrb) return;
    clearTimeout(winkTimer);
    presenceOrb.classList.add("is-winking");
    winkTimer = setTimeout(() => {
      presenceOrb.classList.remove("is-winking");
    }, ms || 560);
  }

  // Real-time smooth cursor-tracking eyes (self-sleeping rAF loop — 0% CPU when still!)
  let gazeTargetX = 0;
  let gazeTargetY = 0;
  let gazeCurX = 0;
  let gazeCurY = 0;
  let gazeRafId = 0;

  function stepGaze() {
    gazeRafId = 0;
    if (document.hidden || prefersReducedMotion()) return;
    const dx = gazeTargetX - gazeCurX;
    const dy = gazeTargetY - gazeCurY;
    gazeCurX += dx * 0.16;
    gazeCurY += dy * 0.16;
    const done = Math.abs(gazeTargetX - gazeCurX) < 0.01 && Math.abs(gazeTargetY - gazeCurY) < 0.01;
    if (done) {
      gazeCurX = gazeTargetX;
      gazeCurY = gazeTargetY;
    }
    if (eyePupilsEl) {
      const px = (gazeCurX * 7).toFixed(2);
      const py = (gazeCurY * 5).toFixed(2);
      eyePupilsEl.style.transform = `translate(${px}px, ${py}px)`;
    }
    if (eloraHeadEl) {
      const hx = (gazeCurX * 4).toFixed(2);
      const hy = (gazeCurY * 2.5).toFixed(2);
      const rot = (gazeCurX * 2.4).toFixed(2);
      eloraHeadEl.style.transform = `translate(${hx}px, ${hy}px) rotate(${rot}deg)`;
    }
    if (miniPupilsEl) {
      const mx = (gazeCurX * 2.4).toFixed(2);
      const my = (gazeCurY * 1.8).toFixed(2);
      miniPupilsEl.style.transform = `translate(${mx}px, ${my}px)`;
    }
    if (!done) {
      gazeRafId = requestAnimationFrame(stepGaze);
    }
  }

  function kickGaze() {
    if (document.hidden || prefersReducedMotion()) return;
    if (!gazeRafId) gazeRafId = requestAnimationFrame(stepGaze);
  }

  document.addEventListener("pointermove", (e) => {
    if (document.hidden || prefersReducedMotion()) return;
    const vw = window.innerWidth || 1;
    const vh = window.innerHeight || 1;
    gazeTargetX = Math.max(-1, Math.min(1, ((e.clientX / vw) * 2) - 1));
    gazeTargetY = Math.max(-1, Math.min(1, ((e.clientY / vh) * 2) - 1));
    kickGaze();
  }, { passive: true });

  document.addEventListener("pointerleave", () => {
    gazeTargetX = 0;
    gazeTargetY = 0;
    kickGaze();
  });

  // Natural blinking scheduler (3.2–6.8s, occasional double-blink!)
  function runBlink(doubleBlink) {
    const targets = [presenceOrb, presenceMiniDial].filter(Boolean);
    for (const el of targets) el.classList.add("is-blinking");
    setTimeout(() => {
      for (const el of targets) el.classList.remove("is-blinking");
      if (doubleBlink && !document.hidden) {
        setTimeout(() => {
          for (const el of targets) el.classList.add("is-blinking");
          setTimeout(() => {
            for (const el of targets) el.classList.remove("is-blinking");
          }, 110);
        }, 120);
      }
    }, 115);
  }

  function scheduleNextBlink() {
    clearTimeout(blinkTimer);
    if (document.hidden || stopped || prefersReducedMotion()) return;
    const delay = 3200 + Math.random() * 3600;
    blinkTimer = setTimeout(() => {
      const st = computePresenceState();
      if (!document.hidden && st !== "offline" && st !== "speaking") {
        runBlink(Math.random() < 0.22);
      }
      scheduleNextBlink();
    }, delay);
  }
  scheduleNextBlink();

  function setVitalText(el, nextText) {
    if (!el) return;
    const val = String(nextText);
    const prev = lastVitalText.get(el);
    if (prev !== undefined && prev !== val) {
      el.classList.remove("is-ticking");
      void el.offsetWidth;
      el.classList.add("is-ticking");
      setTimeout(() => el.classList.remove("is-ticking"), 320);
    }
    el.textContent = val;
    lastVitalText.set(el, val);
  }

  function pingStatusDot() {
    if (!coreDot) return;
    coreDot.classList.remove("is-pinging");
    void coreDot.offsetWidth;
    coreDot.classList.add("is-pinging");
    setTimeout(() => coreDot.classList.remove("is-pinging"), 660);
  }

  function triggerCoreKick() {
    const targets = [presenceOrb, presenceMiniDial].filter(Boolean);
    if (!targets.length) return;
    clearTimeout(coreKickTimer);
    for (const el of targets) {
      el.classList.remove("is-kicking");
      void el.offsetWidth;
      el.classList.add("is-kicking");
      const clearOne = () => el.classList.remove("is-kicking");
      el.addEventListener("animationend", clearOne, { once: true });
    }
    playSfx("click");
    coreKickTimer = setTimeout(() => {
      for (const el of targets) el.classList.remove("is-kicking");
    }, 300);
  }

  function computePresenceState() {
    const dm = (lastPulse && lastPulse.daemon) || {};
    const tr = (lastPulse && lastPulse.training) || {};
    const vc = (lastPulse && lastPulse.voice) || {};
    const findings = Array.isArray(dm.findings) ? dm.findings : [];
    const daemonDead = lastPulse !== null && !dm.alive;

    if (!pulseOk && pulseFailCount > 0) return "offline";
    if (daemonDead && !isThinking && !isListeningLocal && !isSpeakingLocal && !(armHands && armHands.checked)) return "offline";
    if (armHands && armHands.checked) return "armed";
    if (isListeningLocal) return "listening";
    if (isSpeakingLocal || vc.speaking) return "speaking";
    if (isThinking) return "thinking";
    if (tr.running) return "training";
    if (findings.length > 0) return "alert";
    return "idle";
  }

  function formatFinding(f) {
    if (!f) return "";
    if (typeof f === "string") return f.trim();
    if (typeof f === "object") {
      return String(f.message || f.detail || f.summary || f.title || f.key || "").trim();
    }
    return String(f).trim();
  }

  function buildStatusSentence(state) {
    const dm = (lastPulse && lastPulse.daemon) || {};
    const vc = (lastPulse && lastPulse.voice) || {};
    const findings = Array.isArray(dm.findings) ? dm.findings : [];
    const approvals = lastPulse ? Number(lastPulse.approvals_pending || 0) : 0;
    switch (state) {
      case "offline":
        return lastPulse && !dm.alive
          ? "Daemon is offline. Start it to resume autonomous cycles."
          : "Waiting to reconnect to the local ELORA server.";
      case "armed":
        return "Hands are armed. Actions in Senses will control Windows directly.";
      case "listening":
        return "Listening on the microphone now.";
      case "speaking":
        return vc.active_name ? `Speaking with ${vc.active_name}. Click ELORA to stop.` : "Speaking aloud. Click ELORA to stop.";
      case "thinking":
        return "Thinking through your request.";
      case "training":
        return "Running a self-training cycle in the background.";
      case "alert":
        return formatFinding(findings[0]) || "Attention needed on the host.";
      default:
        if (approvals > 0) return `Standing by. ${approvals} approval${approvals === 1 ? "" : "s"} waiting in Forge.`;
        if (dm.paused) return "Daemon is paused. Standing by for your command.";
        return "Standing by and watching host vitals.";
    }
  }

  function buildWhisperLine(state) {
    if ((coreHovered || coreFocused) && lastPulse) {
      if (lastPulse.last_reflection) return `Reflection: ${String(lastPulse.last_reflection)}`;
      if (lastPulse.last_event) {
        const ev = lastPulse.last_event;
        const txt = typeof ev === "string" ? ev : (ev.summary || ev.title || ev.message || ev.kind || "");
        if (txt) return `Latest event: ${String(txt)}`;
      }
    }
    const dm = (lastPulse && lastPulse.daemon) || {};
    const findings = Array.isArray(dm.findings) ? dm.findings : [];
    const approvals = lastPulse ? Number(lastPulse.approvals_pending || 0) : 0;
    if (state === "offline") return "Daemon link offline";
    if (state === "armed") return "Desktop lock is armed";
    if (state === "listening") return "Capturing microphone input";
    if (state === "speaking") return "Audio playback active";
    if (state === "thinking") return lastRouteWhisper ? lastRouteWhisper : "Routing active command";
    if (state === "training") return "Background A/B training active";
    if (state === "alert" && findings[0]) return formatFinding(findings[0]) || "Attention needed on the host.";
    if (approvals > 0) return `${approvals} approval${approvals === 1 ? "" : "s"} pending review in Forge`;
    if (lastRouteWhisper) return lastRouteWhisper;
    return "Standby, ready for command.";
  }

  function setWhisperText(next) {
    if (!traceText) return;
    const val = String(next);
    if (currentWhisperText === val) return;
    currentWhisperText = val;
    clearTimeout(whisperSwapTimer);
    traceText.classList.add("is-swapping");
    whisperSwapTimer = setTimeout(() => {
      traceText.textContent = val;
      traceText.classList.remove("is-swapping");
    }, 90);
  }

  function syncPresenceState() {
    const state = computePresenceState();
    const targets = [heroEl, presenceOrb, presenceMiniDial, stateStampEl, routeTraceEl].filter(Boolean);
    for (const el of targets) {
      for (const s of PRESENCE_STATES) el.classList.remove(`is-${s}`);
      el.classList.add(`is-${state}`);
    }
    if (stateStampTextEl) {
      stateStampTextEl.textContent = STAMP_LABELS[state] || STAMP_LABELS.idle;
    }
    if (prevRenderedState && prevRenderedState !== state) {
      if (state === "armed") { playSfx("alert"); popSfxWord("ARMED!", "crimson"); }
      else if (state === "alert") { playSfx("alert"); popSfxWord("ALERT!", ""); }
      else if (state === "training") { playSfx("confirm"); popSfxWord("EVOLVE!", ""); }
    }
    prevRenderedState = state;
    if (presenceStateEl) {
      presenceStateEl.textContent = buildStatusSentence(state);
    }
    setWhisperText(buildWhisperLine(state));
    if (whisperApprovalsLink) {
      const approvals = lastPulse ? Number(lastPulse.approvals_pending || 0) : 0;
      whisperApprovalsLink.classList.toggle("is-hidden", approvals <= 0);
    }
    const vsStopBtnEl = document.getElementById("vs-stop-btn");
    if (vsStopBtnEl) {
      const speaking = isSpeakingLocal || Boolean(lastPulse && lastPulse.voice && lastPulse.voice.speaking);
      vsStopBtnEl.classList.toggle("is-hidden", !speaking);
    }
    if (presenceOrb) {
      presenceOrb.setAttribute("aria-label", `ELORA companion: ${state}`);
    }
  }

  function setPresenceMood(mood, label) {
    if (mood === "armed" && armHands) {
      syncPresenceState();
      return;
    }
    syncPresenceState();
    if (presenceStateEl && label) presenceStateEl.textContent = label;
  }

  async function stopVoicePlayback() {
    try {
      const res = await apiJson("/api/voice/studio/stop", { method: "POST", headers: apiHeaders(true), body: "{}" });
      if (res.authFailed) return;
      isSpeakingLocal = false;
      if (lastPulse && lastPulse.voice) lastPulse.voice.speaking = false;
      syncPresenceState();
      playSfx("cut");
      popSfxWord("STOP!", "crimson");
      if (res.ok) showBanner("Speech stopped.", false);
    } catch (_e) {
      showBanner("Could not stop speech playback.", true);
    }
  }

  function handleCoreClick() {
    const state = computePresenceState();
    triggerCoreHop();
    triggerWink(520);
    if (state === "speaking") {
      stopVoicePlayback();
      return;
    }
    if (state === "armed") {
      playSfx("alert");
      popSfxWord("LOCKED!", "crimson");
      if (input) input.focus();
      return;
    }
    if ((state === "idle" || state === "alert" || state === "training") && listenBtn && !listenBtn.disabled) {
      playSfx("select");
      popSfxWord("HEARING!", "");
      listenOnce();
      return;
    }
    playSfx("click");
    const word = PLAYFUL_SFX_WORDS[clickCycleIdx % PLAYFUL_SFX_WORDS.length];
    clickCycleIdx += 1;
    popSfxWord(word, "mint");
    if (input) input.focus();
  }

  for (const coreEl of [presenceOrb, presenceMiniDial].filter(Boolean)) {
    coreEl.addEventListener("click", handleCoreClick);
    coreEl.addEventListener("mouseenter", () => { coreHovered = true; syncPresenceState(); });
    coreEl.addEventListener("mouseleave", () => { coreHovered = false; syncPresenceState(); });
    coreEl.addEventListener("focus", () => { coreFocused = true; syncPresenceState(); });
    coreEl.addEventListener("blur", () => { coreFocused = false; syncPresenceState(); });
  }

  // Interactive Mood / Expression Playground Strip
  if (moodWaveBtn) {
    moodWaveBtn.addEventListener("click", () => {
      triggerCoreHop();
      triggerWink(720);
      playSfx("confirm");
      popSfxWord("HI!", "mint");
      const facts = [];
      const dm = (lastPulse && lastPulse.daemon) || {};
      const tr = (lastPulse && lastPulse.training) || {};
      const env = dm.env || {};
      if (typeof dm.cycles === "number") facts.push(`Still running cleanly after ${fmtNum.format(dm.cycles)} daemon cycles.`);
      if (typeof env.ram_free_mb === "number") facts.push(`Host has ${fmtNum.format(Math.round(env.ram_free_mb))} MB RAM free right now.`);
      if (tr.latest && typeof tr.latest.treatment_rate === "number") {
        facts.push(`Latest self-training hit ${Math.round(tr.latest.treatment_rate * 100)}% (${tr.promoted_runs || 0} promoted).`);
      }
      facts.push(`Local time is ${timeFmt.format(new Date())}. Ready when you are.`);
      const line = facts[clickCycleIdx % facts.length];
      clickCycleIdx += 1;
      lastRouteWhisper = line;
      setWhisperText(line);
      if (presenceStateEl && computePresenceState() === "idle") {
        presenceStateEl.textContent = line;
      }
    });
  }

  if (moodVoiceBtn) {
    moodVoiceBtn.addEventListener("click", async () => {
      const state = computePresenceState();
      if (state === "speaking") {
        stopVoicePlayback();
        return;
      }
      moodVoiceBtn.disabled = true;
      isSpeakingLocal = true;
      syncPresenceState();
      playSfx("select");
      popSfxWord("SPEAK!", "mint");
      try {
        const slug = (lastPulse && lastPulse.voice && lastPulse.voice.active_slug) || "";
        const line = "ELORA standing by. Voice link verified.";
        if (slug) {
          const rr = await apiJson("/api/voice/studio/render", {
            method: "POST",
            headers: apiHeaders(true),
            body: JSON.stringify({ slug, text: line, play: true }),
          });
          if (rr.authFailed) return;
          if (!rr.ok) showBanner(`Voice test failed: ${rr.data.error_code || rr.status}`, true);
        } else {
          speakText(line);
        }
      } catch (_e) {
        showBanner("Voice test failed.", true);
      } finally {
        moodVoiceBtn.disabled = false;
        isSpeakingLocal = false;
        syncPresenceState();
      }
    });
  }

  if (moodSfxBtn) {
    moodSfxBtn.addEventListener("click", () => {
      sfxEnabled = !sfxEnabled;
      moodSfxBtn.setAttribute("aria-pressed", String(sfxEnabled));
      moodSfxBtn.textContent = sfxEnabled ? "SFX on" : "SFX off";
      if (sfxEnabled) {
        playSfx("confirm");
        popSfxWord("SFX ON!", "mint");
      } else {
        popSfxWord("MUTE", "");
      }
    });
  }

  if (whisperApprovalsLink) {
    whisperApprovalsLink.addEventListener("click", () => switchView("shipyard"));
  }

  // Close Controls popover on Escape or outside click
  if (controlsPopover) {
    document.addEventListener("click", (e) => {
      if (controlsPopover.open && !controlsPopover.contains(e.target)) {
        controlsPopover.open = false;
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && controlsPopover.open) {
        controlsPopover.open = false;
      }
    });
  }

  function schedulePulse(delayOverride) {
    clearTimeout(pulseTimer);
    pulseTimer = null;
    if (document.hidden || stopped) return;
    let delay = 12000;
    if (typeof delayOverride === "number") {
      delay = delayOverride;
    } else if (pulseFailCount > 0) {
      delay = Math.min(60000, 4000 * Math.pow(2, pulseFailCount - 1));
    } else {
      const state = computePresenceState();
      const dm = (lastPulse && lastPulse.daemon) || {};
      const qRunning = dm.queue && Number(dm.queue.running || 0) > 0;
      const isActive = state === "speaking" || state === "thinking" || state === "training" || state === "listening" || qRunning;
      delay = isActive ? 4000 : 12000;
    }
    pulseTimer = setTimeout(() => refreshVitals(), delay);
  }

  function applyPulseToLedger(d) {
    const dm = d.daemon || {};
    const tr = d.training || {};
    const wk = d.wake || {};
    const vc = d.voice || {};
    const env = dm.env || {};

    if (typeof dm.cycles === "number") {
      if (lastDaemonCycles !== null && dm.cycles > lastDaemonCycles) pingStatusDot();
      lastDaemonCycles = dm.cycles;
    }

    setVitalText(vitalAutonomy, dm.alive ? `PID ${dm.pid}` : "Offline");
    if (vitalAutonomyNote) {
      vitalAutonomyNote.textContent = dm.alive
        ? `${fmtNum.format(dm.cycles || 0)} cycles, ${dm.age_s ?? "?"}s ago`
        : "Start daemon to run autonomously";
    }

    const runs = Number(tr.runs || 0);
    const promoted = Number(tr.promoted_runs || 0);
    const latest = tr.latest || null;
    if (tr.running) {
      setVitalText(vitalTraining, "Training");
      if (vitalTrainingNote) vitalTrainingNote.textContent = "A/B cycle running";
    } else if (latest && typeof latest.baseline_rate === "number" && typeof latest.treatment_rate === "number") {
      const bPct = Math.round(latest.baseline_rate * 100);
      const tPct = Math.round(latest.treatment_rate * 100);
      const deltaPct = Math.round((typeof latest.delta === "number" ? latest.delta : latest.treatment_rate - latest.baseline_rate) * 100);
      setVitalText(vitalTraining, `${bPct}% → ${tPct}%`);
      if (vitalTrainingNote) {
        vitalTrainingNote.textContent = `${deltaPct >= 0 ? "+" : ""}${deltaPct}%, ${promoted} of ${runs} promoted`;
      }
    } else {
      setVitalText(vitalTraining, runs > 0 ? `${runs} run${runs === 1 ? "" : "s"}` : "0 runs");
      if (vitalTrainingNote) vitalTrainingNote.textContent = "Waiting for first training cycle";
    }

    setVitalText(vitalVoice, vc.speaking ? "Speaking" : (vc.active_name || "Default"));
    if (vitalVoiceNote) {
      const engLabel = vc.engine || "sapi-dsp";
      const wakePart = wk.listening ? ", wake on" : "";
      vitalVoiceNote.textContent = `${engLabel}, auto ${vc.auto_enabled ? "on" : "off"}${wakePart}`;
    }

    if (typeof env.ram_free_mb === "number") {
      setVitalText(vitalBody, `${fmtNum.format(Math.round(env.ram_free_mb))} MB free`);
      if (vitalBodyNote) {
        const total = typeof env.ram_total_mb === "number" && env.ram_total_mb > 0 ? `of ${fmtNum.format(Math.round(env.ram_total_mb))} MB` : "";
        const cFree = typeof env.c_free_gb === "number" ? `C: ${env.c_free_gb} GB` : "";
        vitalBodyNote.textContent = [total, cFree].filter(Boolean).join(", ") || "Host memory";
      }
    } else {
      setVitalText(vitalBody, "—");
      if (vitalBodyNote) vitalBodyNote.textContent = "Host memory unavailable";
    }
  }

  async function refreshVitals() {
    if (document.hidden || stopped) return;
    try {
      const res = await apiJson("/api/pulse", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed) {
        pulseOk = false;
        pulseFailCount += 1;
        syncPresenceState();
        return;
      }
      if (!res.ok) {
        pulseOk = false;
        pulseFailCount += 1;
        syncPresenceState();
        schedulePulse();
        return;
      }
      const prevPromoted = lastPulse && lastPulse.training ? Number(lastPulse.training.promoted_runs || 0) : null;
      lastPulse = res.data;
      pulseOk = true;
      pulseFailCount = 0;
      if (prevPromoted !== null && res.data.training && Number(res.data.training.promoted_runs || 0) > prevPromoted && presenceOrb) {
        presenceOrb.classList.add("is-promoted");
        setTimeout(() => presenceOrb.classList.remove("is-promoted"), 320);
      }
      applyPulseToLedger(res.data);
      syncPresenceState();
    } catch (_e) {
      pulseOk = false;
      pulseFailCount += 1;
      syncPresenceState();
    }
    schedulePulse();
  }

  document.addEventListener("visibilitychange", () => {
    document.body.classList.toggle("is-page-hidden", document.hidden);
    if (document.hidden) {
      clearTimeout(pulseTimer);
      pulseTimer = null;
      clearTimeout(blinkTimer);
      blinkTimer = null;
      if (gazeRafId) {
        cancelAnimationFrame(gazeRafId);
        gazeRafId = 0;
      }
    } else {
      refreshVitals();
      scheduleNextBlink();
      kickGaze();
    }
  });
  document.body.classList.toggle("is-page-hidden", document.hidden);

  if (armHands) {
    armHands.addEventListener("change", () => {
      syncPresenceState();
    });
  }

  // Voice Studio & Autonomous Self-Training Lab
  const vsEnginesNote = document.getElementById("vs-engines-note");
  const vsAutoToggle = document.getElementById("vs-auto-toggle");
  const vsStopBtn = document.getElementById("vs-stop-btn");
  const voskTestBtn = document.getElementById("vosk-test-btn");
  const micLevelTextEl = document.getElementById("mic-level-text");
  const vsProfilesList = document.getElementById("vs-profiles-list");
  const vsCreateForm = document.getElementById("vs-create-form");
  const vsNameInput = document.getElementById("vs-name-input");
  const vsEngineSelect = document.getElementById("vs-engine-select");
  const vsKokoroVoiceField = document.getElementById("vs-kokoro-voice-field");
  const vsKokoroVoiceSelect = document.getElementById("vs-kokoro-voice-select");
  const vsEdgeVoiceField = document.getElementById("vs-edge-voice-field");
  const vsEdgeVoiceSelect = document.getElementById("vs-edge-voice-select");
  const vsPitchRange = document.getElementById("vs-pitch-range");
  const vsPitchVal = document.getElementById("vs-pitch-val");
  const vsWarmthRange = document.getElementById("vs-warmth-range");
  const vsWarmthVal = document.getElementById("vs-warmth-val");
  const vsPresenceRange = document.getElementById("vs-presence-range");
  const vsPresenceVal = document.getElementById("vs-presence-val");
  const vsRateRange = document.getElementById("vs-rate-range");
  const vsRateVal = document.getElementById("vs-rate-val");

  function syncVsEngineFields() {
    if (!vsEngineSelect) return;
    if (vsKokoroVoiceField) vsKokoroVoiceField.classList.toggle("is-hidden", vsEngineSelect.value !== "kokoro");
    if (vsEdgeVoiceField) vsEdgeVoiceField.classList.toggle("is-hidden", vsEngineSelect.value !== "edge-tts");
  }
  if (vsEngineSelect) {
    vsEngineSelect.addEventListener("change", syncVsEngineFields);
    syncVsEngineFields();
  }
  if (vsStopBtn) {
    vsStopBtn.addEventListener("click", stopVoicePlayback);
  }

  function bytesToBase64(bytes) {
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  async function recordAndTranscribeOffline() {
    if (!voskTestBtn) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      showBanner("Browser microphone recording is unavailable here.", true);
      return;
    }
    voskTestBtn.disabled = true;
    const origLabel = voskTestBtn.textContent;
    voskTestBtn.textContent = "Recording 4.5s…";
    isListeningLocal = true;
    syncPresenceState();
    if (micLevelTextEl) micLevelTextEl.textContent = "Recording 4.5s for 100% offline Vosk transcription…";
    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
          ? "audio/webm"
          : "";
      const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      const chunks = [];
      const done = new Promise((resolve, reject) => {
        rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
        rec.onerror = (ev) => reject(ev.error || new Error("record_error"));
        rec.onstop = () => resolve();
      });
      rec.start();
      await new Promise((r) => setTimeout(r, 4500));
      if (rec.state !== "inactive") rec.stop();
      await done;
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      if (blob.size < 100) {
        showBanner("Captured audio was empty — check mic mute.", true);
        if (micLevelTextEl) micLevelTextEl.textContent = "Captured audio was empty. Check headset mute.";
        return;
      }
      voskTestBtn.textContent = "Transcribing…";
      const buf = new Uint8Array(await blob.arrayBuffer());
      const ext = (blob.type || "").includes("ogg") ? "ogg" : "webm";
      const res = await apiJson("/api/voice/transcribe", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ audio_b64: bytesToBase64(buf), ext }),
      });
      if (res.authFailed) return;
      if (res.ok && res.data.text) {
        if (micLevelTextEl) micLevelTextEl.textContent = `Vosk (offline) heard: "${res.data.text}"`;
        showBanner(`Offline STT heard: ${res.data.text}`, false);
      } else if (res.ok) {
        if (micLevelTextEl) micLevelTextEl.textContent = "Vosk (offline) heard silence — try speaking closer to the mic.";
        showBanner("Offline STT heard no clear speech.", false);
      } else {
        const msg = res.data.error_code || res.status;
        if (micLevelTextEl) micLevelTextEl.textContent = `Offline STT failed (${msg}).`;
        showBanner(`Offline STT failed: ${msg}`, true);
      }
    } catch (_e) {
      if (micLevelTextEl) micLevelTextEl.textContent = "Microphone access denied or unavailable.";
      showBanner("Offline STT: microphone permission denied or unavailable.", true);
    } finally {
      if (stream) stream.getTracks().forEach((t) => t.stop());
      voskTestBtn.textContent = origLabel;
      voskTestBtn.disabled = false;
      isListeningLocal = false;
      syncPresenceState();
    }
  }
  if (voskTestBtn) {
    voskTestBtn.addEventListener("click", recordAndTranscribeOffline);
  }

  const trainingSummary = document.getElementById("training-summary");
  const trainingAutoToggle = document.getElementById("training-auto-toggle");
  const trainingRunBtn = document.getElementById("training-run-btn");
  const trainingBadges = document.getElementById("training-badges");
  const trainingWeaknesses = document.getElementById("training-weaknesses");
  const trainingHistory = document.getElementById("training-history");

  for (const [rng, lbl] of [[vsPitchRange, vsPitchVal], [vsWarmthRange, vsWarmthVal], [vsPresenceRange, vsPresenceVal], [vsRateRange, vsRateVal]]) {
    if (rng && lbl) rng.addEventListener("input", () => { lbl.textContent = rng.value; });
  }

  async function loadVoiceStudio() {
    if (!vsProfilesList) return;
    try {
      const res = await apiJson("/api/voice/studio", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed) return;
      if (!res.ok) {
        clearEl(vsProfilesList);
        const errP = document.createElement("p");
        errP.className = "muted-note";
        errP.textContent = `Could not load voice profiles (${res.data.error_code || res.status}).`;
        vsProfilesList.appendChild(errP);
        return;
      }
      const d = res.data;
      const eng = d.engines || {};
      if (vsEnginesNote) {
        const activeEng = [
          eng.kokoro ? "kokoro (offline 82M)" : null,
          eng.edge_tts ? "edge-tts" : null,
          eng.sapi ? "SAPI" : null,
          eng.ffmpeg_dsp ? "ffmpeg DSP" : null,
          eng.vosk_stt ? "vosk STT" : null,
          eng.piper ? "piper" : null,
        ].filter(Boolean).join(" + ") || "No local engine";
        vsEnginesNote.textContent = `Active synthesis stack: ${activeEng}`;
      }
      if (voskTestBtn) {
        voskTestBtn.disabled = !eng.vosk_stt;
        voskTestBtn.title = eng.vosk_stt
          ? "Record 4.5s via browser mic and transcribe 100% offline with Vosk"
          : "Vosk offline STT model not found on D:\\Models\\vosk";
      }
      if (vsEngineSelect) {
        const kokoroOpt = Array.from(vsEngineSelect.options).find((o) => o.value === "kokoro");
        if (kokoroOpt) {
          kokoroOpt.disabled = !eng.kokoro;
          kokoroOpt.textContent = eng.kokoro ? "kokoro (Offline Neural 82M)" : "kokoro (model missing)";
        }
        if (!eng.kokoro && vsEngineSelect.value === "kokoro") {
          vsEngineSelect.value = eng.edge_tts ? "edge-tts" : "sapi-dsp";
        }
        const edgeOpt = Array.from(vsEngineSelect.options).find((o) => o.value === "edge-tts");
        if (edgeOpt) {
          edgeOpt.disabled = !eng.edge_tts;
          edgeOpt.textContent = eng.edge_tts ? "edge-tts (Neural)" : "edge-tts (not installed)";
        }
        if (!eng.edge_tts && vsEngineSelect.value === "edge-tts") {
          vsEngineSelect.value = eng.kokoro ? "kokoro" : "sapi-dsp";
        }
        syncVsEngineFields();
      }
      if (vsAutoToggle) vsAutoToggle.checked = Boolean((d.autonomy || {}).enabled);
      clearEl(vsProfilesList);
      for (const p of d.profiles || []) {
        const isActive = p.slug === d.active;
        const row = document.createElement("div");
        row.className = `vs-profile-row${isActive ? " is-active" : ""}`;
        const meta = document.createElement("div");
        meta.className = "vs-profile-meta";
        const nm = document.createElement("div");
        nm.className = "vs-profile-name";
        nm.textContent = `${p.name}${isActive ? " (active)" : ""}`;
        const engBadge = document.createElement("span");
        engBadge.className = "vs-engine-badge";
        const engName = p.engine || "sapi-dsp";
        if (engName === "kokoro" && p.kokoro_voice) {
          engBadge.textContent = `kokoro · ${p.kokoro_voice}`;
        } else if (engName === "edge-tts" && p.edge_voice) {
          engBadge.textContent = `edge-tts · ${p.edge_voice}`;
        } else {
          engBadge.textContent = engName;
        }
        nm.appendChild(engBadge);
        const spec = document.createElement("div");
        spec.className = "vs-profile-spec";
        spec.textContent = `pitch ${p.pitch_semitones >= 0 ? "+" : ""}${p.pitch_semitones} st · warmth ${p.warmth_db} dB · presence ${p.presence_db} dB · rate ${p.rate}`;
        meta.appendChild(nm);
        meta.appendChild(spec);
        const acts = document.createElement("div");
        acts.className = "ops-row-actions";
        const testBtn = document.createElement("button");
        testBtn.type = "button";
        testBtn.className = "btn-quiet";
        testBtn.textContent = "Speak";
        testBtn.addEventListener("click", async () => {
          testBtn.disabled = true;
          isSpeakingLocal = true;
          syncPresenceState();
          try {
            const rr = await apiJson("/api/voice/studio/render", {
              method: "POST",
              headers: apiHeaders(true),
              body: JSON.stringify({ slug: p.slug, text: `I am ${p.name}. Autonomous voice synthesis online.`, play: true }),
            });
            if (rr.authFailed) return;
            showBanner(rr.ok ? `Spoke via ${p.name}${rr.data.dsp_applied ? " (ffmpeg DSP)" : ""}.` : `Voice render failed: ${rr.data.error_code || rr.status}`, !rr.ok);
          } finally {
            testBtn.disabled = false;
            isSpeakingLocal = false;
            syncPresenceState();
          }
        });
        acts.appendChild(testBtn);
        if (!isActive) {
          const useBtn = document.createElement("button");
          useBtn.type = "button";
          useBtn.className = "btn-subtle";
          useBtn.textContent = "Use";
          useBtn.addEventListener("click", async () => {
            try {
              const sr = await apiJson("/api/voice/studio/select", {
                method: "POST",
                headers: apiHeaders(true),
                body: JSON.stringify({ slug: p.slug }),
              });
              if (sr.authFailed) return;
              if (sr.ok) {
                showBanner(`Active voice: ${p.name}`, false);
                loadVoiceStudio();
              } else {
                showBanner(`Could not activate voice: ${sr.data.error_code || sr.status}`, true);
              }
            } catch (_e) {
              showBanner("Could not activate voice. Check server connection.", true);
            }
          });
          acts.appendChild(useBtn);
        }
        if ((d.profiles || []).length > 1) {
          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "btn-quiet";
          delBtn.textContent = "Delete";
          armConfirm(delBtn, "Delete", "Confirm?", async () => {
            try {
              const dr = await apiJson("/api/voice/studio/delete", {
                method: "POST",
                headers: apiHeaders(true),
                body: JSON.stringify({ slug: p.slug }),
              });
              if (dr.authFailed) return;
              if (dr.ok) {
                showBanner(`Deleted voice profile: ${p.name}`, false);
                loadVoiceStudio();
              } else {
                showBanner(`Could not delete voice: ${dr.data.error_code || dr.status}`, true);
              }
            } catch (_e) {
              showBanner("Could not delete voice. Check server connection.", true);
            }
          });
          acts.appendChild(delBtn);
        }
        row.appendChild(meta);
        row.appendChild(acts);
        vsProfilesList.appendChild(row);
      }
    } catch (_e) { console.warn("ELORA voice studio:", _e); }
  }

  if (vsAutoToggle) {
    vsAutoToggle.addEventListener("change", async () => {
      const want = Boolean(vsAutoToggle.checked);
      try {
        const res = await apiJson("/api/voice/studio/autonomy", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ enabled: want }),
        });
        if (res.authFailed) { vsAutoToggle.checked = !want; return; }
        if (res.ok) showBanner(want ? "Autonomous speech enabled (quiet hours 23:00–07:00)." : "Autonomous speech paused.", false);
        else { vsAutoToggle.checked = !want; showBanner(`Could not update autonomous speech: ${res.data.error_code || res.status}`, true); }
      } catch (_e) {
        vsAutoToggle.checked = !want;
        showBanner("Could not update autonomous speech. Check server connection.", true);
      }
    });
  }

  if (vsCreateForm && vsNameInput) {
    vsCreateForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = vsNameInput.value.trim();
      if (!name) return;
      try {
        const selectedEngine = vsEngineSelect ? vsEngineSelect.value : "sapi-dsp";
        const bodyObj = {
          name,
          engine: selectedEngine,
          base_voice: ttsVoiceSelect ? ttsVoiceSelect.value : "Microsoft Zira Desktop - English (United States)",
          pitch_semitones: vsPitchRange ? Number(vsPitchRange.value) : 0,
          warmth_db: vsWarmthRange ? Number(vsWarmthRange.value) : 0,
          presence_db: vsPresenceRange ? Number(vsPresenceRange.value) : 0,
          rate: vsRateRange ? Number(vsRateRange.value) : 0,
          activate: true,
        };
        if (selectedEngine === "kokoro" && vsKokoroVoiceSelect) {
          bodyObj.kokoro_voice = vsKokoroVoiceSelect.value;
        } else if (selectedEngine === "edge-tts" && vsEdgeVoiceSelect) {
          bodyObj.edge_voice = vsEdgeVoiceSelect.value;
        }
        const res = await apiJson("/api/voice/studio/save", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify(bodyObj),
        });
        if (res.authFailed) return;
        if (res.ok) {
          vsNameInput.value = "";
          showBanner(`Created & activated custom voice: ${name}`, false);
          loadVoiceStudio();
        } else {
          showBanner(`Could not save voice: ${res.data.error_code || res.status}`, true);
        }
      } catch (_e) {
        showBanner("Could not save voice. Check server connection.", true);
      }
    });
  }

  let trainingPollTimer = null;

  function scheduleTrainingPoll(running) {
    if (trainingPollTimer) {
      clearTimeout(trainingPollTimer);
      trainingPollTimer = null;
    }
    if (trainingRunBtn) {
      trainingRunBtn.disabled = Boolean(running);
      trainingRunBtn.textContent = running ? "Training…" : "Run training cycle";
    }
    if (running) {
      trainingPollTimer = setTimeout(() => loadTraining(true), 3000);
    }
  }

  async function loadTraining(fromPoll) {
    if (!trainingWeaknesses || !trainingHistory) return;
    try {
      const wasRunning = Boolean(trainingPollTimer) || Boolean(fromPoll);
      const res = await apiJson("/api/training", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed) return;
      if (!res.ok) {
        if (trainingSummary) trainingSummary.textContent = `Could not load training status (${res.data.error_code || res.status}).`;
        scheduleTrainingPoll(false);
        return;
      }
      const d = res.data;
      const cfg = d.config || {};
      const isRunning = Boolean(d.running);
      if (trainingAutoToggle) trainingAutoToggle.checked = Boolean(cfg.enabled);
      if (trainingSummary) {
        const errSuffix = !isRunning && d.last_error ? ` · last error: ${d.last_error}` : "";
        trainingSummary.textContent = isRunning
          ? "Running live A/B self-training cycle in the background…"
          : `${fmtNum.format(d.runs || 0)} training run(s) · ${fmtNum.format(d.promoted_runs || 0)} promoted · auto-train every ${Math.round((cfg.interval_s || 21600) / 3600)}h.${errSuffix}`;
      }
      if (wasRunning && !isRunning) {
        const latest = d.latest;
        if (d.last_error) {
          showBanner(`Training failed: ${d.last_error}`, true);
        } else if (latest) {
          showBanner(`Training done: baseline ${Math.round((latest.baseline_rate || 0) * 100)}% → treatment ${Math.round((latest.treatment_rate || 0) * 100)}% (${latest.promoted ? "promoted" : "not promoted"}).`, !latest.promoted);
        }
        refreshVitals();
        loadEvolution();
      }
      scheduleTrainingPoll(isRunning);
      if (trainingBadges) {
        clearEl(trainingBadges);
        const latest = d.latest;
        const defs = [
          [isRunning ? "Cycle: RUNNING" : (cfg.enabled ? "Auto-train: ON" : "Auto-train: OFF"), isRunning ? "state-cool" : (cfg.enabled ? "state-live" : "state-off")],
          [latest ? `Latest delta: ${latest.delta >= 0 ? "+" : ""}${Math.round(latest.delta * 100)}%` : "Latest delta: none", latest && latest.delta > 0 ? "state-live" : "state-cool"],
        ];
        for (const [label, cls] of defs) {
          const b = document.createElement("span");
          b.className = `state-badge ${cls}`;
          b.textContent = label;
          trainingBadges.appendChild(b);
        }
      }
      clearEl(trainingWeaknesses);
      const weak = d.weaknesses || {};
      const items = [
        ...(weak.weak_origins || []).map((w) => ({ head: `origin · ${w.origin} (${w.failures} fail)`, body: w.sample_error || w.sample_title || "Recurring failure" })),
        ...(weak.degraded_routes || []).map((r) => ({ head: `route · ${r.route} (${Math.round(r.ok_rate * 100)}% ok)`, body: `${r.calls} recent calls` })),
      ];
      if (items.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No weak origins or degraded routes detected.";
        trainingWeaknesses.appendChild(p);
      } else {
        for (const it of items.slice(0, 6)) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          top.textContent = it.head;
          const body = document.createElement("div");
          body.className = "ops-row-title";
          body.textContent = it.body;
          row.appendChild(top);
          row.appendChild(body);
          trainingWeaknesses.appendChild(row);
        }
      }
      clearEl(trainingHistory);
      const hist = d.history || [];
      if (hist.length === 0) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.textContent = "No training runs yet — press Run training cycle to measure A/B learning gain.";
        trainingHistory.appendChild(p);
      } else {
        for (const h of hist.slice(0, 6)) {
          const row = document.createElement("div");
          row.className = "ops-row";
          const top = document.createElement("div");
          top.className = "ops-row-top";
          top.textContent = `${timeFmt.format(new Date((h.ts || 0) * 1000))} · ${h.promoted ? "PROMOTED" : "REJECTED"}`;
          const body = document.createElement("div");
          body.className = "ops-row-title";
          body.textContent = `Baseline ${Math.round((h.baseline_rate || 0) * 100)}% → Treatment ${Math.round((h.treatment_rate || 0) * 100)}% (delta ${h.delta >= 0 ? "+" : ""}${Math.round((h.delta || 0) * 100)}%)`;
          row.appendChild(top);
          row.appendChild(body);
          trainingHistory.appendChild(row);
        }
      }
    } catch (_e) { console.warn("ELORA training load:", _e); }
  }

  if (trainingAutoToggle) {
    trainingAutoToggle.addEventListener("change", async () => {
      const want = Boolean(trainingAutoToggle.checked);
      try {
        const res = await apiJson("/api/training/toggle", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ enabled: want }),
        });
        if (res.authFailed) { trainingAutoToggle.checked = !want; return; }
        if (res.ok) {
          showBanner(want ? "Autonomous self-training enabled (daemon will run periodic A/B cycles)." : "Autonomous self-training paused.", false);
          loadTraining();
        } else {
          trainingAutoToggle.checked = !want;
          showBanner(`Could not update auto-train: ${res.data.error_code || res.status}`, true);
        }
      } catch (_e) {
        trainingAutoToggle.checked = !want;
        showBanner("Could not update auto-train. Check server connection.", true);
      }
    });
  }

  if (trainingRunBtn) {
    trainingRunBtn.addEventListener("click", async () => {
      trainingRunBtn.disabled = true;
      trainingRunBtn.textContent = "Training…";
      showBanner("Started live A/B self-training cycle in the background…", false);
      try {
        const res = await apiJson("/api/training/run", {
          method: "POST",
          headers: apiHeaders(true),
          body: "{}",
        });
        if (res.authFailed) {
          scheduleTrainingPoll(false);
          return;
        }
        if (res.ok || res.status === 409) {
          if (res.status === 409) {
            showBanner("A self-training cycle is already running — polling for completion.", false);
          }
          scheduleTrainingPoll(true);
          loadTraining(true);
        } else {
          showBanner(`Training failed to start: ${res.data.error_code || res.status}`, true);
          scheduleTrainingPoll(false);
        }
      } catch (_e) {
        showBanner("Training request failed. Check server connection.", true);
        scheduleTrainingPoll(false);
      }
    });
  }

  // Real multi-point SVG evolution charts (System & Mind only, strict createElementNS)
  const SVG_NS = "http://www.w3.org/2000/svg";
  const evoRamChart = document.getElementById("evo-ram-chart");
  const evoEpisodesChart = document.getElementById("evo-episodes-chart");
  const evoTrainingChart = document.getElementById("evo-training-chart");
  const evoLedgerChart = document.getElementById("evo-ledger-chart");
  const evoLedgerSummary = document.getElementById("evo-ledger-summary");

  function svgEl(tag, attrs) {
    const el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    }
    return el;
  }

  function renderMetaRow(parent, leftText, rightText) {
    const meta = document.createElement("div");
    meta.className = "evo-meta-row";
    const l = document.createElement("span");
    l.textContent = leftText;
    const r = document.createElement("span");
    r.textContent = rightText;
    meta.appendChild(l);
    meta.appendChild(r);
    parent.appendChild(meta);
  }

  function renderRamChart(perc) {
    if (!evoRamChart) return;
    clearEl(evoRamChart);
    const pts = (perc && Array.isArray(perc.ram_series)) ? perc.ram_series : [];
    if (pts.length < 2) {
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = pts.length === 1 ? `Latest: ${Math.round(pts[0].ram_free_mb)} MB free` : "No perception samples yet.";
      evoRamChart.appendChild(p);
      return;
    }
    const vals = pts.map((p) => Number(p.ram_free_mb || 0));
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = Math.max(10, maxV - minV);
    const W = 240;
    const H = 80;
    const padY = 6;
    const svg = svgEl("svg", { class: "evo-chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "RAM headroom curve" });
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: H - padY, x2: W, y2: H - padY }));
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: padY, x2: W, y2: padY }));
    const coords = vals.map((v, i) => {
      const x = (i / (vals.length - 1)) * W;
      const y = padY + (1 - (v - minV) / span) * (H - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const areaD = `M0,${H - padY} L${coords.join(" L")} L${W},${H - padY} Z`;
    svg.appendChild(svgEl("path", { class: "evo-area-accent", d: areaD }));
    svg.appendChild(svgEl("polyline", { class: "evo-line-accent", points: coords.join(" ") }));
    evoRamChart.appendChild(svg);
    renderMetaRow(evoRamChart, `min ${Math.round(minV)} MB`, `max ${Math.round(maxV)} MB (${pts.length} pts)`);
  }

  function renderEpisodesChart(ep) {
    if (!evoEpisodesChart) return;
    clearEl(evoEpisodesChart);
    const buckets = (ep && Array.isArray(ep.buckets)) ? ep.buckets : [];
    const totals = (ep && ep.totals) || { total: 0, done: 0, failed: 0 };
    if (!buckets.length) {
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = "No episode buckets logged yet.";
      evoEpisodesChart.appendChild(p);
      return;
    }
    const maxTot = Math.max(1, ...buckets.map((b) => Number(b.done || 0) + Number(b.failed || 0)));
    const W = 240;
    const H = 80;
    const padY = 6;
    const svg = svgEl("svg", { class: "evo-chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Episode outcomes over time" });
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: H - padY, x2: W, y2: H - padY }));
    const step = W / buckets.length;
    const bw = Math.max(2, step - 2);
    buckets.forEach((b, i) => {
      const x = i * step + 1;
      const doneH = ((Number(b.done || 0)) / maxTot) * (H - padY * 2);
      const failH = ((Number(b.failed || 0)) / maxTot) * (H - padY * 2);
      if (doneH > 0) {
        svg.appendChild(svgEl("rect", { class: "evo-bar-ok", x: x.toFixed(1), y: (H - padY - doneH).toFixed(1), width: bw.toFixed(1), height: doneH.toFixed(1), rx: 1 }));
      }
      if (failH > 0) {
        svg.appendChild(svgEl("rect", { class: "evo-bar-err", x: x.toFixed(1), y: (H - padY - doneH - failH).toFixed(1), width: bw.toFixed(1), height: failH.toFixed(1), rx: 1 }));
      }
    });
    evoEpisodesChart.appendChild(svg);
    renderMetaRow(evoEpisodesChart, `${totals.done || 0} done`, `${totals.failed || 0} failed`);
  }

  function renderTrainingChart(tr) {
    if (!evoTrainingChart) return;
    clearEl(evoTrainingChart);
    const runs = Number((tr && tr.runs) || 0);
    const latest = tr && tr.latest;
    const series = (tr && Array.isArray(tr.series)) ? tr.series : [];
    if (runs < 3 || series.length < 3) {
      const p = document.createElement("p");
      p.className = "muted-note";
      if (latest && typeof latest.baseline_rate === "number" && typeof latest.treatment_rate === "number") {
        const b = Math.round(latest.baseline_rate * 100);
        const t = Math.round(latest.treatment_rate * 100);
        const d = Math.round((latest.delta || (latest.treatment_rate - latest.baseline_rate)) * 100);
        p.textContent = `${b}% -> ${t}% (${d >= 0 ? "+" : ""}${d}%). Chart unlocks at 3+ runs (${runs}/3).`;
      } else {
        p.textContent = `No training cycles yet. Chart unlocks at 3+ runs (${runs}/3).`;
      }
      evoTrainingChart.appendChild(p);
      return;
    }
    const W = 240;
    const H = 80;
    const padY = 6;
    const svg = svgEl("svg", { class: "evo-chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Self-training baseline vs treatment rate" });
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: H - padY, x2: W, y2: H - padY }));
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: H / 2, x2: W, y2: H / 2 }));
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: padY, x2: W, y2: padY }));
    const toPts = (key) => series.map((s, i) => {
      const x = (i / (series.length - 1)) * W;
      const v = Math.max(0, Math.min(1, Number(s[key] || 0)));
      const y = padY + (1 - v) * (H - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ");
    svg.appendChild(svgEl("polyline", { class: "evo-line-warn", points: toPts("baseline_rate") }));
    svg.appendChild(svgEl("polyline", { class: "evo-line-accent", points: toPts("treatment_rate") }));
    evoTrainingChart.appendChild(svg);
    renderMetaRow(evoTrainingChart, `${runs} runs`, `${tr.promoted_runs || 0} promoted`);
  }

  function renderLedgerChart(led) {
    if (!evoLedgerChart) return;
    clearEl(evoLedgerChart);
    const pts = (led && Array.isArray(led.latency_points)) ? led.latency_points : [];
    const totals = (led && led.totals) || {};
    if (evoLedgerSummary) {
      if (totals.total) {
        const okPct = typeof totals.ok_rate === "number" ? `${Math.round(totals.ok_rate * 100)}% ok` : "—";
        const avg = typeof totals.avg_ms === "number" ? `${(totals.avg_ms / 1000).toFixed(2)}s avg` : "—";
        evoLedgerSummary.textContent = `${totals.total} recent calls, ${okPct}, ${avg}.`;
      } else {
        evoLedgerSummary.textContent = "Latency and success rate from the live route ledger.";
      }
    }
    if (pts.length < 2) {
      const p = document.createElement("p");
      p.className = "muted-note";
      p.textContent = "Not enough route latency samples yet.";
      evoLedgerChart.appendChild(p);
      return;
    }
    const vals = pts.map((p) => Number(p.latency_ms || 0));
    const maxV = Math.max(500, ...vals);
    const W = 560;
    const H = 84;
    const padY = 6;
    const svg = svgEl("svg", { class: "evo-chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Route latency history" });
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: H - padY, x2: W, y2: H - padY }));
    svg.appendChild(svgEl("line", { class: "evo-grid-line", x1: 0, y1: padY, x2: W, y2: padY }));
    const coords = vals.map((v, i) => {
      const x = (i / (vals.length - 1)) * W;
      const y = padY + (1 - v / maxV) * (H - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    svg.appendChild(svgEl("polyline", { class: "evo-line-chalk", points: coords.join(" ") }));
    pts.forEach((p, i) => {
      const x = (i / (pts.length - 1)) * W;
      const y = padY + (1 - Number(p.latency_ms || 0) / maxV) * (H - padY * 2);
      if (p.outcome !== "ok") {
        svg.appendChild(svgEl("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 2.6, class: "evo-bar-err" }));
      }
    });
    evoLedgerChart.appendChild(svg);
    renderMetaRow(evoLedgerChart, `${pts.length} recent calls`, `peak ${(maxV / 1000).toFixed(2)}s`);
  }

  async function loadEvolution() {
    if (!evoRamChart && !evoEpisodesChart && !evoTrainingChart && !evoLedgerChart) return;
    try {
      const res = await apiJson("/api/evolution", { method: "GET", headers: apiHeaders(false) });
      if (res.authFailed || !res.ok) return;
      const d = res.data || {};
      renderRamChart(d.perception);
      renderEpisodesChart(d.episodes);
      renderTrainingChart(d.training);
      renderLedgerChart(d.ledger);
    } catch (_e) {
      console.warn("ELORA evolution load:", _e);
    }
  }

  const initialHash = (window.location.hash || "").replace(/^#/, "");
  if (initialHash && views[initialHash]) switchView(initialHash);
  loadProject();
  loadDaemonPause();
  populateTtsVoices();
  refreshVitals();
  loadVoiceStudio();
  loadTraining();
  loadEvolution();
})();
