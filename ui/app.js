(() => {
  "use strict";

  const tokenMeta = document.querySelector('meta[name="elora-token"]');
  const token = tokenMeta ? tokenMeta.content : "";

  const statusPill = document.getElementById("status-pill");
  const laneSelect = document.getElementById("lane-select");
  const laneTabs = Array.from(document.querySelectorAll(".lane-tab"));
  const noMemoryBox = document.getElementById("no-memory");
  const newChatBtn = document.getElementById("new-chat-btn");
  const stopServerBtn = document.getElementById("stop-server-btn");
  const heroEl = document.getElementById("hero");
  const messagesEl = document.getElementById("messages");
  const thinkingEl = document.getElementById("thinking");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("prompt-input");
  const sendBtn = document.getElementById("send-btn");
  const quickCards = Array.from(document.querySelectorAll(".quick-card"));
  const telemetryLane = document.getElementById("telemetry-lane");
  const telemetryMemory = document.getElementById("telemetry-memory");
  const telemetryModel = document.getElementById("telemetry-model");

  const LANE_LABELS = {
    fast: "FAST",
    coding: "CODE",
    reasoning: "LOGIC",
    vision: "VISION",
  };

  let sessionId = "";
  let busy = false;
  let stopped = false;

  function apiHeaders(includeJson) {
    const headers = {
      "X-Elora-Client": "ui",
      "X-Elora-Token": token,
    };
    if (includeJson) {
      headers["Content-Type"] = "application/json";
    }
    return headers;
  }

  function setStatus(text, kind) {
    statusPill.textContent = text;
    statusPill.className = "status-pill";
    if (kind === "ok") {
      statusPill.classList.add("is-ok");
    } else if (kind === "failover") {
      statusPill.classList.add("is-failover");
    } else if (kind === "error") {
      statusPill.classList.add("is-error");
    }
  }

  function syncHeroVisibility() {
    if (!heroEl) {
      return;
    }
    if (messagesEl.children.length > 0) {
      heroEl.classList.add("is-hidden");
    } else {
      heroEl.classList.remove("is-hidden");
    }
  }

  function syncLaneUI(laneName) {
    if (laneSelect.value !== laneName) {
      laneSelect.value = laneName;
    }
    for (const tab of laneTabs) {
      const active = tab.dataset.lane === laneName;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (telemetryLane) {
      telemetryLane.textContent = `LANE: ${LANE_LABELS[laneName] || laneName.toUpperCase()}`;
    }
  }

  function syncMemoryUI() {
    if (telemetryMemory) {
      telemetryMemory.textContent = noMemoryBox.checked ? "MEM: STEALTH" : "MEM: ON";
    }
  }

  function autoResizeInput() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 140)}px`;
  }

  function appendMessage(role, text, meta) {
    const card = document.createElement("div");
    card.className = `msg msg-${role}`;
    if (meta) {
      const metaEl = document.createElement("span");
      metaEl.className = "msg-meta";
      metaEl.textContent = meta;
      card.appendChild(metaEl);
    }
    const bodyEl = document.createElement("div");
    bodyEl.textContent = text;
    card.appendChild(bodyEl);
    messagesEl.appendChild(card);
    syncHeroVisibility();
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function setControlsDisabled(disabled) {
    input.disabled = disabled;
    sendBtn.disabled = disabled;
    laneSelect.disabled = disabled;
    for (const tab of laneTabs) {
      tab.disabled = disabled;
    }
    for (const card of quickCards) {
      card.disabled = disabled;
    }
    noMemoryBox.disabled = disabled;
    newChatBtn.disabled = disabled;
    stopServerBtn.disabled = disabled || stopped;
  }

  async function refreshStatus() {
    try {
      const resp = await fetch("/api/status", {
        method: "GET",
        headers: apiHeaders(false),
      });
      if (!resp.ok) {
        setStatus(`STATUS ERROR (${resp.status})`, "error");
        return;
      }
      const data = await resp.json();
      if (!data.ok) {
        setStatus("STATUS UNAVAILABLE", "error");
        return;
      }
      const laneNames = Object.keys(data.lanes || {});
      if (laneNames.length > 0) {
        const previous = laneSelect.value;
        while (laneSelect.firstChild) {
          laneSelect.removeChild(laneSelect.firstChild);
        }
        for (const name of laneNames) {
          const opt = document.createElement("option");
          opt.value = name;
          opt.textContent = name;
          laneSelect.appendChild(opt);
        }
        const chosen = laneNames.includes(previous) ? previous : laneNames[0];
        syncLaneUI(chosen);
      }
      let enabledCount = 0;
      for (const targets of Object.values(data.lanes || {})) {
        if (Array.isArray(targets)) {
          enabledCount += targets.filter((t) => t && t.enabled).length;
        }
      }
      const modeTag = enabledCount > 0 ? `${enabledCount} live` : "0 live";
      setStatus(
        `READY · ${modeTag} · cd:${data.cooldowns} · sess:${data.active_sessions}`,
        enabledCount > 0 ? "ok" : "failover"
      );
      if (telemetryModel && enabledCount === 0) {
        telemetryModel.textContent = "ROUTE: NO ENABLED LANES";
      } else if (telemetryModel && messagesEl.children.length === 0) {
        telemetryModel.textContent = "ROUTE: STANDBY";
      }
    } catch (_err) {
      setStatus("CORE OFFLINE", "error");
    }
  }

  async function sendMessage(text) {
    if (busy || stopped) {
      return;
    }
    busy = true;
    sendBtn.disabled = true;
    if (thinkingEl) {
      thinkingEl.classList.remove("is-hidden");
    }
    appendMessage("user", text, noMemoryBox.checked ? "MASTER · STEALTH" : "MASTER");
    setStatus("ROUTING…", "");

    try {
      const payload = {
        message: text,
        lane: laneSelect.value,
        no_memory: Boolean(noMemoryBox.checked),
      };
      if (sessionId && !noMemoryBox.checked) {
        payload.session_id = sessionId;
      }

      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify(payload),
      });
      const data = await resp.json();

      if (data.session_id && !noMemoryBox.checked) {
        sessionId = data.session_id;
      }

      const failoverCount = Array.isArray(data.fallback_from) ? data.fallback_from.length : 0;
      const provider = data.provider || "none";
      const model = data.model || "none";
      const latency = typeof data.latency_ms === "number" ? `${data.latency_ms}ms` : "-";
      const failoverText = failoverCount > 0 ? `failover:${failoverCount}` : "direct";
      const pillText = `${provider} · ${model} · ${latency} · ${failoverText}`;

      if (data.ok) {
        setStatus(pillText, failoverCount > 0 ? "failover" : "ok");
        if (telemetryModel) {
          telemetryModel.textContent = `ROUTE: ${provider.toUpperCase()} (${latency})`;
        }
        appendMessage("assistant", data.text || "", `ELORA · ${pillText}`);
      } else {
        const err = data.error_code || data.outcome || `http_${resp.status}`;
        setStatus(`${pillText} · ${err}`, "error");
        if (telemetryModel) {
          telemetryModel.textContent = `ROUTE: ${err.toUpperCase()}`;
        }
        appendMessage("system", `Request failed: ${err}`, pillText);
      }
    } catch (_err) {
      setStatus("LINK FAILED", "error");
      appendMessage("system", "Network error communicating with ELORA server.", "");
    } finally {
      busy = false;
      if (thinkingEl) {
        thinkingEl.classList.add("is-hidden");
      }
      if (!stopped) {
        sendBtn.disabled = false;
        input.focus();
      }
    }
  }

  for (const tab of laneTabs) {
    tab.addEventListener("click", () => {
      if (busy || stopped) {
        return;
      }
      const lane = tab.dataset.lane;
      if (lane) {
        syncLaneUI(lane);
      }
    });
  }

  laneSelect.addEventListener("change", () => {
    syncLaneUI(laneSelect.value);
  });

  noMemoryBox.addEventListener("change", () => {
    syncMemoryUI();
  });

  for (const card of quickCards) {
    card.addEventListener("click", () => {
      if (busy || stopped) {
        return;
      }
      const targetLane = card.dataset.lane;
      const prompt = card.dataset.prompt;
      if (targetLane) {
        syncLaneUI(targetLane);
      }
      if (prompt) {
        sendMessage(prompt);
      }
    });
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) {
      return;
    }
    input.value = "";
    autoResizeInput();
    sendMessage(text);
  });

  input.addEventListener("input", autoResizeInput);

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && document.activeElement !== input && !stopped) {
      event.preventDefault();
      input.focus();
    }
  });

  newChatBtn.addEventListener("click", () => {
    if (busy || stopped) {
      return;
    }
    sessionId = "";
    while (messagesEl.firstChild) {
      messagesEl.removeChild(messagesEl.firstChild);
    }
    syncHeroVisibility();
    refreshStatus();
    input.focus();
  });

  stopServerBtn.addEventListener("click", async () => {
    if (stopped) {
      return;
    }
    stopped = true;
    setControlsDisabled(true);
    setStatus("HALTING…", "error");
    try {
      await fetch("/api/shutdown", {
        method: "POST",
        headers: apiHeaders(true),
        body: "{}",
      });
      setStatus("CORE HALTED", "error");
      appendMessage("system", "ELORA server has been stopped cleanly.", "");
    } catch (_err) {
      setStatus("CORE HALTED", "error");
    }
  });

  syncLaneUI(laneSelect.value || "fast");
  syncMemoryUI();
  syncHeroVisibility();
  refreshStatus();
})();
