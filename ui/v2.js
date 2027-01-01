(() => {
  "use strict";

  const TOKEN_META = document.querySelector('meta[name="elora-token"]');
  const TOKEN = TOKEN_META ? TOKEN_META.content : "";
  const REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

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
  const STAGE_ORDER = ["intent", "plan", "validate", "execute", "verify", "judge"];
  const PALETTE = {
    bone: "#EDEFF2",
    slate: "#9AA6B8",
    muted: "#677080",
    ice: "#78B7D0",
    amber: "#F59E0B",
    vermilion: "#FF551A",
    emerald: "#22C55E",
  };

  /* DOM refs */
  const chamber = document.getElementById("spatial-stage");
  const canvas = document.getElementById("chamber-canvas");
  const ctx = canvas.getContext("2d");
  const vesselBeam = document.getElementById("vessel-beam");
  const stateStamp = document.getElementById("state-stamp");
  const coreSrSummary = document.getElementById("core-sr-summary");
  const staleBadge = document.getElementById("stale-badge");
  const gateToggle = document.getElementById("gate-toggle");
  const gateVal = document.getElementById("gate-val");
  const grantVal = document.getElementById("grant-val");
  const haltBtn = document.getElementById("halt-btn");
  const haltBtnMob = document.getElementById("halt-btn-mob");
  const cmdBtn = document.getElementById("cmd-btn");
  const stripCadence = document.getElementById("strip-cadence");
  const stripDaemon = document.getElementById("strip-daemon");
  const windowRadar = document.getElementById("window-radar");
  const radarEmpty = document.getElementById("radar-empty");
  const alertStrip = document.getElementById("alert-strip");
  const organDrawer = document.getElementById("organ-drawer");
  const drawerTitle = document.getElementById("drawer-title");
  const drawerBody = document.getElementById("drawer-body");
  const drawerClose = document.getElementById("drawer-close");
  const outputSheet = document.getElementById("output-sheet");
  const sheetTag = document.getElementById("sheet-tag");
  const sheetScore = document.getElementById("sheet-score");
  const sheetBody = document.getElementById("sheet-body");
  const sheetClose = document.getElementById("sheet-close");
  const cmdForm = document.getElementById("bench-cmd-form");
  const cmdInput = document.getElementById("bench-cmd-input");
  const cmdLane = document.getElementById("bench-lane");
  const micBtn = document.getElementById("mic-btn");
  const sendBtn = document.getElementById("bench-send-btn");
  const scanBtn = document.getElementById("scan-btn");
  const waveBtn = document.getElementById("wave-btn");
  const voiceTestBtn = document.getElementById("voice-test-btn");
  const sfxBtn = document.getElementById("sfx-btn");
  const sfxLabel = document.getElementById("sfx-label");
  const paletteChip = document.getElementById("palette-chip");
  const stageCursor = document.getElementById("stage-cursor");
  const railCursorTxt = document.getElementById("rail-cursor-txt");
  const toolNodesEl = document.getElementById("tool-nodes");
  const tapeStatus = document.getElementById("tape-status");
  const eventTape = document.getElementById("event-tape");
  const paletteBackdrop = document.getElementById("palette-backdrop");
  const paletteInput = document.getElementById("palette-input");
  const paletteList = document.getElementById("palette-list");
  const paletteClose = document.getElementById("palette-close");

  /* Shared mutable state */
  let lastSnap = null;
  let lastWindows = { windows: [], screen: { left: 0, top: 0, width: 1920, height: 1080 } };
  let activeOrgan = "";
  let lastCursor = "";
  let lastEventWallMs = Date.now();
  let lastHeartbeatAt = Date.now();
  let streamAbort = null;
  let streamRetryMs = 1000;
  let authDead = false;
  let focusedHwnd = "";
  let hoveredHwnd = "";
  let dragging = null;
  let lastCycleSeen = -1;
  let ramHistory = [];
  let tapeEntries = [];
  let toolTrace = [];
  let signalPulses = [];
  let shockwaves = [];
  let paneAnchors = [];
  let stageW = 1136;
  let stageH = 824;
  let coreX = 568;
  let coreY = 371;
  let coreR = 214;
  let rafId = 0;
  let lastFrameMs = performance.now();
  let bootWallMs = performance.now();
  let simTime = 0;
  let gyroAngle = 0;
  let blipAngle = 0;
  let sweepAngle = 0;
  let prevRamStr = "";
  let sfxEnabled = true;
  try {
    const savedSfx = localStorage.getItem("elora_v2_sfx");
    if (savedSfx === "0") sfxEnabled = false;
  } catch (_e) { /* storage unavailable */ }

  /* =====================================================================
     1. SPRING PHYSICS (6-line critically damped spring helper)
     ===================================================================== */
  function createSpring(value, omega = 10) {
    return { x: value, v: 0, target: value, omega };
  }
  function stepSpring(s, dt) {
    const f = s.x - s.target;
    const acc = -s.omega * s.omega * f - 2 * s.omega * s.v;
    s.v += acc * dt;
    s.x += s.v * dt;
    return s.x;
  }

  const springs = {
    parX: createSpring(0, 8.5),
    parY: createSpring(0, 8.5),
    gimbalX: createSpring(0, 6.2),
    gimbalY: createSpring(0, 6.2),
    wake: createSpring(REDUCED ? 1 : 0, 7.2),
    pulse: createSpring(0, 11),
    recoil: createSpring(1, 14),
    spinRate: createSpring(0.68, 5.5),
    waveAmp: createSpring(3.4, 6.5),
    vessel: createSpring(0.32, 9.5),
    armedMix: createSpring(0, 6.0),
    amberMix: createSpring(0, 6.0),
  };
  springs.wake.target = 1;

  function spawnShockwave(color) {
    if (REDUCED) return;
    shockwaves.push({ t: 0, dur: 0.95, color: color || accentHex(currentState()) });
    if (shockwaves.length > 4) shockwaves.shift();
  }

  function triggerRecoil() {
    if (REDUCED) return;
    springs.recoil.x = 0.91;
    springs.recoil.v = 0;
    springs.recoil.target = 1;
  }

  function triggerPulse(strength = 1) {
    if (REDUCED) return;
    springs.pulse.v += strength * 7.5;
    springs.vessel.x = Math.min(1, springs.vessel.x + 0.55 * strength);
    springs.vessel.target = isDangerMode() ? 1 : 0.34;
    vesselBeam.style.transform = `scaleX(${Math.min(1, 0.38 + 0.62 * strength).toFixed(2)})`;
    vesselBeam.style.opacity = "0.95";
    setTimeout(() => {
      if (!isDangerMode()) {
        vesselBeam.style.transform = "scaleX(0.32)";
        vesselBeam.style.opacity = "0.72";
      }
    }, 220);
  }

  function isDangerMode() {
    if (!lastSnap) return false;
    const st = (lastSnap.presence && lastSnap.presence.state) || "standby";
    const auth = lastSnap.authority || {};
    const free = lastSnap.host && lastSnap.host.ram_free_mb;
    return Boolean(auth.desktop_armed || auth.unrestricted || st === "alert" || st === "halted" || (free != null && free < 512));
  }

  function accentHex(state) {
    if (isDangerMode()) return PALETTE.vermilion;
    if (state === "thinking" || state === "acting" || state === "training" || state === "healing") return PALETTE.amber;
    if (state === "listening" || state === "speaking") return PALETTE.bone;
    return PALETTE.ice;
  }

  /* =====================================================================
     2. AUDIO SYNTH (procedural Web Audio physiology, zero audio files)
     ===================================================================== */
  let audioCtx = null;

  function ensureAudio() {
    if (!sfxEnabled) return null;
    if (!audioCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      try { audioCtx = new AC(); } catch (_e) { return null; }
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function playClick() {
    const ac = ensureAudio();
    if (!ac) return;
    const len = Math.floor(ac.sampleRate * 0.012);
    const buf = ac.createBuffer(1, len, ac.sampleRate);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < len; i++) ch[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const src = ac.createBufferSource();
    src.buffer = buf;
    const flt = ac.createBiquadFilter();
    flt.type = "bandpass";
    flt.frequency.value = 2100;
    flt.Q.value = 1.8;
    const gain = ac.createGain();
    gain.gain.setValueAtTime(0.08, ac.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ac.currentTime + 0.012);
    src.connect(flt).connect(gain).connect(ac.destination);
    src.start();
  }

  function playChime() {
    const ac = ensureAudio();
    if (!ac) return;
    const now = ac.currentTime;
    for (const [freq, amp] of [[587.33, 0.032], [880, 0.018]]) {
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(amp, now + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.19);
      osc.connect(gain).connect(ac.destination);
      osc.start(now);
      osc.stop(now + 0.21);
    }
  }

  function playWarning() {
    const ac = ensureAudio();
    if (!ac) return;
    const now = ac.currentTime;
    [0, 0.16].forEach((offset, idx) => {
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(idx === 0 ? 156 : 122, now + offset);
      gain.gain.setValueAtTime(0.0001, now + offset);
      gain.gain.linearRampToValueAtTime(0.055, now + offset + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.12);
      osc.connect(gain).connect(ac.destination);
      osc.start(now + offset);
      osc.stop(now + offset + 0.13);
    });
  }

  function playHalt() {
    const ac = ensureAudio();
    if (!ac) return;
    const now = ac.currentTime;
    const osc = ac.createOscillator();
    const gain = ac.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(320, now);
    osc.frequency.exponentialRampToValueAtTime(64, now + 0.36);
    gain.gain.setValueAtTime(0.06, now);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.38);
    osc.connect(gain).connect(ac.destination);
    osc.start(now);
    osc.stop(now + 0.4);
  }

  function syncSfxBtn() {
    sfxBtn.classList.toggle("is-on", sfxEnabled);
    sfxBtn.setAttribute("aria-pressed", sfxEnabled ? "true" : "false");
    sfxLabel.textContent = sfxEnabled ? "SFX ON" : "SFX OFF";
  }

  /* =====================================================================
     3. CANVAS RENDERER (HiDPI backdrop, 5-layer Core, tethers, pulses)
     ===================================================================== */
  function resizeCanvas() {
    const rect = chamber.getBoundingClientRect();
    stageW = Math.max(320, Math.round(rect.width));
    stageH = Math.max(300, Math.round(rect.height));
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(stageW * dpr);
    canvas.height = Math.round(stageH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const mobile = window.innerWidth <= 960;
    coreX = stageW * 0.5;
    coreY = mobile ? Math.min(162, stageH * 0.295) : stageH * 0.445;
    coreR = mobile
      ? Math.max(114, Math.min(126, Math.min(stageW * 0.33, stageH * 0.235)))
      : Math.max(176, Math.min(218, Math.min(stageW * 0.21, stageH * 0.275)));
    measurePaneAnchors();
  }

  function proj3D(x, y, z, rx, ry, rz, focal) {
    const cz = Math.cos(rz), sz = Math.sin(rz);
    const cy = Math.cos(ry), sy = Math.sin(ry);
    const cx = Math.cos(rx), sx = Math.sin(rx);
    const x1 = x * cz - y * sz;
    const y1 = x * sz + y * cz;
    const x2 = x1 * cy + z * sy;
    const z2 = -x1 * sy + z * cy;
    const y3 = y1 * cx - z2 * sx;
    const z3 = y1 * sx + z2 * cx;
    const p = focal / (focal - z3);
    return { x: x2 * p, y: y3 * p, z: z3 };
  }

  function emitSignal(kind, hwnd, color) {
    if (REDUCED) return;
    if (kind === "rail") {
      signalPulses.push({
        kind: "rail",
        t: 0,
        dur: 0.52,
        color: color || accentHex(currentState()),
      });
    } else if (kind === "window") {
      signalPulses.push({
        kind: "window",
        hwnd: hwnd || "",
        t: 0,
        dur: 0.44,
        color: color || PALETTE.amber,
      });
    }
    if (signalPulses.length > 10) signalPulses.shift();
  }

  function currentState() {
    if (document.body.dataset.state === "offline") return "offline";
    return (lastSnap && lastSnap.presence && lastSnap.presence.state) || "standby";
  }

  function drawAtmosphere(px, py, st) {
    const dMix = Math.max(0, Math.min(1, springs.armedMix.x));
    const aMix = Math.max(0, Math.min(1, springs.amberMix.x));
    const wake = Math.max(0, Math.min(1, springs.wake.x));

    ctx.fillStyle = "#07080B";
    ctx.fillRect(0, 0, stageW, stageH);

    // State-tinted radial chamber falloff centered on the Core
    const rad = Math.max(stageW, stageH) * 0.62;
    const g = ctx.createRadialGradient(coreX + px * 0.6, coreY + py * 0.6, coreR * 0.15, coreX, coreY, rad);
    if (dMix > 0.35 || st === "alert" || st === "halted") {
      g.addColorStop(0, `rgba(92, 26, 8, ${(0.34 * wake).toFixed(3)})`);
      g.addColorStop(0.5, `rgba(38, 13, 6, ${(0.18 * wake).toFixed(3)})`);
      g.addColorStop(1, "rgba(7, 8, 11, 0)");
    } else if (aMix > 0.35) {
      g.addColorStop(0, `rgba(74, 48, 10, ${(0.34 * wake).toFixed(3)})`);
      g.addColorStop(0.5, `rgba(28, 20, 8, ${(0.16 * wake).toFixed(3)})`);
      g.addColorStop(1, "rgba(7, 8, 11, 0)");
    } else {
      g.addColorStop(0, `rgba(34, 52, 68, ${(0.38 * wake).toFixed(3)})`);
      g.addColorStop(0.46, `rgba(16, 22, 30, ${(0.22 * wake).toFixed(3)})`);
      g.addColorStop(1, "rgba(7, 8, 11, 0)");
    }
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, stageW, stageH);

    // Soft downward light wash from the top Vessel band
    const wash = ctx.createLinearGradient(0, 0, 0, Math.min(260, stageH * 0.38));
    if (dMix > 0.35) wash.addColorStop(0, `rgba(255, 85, 26, ${(0.16 * wake).toFixed(3)})`);
    else if (aMix > 0.35) wash.addColorStop(0, `rgba(245, 158, 11, ${(0.11 * wake).toFixed(3)})`);
    else wash.addColorStop(0, `rgba(120, 183, 208, ${(0.095 * wake).toFixed(3)})`);
    wash.addColorStop(1, "rgba(7, 8, 11, 0)");
    ctx.fillStyle = wash;
    ctx.fillRect(0, 0, stageW, Math.min(260, stageH * 0.38));

    // Perimeter vignette (vermilion in danger mode, deep charcoal at standby)
    const vig = ctx.createRadialGradient(stageW * 0.5, stageH * 0.45, Math.min(stageW, stageH) * 0.3, stageW * 0.5, stageH * 0.5, Math.max(stageW, stageH) * 0.72);
    vig.addColorStop(0, "rgba(0, 0, 0, 0)");
    if (dMix > 0.35) vig.addColorStop(1, `rgba(255, 85, 26, ${(0.16 * dMix).toFixed(3)})`);
    else vig.addColorStop(1, "rgba(2, 3, 5, 0.55)");
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, stageW, stageH);
  }

  function drawDatumGrid(px, py) {
    const wake = Math.max(0, Math.min(1, springs.wake.x));
    ctx.save();
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.036 * wake).toFixed(3)})`;
    ctx.lineWidth = 1;

    // Subtle perspective grid radiating toward horizon at coreY
    const horizY = coreY + py * 0.45;
    const cols = 10;
    for (let i = -cols; i <= cols; i++) {
      const botX = coreX + i * 112 + px * 1.1;
      const topX = coreX + i * 44 + px * 0.35;
      ctx.beginPath();
      ctx.moveTo(topX, 0);
      ctx.lineTo(botX, stageH);
      ctx.stroke();
    }
    const rows = [0.16, 0.34, 0.56, 0.78, 0.96];
    for (const f of rows) {
      const y = stageH * f + py * (f * 0.9);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(stageW, y);
      ctx.stroke();
    }

    // Horizon datum hairlines + center crosshair ticks (no debug labels)
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.065 * wake).toFixed(3)})`;
    ctx.beginPath();
    ctx.moveTo(0, horizY);
    ctx.lineTo(coreX - coreR * 1.08 + px * 0.4, horizY);
    ctx.moveTo(coreX + coreR * 1.08 + px * 0.4, horizY);
    ctx.lineTo(stageW, horizY);
    ctx.stroke();

    // Subtle radial range ticks on horizon
    for (let i = 1; i <= 5; i++) {
      const d = coreR + i * 54;
      ctx.beginPath();
      ctx.moveTo(coreX - d + px * 0.4, horizY - 4);
      ctx.lineTo(coreX - d + px * 0.4, horizY + 4);
      ctx.moveTo(coreX + d + px * 0.4, horizY - 4);
      ctx.lineTo(coreX + d + px * 0.4, horizY + 4);
      ctx.stroke();
    }

    // Corner L-marks anchoring the chamber frame
    const pad = 16;
    const arm = 12;
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.12 * wake).toFixed(3)})`;
    ctx.beginPath();
    ctx.moveTo(pad, pad + arm); ctx.lineTo(pad, pad); ctx.lineTo(pad + arm, pad);
    ctx.moveTo(stageW - pad - arm, pad); ctx.lineTo(stageW - pad, pad); ctx.lineTo(stageW - pad, pad + arm);
    ctx.moveTo(pad, stageH - pad - arm); ctx.lineTo(pad, stageH - pad); ctx.lineTo(pad + arm, stageH - pad);
    ctx.moveTo(stageW - pad - arm, stageH - pad); ctx.lineTo(stageW - pad, stageH - pad); ctx.lineTo(stageW - pad, stageH - pad - arm);
    ctx.stroke();
    ctx.restore();
  }

  function drawTethers(cx, cy, rOuter) {
    if (window.innerWidth <= 960 || !paneAnchors.length) return;
    ctx.save();
    for (const p of paneAnchors) {
      const active = p.hwnd === hoveredHwnd || p.hwnd === focusedHwnd;
      const dx = p.ax - cx;
      const dy = p.ay - cy;
      const len = Math.hypot(dx, dy) || 1;
      const sx = cx + (dx / len) * (rOuter + 5);
      const sy = cy + (dy / len) * (rOuter + 5);
      const mx = (sx + p.ax) * 0.5;
      const my = (sy + p.ay) * 0.5;

      ctx.strokeStyle = active
        ? accentHex(currentState())
        : "rgba(154, 166, 184, 0.24)";
      ctx.lineWidth = active ? 1.25 : 1;
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.lineTo(p.ax, p.ay);
      ctx.stroke();

      // Anchor nodes
      ctx.fillStyle = active ? accentHex(currentState()) : PALETTE.slate;
      ctx.beginPath();
      ctx.arc(sx, sy, active ? 2.8 : 2, 0, Math.PI * 2);
      ctx.arc(p.ax, p.ay, active ? 2.8 : 2, 0, Math.PI * 2);
      ctx.fill();

      // Dimension callout at midpoint
      const tag = `${p.w}×${p.h}${p.flag ? " · " + p.flag : ""}`;
      ctx.font = '500 9px "Geist Mono", monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.fillStyle = active ? PALETTE.bone : "rgba(154, 166, 184, 0.78)";
      ctx.fillText(tag, mx, my - 6);
    }
    ctx.restore();
  }

  function drawCore(cx, cy, rOuter, st) {
    const wake = Math.max(0, Math.min(1, springs.wake.x));
    const accent = accentHex(st);
    const pulse = springs.pulse.x;
    const scale = springs.recoil.x * (0.9 + 0.1 * wake);
    const r = rOuter * scale;
    const frozen = st === "halted" || st === "offline";
    const alphaScale = frozen ? 0.45 : 1;
    const host = (lastSnap && lastSnap.host) || {};
    const routes = (lastSnap && lastSnap.routes) || {};

    ctx.save();
    ctx.translate(cx, cy);

    // Subtle backing disc so the core reads with physical depth over the grid
    const disc = ctx.createRadialGradient(0, 0, r * 0.25, 0, 0, r * 1.06);
    disc.addColorStop(0, "rgba(10, 13, 18, 0.86)");
    disc.addColorStop(0.75, "rgba(9, 11, 15, 0.56)");
    disc.addColorStop(1, "rgba(7, 8, 11, 0)");
    ctx.fillStyle = disc;
    ctx.beginPath();
    ctx.arc(0, 0, r * 1.06, 0, Math.PI * 2);
    ctx.fill();

    // --- Layer 1: Outer Precision Vernier Dial (72 ticks + RAM arc + route ratio arc + daemon blip) ---
    const sweepEnd = -Math.PI / 2 + Math.PI * 2 * wake;
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.1 * alphaScale).toFixed(3)})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(0, 0, r, -Math.PI / 2, sweepEnd);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(0, 0, r - 12, -Math.PI / 2, sweepEnd);
    ctx.strokeStyle = `rgba(255, 255, 255, ${(0.06 * alphaScale).toFixed(3)})`;
    ctx.stroke();

    const ticks = 72;
    const shownTicks = Math.round(ticks * wake);
    for (let i = 0; i < shownTicks; i++) {
      const a = -Math.PI / 2 + (i / ticks) * Math.PI * 2;
      const major = i % 6 === 0;
      const mid = i % 3 === 0;
      const inner = r - (major ? 12 : mid ? 8 : 5);
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * inner, Math.sin(a) * inner);
      ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
      ctx.strokeStyle = major
        ? `rgba(237, 239, 242, ${(0.42 * alphaScale).toFixed(3)})`
        : `rgba(154, 166, 184, ${(0.20 * alphaScale).toFixed(3)})`;
      ctx.lineWidth = major ? 1.2 : 0.85;
      ctx.stroke();
    }

    // Free RAM headroom segmented arc (turns vermilion < 512 MB)
    const ramTotal = host.ram_total_mb || 0;
    const ramFree = host.ram_free_mb;
    if (ramTotal > 0 && ramFree != null && !host.stale) {
      const ratio = Math.max(0.03, Math.min(1, ramFree / ramTotal));
      const startA = Math.PI * 0.72;
      const spanA = Math.PI * 0.56 * wake;
      ctx.strokeStyle = "rgba(255, 255, 255, 0.08)";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(0, 0, r + 7, startA, startA + spanA);
      ctx.stroke();

      ctx.strokeStyle = ramFree < 512 ? PALETTE.vermilion : PALETTE.ice;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(0, 0, r + 7, startA, startA + spanA * ratio);
      ctx.stroke();

      if (wake > 0.75 && window.innerWidth > 960) {
        const la = startA + spanA * 0.14;
        ctx.font = '500 8px "Geist Mono", monospace';
        ctx.fillStyle = "rgba(154, 166, 184, 0.76)";
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillText("RAM", Math.cos(la) * (r + 17), Math.sin(la) * (r + 17));
      }
    }

    // Live / total routes segmented arc (right outer flank)
    const { liveRoutes, totalRoutes } = countRoutes(routes);
    if (totalRoutes > 0) {
      const rRatio = Math.max(0, Math.min(1, liveRoutes / totalRoutes));
      const startA = -Math.PI * 0.28;
      const spanA = Math.PI * 0.56 * wake;
      ctx.strokeStyle = "rgba(255, 255, 255, 0.08)";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(0, 0, r + 7, startA, startA + spanA);
      ctx.stroke();
      ctx.strokeStyle = rRatio < 0.5 ? PALETTE.amber : accent;
      ctx.beginPath();
      ctx.arc(0, 0, r + 7, startA, startA + spanA * rRatio);
      ctx.stroke();

      if (wake > 0.75 && window.innerWidth > 960) {
        const ra = startA + spanA * 0.14;
        ctx.font = '500 8px "Geist Mono", monospace';
        ctx.fillStyle = "rgba(154, 166, 184, 0.76)";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText("RTE", Math.cos(ra) * (r + 17), Math.sin(ra) * (r + 17));
      }
    }

    // --- Radar Sweep Beam (~10s/rev) with soft fading angular phosphor trail ---
    if (!frozen && wake > 0.55) {
      const trailSegs = 20;
      const trailArc = 0.85;
      for (let i = 0; i < trailSegs; i++) {
        const f = i / trailSegs;
        const a0 = sweepAngle - trailArc * (1 - f);
        const a1 = sweepAngle - trailArc * (1 - (i + 1) / trailSegs);
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.arc(0, 0, r - 2, a0, a1);
        ctx.closePath();
        ctx.fillStyle = accent;
        ctx.globalAlpha = 0.012 + f * f * 0.085;
        ctx.fill();
      }
      ctx.globalAlpha = 0.65 * wake;
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(Math.cos(sweepAngle) * (r - 2), Math.sin(sweepAngle) * (r - 2));
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Sweeping daemon heartbeat blip along the outer vernier ring
    if (!frozen && wake > 0.6) {
      const bx = Math.cos(blipAngle) * r;
      const by = Math.sin(blipAngle) * r;
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(0, 0, r, blipAngle - 0.18, blipAngle);
      ctx.stroke();
      ctx.fillStyle = PALETTE.bone;
      ctx.beginPath();
      ctx.arc(bx, by, 2.8 + Math.max(0, pulse * 1.4), 0, Math.PI * 2);
      ctx.fill();
    }

    // --- Layer 2: Continuous 3D Gyroscope + Cursor-Tracking Gimbal + Orbital Nodes ---
    const isLocked = st === "armed" || st === "alert" || isDangerMode();
    const gScale = r * 0.84;
    const gx = springs.gimbalX.x;
    const gy = springs.gimbalY.x;
    const rings = [
      { rad: gScale * 1.0, rx: 1.16 + gy + (1 - wake) * 0.5, ry: 0.24 + gx, rz: gyroAngle * (isLocked ? 0.55 : 0.78), segs: 56, col: accent, nodeCol: PALETTE.bone, nodes: 2, nSpeed: 1.15 },
      { rad: gScale * 0.87, rx: 0.88 + gy * 0.9, ry: -0.62 + gx - (1 - wake) * 0.4, rz: -gyroAngle * (isLocked ? 0.72 : 1.05), segs: 48, col: PALETTE.ice, nodeCol: PALETTE.ice, nodes: 2, nSpeed: -1.45 },
      { rad: gScale * 0.74, rx: 0.42 + gy * 1.1, ry: 1.04 + gx * 0.85, rz: gyroAngle * (isLocked ? 0.85 : 1.38), segs: 44, col: PALETTE.bone, nodeCol: PALETTE.bone, nodes: 2, nSpeed: 1.85 },
    ];
    for (const rg of rings) {
      let prev = null;
      for (let i = 0; i <= rg.segs; i++) {
        const a = (i / rg.segs) * Math.PI * 2;
        const p = proj3D(Math.cos(a) * rg.rad, Math.sin(a) * rg.rad, 0, rg.rx, rg.ry, rg.rz, 520);
        if (prev) {
          const depth = Math.max(0, Math.min(1, (p.z + rg.rad) / (rg.rad * 2)));
          ctx.strokeStyle = rg.col;
          ctx.globalAlpha = (0.16 + depth * 0.56) * alphaScale * wake;
          ctx.lineWidth = 0.85 + depth * 1.05;
          ctx.beginPath();
          ctx.moveTo(prev.x, prev.y);
          ctx.lineTo(p.x, p.y);
          ctx.stroke();
        }
        prev = p;
      }
      if (!frozen) {
        for (let n = 0; n < rg.nodes; n++) {
          const na = gyroAngle * rg.nSpeed + n * Math.PI;
          const np = proj3D(Math.cos(na) * rg.rad, Math.sin(na) * rg.rad, 0, rg.rx, rg.ry, rg.rz, 520);
          const ndepth = Math.max(0, Math.min(1, (np.z + rg.rad) / (rg.rad * 2)));
          ctx.globalAlpha = (0.35 + ndepth * 0.65) * alphaScale * wake;
          ctx.fillStyle = ndepth > 0.55 ? PALETTE.bone : rg.nodeCol;
          ctx.beginPath();
          ctx.arc(np.x, np.y, 1.5 + ndepth * 2.1, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
    ctx.globalAlpha = 1;

    // --- Live Heartbeat Shockwaves (expanding rings on stream heartbeats & daemon ticks) ---
    if (shockwaves.length) {
      for (const sw of shockwaves) {
        const u = Math.min(1, sw.t);
        const eased = 1 - Math.pow(1 - u, 3);
        const sr = r * (0.45 + 0.74 * eased);
        ctx.globalAlpha = (1 - u) * 0.58;
        ctx.strokeStyle = sw.color;
        ctx.lineWidth = 1.8 * (1 - u * 0.5);
        ctx.beginPath();
        ctx.arc(0, 0, sr, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }

    // Quiet optical core backing hub so focal readout & sparkline stay razor legible
    const hub = ctx.createRadialGradient(0, 0, 0, 0, 0, r * 0.47 * wake);
    hub.addColorStop(0, "rgba(8, 10, 14, 0.96)");
    hub.addColorStop(0.76, "rgba(8, 10, 14, 0.88)");
    hub.addColorStop(1, "rgba(8, 10, 14, 0)");
    ctx.fillStyle = hub;
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.47 * wake, 0, Math.PI * 2);
    ctx.fill();

    // --- Layer 3: Harmonic Waveform Membrane ---
    const waveR = r * 0.51 + pulse * 4;
    const wAmp = springs.waveAmp.x + Math.abs(pulse) * 6.5;
    const wPts = 96;
    ctx.beginPath();
    for (let i = 0; i <= wPts; i++) {
      const a = (i / wPts) * Math.PI * 2;
      const breath = frozen ? 0 : Math.sin(simTime * 1.57) * 2.2;
      const h1 = Math.sin(a * 6 + simTime * (frozen ? 0 : 1.9)) * wAmp * 0.55;
      const h2 = Math.cos(a * 11 - simTime * (frozen ? 0 : 2.7)) * wAmp * 0.30;
      const rr = (waveR + breath + h1 + h2) * wake;
      const x = Math.cos(a) * rr;
      const y = Math.sin(a) * rr;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = accent;
    ctx.globalAlpha = (frozen ? 0.25 : 0.72) * wake;
    ctx.lineWidth = 1.45;
    ctx.stroke();

    // Inner quiet datum circle
    ctx.globalAlpha = 0.16 * wake;
    ctx.strokeStyle = PALETTE.bone;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.435 * wake, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = 1;

    // --- Layer 4: Live Micro-Telemetry RAM Sparkline tucked in lower datum arc ---
    const sparkW = r * 0.56;
    const sparkH = Math.max(16, r * 0.105);
    const sparkX = -sparkW * 0.5;
    const sparkY = r * 0.215;
    const pts = ramHistory.slice(-15);
    if (pts.length >= 2 && wake > 0.7) {
      let minV = Math.min(...pts, 440);
      let maxV = Math.max(...pts, 640);
      if (maxV - minV < 80) { minV -= 40; maxV += 40; }

      // Subtle 512 MB threshold hairline if within range
      if (512 >= minV && 512 <= maxV) {
        const ty = sparkY + sparkH - ((512 - minV) / (maxV - minV)) * sparkH;
        ctx.save();
        ctx.setLineDash([2, 3]);
        ctx.strokeStyle = "rgba(255, 85, 26, 0.5)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(sparkX, ty);
        ctx.lineTo(sparkX + sparkW, ty);
        ctx.stroke();
        ctx.restore();
        ctx.font = '500 7px "Geist Mono", monospace';
        ctx.fillStyle = "rgba(255, 85, 26, 0.7)";
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillText("512", sparkX - 4, ty);
      }

      ctx.strokeStyle = (ramFree != null && ramFree < 512) ? PALETTE.vermilion : PALETTE.ice;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      pts.forEach((val, idx) => {
        const sx = sparkX + (idx / (pts.length - 1)) * sparkW;
        const sy = sparkY + sparkH - ((val - minV) / (maxV - minV)) * sparkH;
        if (idx === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      ctx.stroke();

      const lastVal = pts[pts.length - 1];
      const ly = sparkY + sparkH - ((lastVal - minV) / (maxV - minV)) * sparkH;
      ctx.fillStyle = (ramFree != null && ramFree < 512) ? PALETTE.vermilion : PALETTE.bone;
      ctx.beginPath();
      ctx.arc(sparkX + sparkW, ly, 2, 0, Math.PI * 2);
      ctx.fill();
    }

    // --- Layer 5: Focal Tungsten Readout at Center ---
    if (wake > 0.55) {
      const txtAlpha = Math.min(1, (wake - 0.55) / 0.35);
      ctx.globalAlpha = txtAlpha;
      const stamp = STAMPS[st] || st.toUpperCase();
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      // State stamp
      ctx.font = `600 ${Math.round(Math.max(10, r * 0.056))}px "Unbounded", "Manrope", sans-serif`;
      ctx.fillStyle = isDangerMode() ? PALETTE.vermilion : PALETTE.bone;
      ctx.fillText(stamp, 0, -r * 0.115);

      // Free RAM Hero KPI
      const ramTxt = (host.stale || ramFree == null) ? "STALE" : `${Math.round(ramFree)} MB`;
      ctx.font = `600 ${Math.round(Math.max(19, r * 0.118))}px "Geist Mono", monospace`;
      ctx.fillStyle = (ramFree != null && ramFree < 512) ? PALETTE.vermilion : PALETTE.bone;
      ctx.fillText(ramTxt, 0, r * 0.015);

      // Route ratio subline
      const routeTxt = totalRoutes > 0
        ? `${liveRoutes}/${totalRoutes} ROUTES · CD:${routes.cooldowns || 0}`
        : `CD:${routes.cooldowns || 0} · ${(lastSnap && lastSnap.daemon && lastSnap.daemon.alive) ? "DAEMON LIVE" : "STALE"}`;
      ctx.font = `500 ${Math.round(Math.max(9, r * 0.044))}px "Geist Mono", monospace`;
      ctx.fillStyle = PALETTE.slate;
      ctx.fillText(routeTxt, 0, r * 0.135);
      ctx.globalAlpha = 1;
    }

    ctx.restore();
  }

  function drawSignalPulses(cx, cy, rOuter) {
    if (!signalPulses.length) return;
    ctx.save();
    for (let i = signalPulses.length - 1; i >= 0; i--) {
      const sp = signalPulses[i];
      if (sp.t >= 1) {
        signalPulses.splice(i, 1);
        continue;
      }
      let sx = cx + rOuter, sy = cy;
      let ex = stageW, ey = Math.max(56, Math.min(stageH - 60, cy));
      let cpx = (sx + ex) * 0.5, cpy = sy - 38;

      if (sp.kind === "window") {
        const hit = paneAnchors.find((a) => a.hwnd === sp.hwnd) || paneAnchors[0];
        if (!hit) { signalPulses.splice(i, 1); continue; }
        const dx = hit.ax - cx, dy = hit.ay - cy;
        const len = Math.hypot(dx, dy) || 1;
        sx = cx + (dx / len) * (rOuter + 5);
        sy = cy + (dy / len) * (rOuter + 5);
        ex = hit.ax;
        ey = hit.ay;
        cpx = (sx + ex) * 0.5;
        cpy = (sy + ey) * 0.5;
      }

      const pt = (u) => {
        const m = 1 - u;
        return [
          m * m * sx + 2 * m * u * cpx + u * u * ex,
          m * m * sy + 2 * m * u * cpy + u * u * ey,
        ];
      };
      const head = pt(sp.t);
      const tail = pt(Math.max(0, sp.t - 0.18));

      const grad = ctx.createLinearGradient(tail[0], tail[1], head[0], head[1]);
      grad.addColorStop(0, "rgba(237, 239, 242, 0)");
      grad.addColorStop(1, sp.color);
      ctx.strokeStyle = grad;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.moveTo(tail[0], tail[1]);
      ctx.lineTo(head[0], head[1]);
      ctx.stroke();

      ctx.fillStyle = PALETTE.bone;
      ctx.beginPath();
      ctx.arc(head[0], head[1], 3.2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  function renderFrame(now) {
    rafId = 0;
    if (document.hidden) return;
    window.__eloraRafCount = (window.__eloraRafCount || 0) + 1;
    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrameMs) / 1000));
    lastFrameMs = now;

    const st = currentState();
    const frozen = st === "halted" || st === "offline";
    const activeSpin = st === "thinking" || st === "acting" || st === "training";
    const voiceLive = st === "listening" || st === "speaking" || Boolean(lastSnap && lastSnap.voice && lastSnap.voice.speaking);

    springs.armedMix.target = isDangerMode() ? 1 : 0;
    springs.amberMix.target = (!isDangerMode() && (activeSpin || st === "healing")) ? 1 : 0;
    springs.spinRate.target = frozen ? 0 : activeSpin ? 1.35 : isDangerMode() ? 0.44 : 0.68;
    springs.waveAmp.target = frozen ? 0 : voiceLive ? 8.2 : activeSpin ? 5.6 : 3.2;

    const px = stepSpring(springs.parX, dt);
    const py = stepSpring(springs.parY, dt);
    stepSpring(springs.gimbalX, dt);
    stepSpring(springs.gimbalY, dt);
    stepSpring(springs.wake, dt);
    stepSpring(springs.pulse, dt);
    stepSpring(springs.recoil, dt);
    stepSpring(springs.armedMix, dt);
    stepSpring(springs.amberMix, dt);
    const spinRate = stepSpring(springs.spinRate, dt);
    stepSpring(springs.waveAmp, dt);

    if (!frozen) {
      simTime += dt;
      gyroAngle += spinRate * dt;
      blipAngle += (activeSpin ? 1.35 : 0.628) * dt;
      sweepAngle += (activeSpin ? 1.25 : 0.628) * dt;
    }

    for (const sp of signalPulses) {
      sp.t += dt / sp.dur;
    }
    for (let i = shockwaves.length - 1; i >= 0; i--) {
      shockwaves[i].t += dt / shockwaves[i].dur;
      if (shockwaves[i].t >= 1) shockwaves.splice(i, 1);
    }

    drawAtmosphere(px, py, st);
    drawDatumGrid(px, py);
    drawTethers(coreX + px * 0.45, coreY + py * 0.45, coreR * springs.recoil.x);
    drawCore(coreX + px * 0.45, coreY + py * 0.45, coreR, st);
    drawSignalPulses(coreX + px * 0.45, coreY + py * 0.45, coreR * springs.recoil.x);

    if (!REDUCED || (now - bootWallMs < 800)) {
      rafId = requestAnimationFrame(renderFrame);
    }
  }

  function wakeCanvas() {
    if (!rafId && !document.hidden) {
      lastFrameMs = performance.now();
      rafId = requestAnimationFrame(renderFrame);
    }
  }

  /* =====================================================================
     4. STREAM / STATE STORE (real /api/v2/* + seeded /api/events & /api/evolution)
     ===================================================================== */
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

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function countRoutes(routes) {
    const lanes = (routes && routes.lanes) || {};
    let liveRoutes = 0;
    let totalRoutes = 0;
    for (const list of Object.values(lanes)) {
      if (!Array.isArray(list)) continue;
      for (const r of list) {
        totalRoutes += 1;
        if (!r.cooling_down) liveRoutes += 1;
      }
    }
    return { liveRoutes, totalRoutes };
  }

  function flashEl(el) {
    el.classList.add("is-flash");
    setTimeout(() => el.classList.remove("is-flash"), 280);
  }

  function setStale(label) {
    document.body.dataset.stale = label ? "true" : "false";
    tapeStatus.textContent = label ? "STALE" : "LIVE";
    tapeStatus.classList.toggle("is-stale", Boolean(label));
    if (label) {
      staleBadge.classList.remove("is-hidden");
      staleBadge.textContent = label;
    } else {
      staleBadge.classList.add("is-hidden");
    }
  }

  function formatTs(ts) {
    let d;
    if (typeof ts === "number" && ts > 0) d = new Date(ts > 1e12 ? ts : ts * 1000);
    else if (typeof ts === "string" && ts) d = new Date(ts);
    else d = new Date();
    if (Number.isNaN(d.getTime())) d = new Date();
    return d.toTimeString().slice(0, 8);
  }

  function pushTape(entry) {
    tapeEntries.unshift(entry);
    if (tapeEntries.length > 24) tapeEntries.length = 24;
    renderTape();
  }

  function renderTape() {
    clearEl(eventTape);
    const slice = tapeEntries.slice(0, 12);
    if (!slice.length) {
      const p = document.createElement("div");
      p.className = "tape-empty";
      p.textContent = "Waiting for live organism events…";
      eventTape.appendChild(p);
      return;
    }
    for (const ev of slice) {
      const det = document.createElement("details");
      det.className = "tape-row";
      const sum = document.createElement("summary");

      const bar = document.createElement("span");
      const sev = String(ev.level || "info").toLowerCase();
      bar.className = sev === "success" || sev === "ok" ? "tape-bar is-ok"
        : (sev === "error" || sev === "critical") ? "tape-bar is-err"
        : (sev === "warn" || sev === "warning") ? "tape-bar is-warn"
        : "tape-bar";

      const tsEl = document.createElement("span");
      tsEl.className = "tape-ts";
      tsEl.textContent = formatTs(ev.ts);

      const main = document.createElement("div");
      main.className = "tape-main";
      const top = document.createElement("div");
      top.className = "tape-top";
      const kind = document.createElement("span");
      kind.className = "tape-kind";
      kind.textContent = String(ev.kind || "sys").slice(0, 14);
      const metric = document.createElement("span");
      metric.className = "tape-metric";
      metric.textContent = ev.metric ? String(ev.metric) : "";
      top.appendChild(kind);
      top.appendChild(metric);

      const msg = document.createElement("div");
      msg.className = "tape-msg";
      msg.textContent = String(ev.title || "event");
      main.appendChild(top);
      main.appendChild(msg);

      sum.appendChild(bar);
      sum.appendChild(tsEl);
      sum.appendChild(main);
      det.appendChild(sum);

      const pre = document.createElement("pre");
      pre.className = "tape-detail";
      pre.textContent = typeof ev.detail === "string"
        ? (ev.detail || ev.title || "")
        : JSON.stringify(ev.detail || {}, null, 2);
      det.appendChild(pre);
      eventTape.appendChild(det);
    }
  }

  function pushToolTrace(stage, payload) {
    toolTrace.unshift({
      stage,
      tool: payload.tool || stage,
      ms: payload.duration_ms,
      ok: payload.ok !== false,
      score: payload.score,
      payload,
    });
    if (toolTrace.length > 6) toolTrace.length = 6;
    renderToolTrace();
  }

  function renderToolTrace() {
    clearEl(toolNodesEl);
    for (const item of toolTrace) {
      const det = document.createElement("details");
      det.className = "tool-node";
      const sum = document.createElement("summary");
      const left = document.createElement("span");
      left.textContent = `${item.ok ? "●" : "✕"} ${item.tool}`;
      const right = document.createElement("span");
      right.textContent = item.score != null ? `${item.score}/10` : (item.ms != null ? `${item.ms}ms` : item.stage.toUpperCase());
      sum.appendChild(left);
      sum.appendChild(right);
      const pre = document.createElement("pre");
      pre.className = "tool-node-pre";
      pre.textContent = JSON.stringify(item.payload, null, 2);
      det.appendChild(sum);
      det.appendChild(pre);
      toolNodesEl.appendChild(det);
    }
  }

  function renderSnapshot(snap) {
    const prevArmed = lastSnap && lastSnap.authority ? lastSnap.authority.desktop_armed : false;
    const prevState = lastSnap && lastSnap.presence ? lastSnap.presence.state : "standby";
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
    document.body.dataset.ramLow = (host.ram_free_mb != null && host.ram_free_mb < 512) ? "true" : "false";

    stateStamp.textContent = STAMPS[st] || st.toUpperCase();
    gateVal.textContent = auth.desktop_armed ? "ARMED" : "SAFE";
    grantVal.textContent = auth.owner_granted ? (auth.unrestricted ? "UNRESTRICTED" : "GUARDRAILS") : "LOCKED";
    stripCadence.textContent = snap.telemetry_interval_s != null ? `${snap.telemetry_interval_s}s` : "—";
    stripDaemon.textContent = daemon.alive ? `PID ${daemon.pid} · #${daemon.cycles ?? 0}` : "STALE";

    const ramText = (host.stale || host.ram_free_mb == null) ? "STALE" : `${Math.round(host.ram_free_mb)}MB`;
    const ramEl = document.getElementById("tray-host");
    ramEl.textContent = ramText;
    ramEl.classList.toggle("is-warn", host.stale || (host.ram_free_mb != null && host.ram_free_mb < 512));
    if (prevRamStr && prevRamStr !== ramText) flashEl(ramEl);
    prevRamStr = ramText;

    if (!host.stale && host.ram_free_mb != null) {
      const val = Number(host.ram_free_mb);
      if (!ramHistory.length || Math.abs(ramHistory[ramHistory.length - 1] - val) >= 0.5) {
        ramHistory.push(val);
        if (ramHistory.length > 20) ramHistory.shift();
      }
    }

    document.getElementById("tray-route").textContent = `cd:${routes.cooldowns || 0}`;
    document.getElementById("tray-voice").textContent = voice.speaking ? "SPEAK" : (voice.engine || "—");
    document.getElementById("tray-self").textContent = `${training.promoted_runs || 0}/${training.runs || 0}`;
    coreSrSummary.textContent = `ELORA ${st}, RAM ${ramText}, Gate ${gateVal.textContent}, Grant ${grantVal.textContent}`;

    if (daemon.cycles != null && daemon.cycles !== lastCycleSeen) {
      if (lastCycleSeen >= 0) {
        triggerPulse(0.75);
        spawnShockwave(accentHex(st));
        emitSignal("rail", "", accentHex(st));
      }
      lastCycleSeen = daemon.cycles;
    }
    if (!prevArmed && auth.desktop_armed) playWarning();
    if (prevState !== "alert" && st === "alert") {
      triggerRecoil();
      playWarning();
    }
    if (snap.cursor) {
      lastCursor = snap.cursor;
      railCursorTxt.textContent = snap.cursor.slice(-8);
    }

    setStale(snap.stale ? `STALE // ${host.age_s != null ? Math.round(host.age_s) + "s" : "—"}` : "");

    const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
    if (alerts.length > 0) {
      alertStrip.classList.remove("is-hidden");
      const first = alerts[0];
      alertStrip.textContent = `警報 // ${typeof first === "string" ? first : (first.message || first.key || "alert")}`;
    } else {
      alertStrip.classList.add("is-hidden");
    }

    if (activeOrgan) renderOrganDrawer();
    wakeCanvas();
  }

  async function seedTelemetryAndTape() {
    try {
      const [evRes, evoRes] = await Promise.all([
        apiJson("/api/events?kind=all&limit=12", { headers: headers(false) }),
        apiJson("/api/evolution?limit=20", { headers: headers(false) }),
      ]);
      if (evoRes.ok && evoRes.data && evoRes.data.perception && Array.isArray(evoRes.data.perception.ram_series)) {
        const vals = evoRes.data.perception.ram_series
          .map((p) => Number(p.ram_free_mb))
          .filter((n) => Number.isFinite(n));
        if (vals.length) ramHistory = vals.slice(-20);
      }
      if (evRes.ok && evRes.data && Array.isArray(evRes.data.events)) {
        const seeded = evRes.data.events.map((e) => ({
          kind: e.kind || "sys",
          ts: e.ts,
          title: e.title || e.kind || "event",
          detail: e.detail || "",
          level: e.level || "info",
          metric: "",
        }));
        if (seeded.length && !tapeEntries.length) {
          tapeEntries = seeded;
          renderTape();
        }
      }
    } catch (_e) { /* keep live stream authoritative */ }
    wakeCanvas();
  }

  function setStage(stage, status, ms) {
    const idx = STAGE_ORDER.indexOf(stage);
    if (idx < 0) return;
    stageCursor.classList.add("is-visible");
    stageCursor.style.transform = `translateY(${idx * 26}px)`;
    const node = document.querySelector(`.stage-node[data-stage="${stage}"]`);
    if (node) {
      node.classList.remove("is-active", "is-done", "is-err");
      node.classList.add(status === "err" ? "is-err" : status === "done" ? "is-done" : "is-active");
    }
    const msEl = document.getElementById(`ms-${stage}`);
    if (msEl && ms != null) msEl.textContent = `${ms}ms`;
  }

  function resetStages() {
    STAGE_ORDER.forEach((s) => {
      const node = document.querySelector(`.stage-node[data-stage="${s}"]`);
      if (node) node.classList.remove("is-active", "is-done", "is-err");
      const msEl = document.getElementById(`ms-${s}`);
      if (msEl) msEl.textContent = "—";
    });
    stageCursor.classList.remove("is-visible");
    toolTrace = [];
    renderToolTrace();
  }

  function handleStreamEvent(ev) {
    lastEventWallMs = Date.now();
    lastHeartbeatAt = Date.now();
    if (ev.id) {
      lastCursor = ev.id;
      railCursorTxt.textContent = String(ev.id).slice(-8);
    }
    if (ev.type === "heartbeat") {
      const hp = ev.payload || {};
      if (hp.state && (document.body.dataset.state === "offline" || !lastSnap)) {
        document.body.dataset.state = hp.state;
        stateStamp.textContent = STAMPS[hp.state] || String(hp.state).toUpperCase();
      } else if (document.body.dataset.state === "offline" && lastSnap && lastSnap.presence) {
        const rs = lastSnap.presence.state || "standby";
        document.body.dataset.state = rs;
        stateStamp.textContent = STAMPS[rs] || rs.toUpperCase();
      }
      if (hp.stale) setStale("STALE");
      else if (lastSnap && !lastSnap.stale) setStale("");
      if (hp.ram_free_mb != null && !hp.stale) {
        const val = Number(hp.ram_free_mb);
        if (Number.isFinite(val)) {
          ramHistory.push(val);
          if (ramHistory.length > 20) ramHistory.shift();
          if (lastSnap && lastSnap.host) lastSnap.host.ram_free_mb = val;
        }
      }
      spawnShockwave(accentHex(currentState()));
      triggerPulse(0.32);
      wakeCanvas();
      return;
    }
    if (ev.type === "gap") {
      loadSnapshot();
      pushTape({ kind: "stream", ts: ev.ts, title: "cursor gap — resyncing", detail: ev.payload || {}, level: "warn" });
      return;
    }
    if (ev.type === "presence.changed" || ev.type === "halt.changed" || ev.type === "desktop_gate.changed") {
      loadSnapshot();
    }
    const p = ev.payload || {};
    if (ev.type && ev.type.startsWith("stage.")) {
      const stage = ev.type.slice(6);
      const st = p.ok === false ? "err" : (stage === "execute" || stage === "verify" || stage === "judge") ? "done" : "active";
      setStage(stage, st, p.duration_ms);
      pushToolTrace(stage, p);
      emitSignal("rail", "", p.ok === false ? PALETTE.vermilion : PALETTE.amber);
      triggerPulse(0.65);
      if (p.ok !== false && (stage === "judge" || stage === "execute")) playChime();
      if (stage === "judge" && p.score != null) sheetScore.textContent = `SCORE ${p.score}/10`;
    } else {
      emitSignal("rail", "", ev.severity === "error" ? PALETTE.vermilion : accentHex(currentState()));
      triggerPulse(0.42);
    }
    pushTape({
      kind: ev.organ || "sys",
      ts: ev.ts || Date.now(),
      title: p.tool ? `${ev.type} · ${p.tool}` : `${ev.type}`,
      detail: p,
      level: ev.severity || "info",
      metric: p.duration_ms != null ? `${p.duration_ms}ms` : (p.score != null ? `${p.score}/10` : ""),
    });
    wakeCanvas();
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
      lastHeartbeatAt = Date.now();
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

  /* =====================================================================
     5. RADAR CONTROLLER (balanced orbital arc + tethers + throttled drag)
     ===================================================================== */
  function isMaximized(win, scr) {
    return !win.minimized && scr.width > 0 && scr.height > 0
      && win.w >= scr.width * 0.88 && win.h >= scr.height * 0.84;
  }

  function addBrackets(el) {
    for (const cls of ["tl", "tr", "bl", "br"]) {
      const b = document.createElement("div");
      b.className = `bracket ${cls}`;
      b.setAttribute("aria-hidden", "true");
      el.appendChild(b);
    }
  }

  function measurePaneAnchors() {
    if (window.innerWidth <= 960) {
      paneAnchors = [];
      return;
    }
    const cRect = chamber.getBoundingClientRect();
    const out = [];
    windowRadar.querySelectorAll(".radar-pane").forEach((el) => {
      const r = el.getBoundingClientRect();
      const side = el.dataset.side || "left";
      const ax = (side === "left" ? r.right : r.left) - cRect.left;
      const ay = (r.top + r.height * 0.5) - cRect.top;
      out.push({
        hwnd: el.dataset.hwnd || "",
        ax,
        ay,
        w: el.dataset.w || "",
        h: el.dataset.h || "",
        flag: el.dataset.flag || "",
      });
    });
    paneAnchors = out;
  }

  function placeOrbitalPane(el, side, rowIdx, rowCount) {
    const pw = Math.max(176, Math.min(220, Math.round(stageW * 0.19)));
    const ph = 84;
    const midRow = (rowCount - 1) * 0.5;
    const dy = rowIdx - midRow;
    const spacing = Math.min(132, Math.max(98, (stageH - 280) / Math.max(1, rowCount)));
    const py = Math.round(coreY - ph * 0.5 + dy * spacing);
    const curveInset = Math.abs(dy) * 18;
    const px = side === "left"
      ? Math.round(24 + curveInset)
      : Math.round(stageW - pw - 24 - curveInset);
    const isFocused = el.dataset.hwnd === focusedHwnd;
    const rotY = isFocused ? 0 : (side === "left" ? 11 : -11);
    const z = isFocused ? 40 : Math.round(12 - Math.abs(dy) * 18);

    el.dataset.side = side;
    el.style.width = `${pw}px`;
    el.style.height = `${ph}px`;
    el.style.transform = `translate3d(${px}px, ${Math.max(54, Math.min(stageH - ph - 140, py))}px, ${z}px) rotateY(${rotY}deg)`;
    el.classList.toggle("is-focused", isFocused);
  }

  async function desktopAction(kind, args) {
    emitSignal("window", args.hwnd || "", PALETTE.amber);
    const res = await apiJson("/api/v2/desktop/action", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ kind, args }),
    });
    if (!res.ok) {
      pushTape({
        kind: "desktop",
        ts: Date.now(),
        title: `${kind} blocked (${res.data.error_code || res.status})`,
        detail: res.data,
        level: "error",
      });
      triggerRecoil();
      playWarning();
    } else {
      playChime();
      pushTape({
        kind: "desktop",
        ts: Date.now(),
        title: `${kind} ok`,
        detail: args,
        level: "success",
      });
      setTimeout(loadWindows, 140);
    }
    return res;
  }

  function renderWindows() {
    clearEl(windowRadar);
    const wins = (lastWindows.windows || []).slice(0, 6);
    const scr = lastWindows.screen || { left: 0, top: 0, width: 1920, height: 1080 };
    document.getElementById("tray-desktop").textContent = `${wins.length} win`;
    radarEmpty.classList.toggle("is-hidden", wins.length > 0);

    const mobile = window.innerWidth <= 960;
    const leftGroup = [];
    const rightGroup = [];
    wins.forEach((win, idx) => {
      const cx = (win.x + win.w * 0.5) - scr.left;
      if (isMaximized(win, scr) || win.minimized) {
        if (leftGroup.length <= rightGroup.length) leftGroup.push(win);
        else rightGroup.push(win);
      } else if (cx < scr.width * 0.5 && leftGroup.length < 3) {
        leftGroup.push(win);
      } else if (rightGroup.length < 3) {
        rightGroup.push(win);
      } else {
        (idx % 2 === 0 ? leftGroup : rightGroup).push(win);
      }
    });

    const mountPane = (win, side, rowIdx, rowCount) => {
      const pane = document.createElement("div");
      const maxFlag = isMaximized(win, scr);
      const stateFlag = win.minimized ? "MIN" : (maxFlag ? "MAX" : "");
      pane.className = `radar-pane${win.minimized ? " is-min" : ""}`;
      pane.tabIndex = 0;
      pane.dataset.hwnd = String(win.hwnd || "");
      pane.dataset.w = String(win.w || 0);
      pane.dataset.h = String(win.h || 0);
      pane.dataset.flag = stateFlag;
      addBrackets(pane);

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
          playClick();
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
        playClick();
        desktopAction("desktop.close_window", { hwnd: win.hwnd });
      });
      acts.appendChild(closeBtn);
      top.appendChild(proc);
      top.appendChild(acts);

      const ttl = document.createElement("div");
      ttl.className = "pane-title";
      ttl.textContent = win.title || "(untitled)";

      const foot = document.createElement("div");
      foot.className = "pane-foot";
      const rect = document.createElement("span");
      rect.className = "pane-rect";
      rect.textContent = `${win.w}×${win.h}`;
      foot.appendChild(rect);
      if (stateFlag) {
        const flagEl = document.createElement("span");
        flagEl.className = `pane-state ${stateFlag === "MAX" ? "is-max" : "is-min"}`;
        flagEl.textContent = stateFlag;
        foot.appendChild(flagEl);
      }

      pane.appendChild(top);
      pane.appendChild(ttl);
      pane.appendChild(foot);

      if (!mobile) placeOrbitalPane(pane, side, rowIdx, rowCount);

      pane.addEventListener("pointerenter", () => {
        hoveredHwnd = String(win.hwnd || "");
        emitSignal("window", hoveredHwnd, accentHex(currentState()));
        playClick();
        wakeCanvas();
      });
      pane.addEventListener("pointerleave", () => {
        if (hoveredHwnd === String(win.hwnd || "")) hoveredHwnd = "";
        wakeCanvas();
      });
      pane.addEventListener("pointerdown", (ev) => {
        if (ev.target.closest("button")) return;
        focusedHwnd = String(win.hwnd || "");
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
    };

    leftGroup.forEach((w, i) => mountPane(w, "left", i, leftGroup.length));
    rightGroup.forEach((w, i) => mountPane(w, "right", i, rightGroup.length));
    requestAnimationFrame(() => {
      measurePaneAnchors();
      wakeCanvas();
    });
  }

  window.addEventListener("pointermove", (ev) => {
    if (!REDUCED && !document.hidden && window.innerWidth > 960) {
      const nx = (ev.clientX / window.innerWidth) * 2 - 1;
      const ny = (ev.clientY / window.innerHeight) * 2 - 1;
      springs.parX.target = Math.max(-10, Math.min(10, nx * 10));
      springs.parY.target = Math.max(-8, Math.min(8, ny * 8));
      springs.gimbalX.target = Math.max(-0.34, Math.min(0.34, nx * 0.34));
      springs.gimbalY.target = Math.max(-0.28, Math.min(0.28, -ny * 0.28));
      wakeCanvas();
    }
    if (!dragging) return;
    if (!lastSnap || !lastSnap.authority.desktop_armed) {
      dragging = null;
      return;
    }
    const now = performance.now();
    if (now - dragging.lastSend < 120) return;
    dragging.lastSend = now;
    const scr = lastWindows.screen || { width: 1920, height: 1080 };
    const sx = scr.width / Math.max(1, stageW);
    const sy = scr.height / Math.max(1, stageH);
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
      if (activeOrgan === "desktop") renderOrganDrawer();
    }
  }

  /* =====================================================================
     6. CONSOLE / DRAWER / PALETTE UI
     ===================================================================== */
  function showSheet(tag, text, score) {
    sheetTag.textContent = tag || "OUTPUT";
    sheetBody.textContent = text;
    if (score != null) sheetScore.textContent = `SCORE ${score}/10`;
    outputSheet.classList.remove("is-hidden");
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

  function renderOrganDrawer() {
    if (!activeOrgan) return;
    clearEl(drawerBody);
    const snap = lastSnap;
    const labels = {
      desktop: "01 // DESKTOP",
      host: "02 // HOST",
      route: "03 // ROUTE",
      voice: "04 // VOICE",
      self: "05 // SELF",
    };
    drawerTitle.textContent = labels[activeOrgan] || "ORGAN";
    if (!snap) {
      drawerBody.appendChild(kvCell("STATUS", "WAITING SNAPSHOT"));
      return;
    }

    if (activeOrgan === "desktop") {
      const wins = lastWindows.windows || [];
      drawerBody.appendChild(kvCell("EXTERNAL WINS", String(wins.length)));
      drawerBody.appendChild(kvCell("GATE", snap.authority.desktop_armed ? "ARMED" : "SAFE", snap.authority.desktop_armed));
      drawerBody.appendChild(kvCell("GRANT", snap.authority.owner_granted ? (snap.authority.unrestricted ? "UNRESTRICTED" : "GUARDRAILS") : "LOCKED", snap.authority.unrestricted));
      drawerBody.appendChild(kvCell("CADENCE", `${snap.telemetry_interval_s}s`));
      if (wins.length) {
        const list = document.createElement("div");
        list.className = "drawer-list";
        wins.slice(0, 6).forEach((w) => {
          const row = document.createElement("div");
          row.className = "drawer-row";
          const lbl = document.createElement("span");
          lbl.className = "drawer-row-lbl";
          lbl.textContent = `${w.process}: ${w.title}`;
          const val = document.createElement("span");
          val.className = "drawer-row-val";
          val.textContent = `${w.w}×${w.h}`;
          row.appendChild(lbl);
          row.appendChild(val);
          list.appendChild(row);
        });
        drawerBody.appendChild(list);
      }
    } else if (activeOrgan === "host") {
      const h = snap.host || {};
      const d = snap.daemon || {};
      drawerBody.appendChild(kvCell("RAM FREE", h.ram_free_mb != null ? `${Math.round(h.ram_free_mb)} MB` : "STALE", h.stale || (h.ram_free_mb != null && h.ram_free_mb < 512)));
      drawerBody.appendChild(kvCell("RAM TOTAL", h.ram_total_mb != null ? `${Math.round(h.ram_total_mb)} MB` : "STALE"));
      drawerBody.appendChild(kvCell("C: FREE", h.c_free_gb != null ? `${h.c_free_gb} GB` : "STALE", h.stale));
      drawerBody.appendChild(kvCell("DAEMON", d.alive ? `PID ${d.pid}` : "STALE", !d.alive));
      drawerBody.appendChild(kvCell("CYCLES", String(d.cycles ?? "—")));
      drawerBody.appendChild(kvCell("AGE", h.age_s != null ? `${h.age_s}s` : "STALE", h.stale));
    } else if (activeOrgan === "route") {
      const { liveRoutes, totalRoutes } = countRoutes(snap.routes);
      drawerBody.appendChild(kvCell("LIVE / TOTAL", `${liveRoutes} / ${totalRoutes}`));
      drawerBody.appendChild(kvCell("COOLDOWNS", String((snap.routes && snap.routes.cooldowns) || 0), Boolean(snap.routes && snap.routes.cooldowns)));
      const lanes = (snap.routes && snap.routes.lanes) || {};
      const list = document.createElement("div");
      list.className = "drawer-list";
      for (const [lname, arr] of Object.entries(lanes)) {
        const best = arr && arr[0];
        const row = document.createElement("div");
        row.className = "drawer-row";
        const lbl = document.createElement("span");
        lbl.className = "drawer-row-lbl";
        lbl.textContent = `${lname.toUpperCase()} · ${best ? best.model : "none"}`;
        const val = document.createElement("span");
        val.className = "drawer-row-val";
        val.textContent = best && best.ok_rate != null ? `${Math.round(best.ok_rate * 100)}%` : "—";
        row.appendChild(lbl);
        row.appendChild(val);
        list.appendChild(row);
      }
      drawerBody.appendChild(list);
    } else if (activeOrgan === "voice") {
      const v = snap.voice || {};
      const wk = snap.wake || {};
      drawerBody.appendChild(kvCell("ENGINE", v.engine || "—"));
      drawerBody.appendChild(kvCell("PROFILE", v.active_name || "—"));
      drawerBody.appendChild(kvCell("SPEAKING", v.speaking ? "ACTIVE" : "IDLE", v.speaking));
      drawerBody.appendChild(kvCell("WAKE MIC", wk.alive ? (wk.device || "default") : "STALE", !wk.alive));
    } else if (activeOrgan === "self") {
      const t = snap.training || {};
      const lat = t.latest;
      const q = (snap.daemon && snap.daemon.queue) || {};
      drawerBody.appendChild(kvCell("PROMOTED", `${t.promoted_runs || 0} / ${t.runs || 0}`));
      drawerBody.appendChild(kvCell("RUNNING", t.running ? "ACTIVE" : "IDLE", t.running));
      drawerBody.appendChild(kvCell("LATEST DELTA", lat && lat.delta != null ? `${Math.round(lat.baseline_rate * 100)}% → ${Math.round(lat.treatment_rate * 100)}%` : "—"));
      drawerBody.appendChild(kvCell("QUEUE", `${q.done || 0} ok / ${q.failed || 0} err`));
    }
  }

  function toggleOrgan(name) {
    playClick();
    if (activeOrgan === name) {
      activeOrgan = "";
      organDrawer.classList.add("is-hidden");
    } else {
      activeOrgan = name;
      organDrawer.classList.remove("is-hidden");
      renderOrganDrawer();
      if (name === "desktop") loadWindows();
    }
    document.querySelectorAll(".tray-key").forEach((b) => {
      const on = b.dataset.organ === activeOrgan;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-expanded", on ? "true" : "false");
    });
  }

  async function triggerHalt() {
    playHalt();
    triggerRecoil();
    const res = await apiJson("/api/v2/halt", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ reason: "owner_halt_v2" }),
    });
    if (res.ok) {
      dragging = null;
      await loadSnapshot();
      showSheet("HALT", "停止 // HALT acknowledged. Desktop gate disarmed, actuation paused.", null);
      pushTape({ kind: "authority", ts: Date.now(), title: "停止 // HALT acknowledged", detail: res.data, level: "critical" });
    }
  }

  /* Controls binding */
  document.querySelectorAll(".tray-key").forEach((btn) => {
    btn.addEventListener("click", () => toggleOrgan(btn.dataset.organ || "desktop"));
  });
  drawerClose.addEventListener("click", () => {
    if (activeOrgan) toggleOrgan(activeOrgan);
  });
  sheetClose.addEventListener("click", () => {
    playClick();
    outputSheet.classList.add("is-hidden");
  });

  gateToggle.addEventListener("click", async () => {
    playClick();
    const currentlyArmed = lastSnap && lastSnap.authority.desktop_armed;
    const res = await apiJson("/api/v2/desktop/arm", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ armed: !currentlyArmed }),
    });
    if (!res.ok) {
      triggerRecoil();
      playWarning();
      pushTape({ kind: "authority", ts: Date.now(), title: `gate refused (${res.data.error_code || res.status})`, detail: res.data, level: "error" });
      showSheet("AUTHORITY", `Desktop gate refused: ${res.data.error_code || res.status}`, null);
    } else {
      await loadSnapshot();
      renderWindows();
    }
  });

  haltBtn.addEventListener("click", triggerHalt);
  haltBtnMob.addEventListener("click", triggerHalt);

  scanBtn.addEventListener("click", () => {
    playClick();
    triggerPulse(0.6);
    loadWindows();
  });

  waveBtn.addEventListener("click", async () => {
    playClick();
    triggerPulse(1.0);
    emitSignal("rail", "", accentHex(currentState()));
    await loadSnapshot();
    playChime();
    if (lastSnap) {
      const h = lastSnap.host || {};
      const d = lastSnap.daemon || {};
      showSheet(
        "WAVE // VITALS",
        `RAM ${h.ram_free_mb ?? "STALE"} / ${h.ram_total_mb ?? "—"} MB · C: ${h.c_free_gb ?? "STALE"} GB · Daemon ${d.alive ? "PID " + d.pid : "STALE"} · State ${lastSnap.presence.state}`,
        null,
      );
    }
  });

  voiceTestBtn.addEventListener("click", async () => {
    playClick();
    triggerPulse(0.7);
    const res = await apiJson("/api/voice/studio/render", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ text: "ELORA spatial chamber online.", play: true }),
    });
    pushTape({ kind: "voice", ts: Date.now(), title: res.ok ? "voice render dispatched" : "voice render failed", detail: res.data, level: res.ok ? "success" : "error" });
    if (res.ok) playChime();
    else showSheet("VOICE", `Voice test error: ${res.data.error_code || res.status}`, null);
  });

  sfxBtn.addEventListener("click", () => {
    sfxEnabled = !sfxEnabled;
    syncSfxBtn();
    try { localStorage.setItem("elora_v2_sfx", sfxEnabled ? "1" : "0"); } catch (_e) { /* ignore */ }
    if (sfxEnabled) playClick();
  });

  micBtn.addEventListener("click", async () => {
    playClick();
    micBtn.classList.add("is-listening");
    triggerPulse(0.75);
    try {
      const res = await apiJson("/api/voice/listen", {
        method: "POST",
        headers: headers(true),
        body: JSON.stringify({ timeout: 5.0 }),
      });
      if (res.ok && res.data && res.data.text) {
        cmdInput.value = res.data.text;
        showSheet("MIC // STT", `Heard: ${res.data.text}`, null);
        playChime();
      } else {
        showSheet("MIC // STT", `Mic returned: ${(res.data && (res.data.error_code || res.data.error)) || "no speech"}`, null);
      }
    } catch (_e) {
      showSheet("MIC // STT", "Microphone listen request failed.", null);
    } finally {
      micBtn.classList.remove("is-listening");
    }
  });

  cmdForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const msg = cmdInput.value.trim();
    if (!msg) return;
    playClick();
    cmdInput.value = "";
    sendBtn.disabled = true;
    resetStages();
    sheetScore.textContent = "SCORE —";
    showSheet(`CMD // ${cmdLane.value.toUpperCase()}`, "Routing…", null);
    emitSignal("rail", "", PALETTE.amber);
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
          try {
            const obj = JSON.parse(line);
            if (obj.event === "done") {
              showSheet(`CMD // ${cmdLane.value.toUpperCase()}`, obj.text || obj.error_code || "Done.", obj.score);
              playChime();
            }
          } catch (_e) { /* skip */ }
        }
      }
    } catch (_e) {
      showSheet("CMD // ERROR", "Request failed.", null);
      playWarning();
    } finally {
      sendBtn.disabled = false;
    }
  });

  /* Command Palette (Ctrl+K) */
  const PALETTE_ITEMS = [
    { cat: "ORGAN", label: "Toggle 01 DESKTOP drawer", run: () => toggleOrgan("desktop") },
    { cat: "ORGAN", label: "Toggle 02 HOST drawer", run: () => toggleOrgan("host") },
    { cat: "ORGAN", label: "Toggle 03 ROUTE drawer", run: () => toggleOrgan("route") },
    { cat: "ORGAN", label: "Toggle 04 VOICE drawer", run: () => toggleOrgan("voice") },
    { cat: "ORGAN", label: "Toggle 05 SELF drawer", run: () => toggleOrgan("self") },
    { cat: "LANE", label: "Switch lane → fast", run: () => { cmdLane.value = "fast"; } },
    { cat: "LANE", label: "Switch lane → coding", run: () => { cmdLane.value = "coding"; } },
    { cat: "LANE", label: "Switch lane → reasoning", run: () => { cmdLane.value = "reasoning"; } },
    { cat: "LANE", label: "Switch lane → vision", run: () => { cmdLane.value = "vision"; } },
    { cat: "ACTION", label: "Scan open Windows", run: () => scanBtn.click() },
    { cat: "ACTION", label: "Wave (pulse + refresh vitals)", run: () => waveBtn.click() },
    { cat: "ACTION", label: "Test voice", run: () => voiceTestBtn.click() },
    { cat: "ACTION", label: "Clear route cooldowns", run: () => apiJson("/api/cooldowns/clear", { method: "POST", headers: headers(true), body: "{}" }).then((r) => pushTape({ kind: "route", ts: Date.now(), title: "cooldowns cleared", detail: r.data, level: r.ok ? "success" : "error" })) },
    { cat: "SAFETY", label: "Audit shield (/api/defense)", run: () => apiJson("/api/defense", { headers: headers(false) }).then((r) => { pushTape({ kind: "defense", ts: Date.now(), title: "defense audit", detail: r.data, level: "info" }); showSheet("DEFENSE AUDIT", JSON.stringify(r.data, null, 2).slice(0, 600), null); }) },
    { cat: "SAFETY", label: "停止 // HALT ELORA", run: triggerHalt },
  ];

  function renderPalette(q) {
    clearEl(paletteList);
    const needle = String(q || "").trim().toLowerCase();
    PALETTE_ITEMS
      .filter((it) => !needle || it.label.toLowerCase().includes(needle) || it.cat.toLowerCase().includes(needle))
      .forEach((it) => {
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
        btn.addEventListener("click", () => { closePalette(); playClick(); it.run(); });
        paletteList.appendChild(btn);
      });
  }

  function openPalette() {
    playClick();
    paletteBackdrop.classList.remove("is-hidden");
    paletteInput.value = "";
    renderPalette("");
    paletteInput.focus();
  }
  function closePalette() {
    paletteBackdrop.classList.add("is-hidden");
    wakeCanvas();
  }

  cmdBtn.addEventListener("click", openPalette);
  paletteChip.addEventListener("click", openPalette);
  paletteClose.addEventListener("click", closePalette);
  paletteInput.addEventListener("input", () => renderPalette(paletteInput.value));
  paletteBackdrop.addEventListener("click", (ev) => { if (ev.target === paletteBackdrop) closePalette(); });

  window.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      if (paletteBackdrop.classList.contains("is-hidden")) openPalette();
      else closePalette();
    } else if (ev.key === "Escape") {
      if (!paletteBackdrop.classList.contains("is-hidden")) closePalette();
      else if (activeOrgan) toggleOrgan(activeOrgan);
    } else if (ev.altKey && ev.shiftKey && ev.key.toLowerCase() === "h") {
      ev.preventDefault();
      triggerHalt();
    }
  });

  window.addEventListener("resize", () => {
    resizeCanvas();
    renderWindows();
    wakeCanvas();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (streamAbort) streamAbort.abort();
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    } else {
      loadSnapshot();
      loadWindows();
      runStream();
      wakeCanvas();
    }
  });

  // Independent stale watchdog (marks offline if no heartbeat > 12s)
  setInterval(() => {
    if (document.hidden) return;
    if (Date.now() - lastHeartbeatAt > 12000) {
      document.body.dataset.state = "offline";
      stateStamp.textContent = STAMPS.offline;
      setStale("STALE // NO HEARTBEAT");
      wakeCanvas();
    }
  }, 2000);

  // Boot sequence (700ms wake choreography via critically damped springs)
  syncSfxBtn();
  resizeCanvas();
  renderTape();
  wakeCanvas();
  Promise.all([loadSnapshot(), seedTelemetryAndTape()]).then(() => {
    loadWindows();
    runStream();
  });
})();
