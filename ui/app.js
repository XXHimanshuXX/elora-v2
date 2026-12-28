(() => {
  "use strict";

  const tokenMeta = document.querySelector('meta[name="elora-token"]');
  const token = tokenMeta ? tokenMeta.content : "";

  const coreDot = document.getElementById("core-dot");
  const statusPill = document.getElementById("status-pill");
  const globalBanner = document.getElementById("global-banner");
  const stopServerBtn = document.getElementById("stop-server-btn");
  const deckShell = document.querySelector(".deck-shell");
  const historyToggleBtn = document.getElementById("history-toggle-btn");
  const historyNewBtn = document.getElementById("history-new-btn");
  const historyList = document.getElementById("history-list");
  const armChip = document.querySelector(".arm-chip");
  const viewTabs = Array.from(document.querySelectorAll(".view-tab"));
  const views = {
    deck: document.getElementById("view-deck"),
    hands: document.getElementById("view-hands"),
    brain: document.getElementById("view-brain"),
    machine: document.getElementById("view-machine"),
  };

  // Deck controls
  const laneSelect = document.getElementById("lane-select");
  const targetSelect = document.getElementById("target-select");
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
  const procsBody = document.getElementById("procs-body");
  const portsBody = document.getElementById("ports-body");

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

  function showBanner(msg, isErr) {
    if (!globalBanner) return;
    globalBanner.textContent = msg;
    globalBanner.classList.remove("is-hidden");
    globalBanner.classList.toggle("is-err", Boolean(isErr));
    clearTimeout(bannerTimer);
    if (!isErr) {
      bannerTimer = setTimeout(() => {
        globalBanner.classList.add("is-hidden");
      }, 4500);
    }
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
      const resp = await fetch("/api/sessions", { method: "GET", headers: apiHeaders(false) });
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
        archBtn.textContent = "×";
        archBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          archiveSession(s.id);
        });
        row.appendChild(openBtn);
        row.appendChild(archBtn);
        historyList.appendChild(row);
      }
    } catch (_err) {
      // ignore transient error
    }
  }

  async function openSession(sid) {
    if (busy || stopped) return;
    try {
      const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}`, { method: "GET", headers: apiHeaders(false) });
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
      traceText.textContent = `Loaded saved chat (${(sess.messages || []).length / 2} turns)`;
      loadSessions();
    } catch (_err) {
      showBanner("Failed to open saved chat.", true);
    }
  }

  async function archiveSession(sid) {
    try {
      const resp = await fetch("/api/sessions/archive", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ session_id: sid }),
      });
      if (handleAuthStatus(resp.status)) return;
      if (sid === sessionId) {
        sessionId = "";
        clearEl(messagesEl);
        syncHero();
      }
      loadSessions();
      showBanner("Chat moved to archive (D:\\Archive\\elora-v2\\chats).", false);
    } catch (_err) {
      showBanner("Failed to archive chat.", true);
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

  function switchView(name) {
    if (!views[name]) return;
    for (const tab of viewTabs) {
      tab.classList.toggle("is-active", tab.dataset.view === name);
    }
    for (const [k, el] of Object.entries(views)) {
      el.classList.toggle("is-active", k === name);
    }
    if (name === "brain") renderBrain();
    if (name === "machine") loadObservatory();
    if (name === "hands") loadWindows();
  }

  function syncHero() {
    heroEl.classList.toggle("is-hidden", messagesEl.children.length > 0);
  }

  function logAction(text) {
    const stamp = new Date().toLocaleTimeString([], { hour12: false });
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

  // Safe DOM-only inline markdown formatter (**bold**, `code`)
  function appendInline(parent, text) {
    const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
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
          }).catch(() => {});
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
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) {
            listEl = null;
            continue;
          }
          if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
            if (!listEl) {
              listEl = document.createElement("ul");
              root.appendChild(listEl);
            }
            const li = document.createElement("li");
            appendInline(li, trimmed.slice(2));
            listEl.appendChild(li);
          } else {
            listEl = null;
            const p = document.createElement("p");
            appendInline(p, line);
            root.appendChild(p);
          }
        }
      }
    }
    return root;
  }

  function appendMessage(role, text, meta) {
    const card = document.createElement("div");
    card.className = `msg msg-${role}`;
    if (meta) {
      const m = document.createElement("span");
      m.className = "msg-meta";
      m.textContent = meta;
      card.appendChild(m);
    }
    if (role === "assistant") {
      card.appendChild(renderMarkdownSafe(text));
    } else {
      const body = document.createElement("div");
      body.textContent = text;
      card.appendChild(body);
    }
    messagesEl.appendChild(card);
    syncHero();
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  async function refreshStatus() {
    try {
      const resp = await fetch("/api/status", { method: "GET", headers: apiHeaders(false) });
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
    let live = 0;
    let total = 0;
    for (const [lane, targets] of Object.entries(statusLanes)) {
      for (const t of targets || []) {
        total += 1;
        if (t.enabled) live += 1;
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

        card.appendChild(top);
        card.appendChild(prov);
        card.appendChild(slug);
        card.addEventListener("click", () => {
          laneSelect.value = lane;
          populateTargets(lane, `${t.provider}:${t.model}`);
          switchView("deck");
          input.focus();
        });
        brainGrid.appendChild(card);
      }
    }
    brainSummary.textContent = `${live} live / ${total} configured models — click any live card to pin it in Deck.`;
  }

  async function sendMessage(text) {
    if (busy || stopped) return;
    busy = true;
    sendBtn.disabled = true;
    const started = performance.now();
    thinkingEl.classList.remove("is-hidden");
    thinkingLabel.textContent = targetSelect.value ? `Calling ${targetSelect.value}… 0.0s` : `Routing ${laneSelect.value}… 0.0s`;
    routeTimer = setInterval(() => {
      const s = ((performance.now() - started) / 1000).toFixed(1);
      thinkingLabel.textContent = targetSelect.value ? `Calling ${targetSelect.value}… ${s}s` : `Routing ${laneSelect.value}… ${s}s`;
    }, 100);

    appendMessage("user", text, noMemoryBox.checked ? "You · Stealth" : "You");
    setStatus("Routing…", "warn");

    try {
      const payload = {
        message: text,
        lane: laneSelect.value,
        no_memory: Boolean(noMemoryBox.checked),
      };
      if (sessionId && !noMemoryBox.checked) payload.session_id = sessionId;
      if (targetSelect.value) {
        payload.target = targetSelect.value;
        payload.pin_target = true;
      }

      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify(payload),
      });
      if (handleAuthStatus(resp.status)) return;
      const data = await resp.json();
      if (data.session_id && !noMemoryBox.checked) sessionId = data.session_id;

      const fb = Array.isArray(data.fallback_from) ? data.fallback_from : [];
      const prov = data.provider || "none";
      const mod = data.model || "none";
      const lat = typeof data.latency_ms === "number" ? `${data.latency_ms}ms` : "-";
      const chain = fb.length > 0 ? `${fb.join(" → ")} ⟶ ${prov}:${mod} (${lat})` : `${prov}:${mod} (${lat})`;

      if (data.ok) {
        traceText.textContent = chain;
        setStatus(`${prov} · ${lat}`, fb.length > 0 ? "warn" : "ok");
        appendMessage("assistant", data.text || "", `${prov} · ${mod} · ${lat}`);
        if (!noMemoryBox.checked) loadSessions();
      } else {
        const err = data.error_code || data.outcome || `http_${resp.status}`;
        traceText.textContent = `${chain} · ${err}`;
        setStatus(err, "err");
        appendMessage("system", `Request failed: ${err}`, chain);
      }
    } catch (_err) {
      traceText.textContent = "Network error communicating with server";
      setStatus("Error", "err");
      appendMessage("system", "Network error communicating with ELORA server.", "");
    } finally {
      clearInterval(routeTimer);
      routeTimer = null;
      busy = false;
      thinkingEl.classList.add("is-hidden");
      if (!stopped) {
        sendBtn.disabled = false;
        input.focus();
      }
    }
  }

  async function captureScreen() {
    captureBtn.disabled = true;
    logAction("Capturing primary screen…");
    try {
      const resp = await fetch("/api/screen", {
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
      const imgResp = await fetch("/api/screen/latest", { method: "GET", headers: apiHeaders(false) });
      if (!imgResp.ok) {
        logAction(`Image load failed: ${imgResp.status}`);
        return;
      }
      const blob = await imgResp.blob();
      if (lastBlobUrl) URL.revokeObjectURL(lastBlobUrl);
      lastBlobUrl = URL.createObjectURL(blob);
      screenImg.src = lastBlobUrl;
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
      const msg = `Hands are Locked — flip Locked → Armed in Eyes & Hands to run ${kind}.`;
      logAction(msg);
      showBanner(msg, false);
      if (armChip) {
        armChip.classList.remove("needs-attention");
        void armChip.offsetWidth;
        armChip.classList.add("needs-attention");
      }
      return;
    }
    logAction(`Running ${kind}…`);
    try {
      const resp = await fetch("/api/action", {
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
      const resp = await fetch("/api/windows", { method: "GET", headers: apiHeaders(false) });
      const data = await resp.json();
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
      const resp = await fetch("/api/observatory", { method: "GET", headers: apiHeaders(false) });
      const d = await resp.json();
      if (!d.ok) return;

      clearEl(anatomyList);
      for (const a of d.anatomy || []) {
        const c = document.createElement("div");
        c.className = "anatomy-card";
        const n = document.createElement("div");
        n.className = "anatomy-name";
        const dot = document.createElement("span");
        dot.className = "status-dot";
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
      const stats = [
        ["Free RAM", `${Math.round(d.ram.free_mb || 0)} MB`],
        ["C: Free", `${(d.disks["C:"] || {}).free_gb || 0} GB`],
        ["D: Free", `${(d.disks["D:"] || {}).free_gb || 0} GB`],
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
      def.textContent = d.defender.realtime ? "Defender: ON" : `Defender: ${d.defender.realtime}`;
      defenseBadges.appendChild(def);
      for (const f of d.firewall || []) {
        const fb = document.createElement("span");
        fb.className = `state-badge ${f.enabled ? "state-live" : "state-cool"}`;
        fb.textContent = `FW ${f.name}: ${f.enabled ? "ON" : "OFF"}`;
        defenseBadges.appendChild(fb);
      }

      clearEl(procsBody);
      for (const p of d.processes || []) {
        const tr = document.createElement("tr");
        for (const val of [p.name, String(p.pid), `${p.ram_mb} MB`, `${p.cpu_s}s`]) {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        }
        procsBody.appendChild(tr);
      }

      clearEl(portsBody);
      for (const l of d.listeners || []) {
        const tr = document.createElement("tr");
        for (const val of [String(l.port), l.addr, l.process, String(l.pid)]) {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        }
        portsBody.appendChild(tr);
      }
    } catch (_err) {
      // Keep UI quiet on transient failure
    }
  }

  // Event wiring
  for (const tab of viewTabs) {
    tab.addEventListener("click", () => switchView(tab.dataset.view));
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
    traceText.textContent = "Standby — new chat";
    refreshStatus();
    loadSessions();
  }

  newChatBtn.addEventListener("click", resetChat);
  if (historyNewBtn) historyNewBtn.addEventListener("click", resetChat);
  if (historyToggleBtn && deckShell) {
    historyToggleBtn.addEventListener("click", () => {
      deckShell.classList.toggle("history-collapsed");
    });
  }

  armHands.addEventListener("change", () => {
    armLabel.textContent = armHands.checked ? "Armed" : "Locked";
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

  windowsRefreshBtn.addEventListener("click", loadWindows);
  brainRefreshBtn.addEventListener("click", refreshStatus);
  machineRefreshBtn.addEventListener("click", loadObservatory);

  stopServerBtn.addEventListener("click", async () => {
    if (stopped) return;
    if (!haltArmed) {
      haltArmed = true;
      stopServerBtn.textContent = "Confirm?";
      haltTimer = setTimeout(() => {
        haltArmed = false;
        stopServerBtn.textContent = "Halt";
      }, 3000);
      return;
    }
    clearTimeout(haltTimer);
    stopped = true;
    stopServerBtn.disabled = true;
    setStatus("Halting…", "err");
    try {
      await fetch("/api/shutdown", { method: "POST", headers: apiHeaders(true), body: "{}" });
    } catch (_err) {}
    setStatus("Stopped", "err");
  });

  syncHero();
  refreshStatus();
  loadSessions();
})();
