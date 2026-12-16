// The isometric board (docs/UI-PLAN.md §5): SVG only, no library, no build step.
// World units are floor tiles: x runs to the lower right, y to the lower left, z up.
import { KINDS, PATHS, sparkInto, CLAUDE_COLOR } from "./icons.js";

const NS = "http://www.w3.org/2000/svg";
const HW = 34; // half a tile's width on screen
const HH = 17; // half a tile's height
const ZH = 24; // one unit of height
const FINAL = new Set(["integrated", "changes_requested", "conflict", "failed", "canceled"]);
export const ACTIVE = new Set(["preparing", "running", "gating"]);
export const STATE_LABEL = {
  preparing: "Preparing",
  running: "Running",
  gating: "Checking",
  review: "In review",
  integrated: "Merged",
  changes_requested: "Changes requested",
  conflict: "Conflict",
  failed: "Failed",
  canceled: "Canceled",
};
const STATE_VAR = {
  preparing: "--s-preparing",
  running: "--s-running",
  gating: "--s-gating",
  review: "--s-review",
  integrated: "--s-integrated",
  changes_requested: "--s-changes",
  conflict: "--s-failed",
  failed: "--s-failed",
  canceled: "--s-canceled",
};
export const LEAD_ICON = {
  planning: "bulb",
  dispatching: "send",
  waiting: "hourglass",
  reviewing: "search",
  accepting: "checkCircle",
  rejecting: "undo",
  idle: "dark",
};
export const LEAD_WORDS = {
  planning: "Planning",
  dispatching: "Dispatching",
  waiting: "Waiting for runs",
  reviewing: "Reviewing",
  accepting: "Merged",
  rejecting: "Sent back",
  idle: "Idle",
};

let palette = {};
export function readPalette() {
  const cs = getComputedStyle(document.documentElement);
  const v = (name) => cs.getPropertyValue(name).trim();
  palette = {
    floorTop: v("--floor-top"),
    floorSide: v("--floor-side"),
    desk: v("--desk"),
    skin: v("--skin"),
    surface3: v("--surface-3"),
    wall: v("--wall"),
    wallCap: v("--wall-cap"),
    rug: v("--rug"),
    dark: document.documentElement.dataset.theme === "dark",
  };
  for (const [state, name] of Object.entries(STATE_VAR)) palette[state] = v(name);
  return palette;
}
export const stateColor = (state) => palette[state] || "#80868b";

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
function hex(c) {
  const n = parseInt((c || "#808080").slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const toHex = (rgb) => `#${rgb.map((c) => Math.round(Math.max(0, Math.min(255, c))).toString(16).padStart(2, "0")).join("")}`;
export function shade(c, amount) {
  return toHex(hex(c).map((v) => (amount >= 0 ? v + (255 - v) * amount : v * (1 + amount))));
}
export function mix(a, b, t) {
  const x = hex(a);
  const y = hex(b);
  return toHex(x.map((v, i) => v + (y[i] - v) * t));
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
const P = (x, y, z = 0) => [(x - y) * HW, (x + y) * HH - z * ZH]; // local, unrotated

// --- characters ---
// A small figure with a face. `mood` picks the eyes and mouth; `look` nudges the pupils.
export function drawBot(parent, { color, kind = "other", mood = "neutral", look = [0, 0], letter = null, scale = 1 }) {
  const outer = el("g", { transform: scale === 1 ? null : `scale(${scale})` }, parent);
  const bot = el("g", { class: `bot mood-${mood}` }, outer);
  el("ellipse", { cx: 0, cy: 0, rx: 13, ry: 5, class: "shadow" }, bot);
  const body = el("g", { class: "breathe" }, bot);
  el("rect", { x: -12, y: -29, width: 24, height: 26, rx: 11, fill: color }, body);
  el("rect", { x: -9, y: -27, width: 8, height: 14, rx: 4, fill: "#fff", opacity: 0.16 }, body);
  if (kind === "claude") {
    sparkInto(body, 0, -16, 6.4, "#fff8f1");
  } else {
    const mark = letter ?? (KINDS[kind] || KINDS.other).letter;
    text(body, 0, -12.5, mark, {
      "text-anchor": "middle",
      fill: "#fff",
      "font-size": mark.length > 1 ? 8 : 10,
      "font-weight": 700,
      opacity: 0.92,
    });
  }
  el("circle", { cx: 0, cy: -40, r: 12.5, fill: palette.skin || "#fbf7f1", stroke: "rgba(0,0,0,0.12)", "stroke-width": 0.8 }, bot);
  const blush = mood === "happy" || mood === "hopeful" ? 0.75 : 0.3;
  el("ellipse", { cx: -7.4, cy: -36.4, rx: 2.2, ry: 1.3, fill: "#f4a7a0", opacity: blush }, bot);
  el("ellipse", { cx: 7.4, cy: -36.4, rx: 2.2, ry: 1.3, fill: "#f4a7a0", opacity: blush }, bot);
  const ink = "#2a2b2e";
  const line = (d, w = 1.6) => el("path", { d, fill: "none", stroke: ink, "stroke-width": w, "stroke-linecap": "round", "stroke-linejoin": "round" }, bot);
  const eyes = (ry = 2.4, cls = "") => {
    const holder = el("g", { class: `pupils ${cls}`.trim() }, bot);
    holder.style.transform = `translate(${look[0]}px, ${look[1]}px)`;
    el("ellipse", { cx: -4.4, cy: -40.5, rx: 1.9, ry, fill: ink, class: "eye" }, holder);
    el("ellipse", { cx: 4.4, cy: -40.5, rx: 1.9, ry, fill: ink, class: "eye" }, holder);
    el("circle", { cx: -3.8, cy: -41.4, r: 0.6, fill: "#fff" }, holder);
    el("circle", { cx: 5, cy: -41.4, r: 0.6, fill: "#fff" }, holder);
    return holder;
  };
  const grey = palette.dark ? "#c4c7cc" : "#9aa0a6";
  switch (mood) {
    case "focused":
      eyes(1.7, "darting");
      line("M -6.4 -44.6 L -2.6 -44");
      line("M 6.4 -44.6 L 2.6 -44");
      line("M -2 -34.6 L 2 -34.6", 1.4);
      break;
    case "happy":
      line("M -6.6 -40 Q -4.4 -43.4 -2.2 -40");
      line("M 2.2 -40 Q 4.4 -43.4 6.6 -40");
      line("M -3.6 -35.6 Q 0 -31.6 3.6 -35.6");
      break;
    case "hopeful":
      eyes(2.4);
      el("ellipse", { cx: 0, cy: -34.6, rx: 1.6, ry: 1.3, fill: ink }, bot);
      break;
    case "sad":
      eyes(2.1);
      line("M -6.8 -45 L -2.6 -46.2", 1.3);
      line("M 6.8 -45 L 2.6 -46.2", 1.3);
      line("M -3.2 -33.6 Q 0 -36.4 3.2 -33.6");
      break;
    case "worried":
      eyes(2.3);
      line("M -6.6 -46.2 L -2.4 -45", 1.3);
      line("M 6.6 -46.2 L 2.4 -45", 1.3);
      line("M -3 -34.4 Q -1.5 -35.6 0 -34.4 Q 1.5 -33.2 3 -34.4", 1.3);
      el("path", { d: "M 11 -49 q 2.4 3.6 0 5 q -2.4 -1.4 0 -5 z", fill: "#7cc3f0", class: "sweat" }, bot);
      break;
    case "dead":
      line("M -6 -42.4 L -2.8 -39 M -6 -39 L -2.8 -42.4", 1.4);
      line("M 2.8 -42.4 L 6 -39 M 2.8 -39 L 6 -42.4", 1.4);
      line("M -2.6 -34.4 L 2.6 -34.4", 1.4);
      break;
    case "sleep":
      line("M -6.2 -40 Q -4.4 -38.6 -2.6 -40", 1.4);
      line("M 2.6 -40 Q 4.4 -38.6 6.2 -40", 1.4);
      line("M -1.6 -34.6 L 1.6 -34.6", 1.3);
      text(bot, 13, -52, "z", { class: "zz" });
      break;
    case "thinking": {
      eyes(2.3);
      line("M -1.8 -34.6 L 2.4 -35.2", 1.3);
      const dots = el("g", { class: "think" }, bot);
      el("circle", { cx: 13, cy: -52, r: 1.6, fill: grey }, dots);
      el("circle", { cx: 17.5, cy: -56, r: 2.1, fill: grey }, dots);
      el("circle", { cx: 23, cy: -60, r: 2.6, fill: grey }, dots);
      break;
    }
    default:
      eyes(2.4);
      line("M -2.2 -34.8 Q 0 -33.6 2.2 -34.8", 1.4);
  }
  return outer;
}

export function stationMood(run, now) {
  switch (run.state) {
    case "running": {
      const last = run.last_event_at ? Date.parse(run.last_event_at) : Date.parse(run.started_at || run.created_at);
      const idle = (now - last) / 1000;
      return run.stall_timeout_s && idle / run.stall_timeout_s > 0.5 ? "worried" : "focused";
    }
    case "gating":
      return "hopeful";
    case "review":
      return run.review && run.review.verdict !== "approve" ? "sad" : "hopeful";
    case "integrated":
      return "happy";
    case "changes_requested":
    case "conflict":
      return "sad";
    case "failed":
      return "dead";
    case "canceled":
      return "sleep";
    default:
      return "neutral";
  }
}
const LEAD_MOOD = {
  planning: "thinking",
  dispatching: "focused",
  waiting: "neutral",
  reviewing: "focused",
  accepting: "happy",
  rejecting: "sad",
  idle: "sleep",
};

export class Scene {
  constructor(svg, { onSelect, onHover } = {}) {
    this.svg = svg;
    this.onSelect = onSelect || (() => {});
    this.onHover = onHover || (() => {});
    this.rotation = 0;
    this.motion = true;
    this.view = null;
    this.layout = null;
    this.selected = null;
    this.highlight = null; // a Set of run ids to keep bright while searching
    this.stations = new Map();
    this.slots = new Map();
    const defs = el("defs", {}, svg);
    const grad = el("radialGradient", { id: "vignette", cx: "50%", cy: "45%", r: "65%" }, defs);
    el("stop", { offset: "60%", "stop-color": "currentColor", "stop-opacity": 0 }, grad);
    el("stop", { offset: "100%", "stop-color": "currentColor", "stop-opacity": 0.05 }, grad);
    this.world = el("g", { class: "world" }, svg);
    this.objects = el("g", { class: "objects" }, svg);
    this.overlay = el("g", { class: "overlay" }, svg);
    this.fx = el("g", { class: "fx" }, svg);
    this.dragging = null;
    this.anim = null;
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

  prism(parent, x0, y0, w, d, h, color, { z0 = 0, cls = "", top = null, local = false } = {}) {
    const g = el("g", { class: `prism ${cls}`.trim() }, parent);
    const proj = local ? P : (x, y, z) => this.iso(x, y, z);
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
      const fill = nx > 0 ? shade(color, -0.22) : shade(color, -0.1);
      const face = [proj(a[0], a[1], z0), proj(b[0], b[1], z0), proj(b[0], b[1], z1), proj(a[0], a[1], z1)];
      el("polygon", { points: pts(face), fill, class: nx > 0 ? "face-r" : "face-l" }, g);
    }
    const topFace = [proj(x0, y0, z1), proj(x1, y0, z1), proj(x1, y1, z1), proj(x0, y1, z1)];
    el("polygon", { points: pts(topFace), fill: top || shade(color, 0.06), class: "face-t" }, g);
    return g;
  }

  tile(parent, x0, y0, w, d, attrs = {}, z = 0) {
    const c = [this.iso(x0, y0, z), this.iso(x0 + w, y0, z), this.iso(x0 + w, y0 + d, z), this.iso(x0, y0 + d, z)];
    return el("polygon", { points: pts(c), ...attrs }, parent);
  }

  // --- layout ---
  computeLayout(agents, byAgent) {
    const bays = [];
    const widths = [0, 0];
    const bayD = 3;
    agents.forEach((agent, i) => {
      const count = (byAgent.get(agent.name) || []).length;
      const slots = Math.max(1, agent.max_parallel, count);
      const w = Math.max(2, slots) * 2.2 + 0.4;
      widths[i % 2] = Math.max(widths[i % 2], w);
      bays.push({ agent, slots, w, d: bayD });
    });
    const rows = Math.max(1, Math.ceil(bays.length / 2));
    bays.forEach((bay, i) => {
      bay.x0 = i % 2 === 0 ? 0 : widths[0] + 1.6;
      bay.y0 = 4 + Math.floor(i / 2) * (bayD + 1.4);
      bay.pads = [];
      for (let j = 0; j < bay.slots; j++) bay.pads.push([bay.x0 + 1.3 + j * 2.2, bay.y0 + 1.7]);
    });
    const width = Math.max(7, widths[0] + (bays.length > 1 ? 1.6 + widths[1] : 0));
    const bottom = 4 + rows * (bayD + 1.4);
    const fx = -4.4;
    const fy = -0.7;
    return {
      bays,
      width,
      desk: [width / 2 - 1.5, 0.9],
      office: [width / 2 - 2.6, fy, 5.2, 3.3],
      coffee: [fx + 0.15, 0.6],
      tower: [width + 1.0, 0.5],
      floor: [fx, fy, width + 8.0, bottom + 0.9 - fy],
      plants: [
        [fx + 0.6, bottom + 0.3],
        [width + 3.0, bottom + 0.3],
        [width + 3.0, 5.4],
      ],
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

  assignSlots(byAgent) {
    for (const [agent, runs] of byAgent) {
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
    for (const agent of [...this.slots.keys()]) if (!byAgent.has(agent)) this.slots.delete(agent);
  }

  // --- render ---
  render(view) {
    readPalette();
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
    this.drawWorld();
    this.drawObjects(view);
    this.drawStations(view.visible, view.now);
    this.order();
    this.tick(view.now);
    if (!this.viewBox || before !== JSON.stringify([this.layout.floor, this.rotation])) this.fit(!!this.viewBox);
  }

  repaint() {
    for (const g of this.stations.values()) g.dataset.sig = "";
    if (this.view) this.render(this.view);
  }

  // The four edges of a rectangle, each with its outward normal and whether it faces away from the viewer.
  edges([x0, y0, w, d]) {
    const c = [
      [x0, y0],
      [x0 + w, y0],
      [x0 + w, y0 + d],
      [x0, y0 + d],
    ];
    const normals = [
      [0, -1],
      [1, 0],
      [0, 1],
      [-1, 0],
    ];
    return normals.map((n, i) => {
      let [nx, ny] = n;
      for (let k = 0; k < this.rotation; k++) [nx, ny] = [-ny, nx];
      return { a: c[i], b: c[(i + 1) % 4], n, back: nx < 0 || ny < 0 };
    });
  }

  // A thin wall standing just outside one edge of a rectangle.
  slab(parent, [x0, y0, w, d], n, t, h, color, { ext = 0, z0 = 0, top = null } = {}) {
    if (n[1] === -1) return this.prism(parent, x0 - ext, y0 - t, w + 2 * ext, t, h, color, { z0, top });
    if (n[0] === 1) return this.prism(parent, x0 + w, y0 - ext, t, d + 2 * ext, h, color, { z0, top });
    if (n[1] === 1) return this.prism(parent, x0 - ext, y0 + d, w + 2 * ext, t, h, color, { z0, top });
    return this.prism(parent, x0 - t, y0 - ext, t, d + 2 * ext, h, color, { z0, top });
  }

  drawWorld() {
    const w = this.world;
    w.replaceChildren();
    const L = this.layout;
    const [fx, fy, fw, fd] = L.floor;
    const back = this.edges(L.floor).filter((e) => e.back);
    for (const e of back) this.slab(w, L.floor, e.n, 0.24, 2.8, palette.wall, { ext: 0.24, top: palette.wallCap });
    this.prism(w, fx, fy, fw, fd, 0.4, palette.floorSide, { z0: -0.4, top: palette.floorTop, cls: "floor" });
    // Carpet tiles.
    const grid = el("g", { class: "grid" }, w);
    for (let x = fx + 2; x < fx + fw; x += 2) el("line", this.line(x, fy, x, fy + fd), grid);
    for (let y = fy + 2; y < fy + fd; y += 2) el("line", this.line(fx, y, fx + fw, y), grid);
    // The lead's office has a rug.
    const [ox, oy, ow, od] = L.office;
    this.tile(w, ox + 0.3, oy + 0.3, ow - 0.6, od - 0.5, { fill: palette.rug, class: "rug" }, 0.01);
    this.drawWalls(w, back);
    const now = this.view.now;
    for (const bay of L.bays) {
      const info = KINDS[bay.agent.kind] || KINDS.other;
      const g = el("g", { class: "bay", "data-agent": bay.agent.name }, w);
      const rect = [bay.x0, bay.y0, bay.w, bay.d];
      const plate = mix(palette.floorTop, info.color, palette.dark ? 0.1 : 0.07);
      this.tile(g, bay.x0, bay.y0, bay.w, bay.d, { class: "bay-plate", fill: plate }, 0.02);
      this.tile(g, bay.x0, bay.y0 + bay.d - 0.12, bay.w, 0.12, { fill: info.color, opacity: 0.85 }, 0.03);
      // Low partitions on the pod's far sides.
      const panel = mix(palette.wall, info.color, palette.dark ? 0.22 : 0.16);
      for (const e of this.edges(rect).filter((x) => x.back)) this.slab(g, rect, e.n, 0.1, 0.62, panel, { ext: 0.1, top: shade(panel, -0.12) });
      if (bay.agent.cooldown_until && Date.parse(bay.agent.cooldown_until) > now) {
        this.tile(g, bay.x0, bay.y0, bay.w, bay.d, { class: "frost" }, 0.06);
      }
      g.addEventListener("pointerenter", () => this.onHover({ type: "agent", agent: bay.agent }));
      g.addEventListener("pointerleave", () => this.onHover(null));
      g.addEventListener("click", () => this.onSelect({ type: "agent", agent: bay.agent.name }));
    }
  }

  // Window, clock and the backlog corkboard on the two back walls.
  drawWalls(parent, back) {
    const ends = back.flatMap((e) => [e.a, e.b]);
    const key = (p) => p.join(",");
    const C = ends.find((p) => ends.filter((q) => key(q) === key(p)).length === 2);
    if (!C) return;
    const walls = back.map((e) => ({ C, E: key(e.a) === key(C) ? e.b : e.a }));
    const cx = this.iso(...C)[0];
    const left = walls.find((x) => this.iso(...x.E)[0] < cx) || walls[0];
    const right = walls.find((x) => x !== left) || walls[1];
    const wp = (wall, t, z) => this.iso(wall.C[0] + (wall.E[0] - wall.C[0]) * t, wall.C[1] + (wall.E[1] - wall.C[1]) * t, z);
    const len = (wall) => Math.hypot(wall.E[0] - wall.C[0], wall.E[1] - wall.C[1]);
    const quad = (wall, t1, t2, z1, z2, attrs, g = parent) => el("polygon", { points: pts([wp(wall, t1, z1), wp(wall, t2, z1), wp(wall, t2, z2), wp(wall, t1, z2)]), ...attrs }, g);
    const decor = el("g", { class: "walls" }, parent);
    for (const wall of walls) quad(wall, 0, 1, 0, 0.14, { fill: palette.wallCap }, decor);

    // A window whose sky follows the local time of day.
    const hour = new Date(this.view.now).getHours() + new Date(this.view.now).getMinutes() / 60;
    const night = hour < 6 || hour >= 19.5;
    const dusk = !night && (hour < 7.5 || hour >= 17.5);
    const sky = night ? "#1c2541" : dusk ? "#f6c08e" : "#bfe0fa";
    quad(right, 0.41, 0.79, 0.92, 1.0, { fill: palette.wallCap }, decor);
    quad(right, 0.42, 0.78, 1.0, 2.3, { fill: palette.wallCap }, decor);
    quad(right, 0.43, 0.77, 1.06, 2.24, { fill: sky, class: "sky" }, decor);
    if (night) {
      [
        [0.47, 2.0],
        [0.55, 2.12],
        [0.63, 1.9],
        [0.7, 2.15],
        [0.52, 1.7],
      ].forEach(([t, z]) => {
        const [x, y] = wp(right, t, z);
        el("circle", { cx: x, cy: y, r: 0.9, fill: "#fff", opacity: 0.8 }, decor);
      });
      const [mx, my] = wp(right, 0.69, 1.75);
      el("circle", { cx: mx, cy: my, r: 6, fill: "#f1f3f4" }, decor);
    } else {
      const [sx, sy] = wp(right, 0.68, dusk ? 1.35 : 1.85);
      el("circle", { cx: sx, cy: sy, r: 7, fill: dusk ? "#f9a64a" : "#fdd663", class: "sun" }, decor);
      const [kx, ky] = wp(right, 0.5, 1.95);
      el("ellipse", { cx: kx, cy: ky, rx: 9, ry: 3.4, fill: "#fff", opacity: 0.85, class: "cloud" }, decor);
    }
    const bar = { stroke: palette.wallCap, "stroke-width": 2.4 };
    const [m1x, m1y] = wp(right, 0.6, 1.06);
    const [m2x, m2y] = wp(right, 0.6, 2.24);
    el("line", { x1: m1x, y1: m1y, x2: m2x, y2: m2y, ...bar }, decor);
    const [h1x, h1y] = wp(right, 0.43, 1.65);
    const [h2x, h2y] = wp(right, 0.77, 1.65);
    el("line", { x1: h1x, y1: h1y, x2: h2x, y2: h2y, ...bar }, decor);

    // A wall clock showing the local time.
    const L = len(right);
    const tc = 0.2;
    const zc = 1.75;
    const r = 0.36;
    const zr = 38 / 24; // a tile along the wall is 38px, one unit of height 24px
    const at = (rad, a) => wp(right, tc + (rad * Math.sin(a)) / L, zc + rad * zr * Math.cos(a));
    const ring = [];
    for (let i = 0; i < 28; i++) ring.push(at(r, (i / 28) * Math.PI * 2));
    el("polygon", { points: pts(ring), fill: palette.dark ? "#e8eaed" : "#ffffff", stroke: palette.dark ? "#9aa0a6" : "#5f6368", "stroke-width": 1.6 }, decor);
    for (let i = 0; i < 12; i++) {
      const [x, y] = at(r * 0.8, (i / 12) * Math.PI * 2);
      el("circle", { cx: x, cy: y, r: i % 3 ? 0.6 : 1, fill: "#5f6368" }, decor);
    }
    const t = new Date(this.view.now);
    const minute = t.getMinutes() + t.getSeconds() / 60;
    const hand = (a, l, wdt, color) => {
      const [x0, y0] = at(0, 0);
      const [x1, y1] = at(l, a);
      el("line", { x1: x0, y1: y0, x2: x1, y2: y1, stroke: color, "stroke-width": wdt, "stroke-linecap": "round" }, decor);
    };
    hand((((t.getHours() % 12) + minute / 60) / 12) * Math.PI * 2, r * 0.5, 1.8, "#202124");
    hand((minute / 60) * Math.PI * 2, r * 0.75, 1.3, "#202124");
    const [ccx, ccy] = at(0, 0);
    el("circle", { cx: ccx, cy: ccy, r: 1.2, fill: "#ea4335" }, decor);

    // The backlog: ticket cards pinned to a corkboard.
    const board = el("g", { class: "corkboard", role: "button", tabindex: 0, "aria-label": "The backlog board" }, decor);
    board.addEventListener("click", () => this.onSelect({ type: "backlog" }));
    board.addEventListener("keydown", (ev) => (ev.key === "Enter" || ev.key === " ") && this.onSelect({ type: "backlog" }));
    quad(left, 0.35, 0.71, 0.9, 2.32, { fill: palette.dark ? "#6d5136" : "#a7774d" }, board);
    quad(left, 0.36, 0.7, 0.96, 2.26, { fill: palette.dark ? "#8a6a4b" : "#d4a878" }, board);
    const waiting = this.view.tickets.filter((x) => ["ready", "blocked", "exhausted"].includes(x.state));
    waiting.slice(0, 12).forEach((ticket, i) => {
      const col = i % 4;
      const row = Math.floor(i / 4);
      const t1 = 0.375 + col * 0.081;
      const t2 = t1 + 0.064;
      const z2 = 2.17 - row * 0.4;
      const z1 = z2 - 0.29;
      const fill = ticket.state === "ready" ? "#ffffff" : ticket.state === "blocked" ? "#dadce0" : "#fad2cf";
      const card = el("g", { class: `pinned t-${ticket.state}` }, board);
      quad(left, t1, t2, z1, z2, { fill, stroke: "rgba(0,0,0,0.12)", "stroke-width": 0.6 }, card);
      if (ticket.state === "ready") quad(left, t1, t2, z2 - 0.07, z2, { fill: stateColor("running") }, card);
      const [px, py] = wp(left, (t1 + t2) / 2, z2 - 0.03);
      el("circle", { cx: px, cy: py, r: 1.8, fill: ticket.state === "exhausted" ? "#202124" : "#ea4335" }, card);
      card.addEventListener("pointerenter", () => this.onHover({ type: "ticket", ticket }));
      card.addEventListener("pointerleave", () => this.onHover(null));
      card.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.onSelect({ type: "backlog", ticket: ticket.ticket });
      });
    });
    this.shelfCount = waiting.length;
    this.boardAnchor = wp(left, 0.53, 1.6);
    this.boardBounds = [wp(left, 0.35, 0.9), wp(left, 0.71, 0.9), wp(left, 0.71, 2.32), wp(left, 0.35, 2.32)];
    this.boardLabel = wp(left, 0.53, 0.55);
  }

  line(x0, y0, x1, y1) {
    const [ax, ay] = this.iso(x0, y0);
    const [bx, by] = this.iso(x1, y1);
    return { x1: ax, y1: ay, x2: bx, y2: by };
  }

  keyed(key, cls, x, y) {
    let g = this.objects.querySelector(`[data-key="${key}"]`);
    if (!g) g = el("g", { "data-key": key }, this.objects);
    g.setAttribute("class", cls);
    g.replaceChildren();
    g.dataset.depth = String(this.depth(x, y));
    return g;
  }

  drawObjects(view) {
    const lead = view.lead || { state: "idle", name: "lead" };
    const [dx, dy] = this.layout.desk;
    const desk = this.keyed("desk", `lead mood-${lead.state}`, dx + 1.5, dy + 0.7);
    // The lead sits behind the desk; the desk, drawn after, hides its lower half.
    const [bx, by] = this.iso(dx + 1.5, dy - 0.15);
    const seat = el("g", { transform: `translate(${bx},${by})` }, desk);
    const isClaude = (lead.name || "").toLowerCase() === "claude";
    let look = [0, 0];
    if (lead.state === "reviewing" && lead.run) {
      const pad = this.padOf(lead.run);
      if (pad) {
        const [sx] = this.iso(pad[0], pad[1]);
        look = [Math.max(-1.6, Math.min(1.6, (sx - bx) / 80)), 1];
      }
    } else if (lead.state === "planning") look = [-1.2, -1.2];
    drawBot(seat, {
      color: isClaude ? CLAUDE_COLOR : "#5f6368",
      kind: isClaude ? "claude" : "other",
      letter: (lead.name || "L").slice(0, 1).toUpperCase(),
      mood: LEAD_MOOD[lead.state] || "neutral",
      look,
      scale: 1.35,
    });
    if (isClaude) {
      const halo = el("g", { class: "halo" }, seat);
      el("circle", { cx: 0, cy: -86, r: 13, fill: palette.dark ? "#2a2421" : "#fff7f1", stroke: "rgba(217,119,87,0.35)" }, halo);
      sparkInto(halo, 0, -86, 10);
    }
    this.prism(desk, dx, dy, 3, 1.3, 0.62, palette.desk, { cls: "deskbox" });
    this.prism(desk, dx + 1.05, dy + 0.12, 0.9, 0.1, 0.55, "#3c4043", { z0: 0.62, top: "#5f6368" });
    this.prism(desk, dx + 2.2, dy + 0.5, 0.5, 0.36, 0.05, "#ffffff", { z0: 0.62 });
    this.prism(desk, dx + 0.3, dy + 0.55, 0.34, 0.34, 0.32, "#e8eaed", { z0: 0.62, top: "#6d4c41" });
    desk.onclick = () => this.onSelect({ type: "lead" });
    desk.onpointerenter = () => this.onHover({ type: "lead", lead });
    desk.onpointerleave = () => this.onHover(null);

    // Glass walls on the office's open sides.
    const [fx, fy, fw, fd] = this.layout.floor;
    const onBorder = ([x, y]) => Math.abs(x - fx) < 1e-6 || Math.abs(x - fx - fw) < 1e-6 || Math.abs(y - fy) < 1e-6 || Math.abs(y - fy - fd) < 1e-6;
    for (const e of this.edges(this.layout.office)) {
      const mid = [(e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2];
      if (e.back || onBorder(mid)) continue;
      const lerp = (t) => [e.a[0] + (e.b[0] - e.a[0]) * t, e.a[1] + (e.b[1] - e.a[1]) * t];
      const long = Math.hypot(e.b[0] - e.a[0], e.b[1] - e.a[1]) > 4;
      const spans = long ? [[0, 0.38], [0.62, 1]] : [[0, 1]];
      for (const [t1, t2] of spans) {
        const [a, b] = [lerp(t1), lerp(t2)];
        const q = [this.iso(a[0], a[1], 0), this.iso(b[0], b[1], 0), this.iso(b[0], b[1], 1.7), this.iso(a[0], a[1], 1.7)];
        el("polygon", { points: pts(q), class: "glass" }, desk);
        el("line", { x1: q[3][0], y1: q[3][1], x2: q[2][0], y2: q[2][1], class: "glass-rail" }, desk);
        el("line", { x1: q[0][0], y1: q[0][1], x2: q[1][0], y2: q[1][1], class: "glass-rail" }, desk);
      }
    }

    for (const node of this.objects.querySelectorAll('[data-key^="seat:"], [data-key^="cool:"], [data-key^="plant:"]')) node.remove();
    // Empty desks show the free slots.
    for (const bay of this.layout.bays) {
      const used = new Set((this.slots.get(bay.agent.name) || new Map()).values());
      bay.pads.forEach(([px, py], j) => {
        if (used.has(j)) return;
        const g = this.keyed(`seat:${bay.agent.name}:${j}`, "seat", px, py);
        const [x, y] = this.iso(px, py);
        g.setAttribute("transform", `translate(${x},${y})`);
        const unit = el("g", { class: "unit" }, g);
        this.drawChair(unit);
        this.drawDesk(unit, null);
      });
    }

    // The coffee corner, where agents on a quota cooldown wait.
    const [kx, ky] = this.layout.coffee;
    const coffee = this.keyed("coffee", "coffee", kx + 0.45, ky + 1.3);
    this.prism(coffee, kx, ky, 0.9, 2.6, 0.62, palette.dark ? "#4a4f57" : "#ffffff", { top: palette.dark ? "#5f6368" : "#e8eaed" });
    this.prism(coffee, kx + 0.15, ky + 0.25, 0.55, 0.55, 0.62, "#3c4043", { z0: 0.62, top: "#5f6368" });
    this.prism(coffee, kx + 0.3, ky + 1.25, 0.2, 0.2, 0.18, "#ffffff", { z0: 0.62, top: "#6d4c41" });
    this.prism(coffee, kx + 0.3, ky + 1.7, 0.2, 0.2, 0.18, CLAUDE_COLOR, { z0: 0.62, top: "#6d4c41" });
    const [steamX, steamY] = this.iso(kx + 0.4, ky + 0.5, 1.35);
    el("path", { d: `M ${steamX} ${steamY} q -3 -5 0 -10 q 3 -5 0 -10`, class: "steam" }, coffee);
    this.coolers = [];
    const cooling = view.agents.filter((a) => a.cooldown_until && Date.parse(a.cooldown_until) > view.now);
    cooling.slice(0, 3).forEach((agent, i) => {
      const x = kx + 1.85;
      const y = ky + 0.5 + i * 1.15;
      const g = this.keyed(`cool:${agent.name}`, "cooler", x, y);
      const [sx, sy] = this.iso(x, y);
      const holder = el("g", { transform: `translate(${sx},${sy})` }, g);
      drawBot(holder, { color: (KINDS[agent.kind] || KINDS.other).color, kind: agent.kind, mood: "sleep", scale: 1.05 });
      el("rect", { x: -17, y: -22, width: 7, height: 8, rx: 1.5, fill: "#ffffff", stroke: "#9aa0a6", "stroke-width": 0.8 }, holder);
      el("path", { d: "M -10 -20 q 3 1 0 4", fill: "none", stroke: "#9aa0a6", "stroke-width": 0.9 }, holder);
      g.addEventListener("pointerenter", () => this.onHover({ type: "agent", agent }));
      g.addEventListener("pointerleave", () => this.onHover(null));
      this.coolers.push({ agent, at: this.iso(x, y, 2.6) });
    });

    // Merged work leaves on a pallet as boxes.
    const [tx, ty] = this.layout.tower;
    const tower = this.keyed("tower", "tower", tx + 1, ty + 1);
    this.prism(tower, tx, ty, 2.1, 2.1, 0.2, palette.dark ? "#7a5c40" : "#c49a6c", { top: palette.dark ? "#8f6c4c" : "#d8b285" });
    const shown = view.merged.slice(-10);
    const card = palette.dark ? "#a58463" : "#d9b48a";
    const green = stateColor("integrated");
    shown.forEach((ticket, i) => {
      const z0 = 0.2 + i * 0.44;
      const box = this.prism(tower, tx + 0.3, ty + 0.3, 1.5, 1.5, 0.42, i % 2 ? shade(card, -0.06) : card, { z0, cls: "block" });
      this.prism(box, tx + 0.98, ty + 0.3, 0.14, 1.5, 0.425, green, { z0 });
      box.onpointerenter = () => this.onHover({ type: "merged", ticket });
      box.onpointerleave = () => this.onHover(null);
    });
    this.towerHeight = 0.2 + shown.length * 0.44;

    // Plants.
    this.layout.plants.forEach(([x, y], i) => {
      const g = this.keyed(`plant:${i}`, "plant", x, y);
      this.prism(g, x - 0.24, y - 0.24, 0.48, 0.48, 0.48, "#c9805a", { top: "#6d4c41" });
      const [px, py] = this.iso(x, y, 0.48);
      const leaves = el("g", { class: "sway", transform: `translate(${px},${py})` }, g);
      const inner = el("g", {}, leaves);
      inner.style.animationDelay = `${-i * 1.3}s`;
      [-62, -38, -14, 8, 30, 54, -24, 20].forEach((a, k) => {
        const big = k < 6;
        el("ellipse", { cx: 0, cy: big ? -12 : -9, rx: big ? 4.2 : 3.4, ry: big ? 12 : 9, transform: `rotate(${a})`, fill: ["#34a853", "#2d8f47", "#5bb974"][k % 3] }, inner);
      });
    });
  }

  drawChair(unit) {
    const frame = palette.dark ? "#5f6368" : "#3c4043";
    this.prism(unit, -0.04, -0.6, 0.08, 0.08, 0.28, frame, { local: true });
    this.prism(unit, -0.19, -0.74, 0.38, 0.34, 0.05, frame, { local: true, z0: 0.28 });
    this.prism(unit, -0.19, -0.8, 0.38, 0.06, 0.42, frame, { local: true, z0: 0.33, top: shade(frame, 0.15) });
  }

  drawDesk(unit, color) {
    const bench = palette.dark ? "#4a4f57" : "#e3e7ee";
    const desk = el("g", { class: "bench" }, unit);
    this.prism(desk, -0.62, -0.22, 1.24, 0.7, 0.42, bench, { local: true });
    // The monitor stands at the desk's side so the face behind it stays visible.
    this.prism(desk, -0.58, -0.16, 0.1, 0.62, 0.52, "#3c4043", { local: true, z0: 0.42, top: "#5f6368" });
    if (color) {
      const glow = P(-0.53, 0.15, 0.98);
      el("ellipse", { cx: glow[0], cy: glow[1] - 2, rx: 14, ry: 4, fill: color, class: "monitor-glow", opacity: 0.25 }, desk);
    }
    // A mug and a notebook make an empty desk look used.
    this.prism(desk, 0.18, 0.02, 0.16, 0.16, 0.14, "#ffffff", { local: true, z0: 0.42, top: "#6d4c41" });
    return desk;
  }

  drawStations(runs, now) {
    const seen = new Set();
    for (const run of runs) {
      const pad = this.padOf(run.run);
      if (!pad) continue;
      seen.add(run.run);
      let g = this.stations.get(run.run);
      if (!g) {
        g = el("g", { class: "station", "data-run": run.run, tabindex: 0, role: "button" }, this.objects);
        g.dataset.key = `run:${run.run}`;
        g.dataset.sig = "";
        g.addEventListener("click", () => this.onSelect({ type: "run", run: g.dataset.run }));
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") this.onSelect({ type: "run", run: g.dataset.run });
        });
        g.addEventListener("pointerenter", () => this.onHover({ type: "run", run: g.dataset.run }));
        g.addEventListener("pointerleave", () => this.onHover(null));
        this.stations.set(run.run, g);
      }
      const [x, y] = this.iso(pad[0], pad[1]);
      g.setAttribute("transform", `translate(${x},${y})`);
      g.dataset.depth = String(this.depth(pad[0], pad[1]));
      g.setAttribute("aria-label", `${run.ticket} on ${run.agent}: ${STATE_LABEL[run.state] || run.state}`);
      g.classList.toggle("selected", this.selected === run.run);
      g.classList.toggle("dim", !!this.highlight && !this.highlight.has(run.run));
      const mood = stationMood(run, now);
      const signature = JSON.stringify([run.state, run.gates, run.review, run.agent, run.ticket, mood, palette.dark]);
      if (g.dataset.sig === signature) continue;
      g.dataset.sig = signature;
      for (const cls of [...g.classList]) if (cls.startsWith("st-")) g.classList.remove(cls);
      g.classList.add(`st-${run.state}`);
      g.classList.toggle("final", FINAL.has(run.state));
      this.drawStation(g, run, mood);
    }
    for (const [id, g] of this.stations) {
      if (!seen.has(id)) {
        g.remove();
        this.stations.delete(id);
      }
    }
  }

  drawStation(g, run, mood) {
    g.replaceChildren();
    const kind = (this.view.agents.find((a) => a.name === run.agent) || {}).kind || "other";
    const info = KINDS[kind] || KINDS.other;
    const unit = el("g", { class: "unit" }, g);
    this.drawChair(unit);
    const [bx, by] = P(0.05, -0.5);
    const seat = el("g", { transform: `translate(${bx},${by})` }, unit);
    const typing = el("g", { class: "typing" }, seat);
    drawBot(typing, { color: info.color, kind, mood, look: run.state === "gating" ? [0, -1] : [0, 0], scale: 1.15 });
    if (run.state === "review") {
      const held = el("g", { class: "held" }, seat);
      el("rect", { x: -11, y: -84, width: 22, height: 15, rx: 3, fill: palette.dark ? "#e8eaed" : "#ffffff", stroke: stateColor("review"), "stroke-width": 1.4 }, held);
      el("path", { d: "M -6 -78 h 12 M -6 -74 h 8", stroke: stateColor("review"), "stroke-width": 1.4, "stroke-linecap": "round" }, held);
    }
    const desk = this.drawDesk(unit, stateColor(run.state));
    const [lx, ly] = P(-0.48, 0.15, 0.68);
    const sticker = el("g", { transform: `translate(${lx},${ly}) matrix(1,-0.5,0,1,0,0)` }, desk);
    el("rect", { x: -11, y: -6, width: 22, height: 11, rx: 2, fill: stateColor(run.state), class: "monitor-face" }, sticker);
    text(sticker, 0, 2.6, run.ticket.split("/").pop(), { class: "monitor-text", "text-anchor": "middle" });
    // Gate lights along the bench's front edge.
    const gates = (run.gates && run.gates.each) || [];
    const count = Math.max(6, gates.length);
    const colors = { pass: stateColor("integrated"), warn: stateColor("gating"), fail: stateColor("failed"), skip: palette.surface3 };
    for (let i = 0; i < count; i++) {
      const gate = gates[i];
      const [x, y] = P(-0.3 + (0.78 * i) / (count - 1), 0.48, 0.2);
      const off = palette.dark ? "#2a2e35" : "#c9ced6";
      const led = el("circle", { cx: x, cy: y, r: 2.6, class: gate ? "led on" : "led", fill: gate ? colors[gate.result] || off : off }, desk);
      if (gate) led.style.animationDelay = `${i * 0.12}s`;
    }
  }

  order() {
    const items = [...this.objects.children];
    items.sort((a, b) => Number(a.dataset.depth) - Number(b.dataset.depth));
    items.forEach((item) => this.objects.appendChild(item));
  }

  select(runId) {
    this.selected = runId;
    for (const [id, g] of this.stations) g.classList.toggle("selected", id === runId);
  }

  setHighlight(ids) {
    this.highlight = ids;
    for (const [id, g] of this.stations) g.classList.toggle("dim", !!ids && !ids.has(id));
    if (this.view) this.tick(this.view.now);
  }

  // --- overlay: redrawn every second for the clocks ---
  tick(now) {
    const view = this.view;
    if (!view || !this.layout) return;
    let stale = false;
    for (const run of view.visible) {
      const g = this.stations.get(run.run);
      if (g && run.state === "running" && !g.dataset.sig.includes(`"${stationMood(run, now)}"`)) {
        g.dataset.sig = "";
        stale = true;
      }
    }
    if (stale) {
      this.drawStations(view.visible, now);
      this.order();
    }
    const o = this.overlay;
    o.replaceChildren();
    for (const bay of this.layout.bays) this.baySign(o, bay, now);
    for (const run of view.visible) {
      const pad = this.padOf(run.run);
      if (pad) this.runLabel(o, run, pad, now);
    }
    this.leadBubble(o, view.lead || { state: "idle" });
    if (this.boardLabel) this.zoneLabelAt(o, this.boardLabel, this.shelfCount ? `BACKLOG · ${this.shelfCount}` : "BACKLOG · EMPTY");
    const merged = view.merged.length;
    this.zoneLabel(o, this.layout.tower[0] + 1.05, this.layout.tower[1] + 2.9, merged ? `${merged} SHIPPED` : "NOTHING SHIPPED YET");
    for (const { agent, at } of this.coolers || []) {
      const until = Date.parse(agent.cooldown_until);
      if (until <= now) continue;
      const chip = el("g", { class: "chip-cool", transform: `translate(${at[0]},${at[1] - 8})` }, o);
      const label = `${agent.name} · back in ${duration((until - now) / 1000)}`;
      const cw = label.length * 6 + 34;
      el("rect", { x: -cw / 2, y: -13, width: cw, height: 26, rx: 13 }, chip);
      el("path", { d: PATHS.snow, fill: "#fff", transform: `translate(${-cw / 2 + 9},-7) scale(0.58)` }, chip);
      text(chip, -cw / 2 + 26, 4, label);
    }
    if (view.branch) this.zoneLabel(o, this.layout.tower[0] + 1.05, this.layout.tower[1] + 3.5, view.branch, "mono");
  }

  zoneLabelAt(o, [sx, sy], words) {
    const g = el("g", { class: "zone", transform: `translate(${sx},${sy})` }, o);
    text(g, 0, 0, words, { "text-anchor": "middle" });
  }

  zoneLabel(o, x, y, words, cls = "") {
    const [sx, sy] = this.iso(x, y);
    const g = el("g", { class: "zone", transform: `translate(${sx},${sy})` }, o);
    text(g, 0, 0, words, { "text-anchor": "middle", class: cls });
  }

  // The pod's tag is painted on its own floor, along its front edge, so it can't read as a neighbour's.
  baySign(o, bay, now) {
    const info = KINDS[bay.agent.kind] || KINDS.other;
    const rect = [bay.x0, bay.y0, bay.w, bay.d];
    let best = null;
    for (const e of this.edges(rect).filter((x) => !x.back)) {
      const [ax, ay] = this.iso(...e.a);
      const [bx, by] = this.iso(...e.b);
      const len = Math.hypot(bx - ax, by - ay);
      if (!best || len > best.len) best = { e, len };
    }
    const { e } = best;
    let [a, b] = [e.a, e.b];
    if (this.iso(...a)[0] > this.iso(...b)[0]) [a, b] = [b, a];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const [ux, uy] = [(b[0] - a[0]) / len, (b[1] - a[1]) / len];
    const start = [a[0] + ux * 0.35 - e.n[0] * 0.4, a[1] + uy * 0.35 - e.n[1] * 0.4];
    const [sx, sy] = this.iso(start[0], start[1], 0.02);
    const [ex, ey] = this.iso(start[0] + ux, start[1] + uy, 0.02);
    const k = (ey - sy) / (ex - sx);
    const g = el("g", { class: "sign floor-sign", transform: `translate(${sx},${sy}) matrix(1,${k.toFixed(3)},0,1,0,0)` }, o);
    const busy = bay.agent.busy || 0;
    const words = bay.agent.name;
    const cooling = bay.agent.cooldown_until && Date.parse(bay.agent.cooldown_until) > now;
    const sub = bay.agent.missing ? "not configured" : `${busy}/${bay.agent.max_parallel}${cooling ? " · on a break" : ""}`;
    const w = 40 + words.length * 7 + sub.length * 6.2;
    el("rect", { x: 0, y: -11, width: w, height: 22, rx: 11 }, g);
    if (bay.agent.kind === "claude") {
      el("circle", { cx: 12, cy: 0, r: 7.5, fill: palette.dark ? "#3a2a23" : "#fbeee8" }, g);
      sparkInto(g, 12, 0, 6);
    } else {
      el("circle", { cx: 12, cy: 0, r: 7.5, fill: info.color }, g);
      text(g, 12, 3.2, info.letter, { "text-anchor": "middle", fill: "#fff", "font-size": info.letter.length > 1 ? 7 : 9, "font-weight": 700 });
    }
    text(g, 25, 4, words);
    text(g, w - 10, 4, sub, { "text-anchor": "end", class: "sub" });
  }

  runLabel(o, run, pad, now) {
    const [x, y] = this.iso(pad[0], pad[1], 3.55);
    const g = el("g", { class: `label-card st-${run.state}`, transform: `translate(${x},${y})` }, o);
    if (this.highlight && !this.highlight.has(run.run)) g.setAttribute("opacity", "0.3");
    const active = ACTIVE.has(run.state);
    const started = Date.parse(run.started_at || run.created_at);
    const ended = run.ended_at ? Date.parse(run.ended_at) : null;
    const elapsed = ((ended && !active ? ended : now) - started) / 1000;
    let meta = active ? duration(elapsed) : STATE_LABEL[run.state] || run.state;
    if (run.state === "failed" && run.reason) meta = `Failed · ${run.reason.replace("_", " ")}`;
    if (run.state === "review" && run.review) meta = run.review.verdict === "approve" ? "Approved" : "Changes asked";
    const title = run.ticket;
    const w = Math.max(96, 30 + title.length * 6.6 + meta.length * 5.9);
    el("rect", { x: -w / 2, y: -34, width: w, height: active ? 30 : 24, rx: 8, class: "bg" }, g);
    el("circle", { cx: -w / 2 + 11, cy: -22, r: 4, fill: stateColor(run.state), class: "dot" }, g);
    text(g, -w / 2 + 20, -18.2, title, { class: "t" });
    text(g, w / 2 - 9, -18.2, meta, { class: "m", "text-anchor": "end" });
    if (active) {
      const frac = run.hard_timeout_s ? Math.min(1, elapsed / run.hard_timeout_s) : 0;
      const last = run.last_event_at ? Date.parse(run.last_event_at) : started;
      const stall = run.stall_timeout_s ? (now - last) / 1000 / run.stall_timeout_s : 0;
      el("rect", { x: -w / 2 + 9, y: -11, width: w - 18, height: 3, rx: 1.5, class: "track" }, g);
      el("rect", { x: -w / 2 + 9, y: -11, width: Math.max(2, (w - 18) * frac), height: 3, rx: 1.5, fill: stateColor(run.state), class: stall > 0.5 ? "bar warn" : "bar" }, g);
      const line = run.last_line || {};
      const step = line.text || line.step || "";
      if (step) {
        const short = step.length > 34 ? `${step.slice(0, 33)}…` : step;
        text(g, 0, 8, short, { class: "step", "text-anchor": "middle" });
      }
    }
    if (run.supervisor === "gone") {
      el("path", { d: PATHS.warning, fill: stateColor("gating"), transform: `translate(${w / 2 - 6},-44) scale(0.6)` }, g);
    }
  }

  leadBubble(o, lead) {
    const [dx, dy] = this.layout.desk;
    const [x, y] = this.iso(dx + 1.5, dy - 0.15, 0);
    const isClaude = (lead.name || "").toLowerCase() === "claude";
    const top = y - (isClaude ? 130 : 96);
    const g = el("g", { class: `bubble${lead.inferred ? " inferred" : ""}`, transform: `translate(${x + 34},${top})` }, o);
    let words = LEAD_WORDS[lead.state] || lead.state;
    if (lead.run) words += ` ${lead.run}`;
    else if (lead.ticket && lead.state === "dispatching") words += ` ${lead.ticket}`;
    const w = Math.max(96, words.length * 6.7 + 44);
    el("rect", { x: 0, y: -16, width: w, height: 32, rx: 16 }, g);
    el("path", { d: "M 6 10 L -6 22 L 18 14 Z", class: "tail" }, g);
    el("path", { d: PATHS[LEAD_ICON[lead.state] || "hourglass"], class: "ic", transform: "translate(12,-8) scale(0.66)" }, g);
    text(g, 34, 4.5, words);
    if (lead.inferred) text(g, w - 4, -21, "inferred", { class: "inferred-tag", "text-anchor": "end" });
    if (lead.state === "reviewing" && lead.run) {
      const pad = this.padOf(lead.run);
      if (pad) {
        const [ax, ay] = this.iso(dx + 1.5, dy + 0.3, 1.2);
        const [bx, by] = this.iso(pad[0], pad[1], 1.6);
        el("path", { d: `M ${ax} ${ay} Q ${(ax + bx) / 2} ${Math.min(ay, by) - 70} ${bx} ${by}`, class: "beam" }, o);
      }
    }
  }

  // --- effects ---
  anchor(kind, key) {
    if (!this.layout) return null;
    if (kind === "shelf") return this.boardAnchor || null;
    if (kind === "desk") return this.iso(this.layout.desk[0] + 1.5, this.layout.desk[1] + 0.6, 1.2);
    if (kind === "tower") return this.iso(this.layout.tower[0] + 1.05, this.layout.tower[1] + 1.05, (this.towerHeight || 0.4) + 0.4);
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
    const w = Math.max(46, (label || "").length * 6.6 + 22);
    el("rect", { x: -w / 2, y: -11, width: w, height: 22, rx: 5 }, g);
    el("rect", { x: -w / 2, y: -11, width: 5, height: 22, rx: 2, fill: color, class: "stripe" }, g);
    if (label) text(g, 3, 3.8, label, { "text-anchor": "middle" });
    const frames = [];
    points.forEach(([x, y], i) => {
      if (i > 0) {
        const [px, py] = points[i - 1];
        frames.push({ transform: `translate(${(px + x) / 2}px, ${Math.min(py, y) - 70}px) rotate(${x > px ? 6 : -6}deg)` });
      }
      frames.push({ transform: `translate(${x}px, ${y}px) rotate(0deg)` });
    });
    const anim = g.animate(frames, { duration: 720 * (points.length - 1), easing: "cubic-bezier(0.2, 0, 0, 1)", fill: "forwards" });
    return anim.finished.then(
      () => g.remove(),
      () => g.remove(),
    );
  }

  sparkle(runId, color) {
    if (!this.motion) return;
    const at = this.anchor("run", runId);
    if (!at) return;
    for (let i = 0; i < 12; i++) {
      const a = (i / 12) * Math.PI * 2;
      const star = "M 0 -4 L 1.2 -1.2 L 4 0 L 1.2 1.2 L 0 4 L -1.2 1.2 L -4 0 L -1.2 -1.2 Z";
      const s = el("path", { d: star, fill: i % 2 ? color : "#fbbc04" }, this.fx);
      const dx = Math.cos(a) * (34 + (i % 3) * 8);
      const dy = Math.sin(a) * (24 + (i % 3) * 6);
      s.animate(
        [
          { transform: `translate(${at[0]}px, ${at[1] - 20}px) scale(0.4)`, opacity: 1 },
          { transform: `translate(${at[0] + dx}px, ${at[1] - 20 + dy}px) scale(1.1) rotate(90deg)`, opacity: 0 },
        ],
        { duration: 900, easing: "cubic-bezier(0.05, 0.7, 0.1, 1)", fill: "forwards" },
      ).finished.then(
        () => s.remove(),
        () => s.remove(),
      );
    }
  }

  puff(runId) {
    if (!this.motion) return;
    const at = this.anchor("run", runId);
    if (!at) return;
    for (let i = 0; i < 6; i++) {
      const c = el("circle", { cx: 0, cy: 0, r: 6 + (i % 3) * 2, fill: palette.dark ? "#5f6368" : "#bdc1c6" }, this.fx);
      const dx = (i - 2.5) * 7;
      c.animate(
        [
          { transform: `translate(${at[0] + dx * 0.3}px, ${at[1]}px) scale(0.5)`, opacity: 0.85 },
          { transform: `translate(${at[0] + dx}px, ${at[1] - 50 - i * 6}px) scale(1.7)`, opacity: 0 },
        ],
        { duration: 1300 + i * 80, easing: "cubic-bezier(0.2, 0, 0, 1)", fill: "forwards" },
      ).finished.then(
        () => c.remove(),
        () => c.remove(),
      );
    }
  }

  flash(runId, cls, ms = 1500) {
    const g = this.stations.get(runId);
    if (!g) return;
    g.classList.remove(cls);
    void g.getBBox();
    g.classList.add(cls);
    setTimeout(() => g.classList.remove(cls), ms);
  }

  // --- camera ---
  boardBox() {
    const [fx, fy, fw, fd] = this.layout.floor;
    const c = [
      [fx, fy],
      [fx + fw, fy],
      [fx + fw, fy + fd],
      [fx, fy + fd],
    ].map(([x, y]) => this.iso(x, y));
    const xs = c.map((p) => p[0]);
    const ys = c.map((p) => p[1]);
    return { x: Math.min(...xs), y: Math.min(...ys) - 110, w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) + 116 };
  }

  frame(target, animate) {
    const box = this.svg.getBoundingClientRect();
    const aspect = box.width / Math.max(1, box.height);
    let { x, y, w, h } = target;
    if (w / h > aspect) {
      const nh = w / aspect;
      y -= (nh - h) / 2;
      h = nh;
    } else {
      const nw = h * aspect;
      x -= (nw - w) / 2;
      w = nw;
    }
    this.moveTo({ x, y, w, h }, animate);
  }

  fit(animate = true) {
    if (!this.layout) return;
    const b = this.boardBox();
    const pad = 4;
    this.frame({ x: b.x - pad, y: b.y - pad, w: b.w + pad * 2, h: b.h + pad * 2 }, animate);
  }

  focusRun(runId) {
    const at = this.anchor("run", runId);
    if (!at) return false;
    this.frame({ x: at[0] - 260, y: at[1] - 210, w: 520, h: 340 }, true);
    return true;
  }

  focusBay(agentName) {
    const bay = this.layout && this.layout.bays.find((b) => b.agent.name === agentName);
    if (!bay) return;
    const c = [
      this.iso(bay.x0, bay.y0),
      this.iso(bay.x0 + bay.w, bay.y0 + bay.d),
      this.iso(bay.x0 + bay.w, bay.y0),
      this.iso(bay.x0, bay.y0 + bay.d),
    ];
    const xs = c.map((p) => p[0]);
    const ys = c.map((p) => p[1]);
    this.frame({ x: Math.min(...xs) - 60, y: Math.min(...ys) - 150, w: Math.max(...xs) - Math.min(...xs) + 120, h: Math.max(...ys) - Math.min(...ys) + 190 }, true);
  }

  focusBoard() {
    const c = this.boardBounds;
    if (!c) return;
    const xs = c.map((q) => q[0]);
    const ys = c.map((q) => q[1]);
    this.frame({ x: Math.min(...xs) - 140, y: Math.min(...ys) - 60, w: Math.max(...xs) - Math.min(...xs) + 280, h: Math.max(...ys) - Math.min(...ys) + 160 }, true);
  }

  // Where a board point is on the screen, for popups that point at it.
  toScreen([x, y]) {
    const m = this.svg.getScreenCTM();
    if (!m) return null;
    return [m.a * x + m.c * y + m.e, m.b * x + m.d * y + m.f];
  }

  podTop(agentName) {
    const bay = this.layout && this.layout.bays.find((b) => b.agent.name === agentName);
    return bay ? this.iso(bay.x0 + bay.w / 2, bay.y0 + bay.d / 2, 2.2) : null;
  }

  focusLead() {
    const at = this.anchor("desk");
    if (at) this.frame({ x: at[0] - 240, y: at[1] - 200, w: 480, h: 300 }, true);
  }

  moveTo(target, animate) {
    if (!animate || !this.motion || !this.viewBox) {
      this.viewBox = target;
      this.applyViewBox();
      return;
    }
    const from = { ...this.viewBox };
    const start = performance.now();
    const ms = 560;
    if (this.anim) cancelAnimationFrame(this.anim);
    const step = (t) => {
      const k = Math.min(1, (t - start) / ms);
      const e = 1 - Math.pow(1 - k, 4);
      this.viewBox = {
        x: from.x + (target.x - from.x) * e,
        y: from.y + (target.y - from.y) * e,
        w: from.w + (target.w - from.w) * e,
        h: from.h + (target.h - from.h) * e,
      };
      this.applyViewBox();
      if (k < 1) this.anim = requestAnimationFrame(step);
    };
    this.anim = requestAnimationFrame(step);
  }

  applyViewBox() {
    const v = this.viewBox;
    this.svg.setAttribute("viewBox", `${v.x} ${v.y} ${v.w} ${v.h}`);
    if (this.onPan) this.onPan();
  }

  zoom(factor, cx = 0.5, cy = 0.5, animate = true) {
    if (!this.viewBox) return;
    const v = this.viewBox;
    const w = Math.min(9000, Math.max(220, v.w / factor));
    const h = (v.h * w) / v.w;
    this.moveTo({ x: v.x + (v.w - w) * cx, y: v.y + (v.h - h) * cy, w, h }, animate);
  }

  rotate() {
    this.rotation = (this.rotation + 1) % 4;
    if (this.view) {
      for (const g of this.stations.values()) g.dataset.sig = "";
      this.render(this.view);
      this.fit(true);
    }
  }

  _bindPanZoom() {
    const svg = this.svg;
    svg.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const box = svg.getBoundingClientRect();
        const factor = Math.exp(-e.deltaY * 0.0015);
        this.zoom(factor, (e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height, false);
      },
      { passive: false },
    );
    svg.addEventListener("pointerdown", (e) => {
      if (!this.viewBox || e.button !== 0) return;
      if (this.anim) cancelAnimationFrame(this.anim);
      this.dragging = { id: e.pointerId, x: e.clientX, y: e.clientY, v: { ...this.viewBox }, moved: false };
    });
    svg.addEventListener("pointermove", (e) => {
      const d = this.dragging;
      if (!d || e.pointerId !== d.id) return;
      if (!d.moved && Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) > 4) {
        d.moved = true;
        svg.setPointerCapture(e.pointerId);
        svg.classList.add("panning");
      }
      if (!d.moved) return;
      const scale = d.v.w / svg.getBoundingClientRect().width;
      this.viewBox = { ...this.viewBox, x: d.v.x - (e.clientX - d.x) * scale, y: d.v.y - (e.clientY - d.y) * scale };
      this.applyViewBox();
    });
    const end = (e) => {
      const d = this.dragging;
      if (!d || e.pointerId !== d.id) return;
      if (d.moved) {
        const stop = (ev) => ev.stopPropagation();
        svg.addEventListener("click", stop, { capture: true, once: true });
        setTimeout(() => svg.removeEventListener("click", stop, { capture: true }), 0);
      }
      this.dragging = null;
      svg.classList.remove("panning");
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
  }
}
