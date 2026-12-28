(() => {
  "use strict";

  const tokenMeta = document.querySelector('meta[name="elora-token"]');
  const token = tokenMeta ? tokenMeta.content : "";

  const statusPill = document.getElementById("status-pill");
  const laneSelect = document.getElementById("lane-select");
  const noMemoryBox = document.getElementById("no-memory");
  const newChatBtn = document.getElementById("new-chat-btn");
  const stopServerBtn = document.getElementById("stop-server-btn");
  const messagesEl = document.getElementById("messages");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("prompt-input");
  const sendBtn = document.getElementById("send-btn");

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
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function setControlsDisabled(disabled) {
    input.disabled = disabled;
    sendBtn.disabled = disabled;
    laneSelect.disabled = disabled;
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
        setStatus(`status error (${resp.status})`, "error");
        return;
      }
      const data = await resp.json();
      if (!data.ok) {
        setStatus("status unavailable", "error");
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
        if (laneNames.includes(previous)) {
          laneSelect.value = previous;
        }
      }
      setStatus(
        `ready · ${laneNames.length} lanes · cooldowns:${data.cooldowns} · sessions:${data.active_sessions}`,
        "ok"
      );
    } catch (_err) {
      setStatus("offline", "error");
    }
  }

  async function sendMessage(text) {
    if (busy || stopped) {
      return;
    }
    busy = true;
    sendBtn.disabled = true;
    appendMessage("user", text, noMemoryBox.checked ? "you (no-memory)" : "you");
    setStatus("thinking…", "");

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
      const failoverText = failoverCount > 0 ? `failover:${failoverCount}` : "failover:0";
      const pillText = `${provider} · ${model} · ${latency} · ${failoverText}`;

      if (data.ok) {
        setStatus(pillText, failoverCount > 0 ? "failover" : "ok");
        appendMessage("assistant", data.text || "", pillText);
      } else {
        const err = data.error_code || data.outcome || `http_${resp.status}`;
        setStatus(`${pillText} · ${err}`, "error");
        appendMessage("system", `Request failed: ${err}`, pillText);
      }
    } catch (_err) {
      setStatus("request failed", "error");
      appendMessage("system", "Network error communicating with ELORA server.", "");
    } finally {
      busy = false;
      if (!stopped) {
        sendBtn.disabled = false;
        input.focus();
      }
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) {
      return;
    }
    input.value = "";
    sendMessage(text);
  });

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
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
    appendMessage("system", "Started a new chat session.", "");
    refreshStatus();
  });

  stopServerBtn.addEventListener("click", async () => {
    if (stopped) {
      return;
    }
    stopped = true;
    setControlsDisabled(true);
    setStatus("stopping…", "error");
    try {
      await fetch("/api/shutdown", {
        method: "POST",
        headers: apiHeaders(true),
        body: "{}",
      });
      setStatus("server stopped", "error");
      appendMessage("system", "ELORA server has been stopped.", "");
    } catch (_err) {
      setStatus("server stopped", "error");
    }
  });

  refreshStatus();
})();
