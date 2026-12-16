// The live view's page logic: connect, diff snapshots into motion, and drive the rail, lists, details and dialogs.
import { Scene, ACTIVE, STATE_LABEL, LEAD_ICON, LEAD_WORDS, duration, readPalette, stateColor } from "./scene.js";
import { icon, avatar, KINDS } from "./icons.js";

const LINGER_MS = 60_000; // finished stations stay this long on their pad
const $ = (id) => document.getElementById(id);
const store = {
  get: (k, d = "") => localStorage.getItem(`ch.${k}`) ?? d,
  set: (k, v) => localStorage.setItem(`ch.${k}`, v),
};

const ui = {
  snap: null,
  offset: 0, // server time minus client time
  feature: store.get("feature"),
  textView: new URLSearchParams(location.search).get("view") === "text",
  motion: !matchMedia("(prefers-reduced-motion: reduce)").matches && store.get("motion") !== "off",
  keep: store.get("keep") === "on",
  theme: store.get("theme", matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  tab: "activity",
  query: "",
  selected: null, // {type: "run"|"lead"|"ticket", ...}
  activity: [],
  lastSeen: 0,
};
const now = () => Date.now() + ui.offset;

// --- small DOM helpers ---
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "style") for (const [sk, sv] of Object.entries(v)) sk.startsWith("--") ? node.style.setProperty(sk, sv) : (node.style[sk] = sv);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) node.append(c);
  return node;
}
const tone = (state) => ({ "--tone": stateColor(state) });
function chipFor(state, extra = "") {
  const node = h("span", { class: "state-chip", text: `${STATE_LABEL[state] || state}${extra}` });
  node.style.setProperty("--tone", stateColor(state));
  return node;
}
function tokens(n) {
  if (!n) return "0";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}
const clock = (t) => new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
function ago(ms) {
  const s = Math.max(0, ms / 1000);
  if (s < 5) return "just now";
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}
function elapsedOf(run) {
  const start = run.started_at ? Date.parse(run.started_at) : Date.parse(run.created_at);
  const end = run.ended_at && !ACTIVE.has(run.state) ? Date.parse(run.ended_at) : now();
  return (end - start) / 1000;
}

// --- icons on the static buttons ---
const ICONS = {
  "btn-rail": "list",
  "btn-side": "clock",
  "btn-view": "table",
  "btn-motion": "pause",
  "btn-help": "help",
  "btn-zoom-in": "add",
  "btn-zoom-out": "remove",
  "btn-fit": "fit",
  "btn-rotate": "rotate",
  "btn-keep": "pin",
  "search-icon": "search",
};
for (const [id, name] of Object.entries(ICONS)) $(id).replaceChildren(icon(name, 20));

// --- scene ---
const scene = new Scene($("scene"), {
  onSelect: (what) => {
    $("tooltip").hidden = true;
    select(what);
  },
  onHover: (what) => hover(what),
});

// --- connection ---
async function connect() {
  const match = location.hash.match(/t=([0-9a-f]{32})/);
  if (match) {
    try {
      await fetch("/api/session", { method: "POST", headers: { Authorization: `Bearer ${match[1]}` } });
    } catch {
      /* the probe below reports it */
    }
    history.replaceState(null, "", location.pathname + location.search);
  }
  const probe = await fetch("/api/snapshot").catch(() => null);
  if (!probe || probe.status === 403) {
    $("gate").hidden = false;
    setLive("locked");
    return;
  }
  onSnapshot(await probe.json());
  const stream = new EventSource("/api/stream");
  stream.addEventListener("snapshot", (e) => onSnapshot(JSON.parse(e.data)));
  stream.addEventListener("open", () => setLive("live"));
  stream.addEventListener("error", () => setLive("reconnecting"));
}

const LIVE_WORDS = { live: "Live", reconnecting: "Reconnecting", stale: "No updates", locked: "Locked", connecting: "Connecting" };
function setLive(state) {
  const badge = $("live");
  if (badge.dataset.state === state) return;
  badge.dataset.state = state;
  badge.querySelector("span").textContent = LIVE_WORDS[state] || state;
  badge.title = LIVE_WORDS[state] || state;
}

// --- view model ---
const inFeature = (x) => !ui.feature || x.feature === ui.feature;
function visibleRuns(snap) {
  const t = now();
  return snap.runs.filter((r) => {
    if (!inFeature(r)) return false;
    if (ACTIVE.has(r.state) || r.state === "review" || ui.keep) return true;
    return t - (r.ended_at ? Date.parse(r.ended_at) : 0) < LINGER_MS;
  });
}
function viewModel(snap) {
  const integration = snap.integration || {};
  let merged = [];
  let branch = null;
  for (const [feature, entry] of Object.entries(integration)) {
    if (ui.feature && feature !== ui.feature) continue;
    merged = merged.concat(entry.merged);
    branch = ui.feature || Object.keys(integration).length === 1 ? entry.branch : null;
  }
  return { agents: snap.agents, visible: visibleRuns(snap), tickets: snap.tickets.filter(inFeature), merged, branch, lead: snap.lead, now: now() };
}

function onSnapshot(snap) {
  if (snap.error) {
    toast(`Can't read the state: ${snap.error}`, "failed", "error");
    return;
  }
  ui.offset = Date.parse(snap.at) - Date.now();
  ui.lastSeen = Date.now();
  setLive("live");
  const prev = ui.snap;
  ui.snap = snap;
  fillFeatures(snap);
  $("repo").textContent = snap.repo;
  $("banner").hidden = !(snap.options.show_output || snap.options.show_prompts);
  scene.render(viewModel(snap));
  if (prev) diff(prev, snap);
  else seedActivity(snap);
  renderRail(snap, prev);
  renderLists();
  $("empty").hidden = snap.runs.some(inFeature);
  if (ui.textView) renderText(snap);
  if (ui.selected) renderDetail(true);
}

// --- what changed: motion, activity and toasts ---
function diff(before, after) {
  const old = new Map(before.runs.map((r) => [r.run, r]));
  for (const run of after.runs) {
    if (!inFeature(run)) continue;
    const was = old.get(run.run);
    if (!was) {
      log("send", `Dispatched ${run.ticket} to ${run.agent}`, run.state, run.run);
      scene.flash(run.run, "rising", 900);
      scene.flyCard([scene.anchor("shelf"), scene.anchor("desk"), scene.anchor("run", run.run)], stateColor("running"), run.ticket);
      continue;
    }
    if (was.state !== run.state) transition(run);
    if (!was.review && run.review) {
      const ok = run.review.verdict === "approve";
      log(ok ? "checkCircle" : "undo", `${run.review.reviewer || "Lead"} ${ok ? "approved" : "asked for changes on"} ${run.ticket}`, ok ? "integrated" : "changes_requested", run.run);
    }
  }
  const oldAgents = new Map(before.agents.map((a) => [a.name, a]));
  for (const agent of after.agents) {
    const was = oldAgents.get(agent.name);
    if (!was) continue;
    if (!was.cooldown_until && agent.cooldown_until) {
      const words = `${agent.name} hit its quota. Cooling down until ${clock(agent.cooldown_until)}`;
      log("snow", words, "preparing");
      toast(words, "preparing", "snow");
    }
    if (was.cooldown_until && !agent.cooldown_until) log("bolt", `${agent.name} is back from cooldown`, "integrated");
  }
  const lb = before.lead || {};
  const la = after.lead || {};
  if ((lb.state !== la.state || lb.run !== la.run) && !la.inferred && la.state !== "accepting" && la.state !== "rejecting") {
    log(LEAD_ICON[la.state] || "hourglass", `${la.name || "Lead"}: ${LEAD_WORDS[la.state] || la.state}${la.run ? ` ${la.run}` : la.ticket ? ` ${la.ticket}` : ""}`, "lead");
  }
}

function transition(run) {
  const at = (kind, key) => scene.anchor(kind, key);
  const id = run.run;
  switch (run.state) {
    case "running":
      log("motion", `${run.ticket} started on ${run.agent}`, "running", id);
      break;
    case "gating":
      log("gate", `${run.ticket} is running its gates`, "gating", id);
      break;
    case "review":
      log("search", `${run.ticket} is ready for review${run.gates ? ` · gates ${run.gates.overall}` : ""}`, "review", id);
      scene.flyCard([at("run", id), at("desk")], stateColor("review"), run.ticket);
      break;
    case "integrated":
      log("merge", `${run.ticket} merged`, "integrated", id);
      toast(`${run.ticket} merged into the integration branch`, "integrated", "merge", id);
      scene.sparkle(id, stateColor("integrated"));
      scene.flash(id, "celebrate", 1500);
      setTimeout(() => scene.flyCard([at("run", id), at("tower")], stateColor("integrated"), run.ticket), 450);
      break;
    case "changes_requested":
    case "conflict":
      log("undo", `${run.ticket}: ${STATE_LABEL[run.state].toLowerCase()}`, run.state, id);
      scene.flash(id, "sad", 1300);
      scene.flyCard([at("run", id), at("desk"), at("shelf")], stateColor(run.state), run.ticket);
      break;
    case "failed": {
      const why = run.reason ? ` (${run.reason.replace(/_/g, " ")})` : "";
      log("error", `${run.ticket} failed${why}`, "failed", id);
      toast(`${run.ticket} failed${why}`, "failed", "error", id);
      scene.puff(id);
      scene.flash(id, "sad", 1300);
      break;
    }
    case "canceled":
      log("stop", `${run.ticket} was canceled`, "canceled", id);
      scene.flash(id, "sinking", 1100);
      break;
  }
}

function seedActivity(snap) {
  const runs = snap.runs.filter(inFeature).slice().sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  for (const run of runs.slice(-12)) {
    const at = Date.parse(run.ended_at || run.started_at || run.created_at);
    const words = ACTIVE.has(run.state) ? `${run.ticket} is ${STATE_LABEL[run.state].toLowerCase()} on ${run.agent}` : `${run.ticket}: ${STATE_LABEL[run.state] || run.state}`;
    ui.activity.unshift({ at, icon: run.state === "integrated" ? "merge" : run.state === "failed" ? "error" : "clock", words, state: run.state, run: run.run, old: true });
  }
}

function log(iconName, words, state, run = null) {
  ui.activity.unshift({ at: now(), icon: iconName, words, state, run, fresh: true });
  ui.activity = ui.activity.slice(0, 120);
  $("announce").textContent = words;
}

// --- toasts ---
function toast(words, state, iconName, run = null) {
  const box = $("toasts");
  while (box.children.length > 2) box.firstChild.remove();
  const node = h("div", { class: "toast", role: "status" });
  node.style.setProperty("--tone", stateColor(state));
  node.append(icon(iconName, 20), h("span", { text: words }));
  if (run) node.append(h("button", { text: "View", onclick: () => select({ type: "run", run }, true) }));
  box.append(node);
  setTimeout(() => {
    node.classList.add("out");
    setTimeout(() => node.remove(), 260);
  }, 5200);
}

// --- top bar ---
function fillFeatures(snap) {
  const select = $("feature");
  const wanted = ["", ...snap.features];
  if (select.options.length === wanted.length && [...select.options].every((o, i) => o.value === wanted[i])) return;
  select.replaceChildren(...wanted.map((f) => h("option", { value: f, text: f || "All features" })));
  if (!wanted.includes(ui.feature)) ui.feature = "";
  select.value = ui.feature;
}

// --- left rail ---
let lastMetrics = {};
function renderRail(snap) {
  const runs = snap.runs.filter(inFeature);
  const tickets = snap.tickets.filter(inFeature);
  const metrics = [
    ["running", snap.capacity.active, "Running", "running"],
    ["free", snap.capacity.slots_free, "Free slots", ""],
    ["ready", tickets.filter((t) => t.state === "ready").length, "Ready", ""],
    ["review", runs.filter((r) => r.state === "review").length, "In review", "review"],
    ["done", tickets.filter((t) => t.state === "done").length, "Done", "done"],
    ["failed", runs.filter((r) => r.state === "failed").length, "Failed", "failed"],
  ];
  $("metrics").replaceChildren(
    ...metrics.map(([key, value, label, cls]) => {
      const node = h("div", { class: `metric ${value && cls ? `tone-${cls}` : ""}` }, h("b", { text: String(value) }), h("span", { text: label }));
      if (key in lastMetrics && lastMetrics[key] !== value && ui.motion) node.classList.add("bump");
      lastMetrics[key] = value;
      return node;
    }),
  );

  const max = Math.max(1, ...snap.agents.map((a) => a.usage_today.total_tokens || 0));
  $("agents").replaceChildren(
    ...snap.agents.map((agent) => {
      const info = KINDS[agent.kind] || KINDS.other;
      const card = h("button", { class: "agent", type: "button", "aria-label": `${agent.name}: ${agent.busy} of ${agent.max_parallel} busy` });
      card.style.setProperty("--kind", info.color);
      const slots = h("span", { class: "slots" }, ...Array.from({ length: Math.max(1, agent.max_parallel) }, (_, i) => h("i", { class: i < agent.busy ? "on" : "" })));
      const meter = h("div", { class: "meter" }, h("i"));
      meter.firstChild.style.width = `${((agent.usage_today.total_tokens || 0) / max) * 100}%`;
      const cost = agent.usage_today.cost;
      card.append(
        avatar(agent.kind, 36),
        h("span", { class: "name", text: agent.name }),
        h("span", { class: "load", text: `${agent.busy}/${agent.max_parallel}` }),
        h("span", { class: "kind", text: `${info.label}${agent.model ? ` · ${agent.model}` : ""}${agent.default ? " · default" : ""}` }),
        meter,
        h("div", { class: "foot" }, h("span", { text: `${tokens(agent.usage_today.total_tokens)} tokens today${cost !== null && cost !== undefined ? ` · $${cost.toFixed(2)}` : ""}` }), slots),
        h("div", { class: "cool", "data-until": agent.cooldown_until || "" }),
      );
      card.addEventListener("click", () => {
        scene.focusBay(agent.name);
        closeDrawers();
      });
      card.addEventListener("pointerenter", () => hover({ type: "agent", agent }));
      card.addEventListener("pointerleave", () => hover(null));
      return card;
    }),
  );

  const lead = snap.lead || { state: "idle", name: "lead" };
  const isClaude = (lead.name || "").toLowerCase() === "claude";
  const card = $("lead-card");
  card.replaceChildren(
    isClaude ? avatar("claude", 40) : avatar("other", 40),
    h("b", { text: `${isClaude ? "Claude" : lead.name} · lead` }),
    h("span", { text: `${LEAD_WORDS[lead.state] || lead.state}${lead.run ? ` ${lead.run}` : lead.ticket ? ` ${lead.ticket}` : ""}${lead.inferred ? " (inferred)" : ""}` }),
  );
  card.onclick = () => select({ type: "lead" }, true);
  tickRail();
}

function tickRail() {
  for (const cool of document.querySelectorAll(".agent .cool")) {
    const until = cool.dataset.until ? Date.parse(cool.dataset.until) : 0;
    const left = until - now();
    cool.replaceChildren();
    if (left > 0) cool.append(icon("snow", 14), h("span", { text: `Cooling down · ${duration(left / 1000)} left` }));
    cool.parentElement.classList.toggle("cooling", left > 0);
  }
  if (ui.lastSeen && Date.now() - ui.lastSeen > 30_000) setLive("stale");
}

// --- right side: tabs and lists ---
function setTab(tab) {
  ui.tab = tab;
  for (const b of $("tabs").querySelectorAll("button")) b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  for (const name of ["activity", "runs", "tickets"]) $(`tab-${name}`).hidden = name !== tab;
  renderLists();
}

function matches(run) {
  if (!ui.query) return true;
  const q = ui.query.toLowerCase();
  return [run.run, run.ticket, run.title, run.agent, run.state, STATE_LABEL[run.state]].some((v) => v && String(v).toLowerCase().includes(q));
}
function ticketMatches(t) {
  if (!ui.query) return true;
  const q = ui.query.toLowerCase();
  return [t.ticket, t.title, t.state, t.agent].some((v) => v && String(v).toLowerCase().includes(q));
}

function runRow(run) {
  const kind = (ui.snap.agents.find((a) => a.name === run.agent) || {}).kind || "other";
  const active = ui.selected && ui.selected.type === "run" && ui.selected.run === run.run;
  const meta = ACTIVE.has(run.state) ? duration(elapsedOf(run)) : run.ended_at ? clock(run.ended_at) : "";
  return h(
    "button",
    { class: `row${active ? " active" : ""}`, type: "button", onclick: () => select({ type: "run", run: run.run }, true) },
    avatar(kind, 32),
    h("span", { class: "primary", text: `${run.ticket}${run.title ? ` · ${run.title}` : ""}` }),
    h("span", { class: "meta", text: meta }),
    h("span", { class: "secondary" }, chipFor(run.state), ` ${run.agent} · attempt ${run.attempt}`),
  );
}

function renderLists() {
  if (!ui.snap) return;
  const runs = ui.snap.runs.filter(inFeature);
  const tickets = ui.snap.tickets.filter(inFeature);
  $("count-runs").textContent = runs.filter((r) => ACTIVE.has(r.state) || r.state === "review").length || "";
  $("count-tickets").textContent = tickets.length || "";
  const hits = ui.query ? new Set(runs.filter(matches).map((r) => r.run)) : null;
  scene.setHighlight(hits);

  if (ui.tab === "activity") {
    const items = ui.activity.filter((a) => !ui.query || a.words.toLowerCase().includes(ui.query.toLowerCase()));
    const box = $("tab-activity");
    if (!items.length) {
      box.replaceChildren(h("div", { class: "nothing", text: ui.query ? "Nothing matches." : "Waiting for the first event." }));
      return;
    }
    box.replaceChildren(
      ...items.slice(0, 80).map((a) => {
        const lead = a.state === "lead";
        const ic = h("span", { class: "lead-ic tone" }, icon(a.icon, 18));
        ic.style.setProperty("--tone", lead ? "#D97757" : stateColor(a.state));
        const row = h(
          "button",
          { class: `row${a.fresh ? " new" : ""}`, type: "button", onclick: () => (a.run ? select({ type: "run", run: a.run }, true) : lead ? select({ type: "lead" }, true) : null) },
          ic,
          h("span", { class: "primary", text: a.words }),
          h("span", { class: "meta", text: ago(now() - a.at) }),
          h("span", { class: "secondary", text: clock(a.at) }),
        );
        a.fresh = false;
        return row;
      }),
    );
  } else if (ui.tab === "runs") {
    const shown = runs.filter(matches);
    const groups = [
      ["Active", shown.filter((r) => ACTIVE.has(r.state))],
      ["Waiting for review", shown.filter((r) => r.state === "review")],
      ["Finished", shown.filter((r) => !ACTIVE.has(r.state) && r.state !== "review")],
    ];
    const nodes = [];
    for (const [title, list] of groups) {
      if (!list.length) continue;
      nodes.push(h("div", { class: "group-title", text: `${title} · ${list.length}` }), ...list.map(runRow));
    }
    $("tab-runs").replaceChildren(...(nodes.length ? nodes : [h("div", { class: "nothing", text: ui.query ? "No run matches." : "No runs yet." })]));
  } else {
    const shown = tickets.filter(ticketMatches);
    const order = ["running", "review", "ready", "blocked", "exhausted", "done"];
    const words = { running: "In progress", review: "In review", ready: "Ready", blocked: "Blocked", exhausted: "Out of attempts", done: "Done" };
    const nodes = [];
    for (const state of [...order, ...new Set(shown.map((t) => t.state).filter((s) => !order.includes(s)))]) {
      const list = shown.filter((t) => t.state === state);
      if (!list.length) continue;
      nodes.push(h("div", { class: "group-title", text: `${words[state] || state} · ${list.length}` }));
      for (const t of list) {
        const toneState = { done: "integrated", ready: "running", blocked: "preparing", exhausted: "failed", running: "running", review: "review" }[t.state] || "preparing";
        const ic = h("span", { class: "lead-ic tone" }, icon(t.state === "done" ? "check" : t.state === "blocked" ? "hourglass" : t.state === "exhausted" ? "error" : "list", 18));
        ic.style.setProperty("--tone", stateColor(toneState));
        const sub = t.waiting_on && t.waiting_on.length ? `Waits on ${t.waiting_on.join(", ")}` : `${t.attempts} attempt${t.attempts === 1 ? "" : "s"} used${t.agent ? ` · ${t.agent}` : ""}`;
        nodes.push(
          h(
            "button",
            { class: "row", type: "button", onclick: () => select({ type: "ticket", ticket: t.ticket }, true) },
            ic,
            h("span", { class: "primary", text: `${t.ticket} · ${t.title}` }),
            h("span", { class: "meta", text: "" }),
            h("span", { class: "secondary", text: sub }),
          ),
        );
      }
    }
    $("tab-tickets").replaceChildren(...(nodes.length ? nodes : [h("div", { class: "nothing", text: ui.query ? "No ticket matches." : "No tickets." })]));
  }
}

// --- selection and the detail sheet ---
function select(what, focus = false) {
  ui.selected = what;
  scene.select(what.type === "run" ? what.run : null);
  if (focus) {
    if (what.type === "run") scene.focusRun(what.run);
    if (what.type === "lead") scene.focusLead();
  }
  document.getElementById("app").classList.add("side-open");
  document.getElementById("app").classList.remove("rail-open");
  renderDetail();
  renderLists();
}

function closeDetail() {
  ui.selected = null;
  scene.select(null);
  $("detail").hidden = true;
  renderLists();
}

function fact(dl, term, value) {
  if (value === null || value === undefined || value === "") return;
  dl.append(h("dt", { text: term }), h("dd", { text: String(value) }));
}

function command(words) {
  const btn = h("button", { class: "icon-btn", title: "Copy", "aria-label": `Copy ${words}` }, icon("copy", 18));
  btn.addEventListener("click", () => {
    navigator.clipboard?.writeText(words).then(() => {
      btn.replaceChildren(icon("check", 18));
      toast("Copied to the clipboard", "integrated", "check");
      setTimeout(() => btn.replaceChildren(icon("copy", 18)), 1400);
    });
  });
  return h("div", { class: "cmd" }, h("code", { text: words }), btn);
}

function renderDetail(refresh = false) {
  const box = $("detail");
  if (!ui.snap || !ui.selected) return;
  if (refresh && box.contains(document.activeElement) && document.activeElement !== document.body) return;
  const scroll = box.querySelector(".detail-body")?.scrollTop || 0;
  const what = ui.selected;
  let title = "";
  const body = h("div", { class: "detail-body" });

  if (what.type === "lead") {
    const lead = ui.snap.lead || { state: "idle" };
    const isClaude = (lead.name || "").toLowerCase() === "claude";
    title = "The lead";
    body.append(
      h("div", { style: { display: "flex", alignItems: "center", gap: "14px" } }, avatar(isClaude ? "claude" : "other", 48), h("div", {}, h("div", { class: "detail-title", text: isClaude ? "Claude" : lead.name }), h("div", { class: "detail-sub", text: "Plans, dispatches and reviews" }))),
    );
    const dl = h("dl", { class: "facts" });
    fact(dl, "Doing", `${LEAD_WORDS[lead.state] || lead.state}${lead.inferred ? " (inferred)" : ""}`);
    fact(dl, "Run", lead.run);
    fact(dl, "Ticket", lead.ticket);
    fact(dl, "Since", lead.since && `${clock(lead.since)} · ${ago(now() - Date.parse(lead.since))}`);
    body.append(dl, h("p", { class: "detail-sub", text: "The lead's state comes from the Chargehand commands it runs. Between commands, the view infers it from the runs." }));
  } else if (what.type === "ticket") {
    const t = ui.snap.tickets.find((x) => x.ticket === what.ticket);
    if (!t) return closeDetail();
    title = t.ticket;
    body.append(h("div", { class: "detail-title", text: t.title }), h("div", { class: "detail-sub", text: t.ticket }));
    const dl = h("dl", { class: "facts" });
    fact(dl, "State", t.state);
    fact(dl, "Waits on", t.waiting_on && t.waiting_on.join(", "));
    fact(dl, "Attempts", t.attempts);
    fact(dl, "Agent", t.agent);
    fact(dl, "Feature", t.feature);
    body.append(dl);
    const runs = ui.snap.runs.filter((r) => r.ticket === t.ticket);
    if (runs.length) body.append(h("div", { class: "section-title", text: "Runs" }), ...runs.map(runRow));
    if (t.state === "ready") body.append(h("div", { class: "section-title", text: "For the lead" }), command(`chargehand dispatch ${t.ticket}`));
  } else {
    const run = ui.snap.runs.find((r) => r.run === what.run);
    if (!run) return closeDetail();
    const kind = (ui.snap.agents.find((a) => a.name === run.agent) || {}).kind || "other";
    title = run.run;
    body.append(
      h("div", { style: { display: "flex", alignItems: "center", gap: "10px" } }, chipFor(run.state, run.reason ? ` · ${run.reason.replace(/_/g, " ")}` : ""), run.supervisor === "gone" ? h("span", { class: "state-chip", style: tone("gating"), text: "Supervisor gone" }) : null),
      h("div", { class: "detail-title", text: run.title || run.ticket }),
      h("div", { class: "detail-sub" }, `${run.ticket} · `, avatar(kind, 18), ` ${run.agent}${run.model ? ` (${run.model})` : ""} · attempt ${run.attempt}`),
    );
    const secs = elapsedOf(run);
    if (ACTIVE.has(run.state) && run.hard_timeout_s) {
      const bar = h("div", { class: "progress" }, h("i"));
      bar.style.setProperty("--tone", stateColor(run.state));
      bar.firstChild.style.width = `${Math.min(100, (secs / run.hard_timeout_s) * 100)}%`;
      body.append(bar, h("div", { class: "detail-sub", text: `${duration(secs)} of ${duration(run.hard_timeout_s)} allowed` }));
    }
    const dl = h("dl", { class: "facts" });
    fact(dl, "Elapsed", duration(secs));
    if (ACTIVE.has(run.state) && run.last_event_at) fact(dl, "Last output", ago(now() - Date.parse(run.last_event_at)));
    const line = run.last_line || {};
    fact(dl, "Last step", line.text || [line.kind, line.step].filter(Boolean).join(" · "));
    fact(dl, "Sandbox", run.sandbox);
    fact(dl, "Tokens", run.tokens ? tokens(run.tokens) : null);
    fact(dl, "Started", run.started_at && new Date(run.started_at).toLocaleString());
    fact(dl, "Branch", run.branch);
    fact(dl, "Merged as", run.integrated_sha && run.integrated_sha.slice(0, 12));
    fact(dl, "Summary", run.summary);
    fact(dl, "Detail", run.detail);
    body.append(dl);
    if (run.gates) {
      const icons = { pass: "checkCircle", warn: "warning", fail: "error", skip: "remove" };
      const states = { pass: "integrated", warn: "gating", fail: "failed", skip: "canceled" };
      body.append(
        h("div", { class: "section-title" }, "Gates ", chipFor(states[run.gates.overall] || "preparing")),
        h(
          "ul",
          { class: "gates" },
          ...run.gates.each.map((g) => {
            const li = h("li", {}, icon(icons[g.result] || "help", 18), h("span", { text: g.name }), h("span", { class: "detail-sub", style: { margin: "0 0 0 auto" }, text: g.result }));
            li.style.setProperty("--tone", stateColor(states[g.result] || "preparing"));
            return li;
          }),
        ),
      );
      body.querySelector(".section-title .state-chip").textContent = run.gates.overall;
    }
    if (run.review) {
      const ok = run.review.verdict === "approve";
      body.append(h("div", { class: "section-title", text: "Review" }), h("p", {}, chipFor(ok ? "integrated" : "changes_requested"), ` ${run.review.reviewer || "lead"}${run.review.at ? ` · ${clock(run.review.at)}` : ""}`));
      body.querySelector("p .state-chip").textContent = ok ? "Approved" : "Changes asked";
    }
    body.append(h("div", { class: "section-title", text: "Commands for the lead" }), command(`chargehand show ${run.run} --diff`), command(`chargehand show ${run.run} --gates`));
    if (run.state === "review") body.append(command(`chargehand accept ${run.run}`), command(`chargehand reject ${run.run} --feedback-file <file>`));
    if (ACTIVE.has(run.state)) body.append(command(`chargehand cancel ${run.run}`));
    if (run.has_brief) {
      const btn = h("button", { class: "tonal-btn", style: { marginTop: "14px" } }, icon("list", 18), "Show the brief");
      btn.addEventListener("click", async () => {
        const res = await fetch(`/api/brief/${encodeURIComponent(run.run)}`);
        btn.replaceWith(h("pre", { text: res.ok ? await res.text() : "No brief." }));
      });
      body.append(btn);
    }
  }
  const back = h("button", { class: "icon-btn", "aria-label": "Close details", title: "Close (Esc)", onclick: closeDetail }, icon("back", 20));
  const locate = h("button", { class: "icon-btn", "aria-label": "Show on the board", title: "Show on the board", onclick: () => (what.type === "run" ? scene.focusRun(what.run) : what.type === "lead" ? scene.focusLead() : scene.fit()) }, icon("fit", 20));
  box.replaceChildren(h("div", { class: "detail-head" }, back, h("h2", { text: title }), locate), body);
  if (box.hidden) box.hidden = false;
  body.scrollTop = scroll;
}

// --- tooltip ---
let pointer = { x: 0, y: 0 };
window.addEventListener("pointermove", (e) => {
  pointer = { x: e.clientX, y: e.clientY };
  const tip = $("tooltip");
  if (!tip.hidden) place(tip);
});
function place(tip) {
  const x = Math.min(window.innerWidth - tip.offsetWidth - 12, pointer.x + 16);
  const y = Math.min(window.innerHeight - tip.offsetHeight - 12, pointer.y + 18);
  tip.style.left = `${Math.max(8, x)}px`;
  tip.style.top = `${Math.max(8, y)}px`;
}
function hover(what) {
  const tip = $("tooltip");
  if (!what || !ui.snap || matchMedia("(hover: none)").matches) {
    tip.hidden = true;
    return;
  }
  const lines = [];
  if (what.type === "run") {
    const run = ui.snap.runs.find((r) => r.run === what.run);
    if (!run) return;
    lines.push([`${run.ticket}${run.title ? ` · ${run.title}` : ""}`, "strong"]);
    lines.push([`${STATE_LABEL[run.state] || run.state}${run.reason ? ` (${run.reason.replace(/_/g, " ")})` : ""} · ${run.agent} · ${duration(elapsedOf(run))}`]);
    if (run.gates) lines.push([`Gates: ${run.gates.each.map((g) => `${g.name} ${g.result}`).join(", ")}`, "faint"]);
    if (run.review) lines.push([`Review: ${run.review.verdict}`, "faint"]);
  } else if (what.type === "lead") {
    const lead = what.lead;
    lines.push([`${lead.name === "claude" ? "Claude" : lead.name}, the lead`, "strong"]);
    lines.push([`${LEAD_WORDS[lead.state] || lead.state}${lead.run ? ` ${lead.run}` : ""}${lead.ticket && !lead.run ? ` ${lead.ticket}` : ""}`]);
    if (lead.inferred) lines.push(["Inferred from the runs", "faint"]);
  } else if (what.type === "agent") {
    const a = what.agent;
    lines.push([`${a.name} · ${(KINDS[a.kind] || KINDS.other).label}`, "strong"]);
    if (a.missing) lines.push(["Runs of an agent chargehand.toml no longer has", "faint"]);
    else {
      lines.push([`${a.busy} of ${a.max_parallel} slots busy${a.default ? " · default" : ""}`]);
      if (a.skills && a.skills.length) lines.push([`Skills: ${a.skills.join(", ")}`, "faint"]);
      if (a.usage_total) lines.push([`${tokens(a.usage_total.total_tokens)} tokens in all`, "faint"]);
    }
  } else if (what.type === "ticket") {
    const t = what.ticket;
    lines.push([`${t.ticket} · ${t.title}`, "strong"]);
    lines.push([`${t.state}${t.waiting_on && t.waiting_on.length ? ` on ${t.waiting_on.join(", ")}` : ""}`, "faint"]);
  } else if (what.type === "merged") {
    lines.push([`${what.ticket} merged`, "strong"]);
  }
  tip.replaceChildren(...lines.map(([words, cls]) => h("div", { class: cls || null, text: words })));
  tip.hidden = false;
  place(tip);
}

// --- text view ---
function table(head, rows) {
  return h(
    "table",
    {},
    h("thead", {}, h("tr", {}, ...head.map((x) => h("th", { text: x })))),
    h("tbody", {}, ...rows.map((cells) => h("tr", {}, ...cells.map((c) => h("td", { text: c === null || c === undefined ? "" : String(c) }))))),
  );
}
function renderText(snap) {
  const lead = snap.lead || { state: "idle" };
  const runs = snap.runs.filter(inFeature).filter(matches);
  $("textview").replaceChildren(
    h("p", { text: `Lead ${lead.name}: ${LEAD_WORDS[lead.state] || lead.state}${lead.run ? ` ${lead.run}` : ""}${lead.inferred ? " (inferred)" : ""} · ${snap.capacity.active} running · ${snap.capacity.slots_free} free slots` }),
    h("h2", { text: "Agents" }),
    table(
      ["Agent", "Kind", "Busy", "Cooldown", "Tokens today"],
      snap.agents.map((a) => [a.name, a.kind, `${a.busy}/${a.max_parallel}`, a.cooldown_until ? clock(a.cooldown_until) : "–", tokens(a.usage_today.total_tokens)]),
    ),
    h("h2", { text: "Runs" }),
    table(
      ["Run", "Ticket", "Agent", "State", "Elapsed", "Gates", "Review", "Last step"],
      runs.map((r) => {
        const line = r.last_line || {};
        return [r.run, r.ticket, r.agent, `${STATE_LABEL[r.state] || r.state}${r.reason ? ` (${r.reason})` : ""}`, duration(elapsedOf(r)), r.gates ? r.gates.overall : "–", r.review ? r.review.verdict : "–", line.text || line.step || ""];
      }),
    ),
    h("h2", { text: "Tickets" }),
    table(["Ticket", "Title", "State", "Attempts"], snap.tickets.filter(inFeature).filter(ticketMatches).map((t) => [t.ticket, t.title, t.state, t.attempts])),
  );
}

// --- controls ---
function setText(on) {
  ui.textView = on;
  $("scene").toggleAttribute("hidden", on);
  document.querySelector(".controls").hidden = on;
  $("textview").hidden = !on;
  $("btn-view").setAttribute("aria-pressed", String(on));
  $("btn-view").replaceChildren(icon(on ? "board" : "table", 20));
  $("btn-view").title = on ? "Board view (T)" : "Text view (T)";
  if (on && ui.snap) renderText(ui.snap);
}
function setMotion(on) {
  ui.motion = on;
  scene.motion = on;
  document.body.classList.toggle("nomotion", !on);
  $("btn-motion").setAttribute("aria-pressed", String(on));
  $("btn-motion").replaceChildren(icon(on ? "pause" : "motion", 20));
  $("btn-motion").title = on ? "Pause animations (M)" : "Play animations (M)";
  store.set("motion", on ? "on" : "off");
}
function setKeep(on) {
  ui.keep = on;
  $("btn-keep").setAttribute("aria-pressed", String(on));
  store.set("keep", on ? "on" : "off");
  if (ui.snap) scene.render(viewModel(ui.snap));
}
function setTheme(theme) {
  ui.theme = theme;
  document.documentElement.dataset.theme = theme;
  $("btn-theme").replaceChildren(icon(theme === "dark" ? "light" : "dark", 20));
  $("btn-theme").title = theme === "dark" ? "Light theme" : "Dark theme";
  store.set("theme", theme);
  readPalette();
  if (ui.snap) {
    scene.repaint();
    renderRail(ui.snap);
    renderLists();
  }
}
function closeDrawers() {
  $("app").classList.remove("rail-open", "side-open");
}
function setHelp(on) {
  $("help").hidden = !on;
  if (on) $("help-close").focus();
}

$("btn-view").addEventListener("click", () => setText(!ui.textView));
$("btn-motion").addEventListener("click", () => setMotion(!ui.motion));
$("btn-keep").addEventListener("click", () => setKeep(!ui.keep));
$("btn-theme").addEventListener("click", () => setTheme(ui.theme === "dark" ? "light" : "dark"));
$("btn-help").addEventListener("click", () => setHelp(true));
$("help-close").addEventListener("click", () => setHelp(false));
$("help").addEventListener("click", (e) => e.target === $("help") && setHelp(false));
$("btn-rotate").addEventListener("click", () => scene.rotate());
$("btn-zoom-in").addEventListener("click", () => scene.zoom(1.3));
$("btn-zoom-out").addEventListener("click", () => scene.zoom(1 / 1.3));
$("btn-fit").addEventListener("click", () => scene.fit());
$("btn-rail").addEventListener("click", () => {
  $("app").classList.toggle("rail-open");
  $("app").classList.remove("side-open");
});
$("btn-side").addEventListener("click", () => {
  $("app").classList.toggle("side-open");
  $("app").classList.remove("rail-open");
});
$("stage").addEventListener("pointerdown", closeDrawers);
for (const b of $("tabs").querySelectorAll("button")) b.addEventListener("click", () => setTab(b.dataset.tab));
$("feature").addEventListener("change", (e) => {
  ui.feature = e.target.value;
  store.set("feature", ui.feature);
  if (ui.snap) onSnapshot(ui.snap);
});
let searchTimer = null;
$("search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    ui.query = e.target.value.trim();
    if (ui.query && ui.tab === "activity") setTab("runs");
    else renderLists();
    if (ui.textView && ui.snap) renderText(ui.snap);
  }, 80);
});
$("search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    const run = ui.snap && ui.snap.runs.filter(inFeature).find(matches);
    if (run) select({ type: "run", run: run.run }, true);
    else {
      const t = ui.snap && ui.snap.tickets.filter(inFeature).find(ticketMatches);
      if (t) select({ type: "ticket", ticket: t.ticket }, true);
    }
  } else if (e.key === "Escape") {
    e.target.value = "";
    ui.query = "";
    renderLists();
    e.target.blur();
  } else if (e.key === "ArrowDown") {
    document.querySelector(".tabpanel:not([hidden]) .row")?.focus();
    e.preventDefault();
  }
});
// Arrow keys move through the rows of the open list.
$("side").addEventListener("keydown", (e) => {
  if (!e.target.classList.contains("row") || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
  const rows = [...e.target.parentElement.querySelectorAll(".row")];
  const i = rows.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1);
  if (rows[i]) rows[i].focus();
  else if (i < 0) $("search").focus();
  e.preventDefault();
});
window.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "Escape") {
    if (!$("help").hidden) return setHelp(false);
    if (ui.selected) return closeDetail();
    return closeDrawers();
  }
  if (e.target.closest && e.target.closest("select, input, textarea")) return;
  const keys = {
    "/": () => $("search").focus(),
    "?": () => setHelp(true),
    t: () => setText(!ui.textView),
    m: () => setMotion(!ui.motion),
    k: () => setKeep(!ui.keep),
    r: () => scene.rotate(),
    "+": () => scene.zoom(1.3),
    "=": () => scene.zoom(1.3),
    "-": () => scene.zoom(1 / 1.3),
    0: () => scene.fit(),
  };
  const action = keys[e.key];
  if (action) {
    action();
    e.preventDefault();
  }
});
let refit = null;
new ResizeObserver(() => {
  clearTimeout(refit);
  refit = setTimeout(() => scene.layout && scene.fit(false), 120);
}).observe($("stage"));
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  if (!localStorage.getItem("ch.theme")) setTheme(e.matches ? "dark" : "light");
});

setTheme(ui.theme);
setText(ui.textView);
setMotion(ui.motion);
setKeep(ui.keep);
setInterval(() => {
  if (!ui.snap) return;
  const model = viewModel(ui.snap);
  if (model.visible.length !== scene.view.visible.length) scene.render(model);
  else {
    scene.view.now = model.now;
    scene.tick(model.now);
  }
  tickRail();
  if (ui.tab !== "tickets" && !$("side").contains(document.activeElement)) renderLists();
  if (ui.selected && ui.selected.type === "run") renderDetail(true);
}, 1000);
connect();
