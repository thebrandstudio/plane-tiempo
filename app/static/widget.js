/* plane-tiempo \u00b7 widget \u25b6/\u23f8 inyectado en Plane por el gateway.
   Vive en un Shadow DOM flotante (abajo a la derecha) para no depender del HTML interno de Plane:
   si Plane cambia su interfaz, el widget sigue funcionando; solo usa la URL para saber qu\u00e9 elemento est\u00e1 abierto. */
(function () {
  "use strict";
  if (window.__tbsTiempo) return;
  window.__tbsTiempo = true;

  var BASE = "/tiempo";
  var SKIP = /^\/(god-mode|spaces|tiempo|accounts|sign-in|sign-up|onboarding|invitations)(\/|$)/;
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var KEY = /^[A-Z0-9]+-\d+$/i;

  var state = { me: null, ctx: null, ctxSig: null, ctxError: "", open: false, manual: false, busy: false, error: "" };
  var resolved = {};   // firma de URL \u2192 elemento resuelto (o null)
  var host, root, lastHref = "";

  function api(path, opts) {
    opts = opts || {};
    return fetch(BASE + "/api" + path, {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) { var e = new Error(d.error || ("Error " + r.status)); e.status = r.status; throw e; }
        return d;
      });
    });
  }

  function hms(s) {
    s = Math.max(0, Math.floor(s));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return (h < 10 ? "0" : "") + h + ":" + (m < 10 ? "0" : "") + m + ":" + (x < 10 ? "0" : "") + x;
  }
  function hm(s) {
    var m = Math.round(s / 60), h = Math.floor(m / 60);
    return h + "h " + (m % 60 < 10 ? "0" : "") + (m % 60) + "m";
  }
  function esc(t) {
    return String(t == null ? "" : t).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // ---------- contexto: qu\u00e9 elemento est\u00e1 abierto seg\u00fan la URL ----------
  function readUrl() {
    var u = new URL(location.href);
    var parts = u.pathname.split("/").filter(Boolean);
    var out = { project_id: null, issue_id: null, key: null };
    var i = parts.indexOf("projects");
    if (i >= 0 && UUID.test(parts[i + 1] || "")) out.project_id = parts[i + 1];
    ["issues", "work-items"].forEach(function (k) {
      var j = parts.indexOf(k);
      if (j >= 0 && UUID.test(parts[j + 1] || "")) out.issue_id = parts[j + 1];
    });
    var peek = u.searchParams.get("peekId");
    if (peek && UUID.test(peek)) out.issue_id = peek;
    var b = parts.indexOf("browse");
    if (b >= 0 && KEY.test(parts[b + 1] || "")) { out.key = parts[b + 1].toUpperCase(); }
    if (!out.issue_id && !out.key) return null;
    if (out.key && !out.issue_id) out.project_id = null;
    return out;
  }

  function updateContext() {
    var raw = readUrl();
    var sig = raw ? JSON.stringify(raw) : null;
    if (sig === state.ctxSig) return;
    state.ctxSig = sig;
    state.ctxError = "";
    if (!raw) { state.ctx = null; render(); return; }
    if (sig in resolved) { state.ctx = resolved[sig]; render(); return; }
    state.ctx = null; render();
    api("/resolve", { method: "POST", body: raw }).then(function (item) {
      resolved[sig] = item;
      if (state.ctxSig === sig) { state.ctx = item; render(); }
    }).catch(function (e) {
      resolved[sig] = null;
      if (state.ctxSig === sig) { state.ctxError = e.message || "No se reconoció"; render(); }
    });
  }

  // ---------- datos ----------
  var meAt = 0;
  function loadMe() {
    return api("/me").then(function (d) {
      state.me = d; meAt = Date.now(); state.error = ""; render();
    }).catch(function (e) {
      if (e.status === 401) { state.me = null; render(); }
    });
  }

  function act(promise) {
    state.busy = true; state.error = ""; render();
    return promise.then(loadMe).catch(function (e) {
      state.error = e.message || "Error"; render();
    }).then(function () { state.busy = false; render(); });
  }

  function startTimer() {
    if (!state.ctx) return;
    act(api("/start", { method: "POST", body: { project_id: state.ctx.project_id, issue_id: state.ctx.issue_id } }));
  }
  function stopTimer() { act(api("/stop", { method: "POST" })); }
  function addManual(form) {
    var min = parseFloat(form.querySelector("[name=min]").value.replace(",", "."));
    var hrs = parseFloat((form.querySelector("[name=hrs]").value || "0").replace(",", "."));
    var total = (isNaN(hrs) ? 0 : hrs * 60) + (isNaN(min) ? 0 : min);
    if (!(total > 0)) { state.error = "Indica horas o minutos"; render(); return; }
    var note = form.querySelector("[name=note]").value;
    var date = form.querySelector("[name=date]").value;
    act(api("/entries", { method: "POST", body: {
      project_id: state.ctx.project_id, issue_id: state.ctx.issue_id, minutes: total, note: note, date: date || null,
    } })).then(function () { if (!state.error) { state.manual = false; render(); } });
  }

  // ---------- interfaz ----------
  var CSS = [
    ":host{all:initial}",
    ".w{position:fixed;right:16px;bottom:16px;z-index:2147483000;font:13px/1.35 -apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;color:#1f2937}",
    ".pill{display:flex;align-items:center;gap:8px;background:#fff;border:1px solid #e5e7eb;border-radius:999px;padding:6px 8px 6px 12px;box-shadow:0 4px 16px rgba(0,0,0,.12);max-width:420px}",
    ".dot{width:8px;height:8px;border-radius:50%;background:#9ca3af;flex:none}",
    ".on .dot{background:#ef4444;animation:p 1.2s infinite}",
    "@keyframes p{50%{opacity:.35}}",
    ".t{font-variant-numeric:tabular-nums;font-weight:600}",
    ".lbl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:200px;color:#4b5563}",
    "button{font:inherit;cursor:pointer;border:0;border-radius:999px;padding:5px 10px;background:#f3f4f6;color:#111827}",
    "button:hover{background:#e5e7eb}",
    "button.go{background:#3f76ff;color:#fff}button.go:hover{background:#2f5ed8}",
    "button.st{background:#ef4444;color:#fff}button.st:hover{background:#dc2626}",
    "button:disabled{opacity:.5;cursor:default}",
    "a{color:#3f76ff;text-decoration:none}",
    ".card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:12px;margin-bottom:8px;box-shadow:0 4px 16px rgba(0,0,0,.12);width:300px}",
    ".card h4{margin:0 0 8px;font-size:13px}",
    ".row{display:flex;gap:6px;margin-bottom:6px}",
    "input{font:inherit;border:1px solid #d1d5db;border-radius:8px;padding:5px 8px;width:100%;box-sizing:border-box}",
    ".err{color:#b91c1c;font-size:12px;margin-top:4px}",
    ".muted{color:#6b7280;font-size:12px}",
  ].join("");

  function render() {
    if (!root) return;
    var me = state.me;
    if (!me || SKIP.test(location.pathname)) { root.innerHTML = ""; return; }
    var run = me.running, ctx = state.ctx, html = "";

    if (state.manual && ctx) {
      var today = new Date(); var iso = today.getFullYear() + "-" + ("0" + (today.getMonth() + 1)).slice(-2) + "-" + ("0" + today.getDate()).slice(-2);
      html += '<form class="card" data-f="manual"><h4>+ Registro manual \u00b7 ' + esc(ctx.key || "") + '</h4>' +
        '<div class="muted" style="margin-bottom:8px">' + esc(ctx.name) + '</div>' +
        '<div class="row"><input name="hrs" inputmode="decimal" placeholder="Horas"><input name="min" inputmode="decimal" placeholder="Minutos"></div>' +
        '<div class="row"><input name="date" type="date" max="' + iso + '" value="' + iso + '"></div>' +
        '<div class="row"><input name="note" maxlength="200" placeholder="Nota (opcional)"></div>' +
        '<div class="row"><button class="go" type="submit"' + (state.busy ? " disabled" : "") + '>Guardar</button>' +
        '<button type="button" data-a="cancel">Cancelar</button></div></form>';
    }

    html += '<div class="pill' + (run ? " on" : "") + '"><span class="dot"></span>';
    if (run) {
      var label = (run.issue_key || "") + " " + (run.issue_name || "");
      html += '<span class="t" data-el="clock">' + hms(run.elapsed || 0) + '</span>' +
        '<span class="lbl" title="' + esc(label) + '">' + esc(label) + '</span>' +
        '<button class="st" data-a="stop" title="Detener"' + (state.busy ? " disabled" : "") + '>\u23f8</button>';
      if (ctx && ctx.issue_id !== run.issue_id) {
        html += '<button data-a="start" title="Detener el actual e iniciar en ' + esc(ctx.key || "") + '">\u25b6 ' + esc(ctx.key || "este") + '</button>';
      }
    } else if (ctx) {
      html += '<span class="lbl" title="' + esc(ctx.name) + '">' + esc(ctx.key || ctx.name) + '</span>' +
        '<button class="go" data-a="start"' + (state.busy ? " disabled" : "") + '>\u25b6 Iniciar</button>' +
        '<button data-a="manual" title="Registrar tiempo a mano">+</button>';
    } else if (state.ctxError) {
      html += '<span class="muted" title="' + esc(state.ctxError) + '">\u26a0 Elemento no reconocido</span>';
    } else {
      html += '<span class="muted">Hoy ' + hm(me.today_seconds || 0) + '</span>';
    }
    html += '<a href="' + BASE + '/" title="Mis registros">\u23f1</a></div>';
    if (state.error) html += '<div class="err">' + esc(state.error) + '</div>';
    root.innerHTML = '<div class="w">' + html + '</div>';
  }

  function tick() {
    var run = state.me && state.me.running;
    if (!run || !root) return;
    var el = root.querySelector("[data-el=clock]");
    if (el) el.textContent = hms((run.elapsed || 0) + (Date.now() - meAt) / 1000);
  }

  function mount() {
    host = document.createElement("div");
    host.id = "tbs-tiempo";
    root = host.attachShadow({ mode: "open" });
    var style = document.createElement("style");
    style.textContent = CSS;
    var container = document.createElement("div");
    root.appendChild(style);
    root.appendChild(container);
    root = container;
    document.body.appendChild(host);

    root.addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-a]");
      if (!b) return;
      var a = b.getAttribute("data-a");
      if (a === "start") startTimer();
      else if (a === "stop") stopTimer();
      else if (a === "manual") { state.manual = true; state.error = ""; render(); }
      else if (a === "cancel") { state.manual = false; state.error = ""; render(); }
    });
    root.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (ev.target.getAttribute("data-f") === "manual") addManual(ev.target);
    });
    // Evita que los atajos de teclado de Plane capturen lo que se escribe en el formulario
    root.addEventListener("keydown", function (ev) { ev.stopPropagation(); });
  }

  function boot() {
    if (!document.body) return setTimeout(boot, 200);
    mount();
    loadMe();
    setInterval(function () {
      if (!host.isConnected && document.body) document.body.appendChild(host);  // React pudo re-dibujar el body
      if (location.href !== lastHref) { lastHref = location.href; state.manual = false; updateContext(); render(); }
      tick();
    }, 500);
    setInterval(function () { if (!document.hidden) loadMe(); }, 60000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) loadMe(); });
  }

  boot();
})();
