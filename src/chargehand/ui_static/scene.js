// The isometric board (docs/UI-PLAN.md §5). Draws in SVG, with no library and no build step.
// World units are floor tiles: x runs to the lower right, y to the lower left, z up.

const NS = "http://www.w3.org/2000/svg";
const HW = 34; // half a tile's width on screen
const HH = 17; // half a tile's height on screen
const ZH = 24; // one unit of height on screen

export const STATE_COLORS = {
  preparing: "#94a3b8",
  running: "#38bdf8",
  gating: "#fbbf24",
  review: "#a78bfa",
  integrated: "#34d399",
  changes_requested: "#fb7185",
  conflict: "#f43f5e",
  failed: "#64748b",
  canceled: "#475569",
};
export const KIND_COLORS = {
  agy: "#4f8cff",
  codex: "#10b981",
  claude: "#f97316",
  gemini: "#8b5cf6",
  command: "#eab308",
  other: "#94a3b8",
};
const GATE_COLORS = { pass: "#34d399", warn: "#fbbf24", fail: "#f43f5e", skip: "#475569" };
const FINAL = new Set(["integrated", "changes_requested", "conflict", "failed", "canceled"]);
const LEAD_GLYPHS = {
  planning: "✎",
  dispatching: "➜",
  waiting: "⧗",
  reviewing: "⌕",
  accepting: "✔",
  rejecting: "✖",
  idle: "☕",
};

export function el(name, attrs = {}, parent = null) {
  const node = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  }
  if (parent) parent.appendChild(node);
  return node;
}

function text(parent, x, y, content, attrs = {}) {
  const node = el("text", { x, y, ...attrs }, parent);
  node.textContent = content;
  return node;
}

export function shade(hex, amount) {
  const n = parseInt(hex.slice(1), 16);
  const mix = (c) => {
    const v = amount >= 0 ? c + (255 - c) * amount : c * (1 + amount);
    return Math.max(0, Math.min(255, Math.round(v)));
  };
  const r = mix((n >> 16) & 255);
  const g = mix((n >> 8) & 255);
  const b = mix(n & 255);
  return `#${((1 << 24) | (r << 16) | (g << 8) | b).toString(16).slice(1)}`;
}

export function duration(seconds) {
  if (seconds === null || seconds === undefined || !isFinite(seconds)) return "–";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

const pts = (list) => list.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");

export class Scene {
  constructor(svg, { onSelect, onHover } = {}) {
    this.svg = svg;
    this.onSelect = onSelect || (() => {});
    this.onHover = onHover || (() => {});
    this.rotation = 0;
    this.motion = true;
    this.view = null;
    this.layout = null;
    this.stations = new Map(); // run id -> <g>
    this.slots = new Map(); // agent name -> Map(run id -> pad index)
    const defs = el("defs", {}, svg);
    const glow = el("filter", { id: "glow", x: "-50%", y: "-50%", width: "200%", height: "200%" }, defs);
    el("feGaussianBlur", { stdDeviation: 4, result: "b" }, glow);
    const merge = el("feMerge", {}, glow);
    el("feMergeNode", { in: "b" }, merge);
    el("feMergeNode", { in: "SourceGraphic" }, merge);
    const floor = el("linearGradient", { id: "floorgrad", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
    el("stop", { offset: "0", "stop-color": "#1b2440" }, floor);
    el("stop", { offset: "1", "stop-color": "#121a30" }, floor);
    this.world = el("g", { class: "world" }, svg);
    this.objects = el("g", { class: "objects" }, svg);
    this.overlay = el("g", { class: "overlay" }, svg);
    this.fx = el("g", { class: "fx" }, svg);
    this.dragging = null;
    this._bindPanZoom();
  }

  // --- projection ---
  rot(x, y) {
    const c = this.layout ? this.layout.center : [0, 0];
    let dx = x - c[0];
    let dy = y - c[1];
    for (let i = 0; i < this.rotation; i++) [dx, dy] = [-dy, dx];
    return [dx + c[0], dy + c[1]];
  }
  iso(x, y, z = 0) {
    const [rx, ry] = this.rot(x, y);
    return [(rx - ry) * HW, (rx + ry) * HH - z * ZH];
  }
  depth(x, y) {
    const [rx, ry] = this.rot(x, y);
    return rx + ry;
  }

  // A box from (x0, y0, z0), w by d by h, drawn with the faces the viewer sees.
  prism(parent, x0, y0, w, d, h, color, { z0 = 0, cls = "", top = null, local = false } = {}) {
    const g = el("g", { class: `prism ${cls}` }, parent);
    const P = local ? (x, y, z) => [(x - y) * HW, (x + y) * HH - z * ZH] : (x, y, z) => this.iso(x, y, z);
    const x1 = x0 + w;
    const y1 = y0 + d;
    const z1 = z0 + h;
    const sides = [
      [[x0, y0], [x1, y0], [0, -1]],
      [[x1, y0], [x1, y1], [1, 0]],
      [[x1, y1], [x0, y1], [0, 1]],
      [[x0, y1], [x0, y0], [-1, 0]],
    ];
    const turns = local ? 0 : this.rotation;
    for (const [a, b, normal] of sides) {
      let [nx, ny] = normal;
      for (let i = 0; i < turns; i++) [nx, ny] = [-ny, nx];
      if (nx <= 0 && ny <= 0) continue;
      const fill = nx > 0 ? shade(color, -0.32) : shade(color, -0.12);
      const face = [P(a[0], a[1], z0), P(b[0], b[1], z0), P(b[0], b[1], z1), P(a[0], a[1], z1)];
      el("polygon", { points: pts(face), fill, class: nx > 0 ? "face-r" : "face-l" }, g);
    }
    const topFace = [P(x0, y0, z1), P(x1, y0, z1), P(x1, y1, z1), P(x0, y1, z1)];
    el("polygon", { points: pts(topFace), fill: top || shade(color, 0.12), class: "face-t" }, g);
    return g;
  }

  tile(parent, x0, y0, w, d, attrs = {}, z = 0) {
    const corners = [this.iso(x0, y0, z), this.iso(x0 + w, y0, z), this.iso(x0 + w, y0 + d, z), this.iso(x0, y0 + d, z)];
    return el("polygon", { points: pts(corners), ...attrs }, parent);
  }

  // Text painted on the floor, along the rotated x axis.
  floorText(parent, x, y, content, attrs = {}) {
    const [sx, sy] = this.iso(x, y, 0.01);
    const turn = this.rotation % 2 === 0 ? "matrix(1,0.5,-1,0.5,0,0)" : "matrix(1,-0.5,1,0.5,0,0)";
    const g = el("g", { transform: `translate(${sx},${sy})` }, parent);
    return text(el("g", { transform: turn }, g), 0, 0, content, { class: "floortext", ...attrs });
  }

  // --- layout ---
  computeLayout(agents, visibleByAgent) {
    const bays = [];
    const widths = [0, 0];
    const bayD = 2.8;
    agents.forEach((agent, i) => {
      const count = (visibleByAgent.get(agent.name) || []).length;
      const slots = Math.max(1, agent.max_parallel, count);
      const w = Math.max(2, slots) * 2 + 0.4;
      widths[i % 2] = Math.max(widths[i % 2], w);
      bays.push({ agent, slots, w, d: bayD });
    });
    const rows = Math.max(1, Math.ceil(bays.length / 2));
    bays.forEach((bay, i) => {
      bay.x0 = i % 2 === 0 ? 0 : widths[0] + 1.4;
      bay.y0 = 3.6 + Math.floor(i / 2) * (bayD + 1.3);
      bay.pads = [];
      for (let j = 0; j < bay.slots; j++) bay.pads.push([bay.x0 + 1.2 + j * 2, bay.y0 + 1.4]);
    });
    const width = Math.max(6, widths[0] + (bays.length > 1 ? 1.4 + widths[1] : 0));
    const bottom = 3.6 + rows * (bayD + 1.3);
    return {
      bays,
      width,
      desk: [width / 2 - 1.4, 0.4],
      shelf: [-4.6, 0.2],
      tower: [width + 1.6, 0.6],
      floor: [-5.6, -1.2, width + 9, bottom + 2.2],
      center: [width / 2, bottom / 2],
    };
  }

  padOf(runId) {
    for (const [agent, slots] of this.slots) {
      if (slots.has(runId)) {
        const bay = this.layout.bays.find((b) => b.agent.name === agent);
        if (bay) return bay.pads[slots.get(runId)];
      }
    }
    return null;
  }

  assignSlots(visibleByAgent) {
    for (const [agent, runs] of visibleByAgent) {
      const slots = this.slots.get(agent) || new Map();
      const ids = new Set(runs.map((r) => r.run));
      for (const id of [...slots.keys()]) if (!ids.has(id)) slots.delete(id);
      const used = new Set(slots.values());
      for (const run of runs) {
        if (slots.has(run.run)) continue;
        let i = 0;
        while (used.has(i)) i++;
        slots.set(run.run, i);
        used.add(i);
      }
      this.slots.set(agent, slots);
    }
    for (const agent of [...this.slots.keys()]) if (!visibleByAgent.has(agent)) this.slots.delete(agent);
  }

  // --- render ---
  render(view) {
    this.view = view;
    const byAgent = new Map(view.agents.map((a) => [a.name, []]));
    for (const run of view.visible) {
      if (!byAgent.has(run.agent)) byAgent.set(run.agent, []);
      byAgent.get(run.agent).push(run);
    }
    const agents = [...view.agents];
    for (const name of byAgent.keys()) {
      if (!agents.some((a) => a.name === name)) {
        agents.push({ name, kind: "other", max_parallel: 0, busy: 0, cooldown_until: null, missing: true });
      }
    }
    this.assignSlots(byAgent);
    const before = this.layout ? JSON.stringify([this.layout.floor, this.rotation]) : "";
    this.layout = this.computeLayout(agents, byAgent);
    this.drawWorld(agents);
    this.drawObjects(view);
    this.drawStations(view.visible);
    this.order();
    this.tick(view.now);
    if (!this.viewBox || before !== JSON.stringify([this.layout.floor, this.rotation])) this.fit();
  }

  drawWorld(agents) {
    const w = this.world;
    w.replaceChildren();
    const [fx, fy, fw, fd] = this.layout.floor;
    this.prism(w, fx, fy, fw, fd, 0.35, "#1a2340", { z0: -0.35, top: "url(#floorgrad)", cls: "floor" });
    const grid = el("g", { class: "grid" }, w);
    for (let x = Math.ceil(fx); x <= fx + fw; x++) {
      el("line", { ...this.line(x, fy, x, fy + fd) }, grid);
    }
    for (let y = Math.ceil(fy); y <= fy + fd; y++) {
      el("line", { ...this.line(fx, y, fx + fw, y) }, grid);
    }
    const now = this.view.now;
    for (const bay of this.layout.bays) {
      const color = KIND_COLORS[bay.agent.kind] || KIND_COLORS.other;
      const g = el("g", { class: "bay", "data-agent": bay.agent.name }, w);
      this.tile(g, bay.x0, bay.y0, bay.w, bay.d, { class: "bay-floor", fill: shade(color, -0.78), stroke: shade(color, -0.35) }, 0.02);
      this.tile(g, bay.x0, bay.y0 + bay.d - 0.22, bay.w, 0.22, { fill: color, opacity: 0.85 }, 0.03);
      bay.pads.forEach(([px, py], j) => {
        const busy = [...(this.slots.get(bay.agent.name) || new Map()).values()].includes(j);
        this.tile(g, px - 0.85, py - 0.85, 1.7, 1.7, { class: busy ? "pad busy" : "pad", stroke: color }, 0.04);
      });
      const cooling = bay.agent.cooldown_until && Date.parse(bay.agent.cooldown_until) > now;
      if (cooling) this.tile(g, bay.x0, bay.y0, bay.w, bay.d, { class: "frost" }, 0.06);
      const label = `${bay.agent.name}${bay.agent.missing ? " (not configured)" : ""}`;
      this.floorText(g, bay.x0 + 0.25, bay.y0 + 0.35, label.toUpperCase(), { class: "floortext bayname", fill: shade(color, 0.35) });
      g.addEventListener("pointerenter", () => this.onHover({ type: "agent", agent: bay.agent }));
      g.addEventListener("pointerleave", () => this.onHover(null));
    }
    const [sx, sy] = this.layout.shelf;
    this.floorText(w, sx + 0.1, sy + 4.4, "BACKLOG", { class: "floortext zone" });
    const [tx, ty] = this.layout.tower;
    this.floorText(w, tx - 0.2, ty + 2.7, "INTEGRATION", { class: "floortext zone" });
    const [dx, dy] = this.layout.desk;
    this.floorText(w, dx, dy + 1.9, "LEAD", { class: "floortext zone" });
  }

  line(x0, y0, x1, y1) {
    const [ax, ay] = this.iso(x0, y0);
    const [bx, by] = this.iso(x1, y1);
    return { x1: ax, y1: ay, x2: bx, y2: by };
  }

  keyed(key, cls, x, y) {
    let g = this.objects.querySelector(`[data-key="${key}"]`);
    if (!g) g = el("g", { "data-key": key, class: cls }, this.objects);
    g.replaceChildren();
    g.dataset.depth = String(this.depth(x, y));
    return g;
  }

  drawObjects(view) {
    // The lead's desk, with a figure behind it and a monitor on it.
    const [dx, dy] = this.layout.desk;
    const desk = this.keyed("desk", "desk", dx + 1.4, dy + 0.6);
    const lead = view.lead || { state: "idle" };
    desk.classList.toggle("busy", lead.state !== "idle");
    this.prism(desk, dx + 0.9, dy - 0.55, 0.7, 0.55, 1.0, "#e2b088", { cls: "figure" });
    const [hx, hy] = this.iso(dx + 1.25, dy - 0.28, 1.35);
    el("circle", { cx: hx, cy: hy, r: 9, fill: "#f3c9a5", class: "head" }, desk);
    this.prism(desk, dx, dy, 2.8, 1.2, 0.62, "#8b5e3c", { cls: "deskbox" });
    this.prism(desk, dx + 1.0, dy + 0.15, 0.8, 0.12, 0.5, "#0f172a", { z0: 0.62, top: "#334155", cls: "monitor" });
    const papers = lead.state === "reviewing" || lead.state === "planning";
    if (papers) this.prism(desk, dx + 2.0, dy + 0.4, 0.55, 0.4, 0.06, "#f8fafc", { z0: 0.62 });
    desk.onclick = () => this.onSelect({ type: "lead" });
    desk.onpointerenter = () => this.onHover({ type: "lead", lead });
    desk.onpointerleave = () => this.onHover(null);

    // The backlog shelf: ready tickets bright, blocked ones grey.
    const [sx, sy] = this.layout.shelf;
    const shelf = this.keyed("shelf", "shelf", sx + 1.5, sy + 2);
    this.prism(shelf, sx, sy, 3.2, 3.9, 0.3, "#334155");
    const waiting = view.tickets.filter((t) => ["ready", "blocked", "exhausted"].includes(t.state));
    waiting.slice(0, 12).forEach((t, i) => {
      const cx = sx + 0.25 + (i % 2) * 1.5;
      const cy = sy + 0.3 + Math.floor(i / 2) * 0.6;
      const color = t.state === "ready" ? "#fde68a" : t.state === "blocked" ? "#64748b" : "#7f1d1d";
      const card = this.prism(shelf, cx, cy, 1.25, 0.45, 0.08, color, { z0: 0.3, cls: `card t-${t.state}` });
      card.onpointerenter = () => this.onHover({ type: "ticket", ticket: t });
      card.onpointerleave = () => this.onHover(null);
    });
    this.shelfCount = waiting.length;

    // The integration tower: one block per merge.
    const [tx, ty] = this.layout.tower;
    const tower = this.keyed("tower", "tower", tx + 1, ty + 1);
    this.prism(tower, tx, ty, 2, 2, 0.35, "#1f2937", { cls: "plinth" });
    const merged = view.merged;
    const shown = merged.slice(-10);
    shown.forEach((ticket, i) => {
      const color = i % 2 ? "#10b981" : "#34d399";
      const block = this.prism(tower, tx + 0.25, ty + 0.25, 1.5, 1.5, 0.4, color, { z0: 0.35 + i * 0.42, cls: "block" });
      block.dataset.ticket = ticket;
      block.onpointerenter = () => this.onHover({ type: "merged", ticket });
      block.onpointerleave = () => this.onHover(null);
    });
    this.towerHeight = 0.35 + shown.length * 0.42;
  }

  drawStations(runs) {
    const seen = new Set();
    for (const run of runs) {
      const pad = this.padOf(run.run);
      if (!pad) continue;
      seen.add(run.run);
      let g = this.stations.get(run.run);
      if (!g) {
        g = el("g", { class: "station", "data-run": run.run, tabindex: 0, role: "button" }, this.objects);
        g.dataset.key = `run:${run.run}`;
        g.addEventListener("click", () => this.onSelect({ type: "run", run: g.dataset.run }));
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") this.onSelect({ type: "run", run: g.dataset.run });
        });
        g.addEventListener("pointerenter", () => this.onHover({ type: "run", run: g.dataset.run }));
        g.addEventListener("pointerleave", () => this.onHover(null));
        this.stations.set(run.run, g);
      }
      const [sx, sy] = this.iso(pad[0], pad[1]);
      g.setAttribute("transform", `translate(${sx},${sy})`);
      g.dataset.depth = String(this.depth(pad[0], pad[1]));
      g.setAttribute("aria-label", `${run.ticket} on ${run.agent}: ${run.state.replace("_", " ")}`);
      const signature = JSON.stringify([run.state, run.gates, run.review, run.agent, run.ticket]);
      if (g.dataset.sig === signature) continue;
      g.dataset.sig = signature;
      for (const cls of [...g.classList]) if (cls.startsWith("st-")) g.classList.remove(cls);
      g.classList.add(`st-${run.state}`);
      g.classList.toggle("final", FINAL.has(run.state));
      this.drawStation(g, run);
    }
    for (const [id, g] of this.stations) {
      if (!seen.has(id)) {
        g.remove();
        this.stations.delete(id);
      }
    }
  }

  drawStation(g, run) {
    g.replaceChildren();
    const kind = (this.view.agents.find((a) => a.name === run.agent) || {}).kind || "other";
    const body = KIND_COLORS[kind] || KIND_COLORS.other;
    const state = STATE_COLORS[run.state] || "#94a3b8";
    const L = { local: true };
    const lift = el("g", { class: "lift" }, g);
    this.prism(lift, -0.6, -0.6, 1.2, 1.2, 0.18, "#0b1220", L);
    this.prism(lift, -0.5, -0.5, 1.0, 1.0, 1.15, shade(body, -0.35), { ...L, z0: 0.18, top: state, cls: "body" });
    // The screen on the left face, with the ticket's number.
    const P = (x, y, z) => [(x - y) * HW, (x + y) * HH - z * ZH];
    const screen = [P(-0.38, 0.5, 0.45), P(0.38, 0.5, 0.45), P(0.38, 0.5, 1.15), P(-0.38, 0.5, 1.15)];
    el("polygon", { points: pts(screen), class: "screen" }, lift);
    const [qx, qy] = P(0, 0.5, 0.8);
    const label = el("g", { transform: `translate(${qx},${qy}) matrix(1,0.5,0,1,0,0)` }, lift);
    text(label, 0, 4, run.ticket.split("/").pop(), { class: "screentext", "text-anchor": "middle" });
    // Gate lights on the right face.
    const gates = (run.gates && run.gates.each) || [];
    const count = Math.max(gates.length, 6);
    for (let i = 0; i < count; i++) {
      const gate = gates[i];
      const y = -0.42 + (i * 0.84) / (count - 1 || 1);
      const [lx, ly] = P(0.5, y, 0.4);
      const fill = gate ? GATE_COLORS[gate.result] || "#475569" : "#1e293b";
      const light = el("circle", { cx: lx, cy: ly, r: 3.2, fill, class: gate ? "gate on" : "gate" }, lift);
      if (gate) {
        light.style.animationDelay = `${i * 0.18}s`;
        el("title", {}, light).textContent = `${gate.name}: ${gate.result}`;
      }
    }
    // A beacon on top that glows with the state.
    const [bx, by] = P(0, 0, 1.33);
    el("ellipse", { cx: bx, cy: by, rx: 10, ry: 5, fill: state, class: "beacon", filter: "url(#glow)" }, lift);
    if (run.state === "review") {
      const card = el("g", { class: "heldcard" }, lift);
      this.prism(card, -0.35, -0.25, 0.7, 0.5, 0.06, "#ede9fe", { ...L, z0: 1.7 });
    }
  }

  order() {
    const items = [...this.objects.children];
    items.sort((a, b) => Number(a.dataset.depth) - Number(b.dataset.depth));
    items.forEach((item) => this.objects.appendChild(item));
  }

  // --- overlay: redrawn every second for the clocks ---
  tick(now) {
    const view = this.view;
    if (!view || !this.layout) return;
    const o = this.overlay;
    o.replaceChildren();
    for (const run of view.visible) {
      const pad = this.padOf(run.run);
      if (!pad) continue;
      this.runOverlay(o, run, pad, now);
    }
    this.leadOverlay(o, view.lead || { state: "idle" }, now);
    for (const bay of this.layout.bays) {
      const until = bay.agent.cooldown_until && Date.parse(bay.agent.cooldown_until);
      if (until && until > now) {
        const [cx, cy] = this.iso(bay.x0 + bay.w / 2, bay.y0 + bay.d / 2, 0.2);
        const chip = el("g", { class: "coolchip", transform: `translate(${cx},${cy})` }, o);
        el("rect", { x: -54, y: -12, width: 108, height: 24, rx: 12 }, chip);
        text(chip, 0, 5, `❄ cooldown ${duration((until - now) / 1000)}`, { "text-anchor": "middle" });
      }
    }
    if (this.shelfCount > 12) {
      const [sx, sy] = this.iso(this.layout.shelf[0] + 1.6, this.layout.shelf[1] + 3.9, 0.5);
      text(o, sx, sy, `+${this.shelfCount - 12} more`, { class: "olabel", "text-anchor": "middle" });
    }
    const [tx, ty] = this.iso(this.layout.tower[0] + 1, this.layout.tower[1] + 1, this.towerHeight + 0.6);
    const merged = view.merged.length;
    const towerLabel = merged ? `${merged} merged` : "nothing merged yet";
    text(o, tx, ty, towerLabel, { class: "olabel strong", "text-anchor": "middle" });
    if (view.branch) {
      const [bx, by] = this.iso(this.layout.tower[0] + 1, this.layout.tower[1] + 2.4, 0);
      text(o, bx, by + 18, view.branch, { class: "olabel mono", "text-anchor": "middle" });
    }
  }

  runOverlay(o, run, pad, now) {
    const [x, y] = this.iso(pad[0], pad[1], 2.5);
    const g = el("g", { class: `ro st-${run.state}`, transform: `translate(${x},${y})` }, o);
    const started = run.started_at ? Date.parse(run.started_at) : Date.parse(run.created_at);
    const ended = run.ended_at ? Date.parse(run.ended_at) : null;
    const active = ["preparing", "running", "gating"].includes(run.state);
    const elapsed = ((ended && !active ? ended : now) - started) / 1000;
    const ring = (r, frac, cls) => {
      el("circle", { r, class: `track ${cls}` }, g);
      if (frac > 0) {
        const c = 2 * Math.PI * r;
        const arc = el("circle", { r, class: `arc ${cls}`, transform: "rotate(-90)" }, g);
        arc.setAttribute("stroke-dasharray", `${(Math.min(1, frac) * c).toFixed(1)} ${c.toFixed(1)}`);
      }
    };
    if (active) {
      ring(17, run.hard_timeout_s ? elapsed / run.hard_timeout_s : 0, "hard");
      const last = run.last_event_at ? Date.parse(run.last_event_at) : started;
      const idle = (now - last) / 1000;
      const frac = run.stall_timeout_s ? idle / run.stall_timeout_s : 0;
      ring(12, frac, frac > 0.5 ? "stall hot" : "stall");
      el("circle", { r: 8, class: "hub" }, g);
    } else {
      el("circle", { r: 13, class: "hub done" }, g);
    }
    const badge = { integrated: "✔", changes_requested: "↩", conflict: "⚡", failed: "✖", canceled: "■", review: "⌕" }[run.state];
    text(g, 0, 4, badge || duration(elapsed).split(" ")[0], { class: "hubtext", "text-anchor": "middle" });
    text(g, 0, -26, `${run.ticket}`, { class: "olabel strong", "text-anchor": "middle" });
    let caption = active ? duration(elapsed) : run.state.replace("_", " ");
    if (run.reason) caption += ` · ${run.reason}`;
    if (run.review && run.review.verdict) caption += ` · ${run.review.verdict}`;
    text(g, 23, 0, caption, { class: "olabel" });
    const line = run.last_line || {};
    if (active && (line.kind || line.text)) {
      const ticker = line.text ? line.text : [line.kind, line.step].filter(Boolean).join(" · ");
      const short = ticker.length > 46 ? `${ticker.slice(0, 45)}…` : ticker;
      const t = text(g, 23, 13, short, { class: "ticker" });
      t.dataset.run = run.run;
    }
    if (run.supervisor === "gone") text(g, 22, -8, "⚠", { class: "warnsign" });
  }

  leadOverlay(o, lead, now) {
    const [dx, dy] = this.layout.desk;
    const [x, y] = this.iso(dx + 1.25, dy - 0.28, 2.4);
    const g = el("g", { class: `bubble lead-${lead.state}${lead.inferred ? " inferred" : ""}`, transform: `translate(${x},${y})` }, o);
    const verb = { accepting: "accepted", rejecting: "rejected" }[lead.state] || lead.state;
    let words = `${lead.name || "lead"} · ${verb}`;
    if (lead.run) words += ` ${lead.run}`;
    else if (lead.ticket) words += ` ${lead.ticket}`;
    const width = Math.max(90, words.length * 6.6 + 40);
    el("rect", { x: -width / 2, y: -30, width, height: 26, rx: 13 }, g);
    el("path", { d: "M -6 -4 L 0 6 L 6 -4 Z" }, g);
    text(g, -width / 2 + 16, -12, LEAD_GLYPHS[lead.state] || "•", { class: "glyph" });
    text(g, -width / 2 + 30, -12.5, words, { class: "bubbletext" });
    if (lead.inferred) text(g, 0, -36, "inferred", { class: "olabel faint", "text-anchor": "middle" });
    if (lead.state === "reviewing" && lead.run) {
      const pad = this.padOf(lead.run);
      if (pad) {
        const [ax, ay] = this.iso(dx + 1.4, dy + 0.6, 0.7);
        const [bx, by] = this.iso(pad[0], pad[1], 1.4);
        const mx = (ax + bx) / 2;
        const my = Math.min(ay, by) - 50;
        el("path", { d: `M ${ax} ${ay} Q ${mx} ${my} ${bx} ${by}`, class: "beam" }, o);
      }
    }
  }

  // --- effects ---
  anchor(kind, key) {
    if (!this.layout) return null;
    if (kind === "shelf") return this.iso(this.layout.shelf[0] + 1.6, this.layout.shelf[1] + 1.8, 0.6);
    if (kind === "desk") return this.iso(this.layout.desk[0] + 1.4, this.layout.desk[1] + 0.6, 1.1);
    if (kind === "tower") return this.iso(this.layout.tower[0] + 1, this.layout.tower[1] + 1, (this.towerHeight || 0.4) + 0.3);
    if (kind === "run") {
      const pad = this.padOf(key);
      return pad ? this.iso(pad[0], pad[1], 1.6) : null;
    }
    return null;
  }

  flyCard(path, color, label) {
    if (!this.motion) return Promise.resolve();
    const points = path.filter(Boolean);
    if (points.length < 2) return Promise.resolve();
    const g = el("g", { class: "flycard" }, this.fx);
    this.prism(g, -0.35, -0.25, 0.7, 0.5, 0.07, color, { local: true });
    if (label) text(g, 0, -12, label, { class: "olabel strong", "text-anchor": "middle" });
    const frames = [];
    points.forEach(([x, y], i) => {
      if (i > 0) {
        const [px, py] = points[i - 1];
        frames.push({ transform: `translate(${(px + x) / 2}px, ${Math.min(py, y) - 60}px)` });
      }
      frames.push({ transform: `translate(${x}px, ${y}px)` });
    });
    const anim = g.animate(frames, { duration: 650 * (points.length - 1), easing: "ease-in-out", fill: "forwards" });
    return anim.finished.then(() => g.remove(), () => g.remove());
  }

  puff(runId, color = "#94a3b8") {
    if (!this.motion) return;
    const at = this.anchor("run", runId);
    if (!at) return;
    for (let i = 0; i < 6; i++) {
      const c = el("circle", { cx: at[0] + (i - 2.5) * 6, cy: at[1], r: 6 + (i % 3) * 2, fill: color, class: "smoke" }, this.fx);
      const dx = (i - 2.5) * 6;
      c.animate(
        [
          { transform: "translate(0,0) scale(0.6)", opacity: 0.8 },
          { transform: `translate(${dx}px,-${50 + i * 8}px) scale(1.8)`, opacity: 0 },
        ],
        { duration: 1300 + i * 80, easing: "ease-out", fill: "forwards" },
      ).finished.then(() => c.remove(), () => c.remove());
    }
  }

  burst(runId, color) {
    if (!this.motion) return;
    const at = this.anchor("run", runId);
    if (!at) return;
    const ring = el("circle", { cx: at[0], cy: at[1], r: 10, fill: "none", stroke: color, "stroke-width": 3 }, this.fx);
    ring.animate([{ r: 10, opacity: 1 }, { r: 60, opacity: 0 }], { duration: 900, easing: "ease-out", fill: "forwards" })
      .finished.then(() => ring.remove(), () => ring.remove());
  }

  flash(runId, cls) {
    const g = this.stations.get(runId);
    if (!g) return;
    g.classList.remove(cls);
    void g.getBBox();
    g.classList.add(cls);
    setTimeout(() => g.classList.remove(cls), 1400);
  }

  // --- camera ---
  fit() {
    const [fx, fy, fw, fd] = this.layout.floor;
    const corners = [[fx, fy], [fx + fw, fy], [fx + fw, fy + fd], [fx, fy + fd]].map(([x, y]) => this.iso(x, y));
    const xs = corners.map((c) => c[0]);
    const ys = corners.map((c) => c[1]);
    const pad = 30;
    const box = this.svg.getBoundingClientRect();
    const narrow = box.width < 900;
    // Screen pixels the header (and on narrow windows the agent strip and feed) cover.
    const top = narrow ? 200 : 70;
    const bottom = narrow ? 110 : 20;
    const w = Math.max(...xs) - Math.min(...xs) + pad * 2;
    const h = Math.max(...ys) - Math.min(...ys) + 120 + pad;
    // Scale so the board fits the free band, then grow the box to cover the whole svg.
    const free = Math.max(120, box.height - top - bottom);
    const scale = Math.max(w / Math.max(1, box.width), h / free);
    const fullH = box.height * scale;
    this.viewBox = {
      x: Math.min(...xs) - pad - (box.width * scale - w) / 2,
      y: Math.min(...ys) - 120 - top * scale - (free * scale - h) / 2,
      w: box.width * scale,
      h: fullH,
    };
    this.applyViewBox();
  }

  applyViewBox() {
    const v = this.viewBox;
    this.svg.setAttribute("viewBox", `${v.x} ${v.y} ${v.w} ${v.h}`);
  }

  zoom(factor, cx = 0.5, cy = 0.5) {
    if (!this.viewBox) return;
    const v = this.viewBox;
    const w = Math.min(8000, Math.max(200, v.w / factor));
    const h = (v.h * w) / v.w;
    v.x += (v.w - w) * cx;
    v.y += (v.h - h) * cy;
    v.w = w;
    v.h = h;
    this.applyViewBox();
  }

  rotate() {
    this.rotation = (this.rotation + 1) % 4;
    if (this.view) {
      for (const g of this.stations.values()) g.dataset.sig = "";
      this.render(this.view);
      this.fit();
    }
  }

  _bindPanZoom() {
    const svg = this.svg;
    svg.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const box = svg.getBoundingClientRect();
        this.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, (e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height);
      },
      { passive: false },
    );
    svg.addEventListener("pointerdown", (e) => {
      if (!this.viewBox || e.button !== 0) return;
      this.dragging = { x: e.clientX, y: e.clientY, v: { ...this.viewBox }, moved: false };
    });
    window.addEventListener("pointermove", (e) => {
      const d = this.dragging;
      if (!d) return;
      const box = svg.getBoundingClientRect();
      const scale = Math.max(d.v.w / box.width, d.v.h / box.height);
      const dx = (e.clientX - d.x) * scale;
      const dy = (e.clientY - d.y) * scale;
      if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true;
      if (!d.moved) return;
      svg.classList.add("panning");
      this.viewBox.x = d.v.x - dx;
      this.viewBox.y = d.v.y - dy;
      this.applyViewBox();
    });
    window.addEventListener("pointerup", () => {
      if (this.dragging && this.dragging.moved) {
        const stop = (ev) => {
          ev.stopPropagation();
          svg.removeEventListener("click", stop, true);
        };
        svg.addEventListener("click", stop, true);
        setTimeout(() => svg.removeEventListener("click", stop, true), 0);
      }
      this.dragging = null;
      svg.classList.remove("panning");
    });
  }
}
