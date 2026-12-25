"use strict";
// Text always goes in as text nodes, so uploaded content can never run as code.
const $ = id => document.getElementById(id);
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && k !== "list" && k !== "form") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(3).filter(c => c !== null && c !== undefined && c !== false));
  return el;
}
let me = null, keyHandler = null, turn = 0, toastTimer = 0, dirty = false;

async function api(path, body, method) {
  const options = body === undefined && method !== "POST" ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})};
  let res;
  try { res = await fetch("/api/" + path, options); }
  catch { throw Error("The server did not answer. Check that it is running, then try again."); }
  if (res.ok && res.headers.get("Content-Type").startsWith("application/zip")) return res.blob();
  const data = await res.json();
  if (res.status === 401 && me) { me = null; dirty = false; toast("You were signed out. Sign in again."); render(); }
  if (!res.ok) throw Error(data.error || "Request failed.");
  return data;
}
function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 5000);
}
const go = hash => { if (location.hash === hash) render(); else location.hash = hash; };
const pct = x => x === null || x === undefined ? "–" : Math.round(100 * x) + "%";
const plural = (n, one, many) => n.toLocaleString() + " " + (n === 1 ? one : many || one + "s");
const day = s => new Date(s).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
const SIDE = {left: "Left is better", right: "Right is better", tie: "Tie", skip: "Skipped", exclude: "Excluded"};
const ROLE = {admin: "Admin", lead: "Lead", reviewer: "Reviewer"};
const ROLE_HELP = {reviewer: "Reviews pairs.", lead: "Reviews pairs, settles disagreements and sees quality.",
  admin: "Does everything, including data, people and export."};

function form(fields, button, submit, extra) {
  const error = h("p", {class: "error", role: "alert"});
  const go = h("button", {}, button);
  return h("form", {onsubmit: async e => {
    e.preventDefault(); error.textContent = ""; go.disabled = true;
    try { await submit(e.target.elements); } catch (x) { error.textContent = x.message; }
    finally { go.disabled = false; }
  }}, error, fields, h("div", {class: "row"}, go, extra));
}
const field = (label, name, props, hint) => h("label", {}, label, hint && h("span", {class: "hint"}, hint),
  h(props && props.rows ? "textarea" : "input", {name, required: true, ...props}));
const choose = (label, name, options, value, hint) => h("label", {}, label, hint && h("span", {class: "hint"}, hint),
  h("select", {name}, options.map(([v, t]) => h("option", {value: v, selected: v === value}, t))));

// ---------- frame ----------
function header(project, tab) {
  const bar = h("div", {class: "bar"},
    h("a", {class: "brand", href: "#/"}, h("span", {class: "mark", "aria-hidden": "true"}, h("i"), h("i")), "Preference Studio"),
    me && h("nav", {"aria-label": "Account"}, h("a", {href: "#/"}, "Projects"),
      me.role === "admin" && h("a", {href: "#/people"}, "People"), h("a", {href: "#/account"}, me.name),
      h("button", {onclick: async () => { await api("logout", {}); me = null; dirty = false; go("#/"); }}, "Sign out")));
  const tabs = [["review", "Review"]];
  if (me && me.role !== "reviewer") tabs.push(["settle", "Settle"], ["quality", "Quality"]);
  if (me && me.role === "admin") tabs.push(["data", "Data"], ["team", "Team"], ["export", "Export"], ["settings", "Settings"], ["activity", "Activity"]);
  $("top").replaceChildren(bar, ...(project ? [h("div", {class: "tabs"}, h("div", {},
    h("strong", {title: project.name}, project.name),
    tabs.map(([k, t]) => h("a", {href: `#/p/${project.id}/${k}`, "aria-current": k === tab && "page"},
      t + (k === "settle" && project.counts.disputed ? ` (${project.counts.disputed})` : "")))))] : []));
}
function show(...nodes) { $("main").replaceChildren(...nodes.flat().filter(Boolean)); }

async function render() {
  const mine = ++turn;
  keyHandler = null;
  const [, page, id, tab, item] = location.hash.split("/");
  try {
    if (!me) {
      const state = await api("me");
      if (mine !== turn) return;
      me = state.user;
      if (page === "link") { header(); return await linkPage(id); }
      if (!me) { header(); return state.setup ? setupPage() : loginPage(); }
    }
    if (page === "link") { header(); return await linkPage(id); }
    if (page === "people" && me.role === "admin") { header(); return await peoplePage(); }
    if (page === "account") { header(); return accountPage(); }
    if (page === "p") {
      const project = await api("projects/" + id);
      if (mine !== turn) return;
      const name = tab || (me.role === "reviewer" ? "review" : project.counts.total ? "quality" : "data");
      header(project, name);
      document.title = `${project.name} – Preference Studio`;
      const view = {review: reviewPage, settle: settlePage, quality: qualityPage, data: dataPage, team: teamPage,
        export: exportPage, settings: settingsPage, activity: activityPage}[name];
      if (view) return await view(project, item);
    }
    header();
    document.title = "Preference Studio";
    await projectsPage();
  } catch (error) {
    if (mine === turn && me) show(h("h1", {}, "This page did not load"), h("p", {}, error.message), h("button", {onclick: render}, "Try again"));
    else if (mine === turn) show(h("div", {class: "narrow"}, h("p", {class: "error"}, error.message), h("button", {onclick: render}, "Try again")));
  }
}

// ---------- signing in ----------
const PASSWORD = "At least 12 characters. A short sentence works well.";
const entered = async () => { me = (await api("me")).user; go("#/"); };
function setupPage() {
  show(h("div", {class: "narrow sheet"}, h("h1", {}, "Set up your studio"),
    h("p", {}, "This creates the first admin account. You invite everyone else."),
    form([field("Setup code", "code", {autocomplete: "off"}, "Printed in the window where you started the server."),
      field("Your name", "name", {autocomplete: "name"}), field("Email", "email", {type: "email", autocomplete: "username"}),
      field("Password", "password", {type: "password", autocomplete: "new-password", minLength: 12}, PASSWORD)],
    "Create account", async f => {
      await api("setup", {code: f.code.value.trim(), name: f.name.value, email: f.email.value, password: f.password.value});
      await entered();
    })));
}
function loginPage() {
  show(h("div", {class: "narrow sheet"}, h("h1", {}, "Sign in"),
    form([field("Email", "email", {type: "email", autocomplete: "username"}),
      field("Password", "password", {type: "password", autocomplete: "current-password"})], "Sign in", async f => {
      await api("login", {email: f.email.value, password: f.password.value}); await entered();
    }), h("p", {class: "quiet small"}, "Forgot your password? Ask your admin for a reset link.")));
}
async function linkPage(token) {
  let link;
  try { link = await api("link", {token}); }
  catch (e) { return show(h("div", {class: "narrow sheet"}, h("h1", {}, "This link does not work"), h("p", {}, e.message), h("a", {href: "#/"}, "Go to sign in"))); }
  const join = link.kind === "join";
  show(h("div", {class: "narrow sheet"}, h("h1", {}, join ? "Join the studio" : "Choose a new password"),
    h("p", {}, "For ", h("strong", {}, link.email)),
    form([join && field("Your name", "name", {autocomplete: "name"}),
      h("input", {type: "hidden", autocomplete: "username", value: link.email}),
      field("Password", "password", {type: "password", autocomplete: "new-password", minLength: 12}, PASSWORD)],
    join ? "Create account" : "Save password", async f => {
      await api("link/use", {token, name: join ? f.name.value : undefined, password: f.password.value});
      await entered();
    })));
}
function accountPage() {
  show(h("div", {class: "narrow sheet"}, h("h1", {}, me.name), h("p", {class: "quiet"}, `${me.email}, ${ROLE[me.role].toLowerCase()}`),
    h("h2", {}, "Change password"),
    form([field("Current password", "current", {type: "password", autocomplete: "current-password"}),
      field("New password", "new", {type: "password", autocomplete: "new-password", minLength: 12}, PASSWORD)],
    "Change password", async f => {
      await api("password", {current: f.current.value, new: f.new.value});
      f.current.value = f.new.value = ""; toast("Password changed. Your other sessions were signed out.");
    })));
}

// ---------- projects and people ----------
function meter(c) {
  const done = c.agreed + c.settled, width = n => `${c.total ? 100 * n / c.total : 0}%`;
  const a = h("i", {class: "m-done"}), b = h("i", {class: "m-dis"});
  a.style.width = width(done); b.style.width = width(c.disputed);
  return h("div", {}, h("div", {class: "meter", role: "img", "aria-label": `${done} of ${c.total} finished, ${c.disputed} disputed`}, a, b),
    h("div", {class: "key small"}, h("span", {}, h("i", {class: "m-done"}), h("b", {}, done.toLocaleString()), " finished"),
      h("span", {}, h("i", {class: "m-dis"}), h("b", {}, c.disputed.toLocaleString()), " need settling"),
      h("span", {}, h("b", {}, c.open.toLocaleString()), " need reviews")));
}
async function projectsPage() {
  const {projects} = await api("projects");
  const admin = me.role === "admin";
  show(h("div", {class: "head"}, h("h1", {}, "Projects")),
    h("div", {class: admin ? "cols" : ""}, h("div", {class: "projects"},
      projects.length ? projects.map(p => h("a", {class: "sheet", href: `#/p/${p.id}`},
        h("h2", {}, p.name, p.archived && h("span", {class: "quiet"}, " (archived)")),
        p.counts ? p.counts.total ? meter(p.counts) : h("span", {class: "quiet"}, "No pairs yet. Open to add data.") :
          h("span", {class: "quiet"}, `You have reviewed ${plural(p.mine, "pair")}`))) :
        h("p", {class: "sheet"}, admin ? "Create your first project to start." : "You are not on a project yet. Your admin can add you.")),
    admin && h("div", {class: "sheet"}, h("h2", {}, "New project"),
      form([field("Name", "name", {maxLength: 120}, "For example, the assistant or model you are improving."),
        choose("Reviews per pair", "reviews", [[1, "1, fastest"], [2, "2, finds disagreements"], [3, "3, strongest"], [5, "5, for research"]].map(([v, t]) => [String(v), t]), "2")],
      "Create project", async f => {
        const {id} = await api("projects", {name: f.name.value, reviews_per_item: Number(f.reviews.value)});
        go(`#/p/${id}/data`);
      }))));
}
function linkBox(title, token, text) {
  const url = `${location.origin}/#/link/${token}`;
  return h("div", {class: "note"}, h("h3", {}, title), h("p", {}, text), h("p", {class: "link"}, url),
    h("button", {class: "plain", type: "button", onclick: async () => {
      try { await navigator.clipboard.writeText(url); toast("Link copied"); } catch { toast("Select the link and copy it"); }
    }}, "Copy link"));
}
async function peoplePage() {
  const [{people, invites}, {projects}] = await Promise.all([api("people"), api("projects")]);
  const box = h("div");
  const save = async (p, change) => {
    try { await api("people/" + p.id, {role: p.role, active: p.active, ...change}); toast("Saved"); }
    catch (e) { toast(e.message); }
    render();
  };
  show(h("h1", {}, "People"), h("div", {class: "cols"}, h("div", {class: "sheet scroll"}, h("table", {},
    h("tr", {}, h("th", {}, "Name"), h("th", {}, "Role"), h("th", {}, "Access")),
    people.map(p => h("tr", {}, h("td", {}, p.name, h("span", {class: "hint"}, p.email)),
      h("td", {}, h("select", {"aria-label": `Role for ${p.name}`, onchange: e => save(p, {role: e.target.value})},
        Object.entries(ROLE).map(([v, t]) => h("option", {value: v, selected: v === p.role}, t)))),
      h("td", {}, h("div", {class: "row"}, h("button", {class: "plain", onclick: () => save(p, {active: !p.active})}, p.active ? "Turn off" : "Turn on"),
        p.active && h("button", {class: "plain", onclick: async () => {
          try { const {token} = await api(`people/${p.id}/reset`, {}); box.replaceChildren(linkBox(`Reset link for ${p.name}`, token, "Works once, for 24 hours. Send it to them privately.")); box.scrollIntoView({block: "nearest"}); }
          catch (e) { toast(e.message); }
        }}, "Reset link")))))),
    invites.length > 0 && h("div", {}, h("h2", {}, "Waiting to join"), h("ul", {}, invites.map(i => h("li", {}, `${i.email}, ${ROLE[i.role].toLowerCase()}, link ends ${day(i.expires_at)}`))))),
  h("div", {class: "sheet"}, h("h2", {}, "Invite someone"),
    form([field("Email", "email", {type: "email"}), choose("Role", "role", Object.keys(ROLE_HELP).map(r => [r, `${ROLE[r]}: ${ROLE_HELP[r]}`]), "reviewer"),
      projects.length > 0 && h("fieldset", {}, h("legend", {}, "Add to projects"), projects.filter(p => !p.archived).map(p => h("label", {class: "check"}, h("input", {type: "checkbox", name: "project", value: p.id}), p.name)))],
    "Create invite link", async f => {
      const ids = [...document.querySelectorAll("input[name=project]:checked")].map(x => Number(x.value));
      const {token} = await api("invites", {email: f.email.value, role: f.role.value, project_ids: ids});
      box.replaceChildren(linkBox(`Invite for ${f.email.value}`, token, "Works once, for 7 days. No email is sent, so share it yourself."));
      f.email.value = "";
    }), box)));
}

// ---------- reading a pair ----------
const NAMES = {system: "System", user: "User", assistant: "Assistant", tool: "Tool"};
function text(value) {
  const size = typeof value === "string" ? value.length : value.reduce((n, m) => n + m.content.length, 0);
  return h("div", {class: "text" + (size > 2500 ? " long" : ""), tabIndex: size > 2500 ? 0 : -1},
    typeof value === "string" ? value : value.length === 1 && value[0].role === "assistant" ? value[0].content :
      value.map(m => h("div", {class: "turn"}, h("b", {}, NAMES[m.role]), m.content)));
}
const pair = item => [h("section", {class: "prompt"}, h("h3", {}, "Prompt"), text(item.prompt)),
  h("div", {class: "answers"}, h("section", {class: "answer"}, h("h3", {}, "Left answer"), text(item.left)),
    h("section", {class: "answer right"}, h("h3", {}, "Right answer"), text(item.right)))];
const radio = (name, value, label, checked, cls, aria) => h("label", {class: "pick " + (cls || "")},
  h("input", {type: "radio", name, value, checked, "aria-label": aria}), h("span", {}, label));

async function reviewPage(project, itemId) {
  const mine = turn;
  if (!project.member) return show(h("h1", {}, "You are not on this project's team"), h("p", {}, "Add yourself under Team to review pairs. If you only settle disagreements, you do not need to."));
  const data = itemId ? await api(`projects/${project.id}/items/${Number(itemId)}/mine`) : await api(`projects/${project.id}/next`, {});
  if (mine !== turn) return;
  const past = h("details", {class: "sheet", ontoggle: async e => {
    if (!e.target.open || e.target.dataset.done) return;
    e.target.dataset.done = 1;
    const {reviews} = await api(`projects/${project.id}/mine`);
    past.append(h("table", {}, reviews.map(r => h("tr", {}, h("td", {}, r.locked ? r.prompt : h("a", {href: `#/p/${project.id}/review/${r.id}`}, r.prompt)),
      h("td", {}, SIDE[r.choice]), h("td", {class: "quiet small"}, r.locked ? "Settled" : day(r.at))))));
  }}, h("summary", {}, `Your reviews (${data.mine})`));
  if (!data.item) return show(h("h1", {}, project.archived ? "This project is archived" : data.waiting ? "Nothing for you right now" : "You are done here"),
    h("p", {}, data.waiting ? "The remaining pairs are open on other reviewers' screens. Check again in a while." : "There are no more pairs that need your review."),
    h("button", {onclick: render}, "Check again"), h("p"), data.mine > 0 && past);

  const old = data.label, rubric = project.rubric;
  const error = h("p", {class: "error", role: "alert"}), lean = h("span", {class: "quiet", "aria-live": "polite"}), save = h("button", {}, old ? "Save changes" : "Save and next");
  const scale = (side, c) => h("fieldset", {class: side === "left" ? "l" : "r", "aria-label": `${c.name}, ${side} answer`},
    [1, 2, 3, 4, 5].map(n => radio(`${side}:${c.key}`, n, String(n), old && old[side] && old[side][c.key] === n, "", `${n} of 5`)));
  const read = side => Object.fromEntries(rubric.map(c => { const x = el.querySelector(`input[name="${side}:${CSS.escape(c.key)}"]:checked`); return [c.key, x ? Number(x.value) : null]; }));
  const total = s => Object.values(s).includes(null) ? null : rubric.reduce((n, c) => n + c.weight * s[c.key], 0) / 100;
  const picked = () => { const x = el.querySelector("input[name=choice]:checked"); return x && x.value; };
  const refresh = () => {
    dirty = true;
    const l = total(read("left")), r = total(read("right"));
    if (l === null || r === null) { lean.textContent = "Score both answers to see the totals."; return; }
    const side = l > r ? "left" : r > l ? "right" : "tie", c = picked();
    lean.textContent = `Your scores: left ${l.toFixed(2)}, right ${r.toFixed(2)}.` + (c && c !== "skip" && c !== side ? " Your choice differs from your scores, so say why below." : "");
  };
  const el = h("form", {onchange: refresh, onsubmit: async e => {
    e.preventDefault(); error.textContent = "";
    const choice = picked(), left = read("left"), right = read("right"), reason = el.elements.reason.value;
    if (!choice) { error.textContent = "Choose which answer is better."; return; }
    if (choice !== "skip" && (total(left) === null || total(right) === null)) { error.textContent = "Score every criterion for both answers, or skip this pair."; return; }
    if (reason.trim().length < 10) { error.textContent = "Give a reason of at least 10 characters."; el.elements.reason.focus(); return; }
    save.disabled = true;
    try {
      await api(`projects/${project.id}/items/${data.item.id}/review`, choice === "skip" ? {choice, reason} : {choice, reason, left, right});
      dirty = false; toast(old ? "Changes saved" : "Review saved");
      if (old) go(`#/p/${project.id}/review`); else { await render(); scrollTo(0, 0); $("main").focus(); }
    } catch (x) { error.textContent = x.message; } finally { save.disabled = false; }
  }}, pair(data.item),
  h("div", {class: "scores"}, rubric.map(c => h("div", {class: "crit"}, scale("left", c),
    h("div", {}, h("strong", {}, c.name), h("span", {class: "hint"}, c.help || `${c.weight}% of the total`)), scale("right", c)))),
  h("fieldset", {class: "verdict", "aria-label": "Which answer is better?"},
    radio("choice", "left", "Left is better", old && old.choice === "left", "v-left"), radio("choice", "tie", "Tie", old && old.choice === "tie", "v-mid"),
    radio("choice", "right", "Right is better", old && old.choice === "right", "v-right")),
  h("div", {class: "under"}, lean, h("label", {class: "check"}, h("input", {type: "radio", name: "choice", value: "skip", checked: old && old.choice === "skip", class: "skipbox"}), "Skip: I cannot judge this pair")),
  field("Why?", "reason", {rows: 3, value: old ? old.reason : "", maxLength: 4000, required: false, oninput: () => { dirty = true; }}, "Point to what decided it. Do not include personal details."),
  error, h("div", {class: "row"}, save, old && h("a", {class: "button", href: `#/p/${project.id}/review`}, "Back to the queue"),
    h("span", {class: "quiet small"}, h("kbd", {}, "L"), " left ", h("kbd", {}, "T"), " tie ", h("kbd", {}, "R"), " right ", h("kbd", {}, "S"), " skip ", h("kbd", {}, "Ctrl Enter"), " save")));
  dirty = false;
  keyHandler = e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); if (!save.disabled) el.requestSubmit(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey || /^(TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    const choice = {l: "left", r: "right", t: "tie", s: "skip"}[e.key.toLowerCase()];
    if (choice) { el.querySelector(`input[name=choice][value=${choice}]`).checked = true; refresh(); }
  };
  show(h("h1", {}, old ? "Change your review" : "Which answer is better?"),
    project.guidelines && h("details", {class: "sheet", open: !data.mine}, h("summary", {}, "Guidelines"), h("p"), h("div", {class: "guide"}, project.guidelines)),
    el, h("p"), data.mine > 0 && past);
}

// ---------- settling ----------
const pips = list => h("span", {class: "pips", role: "img", "aria-label": list.map(c => SIDE[c]).join(", ")}, list.map(c => h("i", {class: "pip " + c})));
let settleView = "disputed";
async function settlePage(project, itemId) {
  const mine = turn;
  const data = await api(`projects/${project.id}/settle/${settleView}${itemId ? "/" + Number(itemId) : ""}`);
  if (mine !== turn) return;
  const kase = data.case;
  const views = h("div", {class: "row"}, [["disputed", "Need settling"], ["agreed", "Agreed"], ["settled", "Settled"]].map(([v, t]) =>
    h("button", {class: v === settleView ? "" : "plain", "aria-pressed": String(v === settleView), onclick: () => { settleView = v; go(`#/p/${project.id}/settle`); }}, `${t} (${data.counts[v]})`)));
  const head = h("div", {class: "head"}, h("h1", {}, "Settle"), views);
  if (!kase) return show(head, h("p", {class: "sheet"}, {disputed: "No disagreements are waiting.", agreed: "No pairs have been agreed yet.", settled: "No pairs have been settled yet."}[settleView]));
  const at = data.ids.indexOf(kase.item.id), move = n => go(`#/p/${project.id}/settle/${data.ids[n]}`);
  const avg = s => s ? (project.rubric.reduce((n, c) => n + c.weight * s[c.key], 0) / 100).toFixed(1) : "–";
  const cls = {left: "left-t", right: "right-t"};
  const old = kase.decision;
  const box = kase.blocked ? h("p", {class: "note"}, "You reviewed this pair, so another lead must settle it. An admin can change this rule in Settings.") : project.archived ? null :
    form([h("fieldset", {class: "verdict", "aria-label": "Final decision"}, radio("final", "left", "Left is better", old && old.final === "left", "v-left"),
      radio("final", "tie", "Tie", old && old.final === "tie", "v-mid"), radio("final", "right", "Right is better", old && old.final === "right", "v-right")),
    h("label", {class: "check"}, h("input", {type: "radio", name: "final", value: "exclude", checked: old && old.final === "exclude"}), "Exclude: this pair is broken or cannot be judged"),
    field("Reason for the decision", "note", {rows: 3, value: old ? old.note : "", maxLength: 4000}, "Reviewers' notes stay on record. Yours goes in the export next to them.")],
    old ? "Replace decision" : settleView === "agreed" ? "Override the reviewers" : "Settle and next", async f => {
      if (!f.final.value) throw Error("Choose the final answer.");
      await api(`projects/${project.id}/items/${kase.item.id}/settle`, {final: f.final.value, note: f.note.value, replace: !!old});
      toast("Settled"); go(data.ids[at + 1] && settleView === "disputed" ? `#/p/${project.id}/settle/${data.ids[at + 1]}` : `#/p/${project.id}/settle`); scrollTo(0, 0);
    });
  show(head, h("div", {class: "under"}, h("span", {}, pips(kase.reviews.map(r => r.choice)), ` Pair ${kase.ref}`),
    at >= 0 && h("span", {class: "row"}, h("button", {class: "plain", disabled: at === 0, onclick: () => move(at - 1)}, "Previous"), h("span", {class: "num"}, `${at + 1} of ${data.ids.length}`),
      h("button", {class: "plain", disabled: at === data.ids.length - 1, onclick: () => move(at + 1)}, "Next"))),
  pair(kase.item), h("p"),
  h("div", {class: "cols"}, h("section", {class: "sheet"}, h("h2", {}, "What reviewers said"),
    kase.reviews.map(r => h("div", {class: "review"}, h("div", {}, h("strong", {class: cls[r.choice]}, SIDE[r.choice]), h("span", {class: "hint"}, r.alias + (r.you ? " (you)" : "")),
      r.left && h("span", {class: "hint num"}, `Left ${avg(r.left)}, right ${avg(r.right)}`)), h("p", {}, r.reason)))),
  h("section", {class: "sheet"}, h("h2", {}, old ? "Decision" : "Your decision"),
    old && h("p", {class: "small quiet"}, `${SIDE[old.final]}, by ${old.by} on ${day(old.at)}`), box)));
}

// ---------- quality ----------
function alphaWords(a) {
  if (a.alpha === null) return "This needs pairs reviewed by at least two people, with more than one kind of answer.";
  if (a.items < 20) return "Too few shared pairs to rely on yet. Aim for at least 20.";
  return a.alpha >= 0.8 ? "Reviewers read the guidelines the same way." : a.alpha >= 0.667 ? "Usable with care. Look at the disagreements for a pattern."
    : "Reviewers often disagree. Clarify the guidelines before you label more.";
}
async function qualityPage(project) {
  const mine = turn, q = await api(`projects/${project.id}/quality`);
  if (mine !== turn) return;
  if (!q.counts.total) return show(h("h1", {}, "Quality"), h("p", {}, "Add data and collect some reviews to see quality here."));
  const a = q.agreement, short = project.reviews_per_item > project.active_members;
  show(h("h1", {}, "Quality"), short && h("p", {class: "error"}, `Each pair needs ${project.reviews_per_item} reviews, but the team has ${plural(project.active_members, "active person", "active people")}. Add reviewers or lower the number in Settings.`),
    h("section", {class: "sheet"}, h("h2", {}, "Progress"), meter(q.counts)),
    h("section", {class: "sheet"}, h("h2", {}, "Do reviewers agree?"), h("div", {class: "pair"},
      h("div", {}, h("div", {class: "figure"}, a.alpha === null ? "–" : a.alpha.toFixed(2)), h("div", {}, "Agreement beyond chance"),
        h("div", {class: "hint"}, "Krippendorff's alpha. 1 is perfect, 0 is chance.", a.interval && ` 95% interval ${a.interval[0].toFixed(2)} to ${a.interval[1].toFixed(2)}.`)),
      h("div", {}, h("div", {class: "figure"}, pct(a.raw)), h("div", {}, "Same choice"), h("div", {class: "hint"}, `${plural(a.pairs, "comparison")} over ${plural(a.items, "pair")}`))),
      h("p"), h("p", {}, alphaWords(a))),
    q.reviewers.length > 0 && h("section", {class: "sheet scroll"}, h("h2", {}, "Reviewers"), h("p", {class: "quiet small"}, "Use this to start a conversation, not to rank people. Hard pairs lower everyone's numbers."),
      h("table", {}, h("tr", {}, ["Reviewer", "Reviews", "Skips", "Matched others", "Matched existing labels", "Overruled by lead", "Chose left", "Typical time", "To check"].map(t => h("th", {}, t))),
        q.reviewers.map(r => h("tr", {class: "num"}, h("td", {}, r.name, h("span", {class: "hint"}, r.alias)), h("td", {}, r.reviews), h("td", {}, r.skips), h("td", {}, pct(r.agree)),
          h("td", {}, r.known ? `${r.known_right} of ${r.known}` : "–"), h("td", {}, r.judged ? `${r.overruled} of ${r.judged}` : "–"), h("td", {}, r.sided ? `${r.left} of ${r.sided}` : "–"),
          h("td", {}, r.median_seconds === null ? "–" : r.median_seconds < 90 ? Math.round(r.median_seconds) + " s" : Math.round(r.median_seconds / 60) + " min"), h("td", {class: "flag"}, r.flags.join(". ")))))),
    q.models.length > 0 && h("section", {class: "sheet scroll"}, h("h2", {}, "Which model wins?"), h("table", {}, h("tr", {}, ["Models", "Wins", "Ties", "First model's win rate"].map(t => h("th", {}, t))),
      q.models.map(m => h("tr", {class: "num"}, h("td", {}, `${m.one} against ${m.two}`), h("td", {}, `${m.one_wins} to ${m.two_wins}`), h("td", {}, m.ties),
        h("td", {}, m.interval ? `${pct(m.one_wins / (m.one_wins + m.two_wins))}, likely between ${pct(m.interval[0])} and ${pct(m.interval[1])}` : "–")))), h("p", {class: "hint"}, "Finished pairs only. If the range includes 50%, there is no clear winner yet.")),
    h("section", {class: "sheet"}, h("h2", {}, "Checks on the data"), h("ul", {},
      h("li", {}, q.longer.of ? `The longer answer won ${q.longer.wins} of ${q.longer.of} decided pairs.` + (q.longer.interval[0] > 0.5 ? " A model trained on this may learn to write longer answers." : "") : "No decided pairs yet to check for a preference for longer answers."),
      h("li", {}, q.existing.checked ? `Your team changed ${q.existing.changed} of the ${q.existing.checked} existing labels it checked.` : "Upload data that already has labels to see how many your team would change."))));
}

// ---------- data ----------
async function dataPage(project) {
  const c = project.counts, out = h("div");
  let file = null;
  const FIELD = {prompt: "Prompt", a: "First answer", b: "Second answer", reference: "Existing label (A, B or tie)", id: "ID"};
  const preview = async mapping => {
    out.replaceChildren(h("p", {}, "Reading the file…"));
    let p;
    try { p = await api(`projects/${project.id}/preview`, {...file, mapping}); }
    catch (e) { return out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); }
    const selects = h("div", {class: "row"}, Object.entries(FIELD).map(([k, t]) => h("label", {}, t, h("select", {onchange: e => preview({...p.mapping, [k]: e.target.value || null})},
      h("option", {value: ""}, k === "prompt" ? "Inside both answers" : k === "a" || k === "b" ? "Choose a column" : "None"),
      p.columns.map(col => h("option", {value: col, selected: p.mapping[k] === col}, col))))));
    const add = h("button", {disabled: !p.ready, onclick: async () => {
      add.disabled = true;
      try { const r = await api(`projects/${project.id}/import`, {...file, mapping: p.mapping}); toast(`Added ${plural(r.ready, "pair")}`); render(); }
      catch (e) { toast(e.message); add.disabled = false; }
    }}, `Add ${plural(p.ready, "pair")}`);
    out.replaceChildren(h("h2", {}, file.filename), selects,
      p.warnings.map(w => h("p", {class: "note"}, w)),
      p.problem_count > 0 && h("details", {open: !p.ready}, h("summary", {}, `${plural(p.problem_count, "row")} cannot be used`), h("ul", {}, p.problems.map(x => h("li", {}, `Line ${x.line}: ${x.message}`)))),
      p.with_reference > 0 && h("p", {}, `${plural(p.with_reference, "pair has", "pairs have")} an existing label. Reviewers never see it. Quality shows how often they agree with it.`),
      p.sample.length > 0 && h("div", {}, h("h3", {}, "First pair"), pair({prompt: p.sample[0].prompt, left: p.sample[0].a, right: p.sample[0].b}), h("p")), add);
  };
  const input = h("input", {type: "file", accept: ".csv,.tsv,.json,.jsonl,.ndjson", onchange: async () => {
    const f = input.files[0];
    if (!f) return;
    if (f.size > 30e6) return out.replaceChildren(h("p", {class: "error"}, "This file is over 30 MB. Split it and upload the parts."));
    file = {filename: f.name, text: await f.text()}; preview();
  }});
  show(h("h1", {}, "Data"), c.total > 0 && h("section", {class: "sheet"}, h("h2", {}, plural(c.total, "pair")), meter(c)),
    project.archived ? h("p", {}, "This project is archived. Reopen it in Settings to add data.") : h("section", {class: "sheet"},
      h("label", {}, c.total ? "Add more pairs" : "Add your pairs", h("span", {class: "hint"}, "A CSV, JSON or JSONL file with a prompt and two answers on each row. Files with chosen and rejected columns also work."), input),
      h("p", {class: "small quiet"}, "Remove personal details and secrets first. Other columns are kept for the export and never shown to reviewers. Name them model_a and model_b to compare models."),
      !c.total && h("button", {class: "plain", onclick: async () => { file = await api("sample"); preview(); }}, "Try 18 sample pairs"), out));
}

// ---------- team, export, settings, activity ----------
async function teamPage(project) {
  const {people} = await api(`projects/${project.id}/team`);
  show(h("div", {class: "head"}, h("h1", {}, "Team"), h("a", {class: "button", href: "#/people"}, "Invite someone")), h("section", {class: "sheet scroll"},
    h("p", {}, "Only people on the team can open this project. Exports use the alias, not the name."),
    h("table", {}, h("tr", {}, ["Name", "Role", "Alias in exports", ""].map(t => h("th", {}, t))), people.map(p => h("tr", {}, h("td", {}, p.name, h("span", {class: "hint"}, p.email)), h("td", {}, ROLE[p.role]), h("td", {}, p.alias || "–"),
      h("td", {}, h("button", {class: "plain", onclick: async () => { try { await api(`projects/${project.id}/team`, {user_id: p.id, member: !p.member}); } catch (e) { toast(e.message); } render(); }}, p.member ? "Remove" : "Add")))))));
}
async function exportPage(project) {
  const c = project.counts, ready = c.agreed + c.settled;
  show(h("h1", {}, "Export"), h("div", {class: "cols"}, h("section", {class: "sheet"},
    c.disputed + c.open > 0 && h("p", {class: "note"}, `${plural(ready, "pair is", "pairs are")} finished. ${plural(c.disputed + c.open, "pair", "pairs")} will be left out until reviewed and settled.`),
    form([choose("What is it for?", "format", [["preference", "DPO or a reward model: chosen and rejected"], ["unpaired", "KTO: each answer marked good or bad"], ["ratings", "Scores: each answer with its average ratings"]], "preference"),
      choose("Text style", "style", [["chat", "Chat messages with roles"], ["text", "Plain text"]], "chat", "Chat suits most models people talk to."),
      choose("Hold back for testing", "share", [["0", "None"], ["0.1", "About 10%"], ["0.2", "About 20%"]], "0.1", "The same prompt never appears in both files."),
      h("label", {class: "check"}, h("input", {type: "checkbox", name: "strict"}), "Only pairs where every reviewer made the same choice")],
    "Download zip", async f => {
      const blob = await api(`projects/${project.id}/export`, {format: f.format.value, style: f.style.value, test_share: Number(f.share.value), only_unanimous: f.strict.checked});
      const url = URL.createObjectURL(blob);
      h("a", {href: url, download: `${project.name.replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 60)}-${f.format.value}.zip`}).click();
      setTimeout(() => URL.revokeObjectURL(url), 10000); toast("Export downloaded");
    })), h("section", {class: "sheet"}, h("h2", {}, "What you get"), h("ul", {}, h("li", {}, "Training rows, ready for Hugging Face TRL"), h("li", {}, "A quality report you can send to a client"),
      h("li", {}, "A record of every review and decision, including pairs left out"), h("li", {}, "A dataset card and file checksums")))));
}
async function settingsPage(project) {
  const rows = h("div"), locked = project.counts.agreed + project.counts.disputed + project.counts.settled > 0;
  const add = c => rows.append(h("div", {class: "row crit-edit"}, h("label", {}, "Criterion", h("input", {class: "c-name", value: c.name, maxLength: 60, required: true})),
    h("label", {}, "Help for reviewers", h("input", {class: "c-help", value: c.help, maxLength: 300})), h("label", {}, "Weight %", h("input", {class: "c-weight", type: "number", min: 1, max: 100, value: c.weight, required: true})),
    h("label", {}, h("button", {type: "button", class: "plain", onclick: e => e.target.closest(".row").remove()}, "Remove"))));
  project.rubric.forEach(add);
  const danger = form([field("Type the project name to confirm", "name", {autocomplete: "off"})], "Delete project", async f => { await api(`projects/${project.id}/delete`, {name: f.name.value}); toast("Project deleted"); go("#/"); });
  danger.querySelector("button").className = "danger";
  show(h("h1", {}, "Settings"), h("section", {class: "sheet"}, form([field("Name", "name", {value: project.name, maxLength: 120}),
    field("Guidelines", "guidelines", {rows: 8, value: project.guidelines, required: false}, `What a good answer is, and how to handle close calls. Now version ${project.guidelines_version}; each review records the version it used.`),
    h("div", {class: "row"}, field("Reviews per pair", "reviews", {type: "number", min: 1, max: 10, value: project.reviews_per_item}),
      choose("A pair is agreed when", "rule", [["unanimous", "Every reviewer makes the same choice"], ["majority", "More than half make the same choice"]], project.rule)),
    h("label", {class: "check"}, h("input", {type: "checkbox", name: "self", checked: project.self_settle}), "Let leads settle pairs they reviewed. The export marks these."),
    h("h2", {}, "Scoring criteria"), h("p", {class: "quiet small"}, locked ? "Names and weights are fixed because reviewing has started." : "Weights must add up to 100."), rows,
    h("p", {}, h("button", {type: "button", class: "plain", onclick: () => add({name: "", help: "", weight: 10})}, "Add criterion")),
    h("label", {class: "check"}, h("input", {type: "checkbox", name: "archived", checked: project.archived}), "Archive this project. Nobody can add or change reviews.")], "Save settings", async f => {
      await api("projects/" + project.id, {name: f.name.value, guidelines: f.guidelines.value, reviews_per_item: Number(f.reviews.value), rule: f.rule.value, self_settle: f.self.checked, archived: f.archived.checked,
        rubric: [...rows.querySelectorAll(".crit-edit")].map(r => ({name: r.querySelector(".c-name").value, help: r.querySelector(".c-help").value, weight: Number(r.querySelector(".c-weight").value)}))});
      toast("Settings saved"); render();
    })), h("section", {class: "sheet"}, h("h2", {}, "Delete project"), h("p", {}, "This removes its pairs, reviews and decisions for good. Export first if you may need them."), danger));
}
const ACTIONS = {created_project: "created the project", changed_settings: "changed settings", added_member: "added someone to the team", removed_member: "removed someone from the team",
  added_pairs: d => `added ${plural(d.count, "pair")} from ${d.file}`, changed_review: d => `changed their review of ${d.item} from ${d.was} to ${d.now}`,
  settled: d => `settled ${d.item} as ${d.final}`, exported: d => `exported ${plural(d.train + d.test, "row")} (${d.format})`};
async function activityPage(project) {
  const {activity} = await api(`projects/${project.id}/activity`);
  show(h("h1", {}, "Activity"), h("section", {class: "sheet scroll"}, h("p", {class: "quiet"}, "The latest 300 changes. A and B are the stored order of the answers, not left and right."), h("table", {}, activity.map(a => h("tr", {}, h("td", {class: "quiet small"}, day(a.at)),
    h("td", {}, h("strong", {}, a.who), " ", typeof ACTIONS[a.action] === "function" ? ACTIONS[a.action](a.detail) : ACTIONS[a.action] || a.action))))));
}

addEventListener("hashchange", () => { render(); });
addEventListener("keydown", e => { if (keyHandler) keyHandler(e); });
addEventListener("beforeunload", e => { if (dirty) e.preventDefault(); });
render();
