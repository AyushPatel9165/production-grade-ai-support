/* ============================================================================
   Production-Grade AI Support - shared frontend helpers (no build step, no CDN)
   Loaded as a plain script: window.PG holds everything below.
   ========================================================================== */
(function () {
  "use strict";

  const KEY_STORE = "production-grade-ai-support.apiKey";
  const SESSION_STORE = "production-grade-ai-support.sessionId";

  /* ---------------------------------------------------------------- storage */
  const store = {
    get key() {
      try {
        return localStorage.getItem(KEY_STORE) || "";
      } catch (e) {
        return "";
      }
    },
    set key(v) {
      try {
        if (v) localStorage.setItem(KEY_STORE, v);
        else localStorage.removeItem(KEY_STORE);
      } catch (e) {
        /* private mode: the console still works, it just will not remember */
      }
    },
    get session() {
      try {
        return localStorage.getItem(SESSION_STORE) || "";
      } catch (e) {
        return "";
      }
    },
    set session(v) {
      try {
        if (v) localStorage.setItem(SESSION_STORE, v);
        else localStorage.removeItem(SESSION_STORE);
      } catch (e) {}
    },
  };

  /* ------------------------------------------------------------------ http */
  class ApiError extends Error {
    constructor(status, body) {
      const detail = (body && (body.message || body.detail)) || "";
      super(detail || "request failed with HTTP " + status);
      this.status = status;
      this.code = (body && body.code) || "HTTP_" + status;
      this.requestId = (body && body.request_id) || "";
      this.body = body;
    }
  }

  function headers(extra) {
    const h = Object.assign({ "content-type": "application/json" }, extra || {});
    if (store.key) h["x-api-key"] = store.key;
    return h;
  }

  async function request(path, options) {
    const opts = options || {};
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: headers(opts.headers),
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const text = await res.text();
    let body = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch (e) {
      body = { message: text.slice(0, 300) };
    }
    if (!res.ok) throw new ApiError(res.status, body);
    return body;
  }

  /* ------------------------------------------------------------------ sse --
     A POST streaming request cannot use EventSource, so we read the body and
     split it on blank lines. Returns an async iterator of {event, data}.      */
  async function* streamChat(payload) {
    const res = await fetch("/v1/chat/stream", {
      method: "POST",
      headers: headers({ accept: "text/event-stream" }),
      body: JSON.stringify(payload),
    });
    if (!res.ok || !res.body) {
      const text = await res.text();
      let body = null;
      try {
        body = JSON.parse(text);
      } catch (e) {
        body = { message: text.slice(0, 300) };
      }
      throw new ApiError(res.status, body);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) !== -1) {
        const raw = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        let event = "message";
        const dataLines = [];
        raw.split("\n").forEach(function (line) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        });
        if (!dataLines.length) continue;
        let data = null;
        try {
          data = JSON.parse(dataLines.join("\n"));
        } catch (e) {
          data = { raw: dataLines.join("\n") };
        }
        yield { event: event, data: data };
      }
    }
  }

  /* ----------------------------------------------------------------- utils */
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") node.className = attrs[k];
      else if (k === "html") node.innerHTML = attrs[k];
      else if (k === "text") node.textContent = attrs[k];
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined) node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) {
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return node;
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function ms(v) {
    if (v == null || isNaN(v)) return "-";
    return (v >= 1000 ? (v / 1000).toFixed(2) + " s" : Math.round(v) + " ms");
  }

  function pct(v, digits) {
    if (v == null || isNaN(v)) return "-";
    return (v * 100).toFixed(digits == null ? 1 : digits) + "%";
  }

  function num(v, digits) {
    if (v == null || isNaN(v)) return "-";
    return Number(v).toFixed(digits == null ? 3 : digits);
  }

  function timeAgo(iso) {
    if (!iso) return "";
    const then = new Date(iso).getTime();
    if (isNaN(then)) return "";
    const s = Math.max(0, (Date.now() - then) / 1000);
    if (s < 60) return Math.round(s) + "s ago";
    if (s < 3600) return Math.round(s / 60) + "m ago";
    return Math.round(s / 3600) + "h ago";
  }

  /* Minimal, safe markdown: bold, inline code, bullet lists, paragraphs.
     Everything is escaped first, so the renderer can never inject HTML.     */
  function renderAnswer(text) {
    const safe = esc(text || "");
    const html = safe
      .split(/\n{2,}/)
      .map(function (block) {
        const lines = block.split("\n");
        if (lines.every(function (l) { return /^\s*[-*]\s+/.test(l); })) {
          return (
            "<ul style='margin:8px 0 8px 18px;padding:0'>" +
            lines
              .map(function (l) {
                return "<li>" + inline(l.replace(/^\s*[-*]\s+/, "")) + "</li>";
              })
              .join("") +
            "</ul>"
          );
        }
        return "<p style='margin:0 0 9px'>" + inline(block.replace(/\n/g, "<br>")) + "</p>";
      })
      .join("");
    return html;
  }

  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\[(\d+)\]/g, "<span class='cite' data-cite='$1'>[$1]</span>");
  }

  /* ---------------------------------------------------------------- toasts */
  function toast(message, kind) {
    let host = document.getElementById("toasts");
    if (!host) {
      host = el("div", { id: "toasts" });
      document.body.appendChild(host);
    }
    const node = el("div", { class: "toast " + (kind || ""), text: message });
    host.appendChild(node);
    setTimeout(function () {
      node.style.opacity = "0";
      node.style.transition = "opacity .2s ease";
      setTimeout(function () {
        node.remove();
      }, 220);
    }, kind === "bad" ? 6000 : 3200);
  }

  function fail(err) {
    if (err instanceof ApiError) {
      if (err.status === 401) {
        toast("401 · " + err.message + " — check the API key in the sidebar", "bad");
      } else if (err.status === 429) {
        toast("429 · rate limited, retry in a moment", "bad");
      } else {
        toast(err.status + " · " + err.code + " · " + err.message, "bad");
      }
    } else {
      toast(String((err && err.message) || err), "bad");
    }
    // eslint-disable-next-line no-console
    console.error(err);
  }

  /* ------------------------------------------------------------------ ops */
  async function health() {
    return request("/healthz");
  }
  async function readiness() {
    return request("/readyz");
  }

  /* Status pill shared by the three pages. */
  function paintStatus(node, ready) {
    if (!node) return;
    const ok = ready && ready.status === "ready";
    node.className = "badge " + (ok ? "ok" : "warn");
    node.innerHTML =
      "<span class='dot " + (ok ? "" : "pulse") + "'></span>" +
      (ok ? "index ready · " + ready.chunks + " chunks" : "index empty");
    node.title = ok
      ? ready.documents + " documents · " + ready.chunks + " chunks · " + ready.embedding_model
      : (ready && ready.detail) || "run an ingest";
  }

  function mountNav(active) {
    const host = document.querySelector("[data-nav]");
    if (!host) return;
    host.innerHTML =
      "<div class='wrap'>" +
      "<a class='brand' href='/'>" +
      "<span class='mark'>PG</span>" +
      "<span><span class='name'>Production-Grade AI Support</span>" +
      "<span class='sub'>support copilot</span></span></a>" +
      "<nav class='nav-links'>" +
      "<a href='/' class='" + (active === "home" ? "active" : "") + "'>Overview</a>" +
      "<a href='/chat' class='" + (active === "chat" ? "active" : "") + "'>Console</a>" +
      "<a href='/explorer' class='" + (active === "explorer" ? "active" : "") + "'>Retrieval</a>" +
      "<a href='/dashboard' class='" + (active === "dashboard" ? "active" : "") + "'>Ops</a>" +
      "<a href='/docs'>API</a>" +
      "</nav>" +
      "<div class='nav-aside'><span class='badge' id='nav-status'>checking…</span></div>" +
      "</div>";
    const pill = document.getElementById("nav-status");
    readiness()
      .then(function (r) {
        paintStatus(pill, r);
      })
      .catch(function () {
        if (pill) {
          pill.className = "badge bad";
          pill.innerHTML = "<span class='dot'></span>api unreachable";
        }
      });
  }

  window.PG = {
    store: store,
    request: request,
    streamChat: streamChat,
    ApiError: ApiError,
    el: el,
    esc: esc,
    ms: ms,
    pct: pct,
    num: num,
    timeAgo: timeAgo,
    renderAnswer: renderAnswer,
    toast: toast,
    fail: fail,
    health: health,
    readiness: readiness,
    paintStatus: paintStatus,
    mountNav: mountNav,
  };
})();
