/* Steel Yield: signing in, two-factor, your account, and users (admins).
   Loaded before app2.js. Every request from the page carries the X-SY header the server
   checks on writes; the session itself is an HttpOnly cookie the page never sees. */
"use strict";
const AUTH = (() => {
  const _fetch = window.fetch.bind(window);
  window.fetch = (url, opts = {}) => {
    const same = typeof url === "string" && (url.startsWith("/") || url.startsWith(location.origin));
    if (same) opts = {...opts, credentials: "same-origin", headers: {...(opts.headers || {}), "X-SY": "1"}};
    return _fetch(url, opts).then(r => {
      if (same && (r.status === 401 || r.status === 403) && !String(url).startsWith("/api/auth/")) {
        r.clone().json().then(b => { if (b.signin) signIn(); else if (b.must_change) account(true); else if (b.setup_2fa) account(false, true); }).catch(() => {});
      }
      return r;
    });
  };
  let state = {user: null};
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const call = async (path, body) => {
    const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const b = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(b.error || `Request failed (${r.status})`);
    return b;
  };
  const shell = (title, inner) => {
    document.body.dataset.auth = "1";
    $("#main").innerHTML = `<div class="card" style="max-width:440px;margin:40px auto"><h1 style="margin-top:0">${title}</h1>${inner}</div>`;
    const f = $("#main input"); if (f) f.focus();
  };
  const field = (id, label, type = "text", extra = "") => `<div style="margin:10px 0"><label for="${id}">${label}</label><input id="${id}" type="${type}" ${extra} style="width:100%"></div>`;

  // The first person on a new install makes the admin account.
  function setup() {
    shell("Set up Steel Yield", `<p class="muted">Create the admin account for this install. You can add other users afterwards under Settings, Users.</p>
      <form id="af">${field("a-user", "User name", "text", 'autocomplete="username" required')}${field("a-name", "Your name (shown on quotes and in history)", "text", 'autocomplete="name"')}
      ${field("a-pw", "Password (10 characters or more)", "password", 'autocomplete="new-password" required minlength="10"')}${field("a-pw2", "Password again", "password", 'autocomplete="new-password" required')}
      <div class="err" id="aerr" role="alert"></div><button class="btn primary" type="submit">Create admin and sign in</button></form>`);
    $("#af").addEventListener("submit", async e => { e.preventDefault(); $("#aerr").textContent = "";
      if ($("#a-pw").value !== $("#a-pw2").value) { $("#aerr").textContent = "The passwords differ."; return; }
      try { state = await call("/api/auth/setup", {username: $("#a-user").value, name: $("#a-name").value, password: $("#a-pw").value}); location.reload(); }
      catch (err) { $("#aerr").textContent = err.message; } });
  }
  function signIn(msg) {
    shell("Sign in", `${msg ? `<div class="note ok">${esc(msg)}</div>` : ""}<form id="af">${field("a-user", "User name", "text", 'autocomplete="username" required')}
      ${field("a-pw", "Password", "password", 'autocomplete="current-password" required')}<div class="err" id="aerr" role="alert"></div>
      <button class="btn primary" type="submit">Sign in</button></form>
      <p class="muted" style="font-size:13px;margin-top:14px">Forgotten your password? Ask an admin to set a new one.</p>`);
    $("#af").addEventListener("submit", async e => { e.preventDefault(); $("#aerr").textContent = "";
      try { const r = await call("/api/auth/login", {username: $("#a-user").value, password: $("#a-pw").value});
        if (r.stage === "2fa") code(); else location.reload(); }
      catch (err) { $("#aerr").textContent = err.message; $("#a-pw").value = ""; $("#a-pw").focus(); } });
  }
  function code() {
    shell("Two-factor code", `<p class="muted">Enter the 6-digit code from your authenticator app, or one of your recovery codes.</p>
      <form id="af">${field("a-code", "Code", "text", 'inputmode="numeric" autocomplete="one-time-code" required')}<div class="err" id="aerr" role="alert"></div>
      <button class="btn primary" type="submit">Continue</button> <button class="btn link" type="button" id="a-back">Back</button></form>`);
    $("#a-back").addEventListener("click", () => signIn());
    $("#af").addEventListener("submit", async e => { e.preventDefault(); $("#aerr").textContent = "";
      try { const r = await call("/api/auth/2fa", {code: $("#a-code").value});
        if (r.recovery_left != null) alert(`Signed in with a recovery code. ${r.recovery_left} left: set up two-factor again under Account if your phone is lost.`);
        location.reload(); }
      catch (err) { $("#aerr").textContent = err.message; $("#a-code").value = ""; } });
  }
  async function signOut() { await call("/api/auth/logout", {}); location.reload(); }

  // Your account: password and two-factor. forced: a new password is needed first; need2fa: two-factor is required.
  async function account(forced = false, need2fa = false) {
    state = await call("/api/auth/state");
    const u = state.user; if (!u) return signIn();
    if (window.SY2 && SY2.nav) SY2.nav("account");
    $("#main").innerHTML = `<div class="card" style="max-width:640px"><h1 style="margin-top:0">Your account</h1>
      <p class="muted">${esc(u.name)} · <b>${esc(u.username)}</b> · ${esc(u.role)}${state.https ? " · connected over HTTPS" : ""}</p>
      ${forced ? `<div class="note warn">Choose a new password to carry on: the one you have was set for you.</div>` : ""}
      ${need2fa && !u.totp_on ? `<div class="note warn">Two-factor sign-in is required here. Set it up below to carry on.</div>` : ""}
      <h2>Password</h2><form id="pf">${field("p-old", "Current password", "password", 'autocomplete="current-password" required')}
        ${field("p-new", "New password (10 characters or more)", "password", 'autocomplete="new-password" required minlength="10"')}${field("p-new2", "New password again", "password", 'autocomplete="new-password" required')}
        <div class="err" id="perr" role="alert"></div><button class="btn primary" type="submit">Change password</button> <span class="why" id="pok" role="status"></span></form>
      <h2 style="margin-top:22px">Two-factor sign-in</h2>
      <div id="tf">${u.totp_on ? `<p><span class="chip READY">On</span> Signing in needs a code from your authenticator app. ${u.recovery_left} recovery code${u.recovery_left === 1 ? "" : "s"} left.</p>
          <div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn" type="button" id="t-new">Set up again (new phone, or new recovery codes)</button>
          ${state.require_2fa ? "" : `<button class="btn" type="button" id="t-off">Turn off</button>`}</div>`
        : `<p class="muted">Add a code from an authenticator app (Microsoft Authenticator, Google Authenticator, 1Password and the like) to your password.</p><button class="btn primary" type="button" id="t-new">Set up two-factor</button>`}</div>
      <div class="err" id="terr" role="alert"></div>
      <p style="margin-top:22px"><button class="btn" type="button" id="a-out">Sign out</button></p></div>`;
    $("#a-out").addEventListener("click", signOut);
    $("#pf").addEventListener("submit", async e => { e.preventDefault(); $("#perr").textContent = "";
      if ($("#p-new").value !== $("#p-new2").value) { $("#perr").textContent = "The new passwords differ."; return; }
      try { await call("/api/auth/password", {old: $("#p-old").value, new: $("#p-new").value}); $("#pok").textContent = "Changed.";
        if (forced) location.reload(); else $("#pf").reset(); }
      catch (err) { $("#perr").textContent = err.message; } });
    $("#t-new").addEventListener("click", async () => {
      try { const s = await call("/api/auth/2fa/begin", {});
        $("#tf").innerHTML = `<ol style="padding-left:20px;line-height:1.6">
          <li>In your authenticator app, add an account and choose to <b>enter a setup key</b> (time-based).</li>
          <li>Account name: <b>Steel Yield</b> (or ${esc(u.username)}). Key:<div style="font:600 18px ui-monospace,monospace;letter-spacing:1px;margin:6px 0;user-select:all">${esc(s.secret)}</div>
            <details><summary class="muted" style="font-size:13px">Setup link for apps that take one</summary><code style="word-break:break-all;font-size:12px;user-select:all">${esc(s.uri)}</code></details></li>
          <li>Enter the 6-digit code it shows:</li></ol>
          <form id="cf" class="row" style="gap:8px">${field("c-code", "Code", "text", 'inputmode="numeric" autocomplete="one-time-code" required style="width:140px"')}<button class="btn primary" type="submit">Turn on</button></form>`;
        $("#c-code").focus();
        $("#cf").addEventListener("submit", async e => { e.preventDefault(); $("#terr").textContent = "";
          try { const r = await call("/api/auth/2fa/confirm", {code: $("#c-code").value});
            $("#tf").innerHTML = `<div class="note ok"><b>Two-factor is on.</b> Keep these recovery codes somewhere safe, away from your phone. Each signs you in once if the phone is lost. They are not shown again.</div>
              <pre style="font:15px ui-monospace,monospace;columns:2;background:#f6f8fa;padding:10px;border-radius:8px">${r.recovery_codes.map(esc).join("\n")}</pre>
              <button class="btn" type="button" onclick="navigator.clipboard.writeText('${r.recovery_codes.join("\\n")}')">Copy</button> <button class="btn primary" type="button" id="t-done">Done</button>`;
            $("#t-done").addEventListener("click", () => need2fa ? location.reload() : account()); }
          catch (err) { $("#terr").textContent = err.message; } }); }
      catch (err) { $("#terr").textContent = err.message; } });
    const off = $("#t-off"); if (off) off.addEventListener("click", async () => { const pw = prompt("Your password, to turn two-factor off:"); if (pw == null) return;
      try { await call("/api/auth/2fa/off", {password: pw}); account(); } catch (err) { $("#terr").textContent = err.message; } });
  }

  // Admins: the users of this install.
  async function usersTab(box) {
    const [list, log] = await Promise.all([call("/api/users"), call("/api/auth/log")]);
    const me = state.user || {};
    box.innerHTML = `<div class="card" style="max-width:none"><h2>Users</h2>
      <label style="display:block;margin:0 0 12px"><input type="checkbox" id="u-req" ${state.require_2fa ? "checked" : ""}> <b>Require two-factor sign-in for everyone</b>
        <span class="muted" style="font-size:13px">· users without it set it up at their next sign-in</span></label>
      <table class="grid" style="font-size:14px"><thead><tr><th>User</th><th>Name</th><th>Role</th><th>Two-factor</th><th>Last sign-in</th><th>Status</th><th></th></tr></thead><tbody>
      ${list.map(u => `<tr><td><b>${esc(u.username)}</b></td><td>${esc(u.name)}</td>
        <td><select data-role="${u.id}" aria-label="Role of ${esc(u.username)}"><option ${u.role === "user" ? "selected" : ""}>user</option><option ${u.role === "admin" ? "selected" : ""}>admin</option></select></td>
        <td>${u.totp_on ? "on" : "off"}</td><td>${u.last_login ? esc(new Date(u.last_login).toLocaleString()) : "never"}</td>
        <td>${u.active ? (u.locked ? "locked" : "active") : "turned off"}${u.must_change ? " · new password due" : ""}</td>
        <td style="white-space:nowrap"><button class="btn link" type="button" data-pw="${u.id}">Set password</button>
          ${u.totp_on ? `<button class="btn link" type="button" data-r2="${u.id}">Reset two-factor</button>` : ""}
          ${u.locked ? `<button class="btn link" type="button" data-un="${u.id}">Unlock</button>` : ""}
          ${u.id !== me.id ? `<button class="btn link" type="button" data-act="${u.id}" data-on="${u.active ? 0 : 1}">${u.active ? "Turn off" : "Turn on"}</button>` : ""}</td></tr>`).join("")}
      </tbody></table>
      <h3 style="margin-top:18px">Add a user</h3>
      <form id="uf" class="filters"><div><label for="u-user">User name</label><input id="u-user" autocomplete="off"></div><div><label for="u-name">Name</label><input id="u-name"></div>
        <div><label for="u-role">Role</label><select id="u-role"><option>user</option><option>admin</option></select></div>
        <div><label for="u-pw">First password</label><input id="u-pw" type="text" autocomplete="off" placeholder="10+ characters"></div><button class="btn primary" type="submit">Add user</button></form>
      <p class="muted" style="font-size:13px">They choose their own password at first sign-in. Give them the first password in person or by phone, not in the same email as the user name.</p>
      <div class="err" id="uerr" role="alert"></div>
      <details style="margin-top:12px"><summary>Sign-in history (${log.length})</summary><table class="grid" style="font-size:13px;margin-top:6px"><tbody>
        ${log.map(l => `<tr><td class="muted" style="white-space:nowrap">${esc(new Date(l.at).toLocaleString())}</td><td>${esc(l.username || "")}</td><td>${esc(l.event)}</td><td class="muted">${esc(l.ip || "")}</td></tr>`).join("")}</tbody></table></details></div>`;
    const redo = () => usersTab(box), fail = err => { $("#uerr").textContent = err.message; };
    $("#u-req").addEventListener("change", async e => { try { await call("/api/settings", {key: "require_2fa", value: e.target.checked}); state.require_2fa = e.target.checked; } catch (err) { fail(err); e.target.checked = !e.target.checked; } });
    $("#uf").addEventListener("submit", async e => { e.preventDefault(); $("#uerr").textContent = "";
      try { await call("/api/users", {username: $("#u-user").value, name: $("#u-name").value, role: $("#u-role").value, password: $("#u-pw").value}); redo(); } catch (err) { fail(err); } });
    box.querySelectorAll("[data-role]").forEach(s => s.addEventListener("change", () => call(`/api/users/${s.dataset.role}`, {role: s.value}).then(redo, fail)));
    box.querySelectorAll("[data-pw]").forEach(b => b.addEventListener("click", () => { const pw = prompt("New password (10 characters or more). They change it at their next sign-in:"); if (pw) call(`/api/users/${b.dataset.pw}`, {password: pw}).then(redo, fail); }));
    box.querySelectorAll("[data-r2]").forEach(b => b.addEventListener("click", () => { if (confirm("Reset their two-factor? They sign in with the password alone until they set it up again.")) call(`/api/users/${b.dataset.r2}`, {reset_2fa: true}).then(redo, fail); }));
    box.querySelectorAll("[data-un]").forEach(b => b.addEventListener("click", () => call(`/api/users/${b.dataset.un}`, {unlock: true}).then(redo, fail)));
    box.querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", () => call(`/api/users/${b.dataset.act}`, {active: b.dataset.on === "1"}).then(redo, fail)));
  }

  // Before the app starts: who is signed in, or the screen that gets them there.
  async function start() {
    state = await call("/api/auth/state");
    if (!state.has_users) { setup(); return false; }
    if (!state.user) { signIn(); return false; }
    if (state.user.must_change) { account(true); return false; }
    if (state.require_2fa && !state.user.totp_on) { account(false, true); return false; }
    localStorage.setItem("sy.operator", state.user.name);
    return true;
  }
  const user = () => state.user;
  return {start, signIn, signOut, account, usersTab, user};
})();
