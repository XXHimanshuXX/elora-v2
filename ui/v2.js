(() => {
  "use strict";

  const TOKEN_META = document.querySelector('meta[name="elora-token"]');
  const TOKEN = TOKEN_META ? TOKEN_META.content : "";
  const STAMPS = {
    standby: "待機 // STANDBY",
    listening: "聴取 // LISTENING",
    thinking: "思考 // THINKING",
    speaking: "音声 // SPEAKING",
    acting: "実行 // ACTING",
    training: "進化 // TRAINING",
    healing: "修復 // HEALING",
    alert: "警報 // ALERT",
    halted: "停止 // HALTED",
    offline: "切断 // OFFLINE",
  };
  const CORE_CODE = {
    standby: "STBY",
    listening: "LSTN",
    thinking: "THNK",
    speaking: "SPK",
    acting: "ACT",
    training: "TRN",
    healing: "HEAL",
    alert: "ALRT",
    halted: "HALT",
    offline: "OFF",
  };
  const STAGE_ORDER = ["intent", "plan", "validate", "execute", "verify", "judge"];
  const REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const stateStamp = document.getElementById("state-stamp");
  const staleBadge = document.getElementById("stale-badge");
  const vesselMeter = document.getElementById("vessel-meter");
  const gateToggle = document.getElementById("gate-toggle");
  const gateVal = document.getElementById("gate-val");
  const grantVal = document.getElementById("grant-val");
  const haltBtn = document.getElementById("halt-btn");
  const haltBtnMob = document.getElementById("halt-btn-mob");
  const cmdBtn = document.getElementById("cmd-btn");
  const cameraRig = document.getElementById("camera-rig");
  const ringOuter = document.getElementById("ring-outer");
  const ringMid = document.getElementById("ring-mid");
  const ramArc = document.getElementById("ram-arc");
  const coreStateTxt = document.getElementById("core-state-txt");
  const coreRamTxt = document.getElementById("core-ram-txt");
  const windowRadar = document.getElementById("window-radar");
  const organDeckBody = document.getElementById("organ-deck-body");
  const deckTitle = document.getElementById("deck-title");
  const alertStrip = document.getElementById("alert-strip");
  const stageCursor = document.getElementById("stage-cursor");
  const railCursorTxt = document.getElementById("rail-cursor-txt");
  const railReply = document.getElementById("rail-reply");
  const railReplyScore = document.getElementById("rail-reply-score");
  const railEvents = document.getElementById("rail-events");
  const cmdForm = document.getElementById("bench-cmd-form");
  const cmdInput = document.getElementById("bench-cmd-input");
  const cmdLane = document.getElementById("bench-lane");
  const sendBtn = document.getElementById("bench-send-btn");
  const refreshWinsBtn = document.getElementById("refresh-wins-btn");
  const waveBtn = document.getElementById("wave-btn");
  const voiceTestBtn = document.getElementById("voice-test-btn");
  const paletteBackdrop = document.getElementById("palette-backdrop");
  const paletteInput = document.getElementById("palette-input");
  const paletteList = document.getElementById("palette-list");
  const paletteClose = document.getElementById("palette-close");

  let lastSnap = null;
  let lastWindows = { windows: [], screen: { left: 0, top: 0, width: 1920, height: 1080 } };
  let activeOrgan = "desktop";
  let lastCursor = "";
  let lastEventWallMs = Date.now();
  let streamAbort = null;
  let streamRetryMs = 1000;
  let authDead = false;
  let focusedHwnd = "";
  let dragging = null;
  let orbitalPhase = 0;
  let targetYaw = 0;
  let targetPitch = 0;
  let curYaw = 0;
  let curPitch = 0;
  let rafId = 0;
  let lastCycleSeen = -1;

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function svgEl(tag, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, String(v));
    return el;
  }

  function headers(isPost) {
    const h = { "X-Elora-Client": "ui", "X-Elora-Token": TOKEN };
    if (isPost) h["Content-Type"] = "application/json";
    return h;
  }

  async function apiJson(path, opts) {
    const resp = await fetch(path, opts);
    if (resp.status === 403 && path.startsWith("/api/v2/snapshot")) {
      authDead = true;
      setStale("AUTH LOST");
    }
    let data = {};
    try { data = await resp.json(); } catch (_e) { data = {}; }
    return { ok: resp.ok, status: resp.status, data };
  }

  function setStale(label) {
    document.body.dataset.stale = label ? "true" : "false";
    if (label) {
      staleBadge.classList.remove("is-hidden");
      staleBadge.textContent = label;
    } else {
      staleBadge.classList.add("is-hidden");
    }
  }

  /* ---------- 3x3 Math-Projected 3D Orbital SVG Core ---------- */
  function proj3D(x, y, z, rx, ry, rz) {
    const cx = Math.cos(rx), sx = Math.sin(rx);
    const cy = Math.cos(ry), sy = Math.sin(ry);
    const cz = Math.cos(rz), sz = Math.sin(rz);
    // Rotate Z -> Y -> X
    const x1 = x * cz - y * sz;
    const y1 = x * sz + y * cz;
    const z1 = z;
    const x2 = x1 * cy + z1 * sy;
    const y2 = y1;
    const z2 = -x1 * sy + z1 * cy;
    const x3 = x2;
    const y3 = y2 * cx - z2 * sx;
    const z3 = y2 * sx + z2 * cx;
    const persp = 560 / (560 - z3);
    return [190 + x3 * persp, 190 + y3 * persp];
  }

  function drawOrbital(phase) {
    const st = lastSnap ? lastSnap.presence.state : "standby";
    const activeSpin = st === "thinking" || st === "acting" || st === "training";
    const p = st === "halted" ? orbitalPhase : phase;
    if (activeSpin && st !== "halted") orbitalPhase = phase;

    clearEl(ringOuter);
    const rOut = 150;
    let dOut = "";
    for (let i = 0; i <= 72; i++) {
      const a = (i / 72) * Math.PI * 2;
      const [px, py] = proj3D(Math.cos(a) * rOut, Math.sin(a) * rOut, 0, 1.18, 0, p * 0.12);
      dOut += (i === 0 ? "M" : "L") + px.toFixed(1) + " " + py.toFixed(1);
      if (i < 72 && i % 3 === 0) {
        const len = i % 6 === 0 ? 140 : 145;
        const [ix, iy] = proj3D(Math.cos(a) * len, Math.sin(a) * len, 0, 1.18, 0, p * 0.12);
        ringOuter.appendChild(svgEl("line", {
          x1: ix.toFixed(1), y1: iy.toFixed(1), x2: px.toFixed(1), y2: py.toFixed(1),
          class: i % 6 === 0 ? "ring-tick-major" : "ring-tick",
        }));
      }
    }
    ringOuter.appendChild(svgEl("path", { d: dOut, class: "ring-seg" }));

    clearEl(ringMid);
    const rMid = 112;
    let dMid = "";
    for (let i = 0; i <= 60; i++) {
      const a = (i / 60) * Math.PI * 2;
      const [px, py] = proj3D(Math.cos(a) * rMid, Math.sin(a) * rMid, 0, 0.94, -0.49, -p * 0.28);
      dMid += (i === 0 ? "M" : "L") + px.toFixed(1) + " " + py.toFixed(1);
    }
    ringMid.appendChild(svgEl("path", { d: dMid, class: "ring-mid-seg" }));
  }

  function updateRamArc(freeMb, totalMb) {
    if (!totalMb || totalMb <= 0 || freeMb == null) {
      ramArc.setAttribute("d", "");
      coreRamTxt.textContent = "STALE";
      document.body.dataset.ramLow = "false";
      return;
    }
    const ratio = Math.max(0.02, Math.min(1, freeMb / totalMb));
    const r = 43;
    const endA = -Math.PI / 2 + ratio * Math.PI * 2;
    const x0 = 190, y0 = 190 - r;
    const x1 = 190 + Math.cos(endA) * r;
    const y1 = 190 + Math.sin(endA) * r;
    const large = ratio > 0.5 ? 1 : 0;
    ramArc.setAttribute("d", `M ${x0} ${y0} A ${r} ${r} 0 ${large} 1 ${x1.toFixed(1)} ${y1.toFixed(1)}`);
    coreRamTxt.textContent = `${Math.round(freeMb)} MB`;
    document.body.dataset.ramLow = freeMb < 512 ? "true" : "false";
  }

  function tickLoop() {
    rafId = 0;
    if (document.hidden || REDUCED) return;
    const st = lastSnap ? lastSnap.presence.state : "standby";
    const spin = st === "thinking" || st === "acting" || st === "training";
    curYaw += (targetYaw - curYaw) * 0.08;
    curPitch += (targetPitch - curPitch) * 0.08;
    if (!document.body.classList.contains("is-palette-open") && st !== "halted") {
      cameraRig.style.transform = `rotateX(${curPitch.toFixed(2)}deg) rotateY(${curYaw.toFixed(2)}deg)`;
    }
    if (spin) {
      orbitalPhase += 0.035;
      drawOrbital(orbitalPhase);
    }
    const needMore = spin || Math.abs(targetYaw - curYaw) > 0.02 || Math.abs(targetPitch - curPitch) > 0.02;
    if (needMore) rafId = requestAnimationFrame(tickLoop);
  }

  function wakeRaf() {
    if (!rafId && !document.hidden && !REDUCED) rafId = requestAnimationFrame(tickLoop);
  }

  window.addEventListener("pointermove", (ev) => {
    if (REDUCED || document.hidden || window.innerWidth <= 900) return;
    const nx = (ev.clientX / window.innerWidth) * 2 - 1;
    const ny = (ev.clientY / window.innerHeight) * 2 - 1;
    targetYaw = Math.max(-4, Math.min(4, nx * 4));
    targetPitch = Math.max(-2.5, Math.min(2.5, -ny * 2.5));
    wakeRaf();
  });

  function recoilOnce() {
    if (REDUCED) return;
    cameraRig.classList.add("is-recoil");
    setTimeout(() => cameraRig.classList.remove("is-recoil"), 90);
  }

  function pulseVessel() {
    if (REDUCED) return;
    vesselMeter.style.transform = "scaleX(1)";
    vesselMeter.style.opacity = "0.75";
    setTimeout(() => {
      vesselMeter.style.transform = "scaleX(0.18)";
      vesselMeter.style.opacity = "0.22";
    }, 180);
  }

  /* ---------- Snapshot Rendering ---------- */
  function renderSnapshot(snap) {
    lastSnap = snap;
    const st = (snap.presence && snap.presence.state) || "standby";
    const auth = snap.authority || {};
    const host = snap.host || {};
    const daemon = snap.daemon || {};
    const voice = snap.voice || {};
    const training = snap.training || {};
    const routes = snap.routes || {};

    document.body.dataset.state = st;
    document.body.dataset.gate = auth.desktop_armed ? "armed" : "safe";
    document.body.dataset.grant = auth.owner_granted ? (auth.unrestricted ? "unrestricted" : "guardrails") : "locked";

    stateStamp.textContent = STAMPS[st] || st.toUpperCase();
    coreStateTxt.textContent = CORE_CODE[st] || st.slice(0, 4).toUpperCase();
    gateVal.textContent = auth.desktop_armed ? "ARMED" : "SAFE";
    grantVal.textContent = auth.owner_granted ? (auth.unrestricted ? "UNRESTRICTED" : "GUARDRAILS") : "LOCKED";

    if (daemon.cycles != null && daemon.cycles !== lastCycleSeen) {
      if (lastCycleSeen >= 0) pulseVessel();
      lastCycleSeen = daemon.cycles;
    }
    if (voice.speaking) pulseVessel();
    if (snap.cursor) {
      lastCursor = snap.cursor;
      railCursorTxt.textContent = snap.cursor.slice(-8);
    }

    updateRamArc(host.ram_free_mb, host.ram_total_mb);
    setStale(snap.stale ? `STALE // ${host.age_s != null ? Math.round(host.age_s) + "s" : "—"}` : "");

    const ramEl = document.getElementById("tray-host");
    if (host.stale || host.ram_free_mb == null) {
      ramEl.textContent = "STALE";
      ramEl.classList.add("is-warn");
    } else {
      ramEl.textContent = `${Math.round(host.ram_free_mb)}MB`;
      ramEl.classList.toggle("is-warn", host.ram_free_mb < 512);
    }
    document.getElementById("tray-route").textContent = `cd:${routes.cooldowns || 0}`;
    document.getElementById("tray-voice").textContent = voice.speaking ? "SPEAK" : (voice.engine || "—");
    document.getElementById("tray-self").textContent = `${training.promoted_runs || 0}/${training.runs || 0}`;

    const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
    if (alerts.length > 0) {
      alertStrip.classList.remove("is-hidden");
      const first = alerts[0];
      alertStrip.textContent = `警報 // ${typeof first === "string" ? first : (first.message || first.key || "alert")}`;
      if (st === "alert") recoilOnce();
    } else {
      alertStrip.classList.add("is-hidden");
    }

    if (st !== "standby") wakeRaf();
    drawOrbital(orbitalPhase);
    renderOrganDeck();
  }

  function kvCell(k, v, warn) {
    const box = document.createElement("div");
    box.className = "kv-cell";
    const kl = document.createElement("span");
    kl.className = "kv-k";
    kl.textContent = k;
    const vl = document.createElement("span");
    vl.className = warn ? "kv-v is-warn" : "kv-v";
    vl.textContent = v;
    box.appendChild(kl);
    box.appendChild(vl);
    return box;
  }

  function renderOrganDeck() {
    clearEl(organDeckBody);
    const snap = lastSnap;
    const labels = {
      desktop: "01 // DESKTOP RADAR",
      host: "02 // HOST VITALS",
      route: "03 // ROUTE TELEMETRY",
      voice: "04 // VOICE STACK",
      self: "05 // SELF-TRAINING",
    };
    deckTitle.textContent = labels[activeOrgan] || "ORGAN";
    if (!snap) {
      const p = document.createElement("p");
      p.className = "mono-dim";
      p.textContent = "Waiting for /api/v2/snapshot…";
      organDeckBody.appendChild(p);
      return;
    }

    if (activeOrgan === "desktop") {
      organDeckBody.appendChild(kvCell("OPEN WINDOWS", String((lastWindows.windows || []).length)));
      organDeckBody.appendChild(kvCell("DESKTOP GATE", snap.authority.desktop_armed ? "ARMED" : "SAFE", snap.authority.desktop_armed));
      organDeckBody.appendChild(kvCell("OWNER GRANT", snap.authority.owner_granted ? (snap.authority.unrestricted ? "UNRESTRICTED" : "GUARDRAILS") : "LOCKED", snap.authority.unrestricted));
      organDeckBody.appendChild(kvCell("INTERVAL", `${snap.telemetry_interval_s}s`));
    } else if (activeOrgan === "host") {
      const h = snap.host;
      const d = snap.daemon;
      organDeckBody.appendChild(kvCell("RAM FREE", h.ram_free_mb != null ? `${h.ram_free_mb} / ${h.ram_total_mb} MB` : "STALE", h.stale || (h.ram_free_mb != null && h.ram_free_mb < 512)));
      organDeckBody.appendChild(kvCell("C: FREE", h.c_free_gb != null ? `${h.c_free_gb} GB` : "STALE", h.stale));
      organDeckBody.appendChild(kvCell("DAEMON", d.alive ? `PID ${d.pid} · ${d.cycles}` : "STALE", !d.alive));
      organDeckBody.appendChild(kvCell("AGE", h.age_s != null ? `${h.age_s}s` : "STALE", h.stale));
    } else if (activeOrgan === "route") {
      const lanes = (snap.routes && snap.routes.lanes) || {};
      for (const [lname, list] of Object.entries(lanes)) {
        const best = list[0];
        const txt = best ? `${best.provider}:${best.model.slice(0, 18)} (${best.ok_rate != null ? Math.round(best.ok_rate * 100) + "%" : "—"})` : "none";
        organDeckBody.appendChild(kvCell(lname.toUpperCase(), txt, best && best.cooling_down));
      }
    } else if (activeOrgan === "voice") {
      organDeckBody.appendChild(kvCell("ENGINE", snap.voice.engine || "—"));
      organDeckBody.appendChild(kvCell("PROFILE", snap.voice.active_name || "—"));
      organDeckBody.appendChild(kvCell("SPEAKING", snap.voice.speaking ? "ACTIVE" : "IDLE", snap.voice.speaking));
      organDeckBody.appendChild(kvCell("WAKE MIC", snap.wake.alive ? (snap.wake.device || "default") : "STALE", !snap.wake.alive));
    } else if (activeOrgan === "self") {
      const t = snap.training;
      const lat = t.latest;
      organDeckBody.appendChild(kvCell("RUNS / PROMOTED", `${t.runs} / ${t.promoted_runs}`));
      organDeckBody.appendChild(kvCell("LATEST DELTA", lat && lat.delta != null ? `${Math.round(lat.baseline_rate * 100)}% → ${Math.round(lat.treatment_rate * 100)}%` : "—"));
      organDeckBody.appendChild(kvCell("ACTIVE", t.running ? "RUNNING" : "IDLE", t.running));
      organDeckBody.appendChild(kvCell("QUEUE", `${(snap.daemon.queue || {}).done || 0} done / ${(snap.daemon.queue || {}).failed || 0} fail`));
    }
  }

  /* ---------- 3D Window Radar ---------- */
  function placePane(el, win, idx, total, scr, sameSpotCount, sameSpotIdx) {
    const stageW = windowRadar.clientWidth || 800;
    const stageH = windowRadar.clientHeight || 340;
    const pw = Math.round(Math.max(176, Math.min(270, (win.w / Math.max(1, scr.width)) * stageW * 0.42)));
    const ph = Math.round(Math.max(76, Math.min(112, (win.h / Math.max(1, scr.height)) * stageH * 0.45)));
    let px = Math.round(Math.max(8, Math.min(stageW - pw - 8, ((win.x - scr.left) / Math.max(1, scr.width)) * stageW)));
    let py = Math.round(Math.max(8, Math.min(stageH - ph - 8, ((win.y - scr.top) / Math.max(1, scr.height)) * stageH)));
    if (sameSpotCount > 1) {
      // Fan maximized/overlapping windows cleanly onto left/right flanks around the orbital core
      const flank = sameSpotIdx % 2 === 0 ? 12 : Math.max(12, stageW - pw - 12);
      const tier = Math.floor(sameSpotIdx / 2);
      px = flank;
      py = Math.round(Math.max(12, Math.min(stageH - ph - 12, 24 + tier * (ph + 18))));
    }
    const arcFrac = total > 1 ? (idx / (total - 1)) * 2 - 1 : 0;
    const isFocused = win.hwnd === focusedHwnd;
    const rotY = isFocused ? 0 : Math.round(-arcFrac * 14);
    const z = isFocused ? 48 : Math.round(16 - Math.abs(arcFrac) * 40);
    el.style.width = `${pw}px`;
    el.style.height = `${ph}px`;
    el.style.transform = `translate3d(${px}px, ${py}px, ${z}px) rotateY(${rotY}deg)`;
    el.classList.toggle("is-focused", isFocused);
    el.classList.toggle("is-min", Boolean(win.minimized));
  }

  async function desktopAction(kind, args) {
    const res = await apiJson("/api/v2/desktop/action", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ kind, args }),
    });
    if (!res.ok) {
      appendEvent({ organ: "desktop", type: kind, severity: "error", payload: { error: res.data.error_code || res.status } });
      recoilOnce();
    } else {
      appendEvent({ organ: "desktop", type: kind, severity: "success", payload: args });
      setTimeout(loadWindows, 140);
    }
    return res;
  }

  function renderWindows() {
    clearEl(windowRadar);
    const wins = (lastWindows.windows || []).slice(0, 6);
    const scr = lastWindows.screen || { left: 0, top: 0, width: 1920, height: 1080 };
    document.getElementById("tray-desktop").textContent = `${wins.length} win`;
    const bucketKey = (w) => `${Math.round(w.x / 64)}:${Math.round(w.y / 64)}`;
    const bucketTotals = {};
    const bucketSeen = {};
    wins.forEach((w) => { const k = bucketKey(w); bucketTotals[k] = (bucketTotals[k] || 0) + 1; });
    wins.forEach((win, idx) => {
      const k = bucketKey(win);
      const bIdx = bucketSeen[k] || 0;
      bucketSeen[k] = bIdx + 1;
      const pane = document.createElement("div");
      pane.className = "radar-pane";
      pane.tabIndex = 0;
      const top = document.createElement("div");
      top.className = "pane-top";
      const proc = document.createElement("span");
      proc.className = "pane-proc";
      proc.textContent = win.process || "app";
      const acts = document.createElement("div");
      acts.className = "pane-acts";
      for (const [lbl, slot] of [["L", "left"], ["R", "right"], ["M", "max"], ["_", "min"]]) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "pane-btn";
        b.textContent = lbl;
        b.title = `Snap ${slot}`;
        b.addEventListener("click", (ev) => {
          ev.stopPropagation();
          desktopAction("desktop.snap_window", { hwnd: win.hwnd, slot });
        });
        acts.appendChild(b);
      }
      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "pane-btn is-danger";
      closeBtn.textContent = "×";
      closeBtn.title = "Graceful WM_CLOSE";
      closeBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        desktopAction("desktop.close_window", { hwnd: win.hwnd });
      });
      acts.appendChild(closeBtn);
      top.appendChild(proc);
      top.appendChild(acts);

      const ttl = document.createElement("div");
      ttl.className = "pane-title";
      ttl.textContent = win.title || "(untitled)";
      const rect = document.createElement("div");
      rect.className = "pane-rect";
      rect.textContent = `${win.x},${win.y} · ${win.w}×${win.h}`;

      pane.appendChild(top);
      pane.appendChild(ttl);
      pane.appendChild(rect);
      placePane(pane, win, idx, wins.length, scr, bucketTotals[k], bIdx);

      pane.addEventListener("pointerdown", (ev) => {
        if (ev.target.closest("button")) return;
        focusedHwnd = win.hwnd;
        renderWindows();
        if (!lastSnap || !lastSnap.authority.desktop_armed) return;
        dragging = {
          hwnd: win.hwnd,
          startX: ev.clientX,
          startY: ev.clientY,
          origX: win.x,
          origY: win.y,
          w: win.w,
          h: win.h,
          lastSend: 0,
        };
      });
      pane.addEventListener("dblclick", () => desktopAction("desktop.focus", { hwnd: win.hwnd }));
      windowRadar.appendChild(pane);
    });
  }

  window.addEventListener("pointermove", (ev) => {
    if (!dragging) return;
    if (!lastSnap || !lastSnap.authority.desktop_armed) {
      dragging = null;
      return;
    }
    const now = performance.now();
    if (now - dragging.lastSend < 120) return;
    dragging.lastSend = now;
    const scr = lastWindows.screen || { width: 1920, height: 1080 };
    const sx = scr.width / Math.max(1, windowRadar.clientWidth || 800);
    const sy = scr.height / Math.max(1, windowRadar.clientHeight || 340);
    const nx = Math.round(dragging.origX + (ev.clientX - dragging.startX) * sx);
    const ny = Math.round(dragging.origY + (ev.clientY - dragging.startY) * sy);
    desktopAction("desktop.move_window", { hwnd: dragging.hwnd, x: nx, y: ny, w: dragging.w, h: dragging.h });
  });
  window.addEventListener("pointerup", () => { dragging = null; });

  async function loadWindows() {
    const res = await apiJson("/api/v2/windows", { headers: headers(false) });
    if (res.ok && res.data.windows) {
      lastWindows = res.data;
      renderWindows();
      if (activeOrgan === "desktop") renderOrganDeck();
    }
  }

  /* ---------- Execution Timeline Rail & Event Stream ---------- */
  function setStage(stage, status, ms) {
    const idx = STAGE_ORDER.indexOf(stage);
    if (idx < 0) return;
    stageCursor.classList.add("is-visible");
    stageCursor.style.transform = `translateY(${idx * 26}px)`;
    STAGE_ORDER.forEach((s) => {
      const node = document.querySelector(`.stage-node[data-stage="${s}"]`);
      if (!node) return;
      if (s === stage) {
        node.classList.remove("is-active", "is-done", "is-err");
        node.classList.add(status === "err" ? "is-err" : status === "done" ? "is-done" : "is-active");
        const msEl = document.getElementById(`ms-${s}`);
        if (msEl && ms != null) msEl.textContent = `${ms}ms`;
      }
    });
  }

  function resetStages() {
    STAGE_ORDER.forEach((s) => {
      const node = document.querySelector(`.stage-node[data-stage="${s}"]`);
      if (node) node.classList.remove("is-active", "is-done", "is-err");
      const msEl = document.getElementById(`ms-${s}`);
      if (msEl) msEl.textContent = "—";
    });
    stageCursor.classList.remove("is-visible");
  }

  function appendEvent(ev) {
    const det = document.createElement("details");
    det.className = "ev-item";
    const sum = document.createElement("summary");
    const left = document.createElement("span");
    left.className = "ev-left";
    const dot = document.createElement("span");
    const sev = ev.severity || "info";
    dot.className = sev === "success" ? "ev-dot is-ok" : (sev === "error" || sev === "critical" || sev === "warn") ? "ev-dot is-err" : "ev-dot";
    const lbl = document.createElement("span");
    const p = ev.payload || {};
    lbl.textContent = p.tool ? `${ev.type} · ${p.tool}` : `${ev.organ}.${ev.type}`;
    left.appendChild(dot);
    left.appendChild(lbl);
    const rt = document.createElement("span");
    rt.textContent = p.duration_ms != null ? `${p.duration_ms}ms` : (p.score != null ? `${p.score}/10` : "");
    sum.appendChild(left);
    sum.appendChild(rt);
    det.appendChild(sum);
    const body = document.createElement("div");
    body.className = "ev-detail";
    body.textContent = JSON.stringify(p, null, 2);
    det.appendChild(body);
    railEvents.prepend(det);
    while (railEvents.children.length > 40) railEvents.removeChild(railEvents.lastChild);
  }

  function handleStreamEvent(ev) {
    lastEventWallMs = Date.now();
    if (ev.id) lastCursor = ev.id;
    if (ev.type === "heartbeat") {
      if (ev.payload && ev.payload.stale) setStale("STALE");
      else if (lastSnap && !lastSnap.stale) setStale("");
      return;
    }
    if (ev.type === "gap") {
      loadSnapshot();
      appendEvent(ev);
      return;
    }
    if (ev.type === "presence.changed" || ev.type === "halt.changed" || ev.type === "desktop_gate.changed") {
      loadSnapshot();
    }
    if (ev.type.startsWith("stage.")) {
      const stage = ev.type.slice(6);
      const p = ev.payload || {};
      const st = p.ok === false ? "err" : (stage === "execute" || stage === "verify" || stage === "judge") ? "done" : "active";
      setStage(stage, st, p.duration_ms);
      if (stage === "judge" && p.score != null) railReplyScore.textContent = `SCORE ${p.score}/10`;
    }
    appendEvent(ev);
  }

  async function loadSnapshot() {
    if (authDead) return;
    const res = await apiJson("/api/v2/snapshot", { headers: headers(false) });
    if (res.ok) renderSnapshot(res.data);
  }

  async function runStream() {
    if (authDead || document.hidden) return;
    if (streamAbort) streamAbort.abort();
    streamAbort = new AbortController();
    const hdrs = headers(false);
    if (lastCursor) hdrs["Last-Event-ID"] = lastCursor;
    try {
      const resp = await fetch("/api/v2/stream", { headers: hdrs, signal: streamAbort.signal });
      if (resp.status === 403) {
        authDead = true;
        setStale("AUTH LOST");
        return;
      }
      if (!resp.ok || !resp.body) throw new Error("stream_bad");
      streamRetryMs = 1000;
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line) continue;
          try { handleStreamEvent(JSON.parse(line)); } catch (_e) { /* skip malformed line */ }
        }
      }
    } catch (_e) {
      if (streamAbort && streamAbort.signal.aborted) return;
    }
    if (!authDead && !document.hidden) {
      const delay = streamRetryMs;
      streamRetryMs = Math.min(30000, streamRetryMs * 2);
      setTimeout(runStream, delay);
    }
  }

  /* ---------- Actions: Gate, Halt, Command ---------- */
  async function triggerHalt() {
    recoilOnce();
    const res = await apiJson("/api/v2/halt", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ reason: "owner_halt_v2" }),
    });
    if (res.ok) {
      dragging = null;
      await loadSnapshot();
      appendEvent({ organ: "authority", type: "halt.changed", severity: "critical", payload: res.data });
    }
  }

  gateToggle.addEventListener("click", async () => {
    const currentlyArmed = lastSnap && lastSnap.authority.desktop_armed;
    const res = await apiJson("/api/v2/desktop/arm", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ armed: !currentlyArmed }),
    });
    if (!res.ok) {
      appendEvent({ organ: "authority", type: "gate_refused", severity: "error", payload: res.data });
      recoilOnce();
    } else {
      await loadSnapshot();
      renderWindows();
    }
  });

  haltBtn.addEventListener("click", triggerHalt);
  haltBtnMob.addEventListener("click", triggerHalt);
  refreshWinsBtn.addEventListener("click", loadWindows);
  waveBtn.addEventListener("click", async () => {
    await loadSnapshot();
    pulseVessel();
    railReply.textContent = lastSnap
      ? `Vitals: RAM ${lastSnap.host.ram_free_mb ?? "STALE"} MB · Daemon ${lastSnap.daemon.alive ? "PID " + lastSnap.daemon.pid : "STALE"} · State ${lastSnap.presence.state}`
      : "No snapshot yet.";
  });
  voiceTestBtn.addEventListener("click", async () => {
    const res = await apiJson("/api/voice/studio/render", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ text: "ELORA spatial bench online.", play: true }),
    });
    appendEvent({ organ: "voice", type: "test", severity: res.ok ? "success" : "error", payload: res.data });
  });

  cmdForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const msg = cmdInput.value.trim();
    if (!msg) return;
    cmdInput.value = "";
    sendBtn.disabled = true;
    resetStages();
    railReply.textContent = "Routing…";
    railReplyScore.textContent = "SCORE —";
    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: headers(true),
        body: JSON.stringify({ message: msg, lane: cmdLane.value, agent_mode: true }),
      });
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line) continue;
          const obj = JSON.parse(line);
          if (obj.event === "done") {
            railReply.textContent = obj.text || obj.error_code || "Done.";
            if (obj.score != null) railReplyScore.textContent = `SCORE ${obj.score}/10`;
          }
        }
      }
    } catch (_e) {
      railReply.textContent = "Request failed.";
    } finally {
      sendBtn.disabled = false;
    }
  });

  /* ---------- Organ Trays & Ctrl+K Palette ---------- */
  document.querySelectorAll(".tray-key").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeOrgan = btn.dataset.organ || "desktop";
      document.querySelectorAll(".tray-key").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderOrganDeck();
      if (activeOrgan === "desktop") loadWindows();
    });
  });

  const PALETTE_ITEMS = [
    { cat: "ORGAN", label: "Jump to DESKTOP Radar", run: () => document.querySelector('.tray-key[data-organ="desktop"]').click() },
    { cat: "ORGAN", label: "Jump to HOST Vitals", run: () => document.querySelector('.tray-key[data-organ="host"]').click() },
    { cat: "ORGAN", label: "Jump to ROUTE Telemetry", run: () => document.querySelector('.tray-key[data-organ="route"]').click() },
    { cat: "ORGAN", label: "Jump to VOICE Stack", run: () => document.querySelector('.tray-key[data-organ="voice"]').click() },
    { cat: "ORGAN", label: "Jump to SELF Training", run: () => document.querySelector('.tray-key[data-organ="self"]').click() },
    { cat: "LANE", label: "Switch lane -> fast", run: () => { cmdLane.value = "fast"; } },
    { cat: "LANE", label: "Switch lane -> coding", run: () => { cmdLane.value = "coding"; } },
    { cat: "LANE", label: "Switch lane -> reasoning", run: () => { cmdLane.value = "reasoning"; } },
    { cat: "LANE", label: "Switch lane -> vision", run: () => { cmdLane.value = "vision"; } },
    { cat: "ACTION", label: "Clear route cooldowns", run: () => apiJson("/api/cooldowns/clear", { method: "POST", headers: headers(true), body: "{}" }) },
    { cat: "ACTION", label: "Wave (refresh vitals)", run: () => waveBtn.click() },
    { cat: "ACTION", label: "Test voice", run: () => voiceTestBtn.click() },
    { cat: "SAFETY", label: "Audit shield (/api/defense)", run: () => apiJson("/api/defense", { headers: headers(false) }).then((r) => appendEvent({ organ: "system", type: "defense", severity: "info", payload: r.data })) },
    { cat: "SAFETY", label: "停止 // HALT ELORA", run: triggerHalt },
  ];

  function renderPalette(q) {
    clearEl(paletteList);
    const needle = String(q || "").trim().toLowerCase();
    PALETTE_ITEMS.filter((it) => !needle || it.label.toLowerCase().includes(needle) || it.cat.toLowerCase().includes(needle)).forEach((it) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "palette-row";
      btn.role = "option";
      const l = document.createElement("span");
      l.textContent = it.label;
      const c = document.createElement("span");
      c.className = "palette-cat";
      c.textContent = it.cat;
      btn.appendChild(l);
      btn.appendChild(c);
      btn.addEventListener("click", () => { closePalette(); it.run(); });
      paletteList.appendChild(btn);
    });
  }

  function openPalette() {
    paletteBackdrop.classList.remove("is-hidden");
    document.body.classList.add("is-palette-open");
    paletteInput.value = "";
    renderPalette("");
    paletteInput.focus();
  }
  function closePalette() {
    paletteBackdrop.classList.add("is-hidden");
    document.body.classList.remove("is-palette-open");
    wakeRaf();
  }
  cmdBtn.addEventListener("click", openPalette);
  paletteClose.addEventListener("click", closePalette);
  paletteInput.addEventListener("input", () => renderPalette(paletteInput.value));
  paletteBackdrop.addEventListener("click", (ev) => { if (ev.target === paletteBackdrop) closePalette(); });

  window.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      if (paletteBackdrop.classList.contains("is-hidden")) openPalette();
      else closePalette();
    } else if (ev.key === "Escape" && !paletteBackdrop.classList.contains("is-hidden")) {
      closePalette();
    } else if (ev.altKey && ev.shiftKey && ev.key.toLowerCase() === "h") {
      ev.preventDefault();
      triggerHalt();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (streamAbort) streamAbort.abort();
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    } else {
      loadSnapshot();
      loadWindows();
      runStream();
    }
  });

  // Independent stale watchdog (marks offline if no heartbeat > 25s)
  setInterval(() => {
    if (document.hidden) return;
    if (Date.now() - lastEventWallMs > 25000) {
      document.body.dataset.state = "offline";
      stateStamp.textContent = STAMPS.offline;
      setStale("STALE // NO HEARTBEAT");
    }
  }, 5000);

  // Boot
  drawOrbital(0);
  loadSnapshot().then(() => {
    loadWindows();
    runStream();
  });
})();
