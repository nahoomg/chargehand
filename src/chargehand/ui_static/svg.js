// SVG and colour helpers shared by the board's modules. World units are floor tiles:
// x runs to the lower right, y to the lower left and z up; HW, HH and ZH turn them into
// screen pixels.

const NS = "http://www.w3.org/2000/svg";
export const HW = 34; // half a tile's width on screen
export const HH = 17; // half a tile's height
export const ZH = 24; // one unit of height

// The theme's colours, read from CSS custom properties so the board follows the theme.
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

export let palette = {};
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
export function text(parent, x, y, content, attrs = {}) {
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
export const pts = (list) => list.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
export const P = (x, y, z = 0) => [(x - y) * HW, (x + y) * HH - z * ZH]; // local, unrotated
