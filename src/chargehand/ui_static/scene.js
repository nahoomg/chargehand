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
  reading: "note",
  idle: "dark",
};
export const LEAD_WORDS = {
  planning: "Planning",
  dispatching: "Dispatching",
  waiting: "Waiting for runs",
  reviewing: "Reviewing",
  accepting: "Merged",
  rejecting: "Sent back",
  reading: "Reading your note",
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
// A small figure with a face, arms and legs. `mood` picks the eyes and mouth, `look` nudges
// the pupils, and `pose` the limbs: stand, walk, carry, sip, sit, type, chill, read, lounge.
const SEATED = new Set(["sit", "type", "chill", "read", "lounge"]);
export function drawBot(parent, { color, kind = "other", mood = "neutral", look = [0, 0], letter = null, scale = 1, pose = "sit" }) {
  const outer = el("g", { transform: scale === 1 ? null : `scale(${scale})` }, parent);
  const seated = SEATED.has(pose);
  const bot = el("g", { class: `bot mood-${mood} pose-${pose}${seated ? " seated" : ""}` }, outer);
  el("ellipse", { cx: 0, cy: 0, rx: 13, ry: 5, class: "shadow" }, bot);
  const limb = shade(color, -0.38);
  if (!seated) {
    // Thigh, knee and shin, so a step lifts the foot instead of swinging a stick.
    for (const side of [-1, 1]) {
      const hip = el("g", { transform: `translate(${side * 4.4},-10)` }, bot);
      const leg = el("g", { class: `leg ${side < 0 ? "l" : "r"}` }, hip);
      el("rect", { x: -2.4, y: -1, width: 4.8, height: 6.2, rx: 2.4, fill: limb }, leg);
      const knee = el("g", { transform: "translate(0,4.6)" }, leg);
      const shin = el("g", { class: "shin" }, knee);
      el("rect", { x: -2.2, y: -0.6, width: 4.4, height: 5.8, rx: 2.2, fill: shade(limb, -0.08) }, shin);
      el("ellipse", { cx: side * 0.9, cy: 5.3, rx: 3.3, ry: 1.9, fill: "#2a2b2e" }, shin);
    }
  }
  const lift = el("g", { transform: seated ? "translate(0,1)" : "translate(0,-8)" }, bot);
  const upper = el("g", { class: "upper" }, lift);
  const body = el("g", { class: "breathe" }, upper);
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
  // Arms bend at the elbow; CSS sets the shoulder and the elbow for each pose.
  const skin = palette.skin || "#fbf7f1";
  const arms = {};
  for (const side of [-1, 1]) {
    const shoulder = el("g", { transform: `translate(${side * 10.6},-23)` }, upper);
    const arm = el("g", { class: `arm ${side < 0 ? "l" : "r"}` }, shoulder);
    el("path", { d: "M 0 0 L 0 7.4", stroke: limb, "stroke-width": 4.4, "stroke-linecap": "round", fill: "none" }, arm);
    const elbow = el("g", { transform: "translate(0,7.4)" }, arm);
    const fore = el("g", { class: "fore" }, elbow);
    el("path", { d: "M 0 0 L 0 7", stroke: shade(limb, 0.06), "stroke-width": 4, "stroke-linecap": "round", fill: "none" }, fore);
    el("circle", { cx: 0, cy: 8, r: 2.6, fill: skin, stroke: "rgba(0,0,0,0.15)", "stroke-width": 0.6 }, fore);
    arms[side < 0 ? "l" : "r"] = fore;
  }
  if (pose === "sip") {
    const mug = el("g", { transform: "translate(0,8)" }, arms.r);
    el("rect", { x: -3.2, y: -5, width: 6.4, height: 7, rx: 1.4, fill: "#ffffff", stroke: "#9aa0a6", "stroke-width": 0.7 }, mug);
    el("path", { d: "M 3.2 -3.4 q 2.8 0.8 0 3.6", fill: "none", stroke: "#9aa0a6", "stroke-width": 0.8 }, mug);
  }
  if (pose === "read" || pose === "carry") {
    const paper = el("g", { class: "paper" });
    upper.insertBefore(paper, body.nextSibling); // behind the hands that hold it
    el("rect", { x: -8.5, y: -22, width: 17, height: 12.5, rx: 1.6, fill: "#ffffff", stroke: "#9aa0a6", "stroke-width": 0.7 }, paper);
    el("path", { d: "M -5.5 -18.5 h 11 M -5.5 -15.5 h 8 M -5.5 -12.5 h 9", stroke: "#bdc1c6", "stroke-width": 1, "stroke-linecap": "round" }, paper);
  }
  el("circle", { cx: 0, cy: -40, r: 12.5, fill: skin, stroke: "rgba(0,0,0,0.12)", "stroke-width": 0.8 }, upper);
  const blush = mood === "happy" || mood === "hopeful" ? 0.75 : 0.3;
  el("ellipse", { cx: -7.4, cy: -36.4, rx: 2.2, ry: 1.3, fill: "#f4a7a0", opacity: blush }, upper);
  el("ellipse", { cx: 7.4, cy: -36.4, rx: 2.2, ry: 1.3, fill: "#f4a7a0", opacity: blush }, upper);
  const ink = "#2a2b2e";
  const line = (d, w = 1.6) => el("path", { d, fill: "none", stroke: ink, "stroke-width": w, "stroke-linecap": "round", "stroke-linejoin": "round" }, upper);
  const eyes = (ry = 2.4, cls = "") => {
    const holder = el("g", { class: `pupils ${cls}`.trim() }, upper);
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
      el("ellipse", { cx: 0, cy: -34.6, rx: 1.6, ry: 1.3, fill: ink }, upper);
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
      el("path", { d: "M 11 -49 q 2.4 3.6 0 5 q -2.4 -1.4 0 -5 z", fill: "#7cc3f0", class: "sweat" }, upper);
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
      text(upper, 13, -52, "z", { class: "zz" });
      text(upper, 18, -60, "z", { class: "zz late" });
      break;
    case "calm":
      line("M -6.2 -40.4 Q -4.4 -39 -2.6 -40.4", 1.4);
      line("M 2.6 -40.4 Q 4.4 -39 6.2 -40.4", 1.4);
      line("M -3 -35.4 Q 0 -33 3 -35.4", 1.4);
      break;
    case "thinking": {
      eyes(2.3);
      line("M -1.8 -34.6 L 2.4 -35.2", 1.3);
      const dots = el("g", { class: "think" }, upper);
      el("circle", { cx: 13, cy: -52, r: 1.6, fill: grey }, dots);
      el("circle", { cx: 17.5, cy: -56, r: 2.1, fill: grey }, dots);
      el("circle", { cx: 23, cy: -60, r: 2.6, fill: grey }, dots);
      break;
    }
    default:
      eyes(2.4);
      line("M -2.2 -34.8 Q 0 -33.6 2.2 -34.8", 1.4);
  }
  // A cup raised to the mouth passes in front of the face.
  if (pose === "sip") upper.appendChild(arms.r.parentNode.parentNode.parentNode);
  if (pose === "lounge") {
    // Recharging after a rate limit: a battery that fills, and a ring that circles it.
    const charge = el("g", { class: "charge" }, el("g", { transform: "translate(0,-70)" }, upper));
    el("circle", { cx: 0, cy: 0, r: 11, class: "charge-ring" }, charge);
    el("rect", { x: -6, y: -3.6, width: 11, height: 7.2, rx: 1.6, class: "charge-shell" }, charge);
    el("rect", { x: 5.2, y: -1.6, width: 1.6, height: 3.2, rx: 0.6, class: "charge-tip" }, charge);
    el("rect", { x: -5, y: -2.6, width: 9, height: 5.2, rx: 1, class: "charge-fill" }, charge);
    el("path", { d: "M 0.6 -2.6 L -1.8 0.4 L 0 0.4 L -0.8 2.6 L 1.8 -0.6 L 0 -0.6 Z", class: "charge-bolt" }, charge);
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
const RUN_POSE = {
  preparing: "sit",
  running: "type",
  gating: "chill",
  review: "chill",
  integrated: "chill",
  changes_requested: "sit",
  conflict: "sit",
  failed: "sit",
  canceled: "sit",
};
const LEAD_POSE = {
  planning: "sit",
  dispatching: "type",
  waiting: "chill",
  reviewing: "read",
  reading: "read",
  accepting: "sit",
  rejecting: "sit",
  idle: "chill",
};
const WALK_SPEED = 1.6; // tiles a second: a brisk office walk that matches the steps
const BREAK_STATES = new Set(["gating", "review", "integrated"]);
const LEAD_MOOD = {
  planning: "thinking",
  dispatching: "focused",
  waiting: "neutral",
  reviewing: "focused",
  accepting: "happy",
  rejecting: "sad",
  reading: "focused",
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
    this.actors = new Map();
    this.holds = new Map();
    this.errand = null;
    this.booted = false;
    this.raf = 0;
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
    const bottom = Math.max(4 + rows * (bayD + 1.4), 8.6);
    const fx = -4.4;
    const fy = -0.7;
    const fw = width + 9.8;
    const floor = [fx, fy, fw, bottom + 0.9 - fy];
    return {
      bays,
      width,
      desk: [width / 2 - 1.5, 0.9],
      office: [width / 2 - 2.6, fy, 5.2, 3.3],
      you: [width + 1.0, fy, 4.4, 3.3],
      coffee: [fx + 0.15, 0.6],
      lounge: [fx + 2.15, 0.95],
      tower: [width + 1.7, 4.7],
      floor,
      spine: -0.85, // the lane down the left side, between the lounge and the pods
      // Lanes that run front to back: the spine, between the two pod columns, and right of them.
      aisles: [-0.85, ...(bays.length > 1 ? [widths[0] + 0.8] : []), width + 0.75],
      topLane: 3.35, // the lane between the offices and the first row of pods
      door: [-0.85, fy + floor[3] - 0.35],
      plants: [
        [fx + 0.6, bottom + 0.3],
        [fx + fw - 0.6, bottom + 0.3],
        [fx + fw - 0.6, 4.4],
      ],
      center: [fx + fw / 2, bottom / 2],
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
    this.syncActors();
    this.order();
    this.tick(view.now);
    this.booted = true;
    if (!this.viewBox || before !== JSON.stringify([this.layout.floor, this.rotation])) this.fit(!!this.viewBox);
  }

  repaint() {
    for (const g of this.stations.values()) g.dataset.sig = "";
    for (const actor of this.actors.values()) actor.sig = "";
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
    const [ux, uy, uw, ud] = L.you;
    this.tile(w, ux + 0.3, uy + 0.3, uw - 0.6, ud - 0.5, { fill: mix(palette.rug, "#1a73e8", 0.25), class: "rug" }, 0.01);
    // A soft rug under the lounge's beanbags.
    const [lx, ly] = L.lounge;
    this.tile(w, lx - 0.55, ly - 0.45, 1.6, 2.9, { fill: mix(palette.floorTop, "#34a853", palette.dark ? 0.12 : 0.1), class: "rug" }, 0.01);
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
    const desk = this.keyed("desk", `lead-desk mood-${lead.state}`, dx + 1.5, dy + 0.7);
    this.prism(desk, dx, dy, 3, 1.3, 0.62, palette.desk, { cls: "deskbox" });
    this.prism(desk, dx + 1.05, dy + 0.12, 0.9, 0.1, 0.55, "#3c4043", { z0: 0.62, top: "#5f6368" });
    this.prism(desk, dx + 2.2, dy + 0.5, 0.5, 0.36, 0.05, "#ffffff", { z0: 0.62 });
    this.prism(desk, dx + 0.3, dy + 0.55, 0.34, 0.34, 0.32, "#e8eaed", { z0: 0.62, top: "#6d4c41" });
    desk.onclick = () => this.onSelect({ type: "lead" });
    desk.onpointerenter = () => this.onHover({ type: "lead", lead });
    desk.onpointerleave = () => this.onHover(null);
    // The chair's seat sits where the lead does.
    const chair = this.keyed("desk:chair", "chair", dx + 1.5, dy - 0.6);
    const [cx, cy] = this.iso(dx + 1.5, dy - 0.15 + 0.57 * 1.25);
    const cu = el("g", { transform: `translate(${cx},${cy}) scale(1.25)` }, chair);
    this.drawChair(cu);
    this.glass(this.layout.office, "office-glass", dx + 1.5, dy + 2.2);

    this.drawYou(view);

    for (const node of this.objects.querySelectorAll('[data-key^="seat:"], [data-key^="plant:"], [data-key^="bag:"]')) node.remove();
    // Empty desks show the free slots.
    for (const bay of this.layout.bays) {
      const used = new Set((this.slots.get(bay.agent.name) || new Map()).values());
      bay.pads.forEach((pad, j) => {
        if (used.has(j)) return;
        this.furniture(`seat:${bay.agent.name}:${j}`, pad, null);
      });
    }

    // The coffee corner, and the lounge where agents on a quota cooldown recharge.
    const [kx, ky] = this.layout.coffee;
    const coffee = this.keyed("coffee", "coffee", kx + 0.45, ky + 1.3);
    this.prism(coffee, kx, ky, 0.9, 2.6, 0.62, palette.dark ? "#4a4f57" : "#ffffff", { top: palette.dark ? "#5f6368" : "#e8eaed" });
    this.prism(coffee, kx + 0.15, ky + 0.25, 0.55, 0.55, 0.62, "#3c4043", { z0: 0.62, top: "#5f6368" });
    this.prism(coffee, kx + 0.3, ky + 1.25, 0.2, 0.2, 0.18, "#ffffff", { z0: 0.62, top: "#6d4c41" });
    this.prism(coffee, kx + 0.3, ky + 1.7, 0.2, 0.2, 0.18, CLAUDE_COLOR, { z0: 0.62, top: "#6d4c41" });
    const [steamX, steamY] = this.iso(kx + 0.4, ky + 0.5, 1.35);
    el("path", { d: `M ${steamX} ${steamY} q -3 -5 0 -10 q 3 -5 0 -10`, class: "steam" }, coffee);
    el("path", { d: `M ${steamX + 4} ${steamY} q -3 -5 0 -10 q 3 -5 0 -10`, class: "steam late" }, coffee);
    const bagColors = ["#8ab4f8", "#f6aea9", "#a8dab5"];
    for (let i = 0; i < 3; i++) {
      const [bx, by] = this.loungeSpot(i);
      const g = this.keyed(`bag:${i}`, "beanbag", bx, by - 0.3);
      const [sx, sy] = this.iso(bx, by);
      const c = bagColors[i];
      el("ellipse", { cx: sx, cy: sy - 2, rx: 21, ry: 10, fill: shade(c, -0.25) }, g);
      el("ellipse", { cx: sx, cy: sy - 6, rx: 19, ry: 9, fill: c }, g);
      el("ellipse", { cx: sx - 2, cy: sy - 15, rx: 14, ry: 9, fill: shade(c, 0.12) }, g);
    }

    // Merged work leaves on a pallet as boxes.
    const [tx, ty] = this.layout.tower;
    const tower = this.keyed("tower", "tower", tx + 1, ty + 1);
    tower.setAttribute("role", "button");
    tower.setAttribute("tabindex", "0");
    tower.setAttribute("aria-label", "Shipped work");
    tower.onclick = () => this.onSelect({ type: "shipped" });
    tower.onkeydown = (ev) => (ev.key === "Enter" || ev.key === " ") && this.onSelect({ type: "shipped" });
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

  // Glass walls on a room's open sides, with a door gap on long ones.
  glass(rect, key, x, y) {
    const g = this.keyed(key, "glass-walls", x, y);
    const [fx, fy, fw, fd] = this.layout.floor;
    const onBorder = ([px, py]) => Math.abs(px - fx) < 1e-6 || Math.abs(px - fx - fw) < 1e-6 || Math.abs(py - fy) < 1e-6 || Math.abs(py - fy - fd) < 1e-6;
    for (const e of this.edges(rect)) {
      const mid = [(e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2];
      if (e.back || onBorder(mid)) continue;
      const lerp = (t) => [e.a[0] + (e.b[0] - e.a[0]) * t, e.a[1] + (e.b[1] - e.a[1]) * t];
      const long = Math.hypot(e.b[0] - e.a[0], e.b[1] - e.a[1]) > 4;
      const spans = long ? [[0, 0.38], [0.62, 1]] : [[0, 1]];
      for (const [t1, t2] of spans) {
        const [a, b] = [lerp(t1), lerp(t2)];
        const q = [this.iso(a[0], a[1], 0), this.iso(b[0], b[1], 0), this.iso(b[0], b[1], 1.7), this.iso(a[0], a[1], 1.7)];
        el("polygon", { points: pts(q), class: "glass" }, g);
        el("line", { x1: q[3][0], y1: q[3][1], x2: q[2][0], y2: q[2][1], class: "glass-rail" }, g);
        el("line", { x1: q[0][0], y1: q[0][1], x2: q[1][0], y2: q[1][1], class: "glass-rail" }, g);
      }
    }
    return g;
  }

  // The human's office: their desk and PC, and a tray where notes for the lead wait.
  drawYou(view) {
    const [ux, uy, uw] = this.layout.you;
    const [dx, dy] = [ux + uw / 2 - 1.3, uy + 1.5];
    const waiting = (view.notes || []).filter((n) => n.status === "waiting").length;
    const desk = this.keyed("you", `you-desk${waiting ? " has-notes" : ""}`, dx + 1.3, dy + 0.7);
    desk.setAttribute("role", "button");
    desk.setAttribute("tabindex", "0");
    desk.setAttribute("aria-label", "Your office: leave a note for the lead");
    desk.onclick = () => this.onSelect({ type: "you" });
    desk.onkeydown = (ev) => (ev.key === "Enter" || ev.key === " ") && this.onSelect({ type: "you" });
    desk.onpointerenter = () => this.onHover({ type: "you", waiting });
    desk.onpointerleave = () => this.onHover(null);
    const wood = palette.dark ? "#5d4a3a" : "#d7c2a8";
    this.prism(desk, dx, dy, 2.6, 1.1, 0.62, wood, { cls: "deskbox" });
    // A wide monitor, a keyboard and a lamp: this is where the human works.
    this.prism(desk, dx + 0.7, dy + 0.1, 1.2, 0.1, 0.62, "#202124", { z0: 0.62, top: "#3c4043" });
    const glow = this.iso(dx + 1.3, dy + 0.1, 1.0);
    el("ellipse", { cx: glow[0], cy: glow[1], rx: 22, ry: 6, fill: "#8ab4f8", class: "monitor-glow", opacity: 0.3 }, desk);
    this.prism(desk, dx + 0.8, dy + 0.45, 1.0, 0.3, 0.03, palette.dark ? "#9aa0a6" : "#5f6368", { z0: 0.62 });
    // The note tray, with a note for each one waiting.
    this.prism(desk, dx + 2.0, dy + 0.25, 0.48, 0.62, 0.08, "#3c4043", { z0: 0.62, top: "#5f6368" });
    for (let i = 0; i < Math.min(4, waiting); i++) {
      this.prism(desk, dx + 2.06, dy + 0.3, 0.36, 0.5, 0.02, "#fff8c5", { z0: 0.7 + i * 0.04, cls: "note-paper" });
    }
    this.noteTray = this.iso(dx + 2.24, dy + 0.55, 0.9 + Math.min(4, waiting) * 0.04);
    const chair = this.keyed("you:chair", "chair", dx + 1.3, dy - 0.6);
    const [cx, cy] = this.iso(dx + 1.3, dy - 0.15 + 0.57 * 1.2);
    const cu = el("g", { transform: `translate(${cx},${cy}) scale(1.2)` }, chair);
    this.drawChair(cu);
    const seat = this.keyed("you:bot", "you-bot", dx + 1.3, dy - 0.4);
    const [sx, sy] = this.iso(dx + 1.3, dy - 0.15);
    const holder = el("g", { transform: `translate(${sx},${sy})` }, seat);
    drawBot(holder, { color: "#1a73e8", kind: "other", letter: "You", mood: waiting ? "hopeful" : "calm", pose: "type", scale: 1.2 });
    this.youSpot = [ux + uw / 2, dy + 1.55]; // in front of the desk, inside the door
    this.glass(this.layout.you, "you-glass", dx + 1.3, dy + 2.2);
  }

  loungeGoal(i) {
    const at = this.loungeSpot(i);
    return this.spotGoal(at, "lounge", "sleep", { via: [[at[0] + 0.85, at[1]]] });
  }

  pathLength(actor) {
    let n = 0;
    let last = actor.pos;
    for (const q of actor.route) {
      n += Math.hypot(q[0] - last[0], q[1] - last[1]);
      last = q;
    }
    return n;
  }

  loungeSpot(i) {
    const [lx, ly] = this.layout.lounge;
    return [lx, ly + 0.25 + i * 0.95];
  }

  // A desk and its chair as two pieces, so a figure can sit between them.
  furniture(key, [px, py], color) {
    const d = this.depth(px, py);
    const chair = this.keyed(`${key}:chair`, "seat chair", px, py);
    chair.dataset.depth = String(d - 0.75);
    const [x, y] = this.iso(px, py);
    chair.setAttribute("transform", `translate(${x},${y})`);
    this.drawChair(el("g", { class: "unit" }, chair));
    const desk = this.keyed(key, "seat", px, py);
    desk.setAttribute("transform", `translate(${x},${y})`);
    return this.drawDesk(el("g", { class: "unit" }, desk), color);
  }

  drawChair(unit) {
    const frame = palette.dark ? "#5f6368" : "#3c4043";
    this.prism(unit, -0.04, -0.6, 0.08, 0.08, 0.28, frame, { local: true });
    this.prism(unit, -0.19, -0.74, 0.38, 0.34, 0.05, frame, { local: true, z0: 0.28 });
    this.prism(unit, -0.19, -0.8, 0.38, 0.06, 0.42, frame, { local: true, z0: 0.33, top: shade(frame, 0.15) });
  }

  // A workstation: the desk, a PC tower beside it, and a monitor at the desk's end turned
  // towards the chair, so the screen faces the worker and the viewer sees both.
  drawDesk(unit, color) {
    const bench = palette.dark ? "#4a4f57" : "#e3e7ee";
    const desk = el("g", { class: `bench${color ? " on" : ""}` }, unit);
    this.prism(desk, 0.66, -0.16, 0.2, 0.42, 0.5, palette.dark ? "#2d3035" : "#3c4043", { local: true, top: "#5f6368" });
    const [ledx, ledy] = P(0.86, 0.18, 0.4);
    el("circle", { cx: ledx, cy: ledy, r: 1.3, class: color ? "pc-led on" : "pc-led" }, desk);
    this.prism(desk, -0.62, -0.22, 1.24, 0.7, 0.42, bench, { local: true });
    // The monitor: a stand, a thin panel, and its screen on the side facing the chair.
    this.prism(desk, -0.56, 0.0, 0.18, 0.2, 0.02, "#3c4043", { local: true, z0: 0.42 });
    this.prism(desk, -0.5, 0.07, 0.05, 0.06, 0.1, "#5f6368", { local: true, z0: 0.44 });
    this.prism(desk, -0.56, -0.26, 0.07, 0.72, 0.52, "#202124", { local: true, z0: 0.52, top: "#3c4043" });
    const face = (y0, y1, z0, z1) => pts([P(-0.488, y0, z0), P(-0.488, y1, z0), P(-0.488, y1, z1), P(-0.488, y0, z1)]);
    el("polygon", { points: face(-0.23, 0.43, 0.56, 1.0), class: color ? "screen on" : "screen" }, desk);
    if (color) {
      const code = el("g", { class: "code" }, desk);
      [0.3, 0.42, 0.22, 0.36].forEach((len, i) => {
        const z = 0.8 - i * 0.065;
        const [ax, ay] = P(-0.486, -0.17 + (i % 2) * 0.06, z);
        const [bx, by] = P(-0.486, -0.17 + (i % 2) * 0.06 + len, z);
        const l = el("line", { x1: ax, y1: ay, x2: bx, y2: by, stroke: i === 0 ? color : "#8ab4f8" }, code);
        l.style.animationDelay = `${-i * 0.45}s`;
      });
    }
    // Keyboard and mouse at the edge nearest the chair, under the worker's hands.
    this.prism(desk, -0.2, -0.2, 0.48, 0.16, 0.025, palette.dark ? "#9aa0a6" : "#dadce0", { local: true, z0: 0.42, top: palette.dark ? "#bdc1c6" : "#f1f3f4" });
    this.prism(desk, 0.36, -0.17, 0.08, 0.1, 0.025, palette.dark ? "#9aa0a6" : "#dadce0", { local: true, z0: 0.42 });
    // A mug makes the desk look used.
    this.prism(desk, 0.22, 0.12, 0.15, 0.15, 0.13, "#ffffff", { local: true, z0: 0.42, top: "#6d4c41" });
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
      if (!g.chair) {
        g.chair = el("g", { class: "chair" }, this.objects);
        this.drawChair(el("g", { class: "unit" }, g.chair));
      }
      g.chair.setAttribute("transform", `translate(${x},${y})`);
      g.chair.dataset.depth = String(this.depth(pad[0], pad[1]) - 0.75);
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
      this.drawStation(g, run);
    }
    for (const [id, g] of this.stations) {
      if (!seen.has(id)) {
        g.remove();
        if (g.chair) g.chair.remove();
        this.stations.delete(id);
      }
    }
  }

  // A run's desk: its screen shows the ticket, and lights along the front show the gates.
  drawStation(g, run) {
    g.replaceChildren();
    const unit = el("g", { class: "unit" }, g);
    const desk = this.drawDesk(unit, stateColor(run.state));
    const [lx, ly] = P(-0.485, 0.1, 0.91);
    const sticker = el("g", { transform: `translate(${lx},${ly}) matrix(1,-0.5,0,1,0,0)` }, desk);
    el("rect", { x: -9, y: -4.5, width: 18, height: 8, rx: 1.5, fill: stateColor(run.state), class: "monitor-face" }, sticker);
    text(sticker, 0, 2.2, run.ticket.split("/").pop(), { class: "monitor-text", "text-anchor": "middle" });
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

  // --- people: everyone walks the office ---
  // Each figure has a goal (a seat or a spot, a pose and a mood). When the goal moves, it
  // walks there along the lanes between the pods instead of sliding through desks.
  // `via` leads from the goal out to a lane, around furniture and through doors.
  seatGoal(pad, pose, mood, extra = {}) {
    return { at: [pad[0] + 0.05, pad[1] - 0.36], via: [[pad[0] + 1.05, pad[1] - 0.36]], depth: this.depth(pad[0], pad[1]) - 0.45, pose, mood, key: `seat:${pad}`, ...extra };
  }
  spotGoal(at, pose, mood, extra = {}) {
    return { at, via: [], depth: null, pose, mood, key: `spot:${at}`, ...extra };
  }
  coffeeSpot(i) {
    const [kx, ky] = this.layout.coffee;
    return [kx + 1.15, ky + 0.45 + (i % 3) * 0.8];
  }

  laneOf([x, y]) {
    const L = this.layout;
    if (y < 3.0) return L.topLane;
    for (const bay of L.bays) if (y > bay.y0 - 0.3 && y < bay.y0 + bay.d + 0.3 && x > bay.x0 - 0.3 && x < bay.x0 + bay.w + 0.3) return bay.y0 + bay.d + 0.7;
    return y;
  }

  route(from, fromVia, goal) {
    const L = this.layout;
    const fromExit = fromVia.length ? fromVia[fromVia.length - 1] : from;
    const exit = goal.via.length ? goal.via[goal.via.length - 1] : goal.at;
    const la = this.laneOf(fromExit);
    const lb = this.laneOf(exit);
    // Each point is tagged: "out" leads out of a room, "lane" is on a lane, "in" leads into one.
    const path = [...fromVia.map((q) => [q, "out"]), [[fromExit[0], la], "lane"]];
    if (Math.abs(la - lb) > 0.01) {
      // Cross between lane rows by the aisle that makes the shortest walk.
      const cost = (c) => Math.abs(fromExit[0] - c) + Math.abs(c - exit[0]);
      const aisle = L.aisles.reduce((best, c) => (cost(c) < cost(best) ? c : best));
      path.push([[aisle, la], "lane"], [[aisle, lb], "lane"]);
    }
    path.push([[exit[0], lb], "lane"], ...[...goal.via].reverse().map((q) => [q, "in"]), [goal.at, "in"]);
    const out = [];
    let last = from;
    for (const [q, kind] of path) {
      if (Math.hypot(q[0] - last[0], q[1] - last[1]) > 0.02) out.push(Object.assign([...q], { kind }));
      last = q;
    }
    return out;
  }

  // What everyone wants to be doing now.
  wanted(view) {
    const now = view.now;
    const want = new Map();
    const L = this.layout;
    const agentOf = (name) => view.agents.find((a) => a.name === name) || { name, kind: "other" };
    const cooling = (a) => a.cooldown_until && Date.parse(a.cooldown_until) > now;
    const look = (kind) => ({ kind, color: (KINDS[kind] || KINDS.other).color });
    let cups = 0;
    for (const run of view.visible) {
      const pad = this.padOf(run.run);
      if (!pad) continue;
      const a = agentOf(run.agent);
      if (cooling(a) && FINAL.has(run.state)) continue; // gone to the lounge
      const id = `run:${run.run}`;
      const actor = this.actors.get(id);
      // Waiting on the gates or a review, or done, a worker may fetch a coffee meanwhile.
      const rest = BREAK_STATES.has(run.state);
      const seat = this.seatGoal(pad, RUN_POSE[run.state] || "sit", stationMood(run, now));
      const goal = rest && actor && actor.phase === "coffee" ? this.spotGoal(this.coffeeSpot(cups++), "sip", "happy") : seat;
      want.set(id, { ...look(a.kind), agent: a.name, run: run.run, state: run.state, rest, goal });
    }
    let lounge = 0;
    for (const a of view.agents) {
      if (a.missing) continue;
      const mine = [...want.values()].filter((w) => w.agent === a.name);
      if (cooling(a)) {
        if (mine.some((w) => !FINAL.has(w.state))) continue;
        want.set(`idle:${a.name}`, { ...look(a.kind), agent: a.name, goal: this.loungeGoal(lounge++ % 3) });
        continue;
      }
      if (mine.length) continue;
      const bay = L.bays.find((b) => b.agent.name === a.name);
      if (!bay) continue;
      const used = new Set((this.slots.get(a.name) || new Map()).values());
      const j = bay.pads.findIndex((_, k) => !used.has(k));
      const id = `idle:${a.name}`;
      const actor = this.actors.get(id);
      const desk = j >= 0 ? this.seatGoal(bay.pads[j], "chill", "calm") : this.spotGoal([bay.x0 + bay.w / 2, bay.y0 + bay.d + 0.5], "stand", "calm");
      const goal = actor && actor.phase === "coffee" ? this.spotGoal(this.coffeeSpot(cups++), "sip", "happy") : desk;
      want.set(id, { ...look(a.kind), agent: a.name, rest: true, goal });
    }
    // The lead: at the desk, beside a run it reviews, or off to fetch a note.
    const lead = view.lead || { state: "idle", name: "lead" };
    const isClaude = (lead.name || "").toLowerCase() === "claude";
    const [dx, dy] = L.desk;
    const seat = { at: [dx + 1.5, dy - 0.15], via: [[dx - 0.45, dy - 0.15], [dx - 0.45, dy + 1.6], [dx + 1.5, dy + 1.6]], depth: null, key: "lead-seat" };
    let goal = { ...seat, pose: LEAD_POSE[lead.state] || "sit", mood: LEAD_MOOD[lead.state] || "neutral" };
    const errand = this.errand;
    if (errand && errand.stage === "fetch" && this.youSpot) goal = this.spotGoal(this.youSpot, "stand", "hopeful", { key: "you-spot" });
    else if (errand && errand.stage === "back") goal = { ...seat, pose: "read", mood: "focused", carry: true };
    else if (errand && errand.stage === "read") goal = { ...seat, pose: "read", mood: "focused" };
    else if (lead.state === "reviewing" && lead.run) {
      const pad = this.padOf(lead.run);
      if (pad) goal = this.spotGoal([pad[0] + 0.95, pad[1] + 0.2], "stand", "focused", { key: `review:${lead.run}` });
    }
    want.set("lead", { kind: isClaude ? "claude" : "other", color: isClaude ? CLAUDE_COLOR : "#5f6368", letter: (lead.name || "L").slice(0, 1).toUpperCase(), scale: 1.3, lead: true, goal });
    return want;
  }

  syncActors() {
    const view = this.view;
    if (!view || !this.layout) return;
    this.watchNotes(view);
    const want = this.wanted(view);
    const t = Date.now();
    const spare = [...this.actors.values()].filter((a) => !want.has(a.id) && !a.leaving);
    for (const [id, w] of want) {
      let actor = this.actors.get(id);
      if (!actor) {
        // Someone already in the room takes the new job: an agent at rest gets up for its run.
        const i = spare.findIndex((a) => a.agent && a.agent === w.agent);
        if (i >= 0) {
          actor = spare.splice(i, 1)[0];
          this.actors.delete(actor.id);
          actor.id = id;
          actor.phase = null;
        } else {
          actor = this.spawn(id, this.booted ? this.layout.door : w.goal.at);
        }
        this.actors.set(id, actor);
      }
      Object.assign(actor, { kind: w.kind, color: w.color, letter: w.letter || null, scale: w.scale || 1.15, agent: w.agent || null, run: w.run || null, state: w.state || null, rest: !!w.rest, lead: !!w.lead, leaving: false });
      // The lead keeps a goal at least a few seconds, so a quick change doesn't send it pacing.
      const hold = actor.lead && !this.errand && actor.goal && actor.goal.key !== w.goal.key && t - actor.goalAt < 6000;
      if (!hold) this.setGoal(actor, w.goal);
      else if (actor.goal.key === w.goal.key) Object.assign(actor.goal, { pose: w.goal.pose, mood: w.goal.mood });
    }
    for (const actor of spare) {
      actor.leaving = true;
      this.setGoal(actor, { ...this.spotGoal(this.layout.door, "walk", "calm"), key: "door" });
    }
    // Agents at rest go for a coffee now and then.
    for (const actor of this.actors.values()) {
      if (!actor.rest || actor.route.length) continue;
      if (!actor.nextSwitch) actor.nextSwitch = t + 3000 + Math.random() * 5000;
      if (t < actor.nextSwitch) continue;
      actor.phase = actor.phase === "coffee" ? "desk" : "coffee";
      actor.nextSwitch = 0;
      this.syncActors();
      return;
    }
    for (const actor of this.actors.values()) this.paint(actor);
    this.kick();
  }

  // Notes going from waiting to read send the lead to your office to fetch them.
  watchNotes(view) {
    const notes = view.notes || [];
    const seen = this.noteSeen || new Map();
    let fetched = false;
    for (const n of notes) {
      if (seen.get(n.id) === "waiting" && n.status === "read") fetched = true;
      seen.set(n.id, n.status);
    }
    this.noteSeen = seen;
    if (fetched && this.booted && this.motion && !this.errand) this.errand = { stage: "fetch" };
    if (fetched && !this.motion) this.errand = { stage: "read", until: Date.now() + 15000 };
    if (this.errand && this.errand.stage === "read" && Date.now() > this.errand.until) this.errand = null;
  }

  spawn(id, at) {
    const g = el("g", { class: "actor", "data-actor": id, tabindex: 0, role: "button" }, this.objects);
    const holder = el("g", {}, g);
    const actor = { id, g, holder, pos: [...at], route: [], goal: null, goalAt: 0, sig: "", phase: null, nextSwitch: 0 };
    g.addEventListener("click", () => this.pick(actor));
    g.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && this.pick(actor));
    g.addEventListener("pointerenter", () => {
      if (actor.lead) this.onHover({ type: "lead", lead: this.view.lead || {} });
      else if (actor.run) this.onHover({ type: "run", run: actor.run });
      else if (actor.agent) this.onHover({ type: "agent", agent: this.view.agents.find((a) => a.name === actor.agent) || { name: actor.agent } });
    });
    g.addEventListener("pointerleave", () => this.onHover(null));
    return actor;
  }

  pick(actor) {
    if (actor.lead) this.onSelect({ type: "lead" });
    else if (actor.run) this.onSelect({ type: "run", run: actor.run });
    else if (actor.agent) this.onSelect({ type: "agent", agent: actor.agent });
  }

  setGoal(actor, goal) {
    const same = actor.goal && actor.goal.key === goal.key;
    // The way back out to a lane from where the figure is now (see `back` in frame_).
    const fromVia = actor.route.length ? actor.back || [] : actor.goal ? actor.goal.via : [];
    actor.goal = goal;
    if (same) return;
    actor.goalAt = Date.now();
    if (!this.motion || !this.booted) {
      actor.pos = [...goal.at];
      actor.route = [];
      this.arrive(actor);
      return;
    }
    actor.route = this.route(actor.pos, fromVia, goal);
    actor.back = [...fromVia];
    actor.walked = 0;
    actor.startT = performance.now();
    actor.left = this.pathLength(actor);
    if (!actor.route.length) this.arrive(actor);
  }

  arrive(actor) {
    if (actor.leaving) {
      actor.g.classList.add("gone");
      this.actors.delete(actor.id);
      setTimeout(() => actor.g.remove(), this.motion ? 500 : 0);
      return;
    }
    if (actor.rest) actor.nextSwitch = Date.now() + (actor.phase === "coffee" ? 6500 + Math.random() * 3000 : 4000 + Math.random() * 7000);
    else {
      actor.phase = null;
      actor.nextSwitch = 0;
    }
    const e = this.errand;
    if (actor.lead && e && e.stage === "fetch" && actor.goal.key === "you-spot") {
      // Pick the note up, then carry it back to the desk.
      setTimeout(() => {
        if (this.errand === e) {
          e.stage = "back";
          this.syncActors();
        }
      }, 900);
    } else if (actor.lead && e && e.stage === "back") {
      e.stage = "read";
      e.until = Date.now() + 15000;
    }
  }

  // Draw a figure again only when how it looks has changed.
  paint(actor) {
    const walking = actor.route.length > 0;
    const goal = actor.goal || {};
    const carrying = actor.lead && this.errand && this.errand.stage === "back";
    const pose = walking ? (carrying ? "carry" : "walk") : goal.pose === "walk" ? "stand" : goal.pose || "sit";
    let look = [0, 0];
    if (walking) {
      const [nx] = this.iso(...actor.route[0]);
      const [px] = this.iso(...actor.pos);
      look = [Math.sign(nx - px) * 1.4, 0.4];
    } else if (pose === "type") look = [0, 1.2];
    const sig = JSON.stringify([pose, goal.mood, actor.kind, actor.color, actor.letter, actor.scale, look, palette.dark]);
    const [x, y] = this.iso(...actor.pos);
    actor.holder.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)})`);
    actor.g.dataset.depth = String(!walking && goal.depth != null ? goal.depth : this.depth(...actor.pos));
    for (const cls of [...actor.g.classList]) if (cls.startsWith("st-")) actor.g.classList.remove(cls);
    if (actor.state) actor.g.classList.add(`st-${actor.state}`);
    actor.g.classList.toggle("selected", !!actor.run && this.selected === actor.run);
    actor.g.classList.toggle("dim", !!this.highlight && !!actor.run && !this.highlight.has(actor.run));
    actor.g.classList.toggle("lead", actor.lead);
    for (const cls of [...actor.g.classList]) if (cls.startsWith("mood-")) actor.g.classList.remove(cls);
    if (actor.lead) actor.g.classList.add(`mood-${(this.view.lead || {}).state || "idle"}`);
    if (actor.sig === sig) return;
    actor.sig = sig;
    actor.holder.replaceChildren();
    drawBot(actor.holder, { color: actor.color, kind: actor.kind, letter: actor.letter, mood: goal.mood || "neutral", look, scale: actor.scale, pose });
    if (actor.lead && actor.kind === "claude") {
      const halo = el("g", { class: "halo" }, actor.holder);
      const top = pose === "walk" || pose === "stand" || pose === "carry" ? -94 : -86;
      el("circle", { cx: 0, cy: top, r: 13, fill: palette.dark ? "#2a2421" : "#fff7f1", stroke: "rgba(217,119,87,0.35)" }, halo);
      sparkInto(halo, 0, top, 10);
    }
    actor.g.setAttribute("aria-label", actor.lead ? "The lead" : actor.run ? `Worker on ${actor.run}` : `${actor.agent}, resting`);
  }

  kick() {
    if (this.raf) return;
    this.lastT = performance.now();
    this.raf = requestAnimationFrame((t) => this.frame_(t));
  }

  frame_(t) {
    const dt = Math.min(0.5, (t - this.lastT) / 1000); // a late frame catches up along the route
    this.lastT = t;
    let moving = false;
    for (const actor of [...this.actors.values()]) {
      if (!actor.route.length) continue;
      moving = true;
      // Ease into the walk and out of it, so nobody starts or stops dead.
      const since = (t - actor.startT) / 1000;
      const ease = Math.min(1, 0.35 + since / 0.5, 0.3 + actor.left / 0.6);
      let left = WALK_SPEED * ease * dt;
      actor.walked += left;
      actor.left = Math.max(0, actor.left - left);
      while (left > 0 && actor.route.length) {
        const [tx, ty] = actor.route[0];
        const d = Math.hypot(tx - actor.pos[0], ty - actor.pos[1]);
        if (d <= left) {
          actor.pos = [tx, ty];
          const passed = actor.route.shift();
          // Keep the way out current, so a new goal mid-walk leaves rooms by their doors.
          if (passed.kind === "out") {
            const back = actor.back || [];
            const i = back.findIndex((q) => Math.hypot(q[0] - tx, q[1] - ty) < 0.03);
            actor.back = back.slice(i + 1);
          }
          else if (passed.kind === "lane") actor.back = [];
          else actor.back = [[tx, ty], ...(actor.back || [])];
          left -= d;
        } else {
          actor.pos = [actor.pos[0] + ((tx - actor.pos[0]) * left) / d, actor.pos[1] + ((ty - actor.pos[1]) * left) / d];
          left = 0;
        }
      }
      if (!actor.route.length) this.arrive(actor);
      this.paint(actor);
    }
    if (moving) {
      this.order();
      this.placeBubble();
      this.raf = requestAnimationFrame((n) => this.frame_(n));
    } else {
      this.raf = 0;
      this.placeBubble();
    }
  }

  leadPos() {
    const lead = this.actors && this.actors.get("lead");
    return lead ? lead.pos : this.layout ? [this.layout.desk[0] + 1.5, this.layout.desk[1] - 0.15] : [0, 0];
  }

  placeBubble() {
    const b = this.bubbleEl;
    if (!b || !b.isConnected) return;
    const [x, y] = this.iso(...this.leadPos());
    b.setAttribute("transform", `translate(${Math.round(x + 34)},${Math.round(y - 138)})`);
  }

  // A text that may change only after it has been shown a while, so it can be read.
  held(key, value, ms = 3500) {
    const now = Date.now();
    const h = this.holds.get(key);
    if (!h) {
      this.holds.set(key, { value, since: now, next: null });
      return { value, fresh: false };
    }
    if (h.value === value) {
      h.next = null;
      return { value, fresh: now - h.since < 700 };
    }
    if (now - h.since >= ms) {
      Object.assign(h, { value, since: now, next: null });
      return { value, fresh: true };
    }
    h.next = value;
    return { value: h.value, fresh: now - h.since < 700 };
  }

  order() {
    const items = [...this.objects.children];
    items.sort((a, b) => Number(a.dataset.depth) - Number(b.dataset.depth));
    items.forEach((item) => this.objects.appendChild(item));
  }

  select(runId) {
    this.selected = runId;
    for (const [id, g] of this.stations) g.classList.toggle("selected", id === runId);
    for (const actor of this.actors.values()) this.paint(actor);
  }

  setHighlight(ids) {
    this.highlight = ids;
    for (const [id, g] of this.stations) g.classList.toggle("dim", !!ids && !ids.has(id));
    for (const actor of this.actors.values()) this.paint(actor);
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
    this.syncActors();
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
    for (const actor of this.actors.values()) {
      if (!actor.goal || actor.goal.pose !== "lounge" || actor.route.length) continue;
      const agent = view.agents.find((a) => a.name === actor.agent);
      if (!agent || !agent.cooldown_until) continue;
      const until = Date.parse(agent.cooldown_until);
      if (until <= now) continue;
      const at = this.iso(actor.pos[0], actor.pos[1], 4.1);
      const chip = el("g", { class: "chip-cool", transform: `translate(${at[0]},${at[1] - 8})` }, o);
      const label = `${agent.name} · back in ${duration((until - now) / 1000)}`;
      const cw = label.length * 6 + 34;
      el("rect", { x: -cw / 2, y: -13, width: cw, height: 26, rx: 13 }, chip);
      el("path", { d: PATHS.snow, fill: "#fff", transform: `translate(${-cw / 2 + 9},-7) scale(0.58)` }, chip);
      text(chip, -cw / 2 + 26, 4, label);
    }
    if (view.branch) this.zoneLabel(o, this.layout.tower[0] + 1.05, this.layout.tower[1] + 3.5, view.branch, "mono");
    const [ux, uy, uw, ud] = this.layout.you;
    this.zoneLabel(o, ux + uw / 2, uy + ud + 0.45, "YOUR OFFICE");
    const waiting = (view.notes || []).filter((n) => n.status === "waiting").length;
    if (waiting && this.noteTray) {
      const [x, y] = this.noteTray;
      const chip = el("g", { class: "note-chip" }, el("g", { transform: `translate(${x},${y - 26})` }, o));
      const words = `${waiting} note${waiting > 1 ? "s" : ""} for ${(view.lead && view.lead.name) || "the lead"}`;
      const cw = words.length * 6 + 30;
      el("rect", { x: -cw / 2, y: -12, width: cw, height: 24, rx: 12 }, chip);
      el("path", { d: PATHS.note, transform: `translate(${-cw / 2 + 7},-7.5) scale(0.6)` }, chip);
      text(chip, -cw / 2 + 24, 4, words);
    }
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
      const shown = this.held(`step:${run.run}`, line.text || line.step || "", 4000);
      const step = shown.value;
      if (step) {
        const short = step.length > 34 ? `${step.slice(0, 33)}…` : step;
        text(g, 0, 8, short, { class: `step${shown.fresh ? " fresh" : ""}`, "text-anchor": "middle" });
      }
    }
    if (run.supervisor === "gone") {
      el("path", { d: PATHS.warning, fill: stateColor("gating"), transform: `translate(${w / 2 - 6},-44) scale(0.6)` }, g);
    }
  }

  leadBubble(o, lead) {
    let state = lead.state;
    const e = this.errand;
    if (e && e.stage === "fetch") state = "fetching";
    else if (e && e.stage !== "fetch") state = "reading";
    let words = state === "fetching" ? "Getting your note" : LEAD_WORDS[state] || state;
    if (state !== "fetching" && state !== "reading") {
      if (lead.run) words += ` ${lead.run}`;
      else if (lead.ticket && lead.state === "dispatching") words += ` ${lead.ticket}`;
    }
    const iconName = state === "fetching" ? "note" : LEAD_ICON[state] || "hourglass";
    const shown = this.held("lead", `${iconName}|${words}`, 6000);
    const [heldIcon, heldWords] = shown.value.split("|");
    words = heldWords;
    const g = el("g", { class: `bubble${lead.inferred ? " inferred" : ""}${shown.fresh ? " fresh" : ""}` }, o);
    this.bubbleEl = g;
    this.placeBubble();
    // A steady size: it grows for a long message but doesn't shrink back and forth.
    const need = Math.max(150, words.length * 6.7 + 44);
    this.bubbleW = this.bubbleW && need <= this.bubbleW && need > this.bubbleW - 60 ? this.bubbleW : need;
    const w = this.bubbleW;
    el("rect", { x: 0, y: -16, width: w, height: 32, rx: 16 }, g);
    el("path", { d: "M 6 10 L -6 22 L 18 14 Z", class: "tail" }, g);
    el("path", { d: PATHS[heldIcon], class: "ic", transform: "translate(12,-8) scale(0.66)" }, g);
    text(g, 34, 4.5, words);
    if (lead.inferred) text(g, w - 4, -21, "inferred", { class: "inferred-tag", "text-anchor": "end" });
  }

  // --- effects ---
  anchor(kind, key) {
    if (!this.layout) return null;
    if (kind === "shelf") return this.boardAnchor || null;
    if (kind === "desk") return this.iso(...this.leadPos(), 1.6);
    if (kind === "you") return this.noteTray || null;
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
    const actor = this.actors.get(`run:${runId}`);
    for (const g of [this.stations.get(runId), actor && actor.g]) {
      if (!g) continue;
      g.classList.remove(cls);
      void g.getBBox();
      g.classList.add(cls);
      setTimeout(() => g.classList.remove(cls), ms);
    }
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

  focusYou() {
    const [ux, uy, uw, ud] = this.layout.you;
    const c = [this.iso(ux, uy), this.iso(ux + uw, uy + ud), this.iso(ux + uw, uy), this.iso(ux, uy + ud)];
    const xs = c.map((q) => q[0]);
    const ys = c.map((q) => q[1]);
    this.frame({ x: Math.min(...xs) - 120, y: Math.min(...ys) - 120, w: Math.max(...xs) - Math.min(...xs) + 240, h: Math.max(...ys) - Math.min(...ys) + 170 }, true);
  }

  focusTower() {
    const at = this.anchor("tower");
    if (at) this.frame({ x: at[0] - 230, y: at[1] - 150, w: 460, h: 300 }, true);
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
      for (const actor of this.actors.values()) actor.sig = "";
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
