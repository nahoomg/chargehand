// The live view's page logic: connect, diff snapshots, animate, and the HUD, panel and text view.
import { Scene, STATE_COLORS, KIND_COLORS, duration } from "./scene.js";

const LINGER_MS = 60_000; // finished stations stay this long on their pad
const ACTIVE = new Set(["preparing", "running", "gating"]);
const $ = (id) => document.getElementById(id);

const ui = {
  snap: null,
  prev: null,
  offset: 0, // server time minus client time
  feature: localStorage.getItem("ch.feature") || "",
  textView: new URLSearchParams(location.search).get("view") === "text",
  motion: !matchMedia("(prefers-reduced-motion: reduce)").matches && localStorage.getItem("ch.motion") !== "off",
  keep: localStorage.getItem("ch.keep") === "on",
  selected: null,
  feed: [],
  lastSeen: 0,
};

const now = () => Date.now() + ui.offset;

const scene = new Scene($("scene"), {
  onSelect: (what) => {
    $("tooltip").hidden = true;
    openPanel(what);
  },
  onHover: (what) => hover(what),
});
scene.motion = ui.motion;

// --- connection ---
async function connect() {
  const match = location.hash.match(/t=([0-9a-f]{32})/);
  if (match) {
    try {
      await fetch("/api/session", { method: "POST", headers: { Authorization: `Bearer ${match[1]}` } });
    } catch (e) {
      /* the stream below reports it */
    }
    history.replaceState(null, "", location.pathname + location.search);
  }
  const probe = await fetch("/api/snapshot").catch(() => null);
  if (!probe || probe.status === 403) {
    showGate();
    return;
  }
  onSnapshot(await probe.json());
  const stream = new EventSource("/api/stream");
  stream.addEventListener("snapshot", (e) => onSnapshot(JSON.parse(e.data)));
  stream.addEventListener("open", () => setLive("live"));
  stream.addEventListener("error", () => setLive("reconnecting"));
}

function showGate() {
  $("gate").hidden = false;
  setLive("locked");
}

function setLive(state) {
  const badge = $("live");
  badge.dataset.state = state;
  badge.textContent = state;
}

// --- snapshots ---
function visibleRuns(snap) {
  const t = now();
  return snap.runs.filter((r) => {
    if (ui.feature && r.feature !== ui.feature) return false;
    if (ACTIVE.has(r.state) || r.state === "review") return true;
    if (ui.keep) return true;
    const ended = r.ended_at ? Date.parse(r.ended_at) : 0;
    return t - ended < LINGER_MS;
  });
}

function viewModel(snap) {
  const tickets = snap.tickets.filter((t) => !ui.feature || t.feature === ui.feature);
  const integration = snap.integration || {};
  let merged = [];
  let branch = null;
  for (const [feature, entry] of Object.entries(integration)) {
    if (ui.feature && feature !== ui.feature) continue;
    merged = merged.concat(entry.merged);
    branch = ui.feature || Object.keys(integration).length === 1 ? entry.branch : null;
  }
  return {
    agents: snap.agents,
    visible: visibleRuns(snap),
    tickets,
    merged,
    branch,
    lead: snap.lead,
    now: now(),
  };
}

function onSnapshot(snap) {
  if (snap.error) {
    toast(`can't read state: ${snap.error}`, "bad");
    return;
  }
  ui.offset = Date.parse(snap.at) - Date.now();
  ui.lastSeen = Date.now();
  setLive("live");
  ui.prev = ui.snap;
  ui.snap = snap;
  fillFeatures(snap);
  $("repo").textContent = snap.repo;
  $("banner").hidden = !(snap.options.show_output || snap.options.show_prompts);
  const model = viewModel(snap);
  scene.render(model);
  if (ui.prev) diff(ui.prev, snap);
  renderHud(snap);
  if (ui.textView) renderText(snap);
  if (ui.selected) openPanel(ui.selected, true);
}

function diff(before, after) {
  const old = new Map(before.runs.map((r) => [r.run, r]));
  for (const run of after.runs) {
    if (ui.feature && run.feature !== ui.feature) continue;
    const was = old.get(run.run);
    const who = `${run.ticket} · ${run.agent}`;
    if (!was) {
      event(`${who}: dispatched`, "info");
      scene.flash(run.run, "rising");
      scene.flyCard([scene.anchor("shelf"), scene.anchor("desk"), scene.anchor("run", run.run)], "#fde68a", run.ticket);
      continue;
    }
    if (was.state !== run.state) {
      const tone = { integrated: "good", failed: "bad", conflict: "bad", changes_requested: "warn", canceled: "warn" }[run.state] || "info";
      let words = `${who}: ${was.state.replace("_", " ")} → ${run.state.replace("_", " ")}`;
      if (run.reason) words += ` (${run.reason})`;
      event(words, tone);
      transition(run);
    } else if (run.last_event_at !== was.last_event_at && ACTIVE.has(run.state)) {
      scene.flash(run.run, "pinged");
    }
    if (!was.review && run.review) {
      event(`${who}: review ${run.review.verdict}`, run.review.verdict === "approve" ? "good" : "warn");
      scene.flash(run.run, "stamped");
    }
  }
  const oldAgents = new Map(before.agents.map((a) => [a.name, a]));
  for (const agent of after.agents) {
    const was = oldAgents.get(agent.name);
    if (was && !was.cooldown_until && agent.cooldown_until) event(`${agent.name}: quota cooldown until ${new Date(agent.cooldown_until).toLocaleTimeString()}`, "warn");
    if (was && was.cooldown_until && !agent.cooldown_until) event(`${agent.name}: cooldown over`, "good");
  }
  const lb = before.lead || {};
  const la = after.lead || {};
  if (lb.state !== la.state && !la.inferred) event(`lead: ${la.state}${la.run ? ` ${la.run}` : la.ticket ? ` ${la.ticket}` : ""}`, "lead");
}

function transition(run) {
  const at = (kind, key) => scene.anchor(kind, key);
  switch (run.state) {
    case "running":
      scene.flash(run.run, "poweron");
      break;
    case "gating":
      scene.flash(run.run, "gating-in");
      break;
    case "review":
      scene.flyCard([at("run", run.run), at("desk")], "#ede9fe", run.ticket);
      break;
    case "integrated":
      scene.burst(run.run, STATE_COLORS.integrated);
      scene.flyCard([at("run", run.run), at("tower")], "#34d399", run.ticket);
      break;
    case "changes_requested":
    case "conflict":
      scene.flyCard([at("run", run.run), at("desk"), at("shelf")], "#fb7185", run.ticket);
      break;
    case "failed":
      scene.puff(run.run);
      break;
    case "canceled":
      scene.flash(run.run, "sinking");
      break;
  }
}

// --- HUD ---
function fillFeatures(snap) {
  const select = $("feature");
  const wanted = ["", ...snap.features];
  if (select.options.length === wanted.length && [...select.options].every((o, i) => o.value === wanted[i])) return;
  select.replaceChildren();
  for (const f of wanted) {
    const option = document.createElement("option");
    option.value = f;
    option.textContent = f || "all features";
    select.appendChild(option);
  }
  if (!wanted.includes(ui.feature)) ui.feature = "";
  select.value = ui.feature;
}

function chip(parent, label, value, cls = "") {
  const node = document.createElement("div");
  node.className = `chip ${cls}`;
  const v = document.createElement("b");
  v.textContent = value;
  const l = document.createElement("span");
  l.textContent = label;
  node.append(v, l);
  parent.appendChild(node);
  return node;
}

function tokens(n) {
  if (!n) return "0";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}

function renderHud(snap) {
  const stats = $("stats");
  stats.replaceChildren();
  const runs = snap.runs.filter((r) => !ui.feature || r.feature === ui.feature);
  const tickets = snap.tickets.filter((t) => !ui.feature || t.feature === ui.feature);
  chip(stats, "running", snap.capacity.active, snap.capacity.active ? "hot" : "");
  chip(stats, "free slots", snap.capacity.slots_free);
  chip(stats, "ready", tickets.filter((t) => t.state === "ready").length);
  chip(stats, "in review", runs.filter((r) => r.state === "review").length, "violet");
  chip(stats, "done", tickets.filter((t) => t.state === "done").length, "good");
  const failed = runs.filter((r) => r.state === "failed").length;
  if (failed) chip(stats, "failed", failed, "bad");

  const strip = $("agents");
  strip.replaceChildren();
  const max = Math.max(1, ...snap.agents.map((a) => a.usage_today.total_tokens));
  for (const agent of snap.agents) {
    const card = document.createElement("div");
    card.className = "agent";
    card.style.setProperty("--kind", KIND_COLORS[agent.kind] || KIND_COLORS.other);
    const head = document.createElement("div");
    head.className = "agent-head";
    const dot = document.createElement("i");
    const name = document.createElement("b");
    name.textContent = agent.name;
    const kind = document.createElement("span");
    kind.textContent = agent.kind === agent.name ? "" : agent.kind;
    const load = document.createElement("span");
    load.className = "load";
    load.textContent = `${agent.busy}/${agent.max_parallel}`;
    head.append(dot, name, kind, load);
    const bar = document.createElement("div");
    bar.className = "bar";
    const fill = document.createElement("div");
    fill.style.width = `${(agent.usage_today.total_tokens / max) * 100}%`;
    bar.appendChild(fill);
    const foot = document.createElement("div");
    foot.className = "agent-foot";
    let words = `${tokens(agent.usage_today.total_tokens)} tokens today`;
    if (agent.usage_today.cost !== null) words += ` · $${agent.usage_today.cost.toFixed(2)}`;
    foot.textContent = words;
    const cool = document.createElement("div");
    cool.className = "cool";
    cool.dataset.until = agent.cooldown_until || "";
    card.append(head, bar, foot, cool);
    strip.appendChild(card);
  }
  tickHud();
}

function tickHud() {
  for (const cool of document.querySelectorAll(".agent .cool")) {
    const until = cool.dataset.until ? Date.parse(cool.dataset.until) : 0;
    const left = until - now();
    cool.textContent = left > 0 ? `❄ cooldown ${duration(left / 1000)}` : "";
    cool.parentElement.classList.toggle("cooling", left > 0);
  }
  const silent = Date.now() - ui.lastSeen;
  if (ui.lastSeen && silent > 30_000) setLive("stale");
  $("age").textContent = ui.lastSeen ? `updated ${duration(silent / 1000)} ago` : "";
}

// --- feed and announcements ---
function event(words, tone) {
  const time = new Date(now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  ui.feed.unshift({ time, words, tone });
  ui.feed = ui.feed.slice(0, 40);
  const feed = $("feed");
  feed.replaceChildren();
  for (const item of ui.feed.slice(0, 9)) {
    const row = document.createElement("div");
    row.className = `ev ${item.tone}`;
    const t = document.createElement("time");
    t.textContent = item.time;
    const w = document.createElement("span");
    w.textContent = item.words;
    row.append(t, w);
    feed.appendChild(row);
  }
  $("announce").textContent = words;
}

function toast(words, tone) {
  event(words, tone);
}

// --- tooltip ---
let pointer = { x: 0, y: 0 };
window.addEventListener("pointermove", (e) => {
  pointer = { x: e.clientX, y: e.clientY };
  const tip = $("tooltip");
  if (!tip.hidden) place(tip);
});

function place(tip) {
  const w = tip.offsetWidth;
  const x = Math.min(window.innerWidth - w - 12, pointer.x + 16);
  tip.style.left = `${Math.max(8, x)}px`;
  tip.style.top = `${pointer.y + 18}px`;
}

function hover(what) {
  const tip = $("tooltip");
  if (!what || !ui.snap) {
    tip.hidden = true;
    return;
  }
  const lines = [];
  if (what.type === "run") {
    const run = ui.snap.runs.find((r) => r.run === what.run);
    if (!run) return;
    lines.push([`${run.ticket} ${run.title ? "· " + run.title : ""}`, "strong"]);
    lines.push([`${run.run} on ${run.agent} · attempt ${run.attempt}`]);
    lines.push([`state: ${run.state.replace("_", " ")}${run.reason ? ` (${run.reason})` : ""}`]);
    if (run.gates) lines.push([`gates: ${run.gates.each.map((g) => `${g.name} ${g.result}`).join(", ")}`]);
    if (run.review) lines.push([`review: ${run.review.verdict} by ${run.review.reviewer}`]);
    if (run.summary) lines.push([run.summary, "faint"]);
    lines.push(["click for details", "faint"]);
  } else if (what.type === "lead") {
    const lead = what.lead;
    lines.push([`${lead.name}, the lead`, "strong"]);
    lines.push([`${lead.state}${lead.run ? ` ${lead.run}` : ""}${lead.ticket ? ` ${lead.ticket}` : ""}`]);
    if (lead.inferred) lines.push(["inferred from the runs: no recent lead command", "faint"]);
    else if (lead.since) lines.push([`since ${new Date(lead.since).toLocaleTimeString()}`, "faint"]);
  } else if (what.type === "agent") {
    const a = what.agent;
    lines.push([`${a.name} (${a.kind})`, "strong"]);
    if (!a.missing) {
      lines.push([`${a.busy} of ${a.max_parallel} slots busy${a.default ? " · default agent" : ""}`]);
      if (a.model) lines.push([`model ${a.model}`]);
      if (a.skills && a.skills.length) lines.push([`skills: ${a.skills.join(", ")}`]);
      lines.push([`${tokens(a.usage_total.total_tokens)} tokens in all`, "faint"]);
    } else lines.push(["runs of an agent chargehand.toml no longer has", "faint"]);
  } else if (what.type === "ticket") {
    const t = what.ticket;
    lines.push([`${t.ticket} · ${t.title}`, "strong"]);
    lines.push([`${t.state}${t.waiting_on.length ? ` on ${t.waiting_on.join(", ")}` : ""} · ${t.attempts} attempts used`]);
    if (t.agent) lines.push([`agent: ${t.agent}`]);
  } else if (what.type === "merged") {
    lines.push([`${what.ticket} merged`, "strong"]);
  }
  tip.replaceChildren();
  for (const [words, cls] of lines) {
    const div = document.createElement("div");
    if (cls) div.className = cls;
    div.textContent = words;
    tip.appendChild(div);
  }
  tip.hidden = false;
  place(tip);
}

// --- side panel ---
function row(dl, term, value) {
  if (value === null || value === undefined || value === "") return;
  const dt = document.createElement("dt");
  dt.textContent = term;
  const dd = document.createElement("dd");
  dd.textContent = value;
  dl.append(dt, dd);
}

function command(parent, words) {
  const line = document.createElement("div");
  line.className = "cmd";
  const code = document.createElement("code");
  code.textContent = words;
  const copy = document.createElement("button");
  copy.textContent = "copy";
  copy.addEventListener("click", () => {
    navigator.clipboard?.writeText(words).then(() => (copy.textContent = "copied"));
  });
  line.append(code, copy);
  parent.appendChild(line);
}

function openPanel(what, refresh = false) {
  const panel = $("panel");
  if (!ui.snap) return;
  ui.selected = what;
  const body = $("panel-body");
  const title = $("panel-title");
  if (refresh && panel.contains(document.activeElement) && document.activeElement.tagName === "BUTTON") return;
  body.replaceChildren();
  if (what.type === "lead") {
    const lead = ui.snap.lead;
    title.textContent = `Lead · ${lead.name}`;
    const dl = document.createElement("dl");
    row(dl, "doing", `${lead.state}${lead.inferred ? " (inferred)" : ""}`);
    row(dl, "run", lead.run);
    row(dl, "ticket", lead.ticket);
    row(dl, "since", lead.since && new Date(lead.since).toLocaleString());
    body.appendChild(dl);
    const note = document.createElement("p");
    note.className = "faint";
    note.textContent = "The lead's state comes from the commands it runs (lead.ndjson). Between commands, Chargehand can only guess.";
    body.appendChild(note);
  } else {
    const run = ui.snap.runs.find((r) => r.run === what.run);
    if (!run) {
      closePanel();
      return;
    }
    title.textContent = `${run.ticket} · ${run.run}`;
    const pill = document.createElement("div");
    pill.className = `pill st-${run.state}`;
    pill.style.setProperty("--state", STATE_COLORS[run.state] || "#94a3b8");
    pill.textContent = run.state.replace("_", " ") + (run.reason ? ` · ${run.reason}` : "");
    body.appendChild(pill);
    const dl = document.createElement("dl");
    row(dl, "title", run.title);
    row(dl, "agent", `${run.agent}${run.model ? ` (${run.model})` : ""}`);
    row(dl, "attempt", run.attempt);
    row(dl, "sandbox", run.sandbox);
    row(dl, "created", new Date(run.created_at).toLocaleString());
    const start = run.started_at ? Date.parse(run.started_at) : null;
    const end = run.ended_at ? Date.parse(run.ended_at) : now();
    if (start) row(dl, "elapsed", `${duration((end - start) / 1000)}${run.hard_timeout_s ? ` of ${duration(run.hard_timeout_s)}` : ""}`);
    if (ACTIVE.has(run.state) && run.last_event_at) row(dl, "last output", `${duration((now() - Date.parse(run.last_event_at)) / 1000)} ago`);
    const line = run.last_line || {};
    row(dl, "last line", line.text || [line.kind, line.step].filter(Boolean).join(" · "));
    row(dl, "supervisor", run.supervisor === "gone" ? "gone, not yet marked lost" : run.supervisor);
    row(dl, "tokens", run.tokens ? tokens(run.tokens) : null);
    row(dl, "summary", run.summary);
    row(dl, "detail", run.detail);
    row(dl, "branch", run.branch);
    row(dl, "merged as", run.integrated_sha);
    body.appendChild(dl);
    if (run.gates) {
      const h = document.createElement("h3");
      h.textContent = `Gates · ${run.gates.overall}`;
      const list = document.createElement("ul");
      list.className = "gates";
      for (const gate of run.gates.each) {
        const li = document.createElement("li");
        li.className = gate.result;
        li.textContent = `${gate.name}: ${gate.result}`;
        list.appendChild(li);
      }
      body.append(h, list);
    }
    if (run.review) {
      const h = document.createElement("h3");
      h.textContent = `Review · ${run.review.verdict}`;
      const p = document.createElement("p");
      p.textContent = `by ${run.review.reviewer}${run.review.at ? `, ${new Date(run.review.at).toLocaleString()}` : ""}`;
      body.append(h, p);
    }
    const h = document.createElement("h3");
    h.textContent = "Commands for the lead";
    body.appendChild(h);
    command(body, `chargehand show ${run.run} --diff`);
    command(body, `chargehand show ${run.run} --gates`);
    if (run.state === "review") {
      command(body, `chargehand accept ${run.run}`);
      command(body, `chargehand reject ${run.run} --feedback-file <file>`);
    }
    if (ACTIVE.has(run.state)) command(body, `chargehand cancel ${run.run}`);
    if (run.has_brief) {
      const button = document.createElement("button");
      button.className = "wide";
      button.textContent = "Show the brief";
      button.addEventListener("click", async () => {
        const res = await fetch(`/api/brief/${run.run}`);
        const pre = document.createElement("pre");
        pre.textContent = res.ok ? await res.text() : "no brief";
        button.replaceWith(pre);
      });
      body.appendChild(button);
    }
  }
  panel.hidden = false;
}

function closePanel() {
  ui.selected = null;
  $("panel").hidden = true;
}

// --- text view ---
function table(head, rows) {
  const t = document.createElement("table");
  const tr = document.createElement("tr");
  for (const h of head) {
    const th = document.createElement("th");
    th.textContent = h;
    tr.appendChild(th);
  }
  const thead = document.createElement("thead");
  thead.appendChild(tr);
  const tbody = document.createElement("tbody");
  for (const cells of rows) {
    const r = document.createElement("tr");
    for (const cell of cells) {
      const td = document.createElement("td");
      td.textContent = cell === null || cell === undefined ? "" : String(cell);
      r.appendChild(td);
    }
    tbody.appendChild(r);
  }
  t.append(thead, tbody);
  return t;
}

function renderText(snap) {
  const box = $("textview");
  box.replaceChildren();
  const lead = snap.lead;
  const p = document.createElement("p");
  p.textContent = `Lead ${lead.name}: ${lead.state}${lead.run ? ` ${lead.run}` : ""}${lead.inferred ? " (inferred)" : ""} · ${snap.capacity.active} running · ${snap.capacity.slots_free} free slots`;
  const h = (words) => {
    const node = document.createElement("h2");
    node.textContent = words;
    return node;
  };
  const runs = snap.runs.filter((r) => !ui.feature || r.feature === ui.feature);
  box.append(
    p,
    h("Agents"),
    table(["Agent", "Kind", "Busy", "Cooldown", "Tokens today"], snap.agents.map((a) => [a.name, a.kind, `${a.busy}/${a.max_parallel}`, a.cooldown_until ? new Date(a.cooldown_until).toLocaleTimeString() : "–", tokens(a.usage_today.total_tokens)])),
    h("Runs"),
    table(["Run", "Ticket", "Agent", "State", "Reason", "Elapsed", "Gates", "Review", "Last line"], runs.map((r) => {
      const start = r.started_at ? Date.parse(r.started_at) : null;
      const end = r.ended_at ? Date.parse(r.ended_at) : now();
      const line = r.last_line || {};
      return [r.run, r.ticket, r.agent, r.state, r.reason, start ? duration((end - start) / 1000) : "–", r.gates ? r.gates.overall : "–", r.review ? r.review.verdict : "–", line.text || [line.kind, line.step].filter(Boolean).join(" · ")];
    })),
    h("Tickets"),
    table(["Ticket", "Title", "State", "Attempts"], snap.tickets.filter((t) => !ui.feature || t.feature === ui.feature).map((t) => [t.ticket, t.title, t.state, t.attempts])),
  );
}

// --- controls ---
function setText(on) {
  ui.textView = on;
  $("scene").toggleAttribute("hidden", on);
  $("textview").hidden = !on;
  $("btn-text").setAttribute("aria-pressed", String(on));
  if (on && ui.snap) renderText(ui.snap);
}

function setMotion(on) {
  ui.motion = on;
  scene.motion = on;
  document.body.classList.toggle("nomotion", !on);
  $("btn-motion").setAttribute("aria-pressed", String(on));
  localStorage.setItem("ch.motion", on ? "on" : "off");
}

function setKeep(on) {
  ui.keep = on;
  $("btn-keep").setAttribute("aria-pressed", String(on));
  localStorage.setItem("ch.keep", on ? "on" : "off");
  if (ui.snap) scene.render(viewModel(ui.snap));
}

$("btn-text").addEventListener("click", () => setText(!ui.textView));
$("btn-motion").addEventListener("click", () => setMotion(!ui.motion));
$("btn-keep").addEventListener("click", () => setKeep(!ui.keep));
$("btn-rotate").addEventListener("click", () => scene.rotate());
$("btn-zoom-in").addEventListener("click", () => scene.zoom(1.25));
$("btn-zoom-out").addEventListener("click", () => scene.zoom(1 / 1.25));
$("btn-fit").addEventListener("click", () => scene.fit());
$("panel-close").addEventListener("click", closePanel);
$("feature").addEventListener("change", (e) => {
  ui.feature = e.target.value;
  localStorage.setItem("ch.feature", ui.feature);
  if (ui.snap) onSnapshot(ui.snap);
});
window.addEventListener("keydown", (e) => {
  if (e.target.closest && e.target.closest("select, input, textarea")) return;
  const keys = {
    t: () => setText(!ui.textView),
    m: () => setMotion(!ui.motion),
    k: () => setKeep(!ui.keep),
    r: () => scene.rotate(),
    "+": () => scene.zoom(1.25),
    "=": () => scene.zoom(1.25),
    "-": () => scene.zoom(1 / 1.25),
    0: () => scene.fit(),
    Escape: () => closePanel(),
  };
  const action = keys[e.key];
  if (action && !e.ctrlKey && !e.metaKey && !e.altKey) {
    action();
    e.preventDefault();
  }
});

// Keep the overlays below the header, whose height changes when it wraps.
new ResizeObserver(() => {
  document.documentElement.style.setProperty("--hud-h", `${$("hud").offsetHeight}px`);
}).observe($("hud"));
let refit = null;
window.addEventListener("resize", () => {
  clearTimeout(refit);
  refit = setTimeout(() => scene.layout && scene.fit(), 150);
});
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
  tickHud();
}, 1000);
connect();
