// Icons for the live view, drawn on a 24-unit grid. Most are Material Icons paths
// (Apache License 2.0). The Claude mark is drawn here as a radial spark.

const NS = "http://www.w3.org/2000/svg";

export const PATHS = {
  search: "M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z",
  close: "M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z",
  add: "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z",
  remove: "M19 13H5v-2h14v2z",
  fit: "M3 5v4h2V5h4V3H5c-1.1 0-2 .9-2 2zm2 10H3v4c0 1.1.9 2 2 2h4v-2H5v-4zm14 4h-4v2h4c1.1 0 2-.9 2-2v-4h-2v4zm0-16h-4v2h4v4h2V5c0-1.1-.9-2-2-2z",
  rotate: "M15.55 5.55 11 1v3.07C7.06 4.56 4 7.92 4 12s3.05 7.44 7 7.93v-2.02c-2.84-.48-5-2.94-5-5.91s2.16-5.43 5-5.91V10l4.55-4.45zM19.93 11a7.906 7.906 0 0 0-1.62-3.89l-1.42 1.42c.54.75.88 1.6 1.02 2.47h2.02zM13 17.9v2.02c1.39-.17 2.74-.71 3.9-1.61l-1.44-1.44c-.75.54-1.59.89-2.46 1.03zm3.89-2.42 1.42 1.41c.9-1.16 1.45-2.5 1.62-3.89h-2.02c-.14.87-.48 1.72-1.02 2.48z",
  table: "M3 14h4v-4H3v4zm0 5h4v-4H3v4zM3 9h4V5H3v4zm5 5h13v-4H8v4zm0 5h13v-4H8v4zM8 5v4h13V5H8z",
  board: "M12 2 2 7l10 5 10-5-10-5zm0 12.5-8.53-4.27L2 11l10 5 10-5-1.47-.73L12 14.5zm0 4-8.53-4.27L2 15l10 5 10-5-1.47-.73L12 18.5z",
  motion: "M8 5v14l11-7z",
  pause: "M6 19h4V5H6v14zm8-14v14h4V5h-4z",
  dark: "M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.389 5.389 0 0 1-4.4 2.26 5.403 5.403 0 0 1-3.14-9.8c-.44-.06-.9-.1-1.36-.1z",
  light: "M12 7c-2.76 0-5 2.24-5 5s2.24 5 5 5 5-2.24 5-5-2.24-5-5-5zM2 13h2c.55 0 1-.45 1-1s-.45-1-1-1H2c-.55 0-1 .45-1 1s.45 1 1 1zm18 0h2c.55 0 1-.45 1-1s-.45-1-1-1h-2c-.55 0-1 .45-1 1s.45 1 1 1zM11 2v2c0 .55.45 1 1 1s1-.45 1-1V2c0-.55-.45-1-1-1s-1 .45-1 1zm0 18v2c0 .55.45 1 1 1s1-.45 1-1v-2c0-.55-.45-1-1-1s-1 .45-1 1zM5.99 4.58a.996.996 0 0 0-1.41 0 .996.996 0 0 0 0 1.41l1.06 1.06c.39.39 1.03.39 1.41 0s.39-1.03 0-1.41L5.99 4.58zm12.37 12.37a.996.996 0 0 0-1.41 0 .996.996 0 0 0 0 1.41l1.06 1.06c.39.39 1.03.39 1.41 0a.996.996 0 0 0 0-1.41l-1.06-1.06zm1.06-10.96a.996.996 0 0 0 0-1.41.996.996 0 0 0-1.41 0l-1.06 1.06c-.39.39-.39 1.03 0 1.41s1.03.39 1.41 0l1.06-1.06zM7.05 18.36a.996.996 0 0 0 0-1.41.996.996 0 0 0-1.41 0l-1.06 1.06c-.39.39-.39 1.03 0 1.41s1.03.39 1.41 0l1.06-1.06z",
  help: "M11 18h2v-2h-2v2zm1-16C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm0-14c-2.21 0-4 1.79-4 4h2c0-1.1.9-2 2-2s2 .9 2 2c0 2-3 1.75-3 5h2c0-2.25 3-2.5 3-5 0-2.21-1.79-4-4-4z",
  copy: "M16 1H4c-1.1 0-2 .9-2 2v14h2V3h12V1zm3 4H8c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h11c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2zm0 16H8V7h11v14z",
  check: "M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z",
  checkCircle: "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-2 15-5-5 1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9z",
  error: "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z",
  warning: "M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z",
  snow: "M22 11h-4.17l3.24-3.24-1.41-1.42L15 11h-2V9l4.66-4.66-1.42-1.41L13 6.17V2h-2v4.17L7.76 2.93 6.34 4.34 11 9v2H9L4.34 6.34 2.93 7.76 6.17 11H2v2h4.17l-3.24 3.24 1.41 1.42L9 13h2v2l-4.66 4.66 1.42 1.41L11 17.83V22h2v-4.17l3.24 3.24 1.42-1.41L13 15v-2h2l4.66 4.66 1.41-1.42L17.83 13H22z",
  send: "M2.01 21 23 12 2.01 3 2 10l15 2-15 2z",
  hourglass: "M6 2v6h.01L6 8.01 10 12l-4 4 .01.01H6V22h12v-5.99h-.01L18 16l-4-4 4-3.99-.01-.01H18V2H6zm10 14.5V20H8v-3.5l4-4 4 4zm-4-5-4-4V4h8v3.5l-4 4z",
  bulb: "M9 21c0 .55.45 1 1 1h4c.55 0 1-.45 1-1v-1H9v1zm3-19C8.14 2 5 5.14 5 9c0 2.38 1.19 4.47 3 5.74V17c0 .55.45 1 1 1h6c.55 0 1-.45 1-1v-2.26c1.81-1.27 3-3.36 3-5.74 0-3.86-3.14-7-7-7z",
  undo: "M12.5 8c-2.65 0-5.05.99-6.9 2.6L2 7v9h9l-3.62-3.62c1.39-1.16 3.16-1.88 5.12-1.88 3.54 0 6.55 2.31 7.6 5.5l2.37-.78C21.08 11.03 17.15 8 12.5 8z",
  merge: "M17 20.41 18.41 19 15 15.59 13.59 17 17 20.41zM7.5 8H11v5.59L5.59 19 7 20.41l6-6V8h3.5L12 3.5 7.5 8z",
  clock: "M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm.5-13H11v6l5.25 3.15.75-1.23-4.5-2.67z",
  back: "M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z",
  stop: "M6 6h12v12H6z",
  gate: "M12 1 3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4zm-2 16-4-4 1.41-1.41L10 14.17l6.59-6.59L18 9l-8 8z",
  sync: "M12 4V1L8 5l4 4V6c3.31 0 6 2.69 6 6 0 1.01-.25 1.97-.7 2.8l1.46 1.46A7.93 7.93 0 0 0 20 12c0-4.42-3.58-8-8-8zm0 14c-3.31 0-6-2.69-6-6 0-1.01.25-1.97.7-2.8L5.24 7.74A7.93 7.93 0 0 0 4 12c0 4.42 3.58 8 8 8v3l4-4-4-4v3z",
  pin: "M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z",
  list: "M3 13h2v-2H3v2zm0 4h2v-2H3v2zm0-8h2V7H3v2zm4 4h14v-2H7v2zm0 4h14v-2H7v2zM7 7v2h14V7H7z",
  bolt: "M7 2v11h3v9l7-12h-4l4-8z",
  note: "M19 3H4.99C3.89 3 3 3.9 3 5l.01 14c0 1.1.89 2 1.99 2h10l6-6V5c0-1.1-.9-2-2-2zM7 8h10v2H7V8zm5 6H7v-2h5v2zm2 5.5V14h5.5L14 19.5z",
  ship: "M20 8h-3V4H3c-1.1 0-2 .9-2 2v11h2c0 1.66 1.34 3 3 3s3-1.34 3-3h6c0 1.66 1.34 3 3 3s3-1.34 3-3h2v-5l-3-4zM6 18.5c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zm13.5-9 1.96 2.5H17V9.5h2.5zm-1.5 9c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5z",
  popout: "M19 11h-8v6h8v-6zm4 8V4.98C23 3.88 22.1 3 21 3H3c-1.1 0-2 .88-2 1.98V19c0 1.1.9 2 2 2h18c1.1 0 2-.9 2-2zm-2 .02H3V4.97h18v14.05z",
};

export function icon(name, size = 20, cls = "") {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", `icon ${cls}`.trim());
  if (name === "claude") {
    sparkInto(svg, 12, 12, 11);
    return svg;
  }
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", PATHS[name] || PATHS.help);
  svg.appendChild(path);
  return svg;
}

// The Claude mark: a spark of rounded rays around a centre, in Claude's terracotta.
// Ray lengths vary a little, as in the mark, so it doesn't read as a plain asterisk.
const RAYS = [1, 0.82, 0.95, 0.78, 1, 0.86, 0.93, 0.8, 0.98, 0.84, 0.9, 0.79];
export const CLAUDE_COLOR = "#D97757";

export function sparkInto(parent, cx, cy, r, color = CLAUDE_COLOR) {
  const g = document.createElementNS(NS, "g");
  g.setAttribute("class", "spark");
  g.setAttribute("fill", color);
  RAYS.forEach((len, i) => {
    const a = (i / RAYS.length) * Math.PI * 2 - Math.PI / 2;
    const outer = r * len;
    const inner = r * 0.16;
    const half = r * 0.085;
    const nx = Math.cos(a + Math.PI / 2);
    const ny = Math.sin(a + Math.PI / 2);
    const tip = [cx + Math.cos(a) * outer, cy + Math.sin(a) * outer];
    const b1 = [cx + Math.cos(a) * inner + nx * half * 1.3, cy + Math.sin(a) * inner + ny * half * 1.3];
    const b2 = [cx + Math.cos(a) * inner - nx * half * 1.3, cy + Math.sin(a) * inner - ny * half * 1.3];
    const t1 = [tip[0] + nx * half * 0.55, tip[1] + ny * half * 0.55];
    const t2 = [tip[0] - nx * half * 0.55, tip[1] - ny * half * 0.55];
    const ray = document.createElementNS(NS, "path");
    const f = (p) => `${p[0].toFixed(2)} ${p[1].toFixed(2)}`;
    ray.setAttribute("d", `M ${f(b1)} L ${f(t1)} Q ${f([tip[0] + Math.cos(a) * half, tip[1] + Math.sin(a) * half])} ${f(t2)} L ${f(b2)} Z`);
    g.appendChild(ray);
  });
  const core = document.createElementNS(NS, "circle");
  core.setAttribute("cx", cx);
  core.setAttribute("cy", cy);
  core.setAttribute("r", r * 0.2);
  g.appendChild(core);
  parent.appendChild(g);
  return g;
}

// The avatar of an agent kind: the Claude mark for Claude, a monogram for the others.
export const KINDS = {
  agy: { color: "#4285F4", letter: "A", label: "Antigravity" },
  codex: { color: "#10A37F", letter: "C", label: "Codex" },
  claude: { color: CLAUDE_COLOR, letter: "", label: "Claude Code" },
  gemini: { color: "#7B6CF6", letter: "G", label: "Gemini CLI" },
  cursor: { color: "#3A3A40", letter: "Cu", label: "Cursor" },
  grok: { color: "#2B2B33", letter: "X", label: "Grok" },
  copilot: { color: "#8957E5", letter: "Cp", label: "GitHub Copilot" },
  aider: { color: "#14A86B", letter: "Ai", label: "Aider" },
  opencode: { color: "#E8710A", letter: "Oc", label: "opencode" },
  amp: { color: "#E5484D", letter: "Am", label: "Amp" },
  qwen: { color: "#615CED", letter: "Qw", label: "Qwen Code" },
  goose: { color: "#0B8FD6", letter: "Go", label: "Goose" },
  crush: { color: "#D946EF", letter: "Cr", label: "Crush" },
  kiro: { color: "#7C3AED", letter: "Ki", label: "Kiro" },
  droid: { color: "#F97316", letter: "Dr", label: "Droid" },
  cline: { color: "#5A67D8", letter: "Cl", label: "Cline" },
  command: { color: "#E8A10C", letter: ">", label: "Command" },
  other: { color: "#80868B", letter: "?", label: "Unknown" },
};

export function avatar(kind, size = 32) {
  const info = KINDS[kind] || KINDS.other;
  const node = document.createElement("span");
  node.className = `avatar k-${kind in KINDS ? kind : "other"}`;
  node.style.setProperty("--kind", info.color);
  node.style.width = node.style.height = `${size}px`;
  if (kind === "claude") node.appendChild(icon("claude", Math.round(size * 0.7)));
  else {
    node.textContent = info.letter;
    if (info.letter.length > 1) node.classList.add("two");
  }
  return node;
}
