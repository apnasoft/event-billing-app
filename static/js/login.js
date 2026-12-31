// Event Billing — login/register logic (login.html se extract)
(function(){
  var $ = function(id){ return document.getElementById(id); };
  var USERNAME_RE = /^[a-zA-Z0-9_.-]{3,32}$/;
  var MIN_PASSWORD_LEN = 6;

  var ROLE_INFO = {
    user:    "Own data only — a private workspace. Estimates, bills, customers and design are visible only to you.",
    manager: "Full app data — estimates, bills, payments, catalog, design and business profile. Cannot manage users.",
    admin:   "Everything — full data, user management, reset, import and export."
  };
  var STRENGTH_LABELS = ["", "Weak password", "Fair password", "Good password", "Strong password"];

  var tabs = { login: $("tabLogin"), reg: $("tabReg") };
  var forms = { login: $("loginForm"), reg: $("regForm") };
  var subTitle = $("subTitle");
  var SUB = { login: "Sign in to continue to Event Billing.", reg: "Create your account — pick a role from the list." };

  // ---- tabs ---------------------------------------------------------------------
  function showTab(t, focus){
    var isLogin = t === "login";
    tabs.login.setAttribute("aria-selected", isLogin ? "true" : "false");
    tabs.reg.setAttribute("aria-selected", isLogin ? "false" : "true");
    $("seg").setAttribute("data-active", t);
    forms.login.hidden = !isLogin;
    forms.reg.hidden = isLogin;
    subTitle.textContent = SUB[t];
    hideMsg();
    var f = forms[t];
    f.classList.remove("enter"); void f.offsetWidth; f.classList.add("enter");
    if (focus !== false) { var first = f.querySelector("input"); if (first) first.focus(); }
  }
  tabs.login.addEventListener("click", function(){ showTab("login"); });
  tabs.reg.addEventListener("click", function(){ showTab("reg"); });
  $("seg").addEventListener("keydown", function(e){
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    var next = e.key === "ArrowRight" ? "reg" : "login";
    showTab(next); tabs[next].focus();
  });

  // ---- messages -----------------------------------------------------------------
  function hideMsg(){ $("err").classList.remove("show"); }
  function showMsg(txt){ $("errText").textContent = txt; $("err").classList.add("show"); }

  // ---- validation (server ke rules se match) ------------------------------------
  function invalid(el, msg){ el.setCustomValidity(msg); if (msg) el.reportValidity(); }
  function checkUsername(el){
    var v = el.value.trim();
    invalid(el, USERNAME_RE.test(v) ? "" : "Username 3–32 characters — sirf letters, digits, _ . -");
    return !v || USERNAME_RE.test(v);
  }
  function checkConfirm(){
    var c = $("rpc");
    invalid(c, c.value && c.value !== $("rp").value ? "Password aur confirmation match nahi kar rahe" : "");
  }

  // ---- password show/hide -------------------------------------------------------
  var EYE = '<path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z"/><circle cx="12" cy="12" r="3"/>';
  var EYE_OFF = '<path d="M3 3l18 18"/><path d="M10.6 6.3A11 11 0 0 1 12 6.2c6 0 9.5 5.8 9.5 5.8a17.5 17.5 0 0 1-3.2 3.8"/><path d="M6.4 7.6A17 17 0 0 0 2.5 12s3.5 5.8 9.5 5.8c1.5 0 2.9-.3 4.1-.9"/>';
  Array.prototype.forEach.call(document.querySelectorAll(".eye"), function(btn){
    btn.addEventListener("click", function(){
      var input = $(btn.getAttribute("data-for"));
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + (show ? EYE_OFF : EYE) + '</svg>';
      input.focus();
    });
  });

  // ---- password strength --------------------------------------------------------
  function strength(p){
    if (!p) return 0;
    var s = 1 + (p.length >= 8 ? 1 : 0) + (/\d/.test(p) ? 1 : 0) + ((/[a-z]/.test(p) && /[A-Z]/.test(p)) || /[^A-Za-z0-9]/.test(p) ? 1 : 0);
    return Math.min(4, s);
  }
  function updateStrength(){
    var lvl = strength($("rp").value);
    $("strength").setAttribute("data-level", lvl);
    $("strengthLabel").textContent = lvl ? STRENGTH_LABELS[lvl] : "";
  }
  $("rp").addEventListener("input", function(){ updateStrength(); checkConfirm(); });
  $("rpc").addEventListener("input", checkConfirm);

  // ---- role select (combobox) — description selected role ke hisaab se -----------
  function updateRole(){ $("roleDescText").textContent = ROLE_INFO[$("rrole").value] || ""; }
  $("rrole").addEventListener("change", updateRole);
  updateRole();

  // ---- demo chips ---------------------------------------------------------------
  Array.prototype.forEach.call(document.querySelectorAll(".chip"), function(chip){
    chip.addEventListener("click", function(){
      $("lu").value = chip.getAttribute("data-u");
      $("lp").value = chip.getAttribute("data-p");
      showTab("login", false);
      $("lp").focus();
    });
  });

  // ---- username live validation -------------------------------------------------
  [["lu"], ["ru"]].forEach(function(id){
    var el = $(id);
    el.addEventListener("input", function(){ el.setCustomValidity(""); });
  });

  // ---- submit -------------------------------------------------------------------
  async function submit(kind, payload){
    hideMsg();
    var form = forms[kind === "login" ? "login" : "reg"], btn = form.querySelector(".btn"), label = btn.querySelector(".btn-label");
    var original = label.textContent;
    btn.disabled = true; btn.classList.add("loading"); label.textContent = kind === "login" ? "Signing in…" : "Creating account…";
    try {
      var r = await fetch("api/auth/" + kind, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      var j = {};
      try { j = await r.json(); } catch (e) {}
      if (!r.ok) { showMsg(j.error || j.message || (kind === "login" ? "Login failed" : "Registration failed")); return; }
      try { if (j.token) localStorage.setItem("eventBilling.token", j.token); else localStorage.removeItem("eventBilling.token"); } catch (e) {}
      label.textContent = "Welcome, " + (j.user && j.user.username ? j.user.username : "") + "!";
      window.location.replace("index.html");
    } catch (err) {
      showMsg("Server se connect nahi hua. Server chal raha hai? (" + String(err).replace(/^Error:\s*/, "") + ")");
      label.textContent = original;
    } finally {
      btn.disabled = false; btn.classList.remove("loading");
    }
  }

  forms.login.addEventListener("submit", async function(ev){
    ev.preventDefault();
    if (!checkUsername($("lu"))) return;
    await submit("login", { username: $("lu").value.trim(), password: $("lp").value });
  });
  forms.reg.addEventListener("submit", async function(ev){
    ev.preventDefault();
    var okU = checkUsername($("ru")), okC = true;
    if ($("rp").value.length < MIN_PASSWORD_LEN) { invalid($("rp"), "Password kam se kam 6 characters"); okC = false; }
    else invalid($("rp"), "");
    checkConfirm();
    if (!okU || !okC || !$("rpc").validity.valid) return;
    await submit("register", { username: $("ru").value.trim(), password: $("rp").value, confirm: $("rpc").value, role: $("rrole").value });
  });

  // initial focus
  var first = forms.login.querySelector("input"); if (first) first.focus();
})();
