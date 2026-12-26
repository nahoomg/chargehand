// The crew: one puppet rig, and a creature of its own for every kind of agent.
// A Puppet eases a few channels (lift, lean, squash, head, hands, feet, gaze) towards what
// its pose asks for, so any pose flows into any other. Everything is drawn on a canvas.
import { KINDS, CLAUDE_COLOR } from "./icons.js";
import { shade, mix } from "./svg.js";

const TAU = Math.PI * 2;
const { sin, cos, abs, max, min, PI } = Math;
const INK = "#26272b";
const CREAM = "#fdf6ec";

export const SEATED = new Set(["sit", "type", "chill", "read", "lounge"]);

// --- drawing helpers ---
const tones = new Map();
function tint(color) {
  let t = tones.get(color);
  if (!t) {
    t = { c: color, d: shade(color, -0.2), dd: shade(color, -0.42), l: shade(color, 0.22), ll: shade(color, 0.55) };
    tones.set(color, t);
  }
  return t;
}
function ell(c, x, y, rx, ry, fill, turn = 0) {
  c.beginPath();
  c.ellipse(x, y, max(0.01, rx), max(0.01, ry), turn, 0, TAU);
  c.fillStyle = fill;
  c.fill();
}
function box(c, x, y, w, h, r, fill) {
  c.beginPath();
  c.roundRect(x, y, w, h, r);
  c.fillStyle = fill;
  c.fill();
}
function poly(c, points, fill) {
  c.beginPath();
  points.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
  c.closePath();
  c.fillStyle = fill;
  c.fill();
}
function stroke(c, w, color, draw) {
  c.beginPath();
  draw(c);
  c.lineWidth = w;
  c.strokeStyle = color;
  c.lineCap = "round";
  c.lineJoin = "round";
  c.stroke();
}
// A bendy limb from a joint to a hand or foot.
function limb(c, x0, y0, x1, y1, bend, w, color) {
  const mx = (x0 + x1) / 2 + bend;
  const my = (y0 + y1) / 2 + abs(bend) * 0.35;
  stroke(c, w, color, () => {
    c.moveTo(x0, y0);
    c.quadraticCurveTo(mx, my, x1, y1);
  });
}
function star(c, x, y, r, points, inner, fill, turn = 0) {
  c.beginPath();
  for (let i = 0; i < points * 2; i++) {
    const a = turn + (i / (points * 2)) * TAU - PI / 2;
    const k = i % 2 ? r * inner : r;
    c.lineTo(x + cos(a) * k, y + sin(a) * k);
  }
  c.closePath();
  c.fillStyle = fill;
  c.fill();
}

// --- faces ---
// Eyes and mouth from the mood, the gaze and the blink; every creature shares them.
function face(c, R, { x = 0, y = 0, gap = 4.7, size = 2.1, ink = INK, mouth = true, blush = true, shine = "#fff" } = {}) {
  const { mood } = R;
  const gx = x + R.gx;
  const gy = y + R.gy;
  if (blush) {
    c.globalAlpha *= mood === "happy" || mood === "hopeful" ? 0.75 : 0.32;
    ell(c, x - gap - 3.2, y + 4.2, 2.4, 1.4, "#f49a90");
    ell(c, x + gap + 3.2, y + 4.2, 2.4, 1.4, "#f49a90");
    c.globalAlpha = R.alpha;
  }
  const arc = (ex, ey, w, h) => stroke(c, 1.6, ink, () => {
    c.moveTo(ex - w, ey);
    c.quadraticCurveTo(ex, ey - h, ex + w, ey);
  });
  if (mood === "happy") for (const s of [-1, 1]) arc(gx + s * gap, gy + 0.6, 2.3, 4.4);
  else if (mood === "sleep") for (const s of [-1, 1]) arc(gx + s * gap, y + 0.4, 2.1, -2.8);
  else if (mood === "dead") {
    for (const s of [-1, 1]) {
      const ex = x + s * gap;
      stroke(c, 1.5, ink, () => {
        c.moveTo(ex - 1.7, y - 1.7);
        c.lineTo(ex + 1.7, y + 1.7);
        c.moveTo(ex + 1.7, y - 1.7);
        c.lineTo(ex - 1.7, y + 1.7);
      });
    }
  } else {
    const open = (mood === "focused" ? 0.8 : mood === "calm" ? 0.72 : 1.12) * R.open;
    for (const s of [-1, 1]) {
      const big = R.lens && s > 0 ? 1.5 : 1;
      ell(c, gx + s * gap, gy, size * big, size * 1.22 * open * big, ink);
      if (open > 0.4) ell(c, gx + s * gap + 0.7, gy - 0.9, 0.7, 0.7, shine);
    }
    const brow = { focused: 0.25, sad: -1.3, worried: -1.5 }[mood];
    if (brow) {
      for (const s of [-1, 1]) stroke(c, 1.3, ink, () => {
        c.moveTo(gx + s * (gap + 2.2), gy - 4.4 - brow * 0.7);
        c.lineTo(gx + s * (gap - 1.8), gy - 4.4 + brow * 0.7);
      });
    }
  }
  if (!mouth) return;
  const mx = x + R.gx * 0.6;
  const my = y + 5.4 + R.gy * 0.3;
  if (R.talk > 0.05) ell(c, mx, my, 2, 0.7 + 1.9 * R.talk, ink);
  else if (mood === "happy") {
    c.beginPath();
    c.arc(mx, my - 1, 3, 0.1, PI - 0.1);
    c.closePath();
    c.fillStyle = "#8c3b35";
    c.fill();
  } else if (mood === "hopeful") ell(c, mx, my, 1.4, 1.2, ink);
  else {
    const curve = { sad: -2.6, worried: -1.2, dead: 0, focused: 0.2, sleep: 0.8, calm: 2.2 }[mood] ?? 1.5;
    stroke(c, 1.35, ink, () => {
      c.moveTo(mx - 2.6, my);
      c.quadraticCurveTo(mx, my + curve, mx + 2.6, my);
    });
  }
}

// --- creatures ---
// A creature sets its gait and draws its parts in the rig's frames: `back` and `body` from
// the hips up, `head` around the head's centre, `front` over everything. R holds the eased
// channels, T the colour's tones, and R.sig runs 0 to 1 during the signature move.
const torso = (c, T, w = 23, h = 23, r = 10) => {
  box(c, -w / 2, -h, w, h, r, T.c);
  c.globalAlpha *= 0.2;
  box(c, -w / 2 + 2.6, -h + 2.2, 6.4, h * 0.55, 3.2, "#fff");
  c.globalAlpha /= 0.2;
};
const halfRing = (c, rx, ry, turn, from, w, color) => stroke(c, w, color, () => c.ellipse(0, 0, rx, ry, turn, from, from + PI));

const CREATURES = {
  // Antigravity: an astronaut who never touches the floor, with two moons in orbit.
  agy: {
    name: "Zip", what: "a floating astronaut", gait: "glide", arm: "#dfe7f5", hand: "#ffffff",
    back(c, R, T) {
      const f = 5 + sin(R.t * 17) * 1.3 + R.speed * 4;
      c.globalAlpha *= 0.55;
      ell(c, 0, 5 + f * 0.4, 5.4, f, "#8fd0ff");
      c.globalAlpha = R.alpha;
      ell(c, 0, 4, 2.7, f * 0.55, "#ffffff");
      c.save();
      c.translate(0, -14);
      halfRing(c, 22, 6.5, -0.3, PI, 1.5, T.l);
      this.moon(c, R, T, false);
      c.restore();
    },
    moon(c, R, T, front) {
      for (let i = 0; i < 2; i++) {
        const a = R.t * (1.1 + R.speed) + i * PI;
        if (sin(a) > 0 !== front) continue;
        const x = cos(a) * 22;
        const y = sin(a) * 6.5;
        ell(c, x * cos(-0.3) - y * sin(-0.3), x * sin(-0.3) + y * cos(-0.3), i ? 2.1 : 2.9, i ? 2.1 : 2.9, i ? "#fbbc04" : T.ll);
      }
    },
    body(c, R, T) {
      c.beginPath();
      c.moveTo(-11, -20);
      c.quadraticCurveTo(-11, 2, 0, 4);
      c.quadraticCurveTo(11, 2, 11, -20);
      c.quadraticCurveTo(0, -27, -11, -20);
      c.fillStyle = "#eef3fb";
      c.fill();
      box(c, -7, -15, 14, 8, 2.6, T.c);
      ell(c, -3.4, -11, 1.5, 1.5, "#fff");
      ell(c, 2.6, -11, 2.4, 1.2, sin(R.t * 3) > 0 ? "#9ff0b8" : "#34a853");
    },
    head(c, R, T) {
      ell(c, 0, 0, 14.4, 13.8, "#f7faff");
      ell(c, 0, 0.8, 11.6, 10.4, "#18264a");
      c.globalAlpha *= 0.3;
      ell(c, -5, -4.6, 4.2, 2.1, "#bfe0ff", -0.6);
      c.globalAlpha = R.alpha;
      face(c, R, { y: 0.4, ink: "#a9e1ff", blush: false, shine: "#ffffff" });
      box(c, -16, -3, 3.4, 7, 1.7, T.c);
      box(c, 12.6, -3, 3.4, 7, 1.7, T.c);
    },
    front(c, R, T) {
      c.save();
      c.translate(0, -14);
      halfRing(c, 22, 6.5, -0.3, 0, 1.5, T.l);
      this.moon(c, R, T, true);
      c.restore();
    },
  },
  // Codex: a terminal with legs. Its face is its screen.
  codex: {
    name: "Tock", what: "a walking terminal", gait: "walk", arm: "#35433f", hand: "#7ff0c8",
    body(c, R, T) {
      box(c, -11, -21, 22, 21, 5, T.d);
      box(c, -8, -17, 16, 8, 2, T.dd);
      for (let i = 0; i < 4; i++) box(c, -6.4 + i * 3.6, -15 + (sin(R.t * 5 + i * 1.7) > 0 ? 0 : 1.6), 2, 3, 0.8, i % 2 ? "#7ff0c8" : "#fbbc04");
    },
    head(c, R, T) {
      stroke(c, 1.7, "#5c6b66", () => {
        c.moveTo(0, -11);
        c.quadraticCurveTo(-R.lean * 20, -16, -R.lean * 34, -19);
      });
      ell(c, -R.lean * 34, -20, 2.5, 2.5, R.busy && sin(R.t * 9) > 0 ? "#ff8a65" : "#ffd54f");
      box(c, -15, -12, 30, 23.5, 6.5, T.c);
      box(c, -12.4, -9.6, 24.8, 18.6, 4, "#0e1f1b");
      const g = "#7ff0c8";
      if (R.act === "type" && R.burst > 0.5) {
        for (let i = 0; i < 4; i++) {
          const w = 5 + ((i * 7 + Math.floor(R.t * 6 + i)) % 5) * 2.6;
          box(c, -9.6, -7 + i * 3.9, w, 1.7, 0.8, i % 3 ? g : "#ffd54f");
        }
      } else if (R.sig) {
        c.font = "700 9px ui-monospace, monospace";
        c.fillStyle = g;
        c.textAlign = "center";
        c.fillText("hi :)".slice(0, 1 + Math.floor(R.sig * 9)), 0, 2.6);
      } else if (R.mood === "calm" || R.mood === "neutral") {
        stroke(c, 2, g, () => {
          c.moveTo(-6.4 + R.gx, -3.6 + R.gy);
          c.lineTo(-2.8 + R.gx, -0.4 + R.gy);
          c.lineTo(-6.4 + R.gx, 2.8 + R.gy);
        });
        if (sin(R.t * 4.2) > -0.2) box(c, 0.4 + R.gx, 1.6 + R.gy, 6, 1.9, 0.6, g);
      } else face(c, R, { y: -1.6, ink: g, blush: false, gap: 5, shine: "#0e1f1b" });
    },
  },
  // Claude: an ember with a mane of rays that ripples as it thinks.
  claude: {
    name: "Ember", what: "a spark with a mane", gait: "bounce", arm: "#b85c3f", hand: "#ffe3d3",
    back(c, R) {
      if (!R.lead) return;
      // The lead wears a short cape that trails behind its walk.
      const f = R.drag * 9 + sin(R.t * 3.1) * 1.2;
      const hem = R.seated ? -5 : 5;
      c.beginPath();
      c.moveTo(-9, -20);
      c.quadraticCurveTo(-15 - f * 0.6, -6, -12 - f, hem + sin(R.t * 4) * 0.8);
      c.quadraticCurveTo(-f * 0.6, hem + 3, 12 - f, hem - sin(R.t * 4) * 0.8);
      c.quadraticCurveTo(15 - f * 0.4, -6, 9, -20);
      c.closePath();
      c.fillStyle = "#2f3b66";
      c.fill();
    },
    body(c, R, T) {
      torso(c, T);
      if (R.lead) {
        box(c, -9.6, -23, 19.2, 5, 2.5, "#3f4e86");
        star(c, 0, -20.4, 3, 5, 0.5, "#ffd566");
      } else ell(c, 0, -9, 6.6, 7, T.l);
    },
    head(c, R, T) {
      const spin = R.sig * TAU * R.ease(R.sig) + (R.mood === "thinking" ? R.t * 0.7 : 0);
      for (let i = 0; i < 12; i++) {
        const a = (i / 12) * TAU + spin;
        const k = 16.4 + sin(R.t * 3.4 + i * 1.9) * 1.5 + (i % 2 ? -1.6 : 1) + R.speed * 0.6 + (R.mood === "happy" ? 1.6 : 0) - (R.mood === "sad" || R.mood === "dead" ? 3 : 0);
        stroke(c, 4.6, i % 2 ? T.d : T.c, () => {
          c.moveTo(cos(a) * 9, sin(a) * 9);
          c.lineTo(cos(a) * k - R.drag * 2, sin(a) * k * 0.96);
        });
      }
      ell(c, 0, 0, 12.4, 12, "#ffeadd");
      face(c, R, { y: -0.4 });
    },
  },
  // Gemini: twins that share one desk, one brain and most of their sentences.
  gemini: {
    name: "Pol & Lux", what: "twin stars", gait: "hop", arm: "#5a4bd0", hand: "#efeaff", solo: true,
    twin(c, R, side, color) {
      const T = tint(color);
      const beat = R.t * 2.4 + (side > 0 ? PI : 0);
      const walkHop = R.walking ? max(0, sin(R.phase * 1.4 + (side > 0 ? PI : 0))) * 7 : 0;
      const swap = R.sig ? sin(R.ease(R.sig) * PI) : 0;
      const at = side * 8.2 * (R.sig ? cos(R.ease(R.sig) * PI) : 1);
      const up = walkHop + (side > 0 ? swap * 20 : 0) + (R.act === "cheer" ? max(0, sin(beat * 3)) * 6 : 0);
      c.save();
      c.translate(at, -up - (R.seated ? 5 : 0));
      c.rotate(R.mood === "sleep" ? -side * 0.3 : sin(beat * 0.5) * 0.05 + R.lean);
      if (!R.seated) for (const s of [-1, 1]) ell(c, s * 3, -1.4, 2.8, 1.8, T.dd);
      const type = R.act === "type" ? max(0, sin(R.t * 12 + (side > 0 ? 2 : 0))) * 3.4 * R.burst : 0;
      box(c, -6.4, -16, 12.8, 15, 6, T.c);
      const up2 = R.act === "cheer" ? -16 : 0;
      limb(c, side * 5, -12, side * 7.6, -6 - type + up2, side * 2, 3.2, T.d);
      limb(c, -side * 5, -12, -side * 3.2, -6 - type * 0.5 + up2, -side, 3.2, T.d);
      c.save();
      c.translate(0, -24 + R.hy * 0.5);
      c.rotate(sin(R.t * 1.3 + side) * 0.07);
      c.beginPath();
      for (let i = 0; i < 4; i++) {
        const a = (i / 4) * TAU - PI / 2;
        const b = a + PI / 4;
        if (i === 0) c.moveTo(cos(a) * 14, sin(a) * 14);
        c.quadraticCurveTo(cos(b) * 7.4, sin(b) * 7.4, cos(a + PI / 2) * 14, sin(a + PI / 2) * 14);
      }
      c.fillStyle = T.l;
      c.fill();
      ell(c, 0, 0.6, 8.6, 8, "#f6f2ff");
      face(c, R, { gap: 3.2, size: 1.6, y: -0.6 });
      c.restore();
      c.restore();
    },
    body(c, R, T) {
      this.twin(c, R, -1, T.c);
      this.twin(c, R, 1, R.dead ? T.d : "#3f8cf4");
    },
  },
  // Cursor: a folded-paper fox whose tail blinks like a caret.
  cursor: {
    name: "Ori", what: "a folded-paper fox", gait: "walk", arm: "#5b5d68", hand: "#ececf2",
    back(c, R, T) {
      const a = 0.7 + sin(R.t * 2.3) * 0.16 + R.drag * 0.4;
      c.save();
      c.translate(8, -5);
      c.rotate(a);
      poly(c, [[-3, 0], [3, 0], [6, -15], [0, -24]], T.l);
      poly(c, [[3, 0], [6, -15], [0, -24]], T.c);
      if (sin(R.t * 5) > 0 || !R.busy) poly(c, [[6, -15], [0, -24], [-1.6, -14]], "#7cc4ff");
      c.restore();
    },
    body(c, R, T) {
      poly(c, [[-9, 0], [9, 0], [7, -23], [-7, -23]], T.c);
      poly(c, [[0, 0], [9, 0], [7, -23], [0, -20]], T.d);
      poly(c, [[-4.6, -22], [4.6, -22], [0, -8]], "#ececf2");
    },
    head(c, R, T) {
      const fold = 1 - (R.sig ? sin(R.sig * PI) * 0.85 : 0);
      c.scale(fold, 1);
      const ear = sin(R.t * 1.7) > 0.93 ? 3 : 0;
      poly(c, [[-13, -3], [-12 - ear, -19], [-2, -9]], T.c);
      poly(c, [[13, -3], [12, -19], [2, -9]], T.d);
      poly(c, [[-10.6, -7], [-10.8 - ear, -15], [-5, -9.4]], "#7cc4ff");
      poly(c, [[-14.6, -4], [0, -10], [14.6, -4], [0, 14]], T.l);
      poly(c, [[0, -10], [14.6, -4], [0, 14]], T.c);
      poly(c, [[-14.6, -4], [-5.4, 0.6], [0, 14]], "#f4f4f8");
      poly(c, [[14.6, -4], [5.4, 0.6], [0, 14]], "#dadae4");
      face(c, R, { y: -0.6, gap: 5, ink: "#fff", mouth: false, blush: false, shine: "#7cc4ff" });
      ell(c, 0, 12.6, 1.9, 1.5, INK);
    },
  },
  // Grok: a cat cut out of the night sky, with a ring of light.
  grok: {
    name: "Nox", what: "a cat made of night sky", gait: "prowl", arm: "#34344e", hand: "#4d4d70",
    back(c, R) {
      const w = sin(R.t * 2) * 6;
      stroke(c, 4.4, "#34344e", () => {
        c.moveTo(8, -3);
        c.bezierCurveTo(20, -2, 14 + w, -16, 20 + w * 0.6 - R.drag * 5, -24);
      });
      c.save();
      c.translate(0, -34);
      halfRing(c, 20, 5.4, 0.24, PI, 1.7, "#ffcf7a");
      c.restore();
    },
    body(c, R, T) {
      torso(c, T);
      for (let i = 0; i < 5; i++) {
        c.globalAlpha = R.alpha * (0.45 + 0.55 * abs(sin(R.t * 1.3 + i * 2.1)));
        ell(c, ((i * 37) % 17) - 8, -4 - ((i * 23) % 16), 0.9, 0.9, "#fff");
      }
      c.globalAlpha = R.alpha;
    },
    head(c, R, T) {
      poly(c, [[-12, -4], [-11, -18], [-2, -10]], T.c);
      poly(c, [[12, -4], [11, -18], [2, -10]], T.c);
      ell(c, 0, 0, 13.4, 11.8, T.c);
      face(c, R, { gap: 5.2, size: 2.7, ink: "#ffe9a8", shine: T.c, blush: false });
      halfRing(c, 20, 5.4, 0.24, 0, 1.7, "#ffcf7a");
      if (R.sig) star(c, cos(R.sig * TAU) * 20, sin(R.sig * TAU) * 6, 4, 4, 0.35, "#fff", R.t * 4);
    },
  },
  // Copilot: a round penguin in a flying cap, scarf always in the wind.
  copilot: {
    name: "Wingman", what: "a penguin in a flying cap", gait: "waddle", arm: "#5b3ba6", hand: "#5b3ba6",
    back(c, R, T) {
      const f = R.drag * 12 + 5;
      c.beginPath();
      c.moveTo(4, -22);
      c.quadraticCurveTo(10 + f, -26 + sin(R.t * 6) * 2, 14 + f, -19 + sin(R.t * 6 + 1) * 3);
      c.quadraticCurveTo(10 + f, -18, 4, -17);
      c.fillStyle = "#ff7a59";
      c.fill();
      void T;
    },
    body(c, R, T) {
      ell(c, 0, -11, 13, 13, T.d);
      ell(c, 0, -8.6, 9, 10, CREAM);
      box(c, -9, -24, 18, 5, 2.5, "#ff7a59");
    },
    head(c, R, T) {
      ell(c, 0, 0, 13, 12, T.d);
      ell(c, 0, 2.4, 10.4, 8.6, CREAM);
      c.beginPath();
      c.ellipse(0, -1, 13.6, 12.6, 0, PI, TAU);
      c.fillStyle = "#7a4b2e";
      c.fill();
      face(c, R, { y: 1.6, gap: 4.6, mouth: false });
      poly(c, [[-3, 5.4], [3, 5.4], [0, 9 + R.talk * 2]], "#ffb02e");
      const g = -7.4 + (R.act === "type" || R.act === "search" ? 8 : 0) * R.burst + (R.sig ? sin(R.sig * PI) * 8 : 0);
      for (const s of [-1, 1]) {
        ell(c, s * 5, g, 4.7, 4.3, "#d9dce3");
        c.globalAlpha *= 0.75;
        ell(c, s * 5, g, 3.4, 3.1, "#7fd4ff");
        c.globalAlpha = R.alpha;
      }
    },
  },
  // Aider: a hermit crab that lives in its toolbox.
  aider: {
    name: "Pinch", what: "a hermit crab in a toolbox", gait: "scuttle", arm: "#e4573d", hand: "#ff7a5c", claws: true,
    back(c, R, T) {
      const hide = R.sig ? sin(R.sig * PI) : 0;
      if (R.seated) return;
      for (let i = 0; i < 6; i++) {
        const s = i < 3 ? -1 : 1;
        const k = i % 3;
        const step = R.walking ? sin(R.phase * 2 + i * 2.1) * 2.6 : 0;
        limb(c, s * 7, -2, s * (13 + k * 3 - hide * 8), 7 - k + min(0, step), s * 3, 2.6, "#e4573d");
      }
      void T;
    },
    body(c, R, T) {
      box(c, -15, -22, 30, 21, 4, T.c);
      box(c, -15, -22, 30, 6.4, 3, T.d);
      box(c, -5, -18, 10, 4.6, 1.6, "#ffd566");
      stroke(c, 2.6, T.dd, () => c.arc(0, -22, 6, PI, TAU));
    },
    head(c, R) {
      const hide = R.sig ? sin(R.sig * PI) * 17 : 0;
      c.translate(0, 13 + hide);
      if (hide > 12) return;
      for (const s of [-1, 1]) {
        limb(c, s * 3, 0, s * 5 + R.gx * 0.6, -11 + sin(R.t * 2 + s) * 0.8, s, 2.4, "#e4573d");
      }
      ell(c, 0, 1.6, 10.4, 7.4, "#ff7a5c");
      for (const s of [-1, 1]) ell(c, s * 5 + R.gx * 0.6, -12.6, 4, 4, "#fff");
      face(c, R, { y: -12.6, gap: 5, size: 1.7, blush: false, mouth: false });
      stroke(c, 1.4, INK, () => {
        c.moveTo(-3, 2.6);
        c.quadraticCurveTo(0, R.mood === "sad" || R.mood === "dead" ? 0.8 : 5, 3, 2.6);
      });
    },
  },
  // opencode: a friendly crate whose lid is its mouth.
  opencode: {
    name: "Lid", what: "a crate that talks", gait: "hop", arm: "#8a4a14", hand: "#ffd9a8", solo: true,
    body(c, R, T) {
      const chat = R.act === "type" ? abs(sin(R.t * 6)) * 0.3 * R.burst : 0;
      const open = 0.16 + chat + R.talk * 0.3 + (R.mood === "happy" ? 0.24 : 0) + (R.sig ? abs(sin(R.sig * PI * 3)) * 0.5 : 0);
      box(c, -15, -22, 30, 22, 3, T.c);
      box(c, -15, -13, 30, 3, 0, T.d);
      poly(c, [[-13, -22], [13, -22], [11, -22 - open * 26], [-11, -22 - open * 26]], "#2a1b12");
      for (const s of [-1, 1]) {
        c.font = "700 19px ui-monospace, monospace";
        c.fillStyle = T.dd;
        c.textAlign = "center";
        const wave = R.act === "cheer" ? -9 + sin(R.t * 14 + s) * 4 : R.act === "type" ? sin(R.t * 12 + s) * 2 * R.burst : 0;
        c.fillText(s < 0 ? "{" : "}", s * 19, -6 + wave);
      }
      c.save();
      c.translate(-15, -23);
      c.rotate(-open);
      box(c, 0, -8, 30, 8, 3, T.l);
      box(c, 12, -2, 6, 4, 1.4, "#ffd566");
      c.restore();
      face(c, R, { y: -8.4, gap: 6, size: 2.3, ink: "#2a1b12", mouth: false });
    },
  },
  // Goose: a goose. It means well.
  goose: {
    name: "Honk", what: "a well-meaning goose", gait: "waddle", arm: "#dfe6ee", hand: "#ffffff",
    body(c, R, T) {
      ell(c, 1, -9, 14, 10.4, "#f8fafc");
      poly(c, [[10, -14], [21, -17 + sin(R.t * 4) * 1.4], [12, -5]], "#e4eaf1");
      box(c, -10, -20, 14, 4.6, 2.3, T.c);
    },
    head(c, R) {
      const honk = R.sig ? abs(sin(R.sig * PI * 4)) : R.talk;
      stroke(c, 8, "#f8fafc", () => {
        c.moveTo(-1, 18);
        c.quadraticCurveTo(5, 8, 0, -4);
      });
      ell(c, 0, -5, 9, 8, "#ffffff");
      face(c, R, { y: -6.4, gap: 3.8, size: 1.7, mouth: false, blush: false });
      poly(c, [[-4.4, -2.4], [4.4, -2.4], [0, 2.6 - honk]], "#ff9d2e");
      poly(c, [[-3.4, -0.4 + honk * 1.4], [3.4, -0.4 + honk * 1.4], [0, 3.4 + honk * 3]], "#e57f12");
    },
  },
  // Amp: a guitar amplifier; the speaker is its mouth.
  amp: {
    name: "Decibel", what: "an amplifier with opinions", gait: "walk", arm: "#3d3d49", hand: "#f3c7b8", solo: true,
    body(c, R, T) {
      const thump = 1 + (R.busy || R.sig ? abs(sin(R.t * 7)) * 0.13 : sin(R.t * 2) * 0.03);
      box(c, -15, -39, 30, 38, 4, "#3d3d49");
      box(c, -13, -37, 26, 7, 2, T.c);
      for (let i = 0; i < 4; i++) ell(c, -8.6 + i * 5.8, -33.5, 1.7, 1.7, "#fff");
      ell(c, 0, -11, 9.4 * thump, 9 * thump, "#4b4b55");
      ell(c, 0, -11, 6 * thump, 5.7 * thump, T.d);
      ell(c, 0, -11, 2.4, 2.2, "#1c1c20");
      face(c, R, { y: -24.4, gap: 6, size: 2.3, ink: "#fff", mouth: false, blush: false, shine: "#3d3d49" });
      this.arms(c, R);
    },
    arms(c, R) {
      limb(c, -15, -20, R.lx - 5, R.ly - 1, -4, 3.6, "#4b4b55");
      limb(c, 15, -20, R.rx + 5, R.ry - 1, 4, 3.6, "#4b4b55");
    },
  },
  // Qwen: a bear cub in a hoodie.
  qwen: {
    name: "Momo", what: "a bear cub in a hoodie", gait: "waddle", arm: "#4a45c4", hand: "#6f5a4c",
    body(c, R, T) {
      torso(c, T, 25, 23, 11);
      box(c, -7, -9, 14, 6.4, 3, T.d);
    },
    head(c, R, T) {
      for (const s of [-1, 1]) {
        ell(c, s * 9.6, -9.6 - (R.sig ? abs(sin(R.sig * PI * 4)) * 3 : 0), 4.8, 4.8, "#6f5a4c");
        ell(c, s * 9.6, -9.6, 2.4, 2.4, "#d9a58b");
      }
      ell(c, 0, 0, 14, 12.4, "#8a7060");
      ell(c, 0, 4.6, 6.6, 5, "#f0dccb");
      face(c, R, { y: -1.4, gap: 6 });
      ell(c, 0, 2.2, 2.2, 1.5, INK);
      void T;
    },
  },
  // Crush: a jelly heart that beats faster under load.
  crush: {
    name: "Thump", what: "a jelly heart", gait: "hop", arm: "#a32bb8", hand: "#ffd3f6", solo: true,
    body(c, R, T) {
      const beat = 1 + max(0, sin(R.t * (R.busy ? 7 : 3))) ** 6 * 0.09 + (R.sig ? sin(R.sig * PI) * 0.22 : 0);
      c.save();
      c.scale(beat, beat);
      c.beginPath();
      c.moveTo(0, 0);
      c.bezierCurveTo(-26, -15, -19, -40, 0, -29);
      c.bezierCurveTo(19, -40, 26, -15, 0, 0);
      c.fillStyle = T.c;
      c.fill();
      c.globalAlpha *= 0.4;
      ell(c, -8.6, -26, 4, 2.6, "#fff", -0.6);
      c.globalAlpha = R.alpha;
      face(c, R, { y: -19, gap: 5.4, size: 2.4 });
      c.restore();
      limb(c, -14, -15, R.lx - 5, R.ly, -3, 3.4, T.d);
      limb(c, 14, -15, R.rx + 5, R.ry, 3, 3.4, T.d);
    },
  },
  // Kiro: a toadstool; its spots glow while it works.
  kiro: {
    name: "Spore", what: "a glowing toadstool", gait: "hop", arm: "#e6d9f7", hand: "#ffffff",
    body(c) {
      box(c, -9, -20, 18, 20, 8, "#f3ebff");
    },
    head(c, R, T) {
      box(c, -9.4, -4, 18.8, 14, 7, "#f3ebff");
      face(c, R, { y: 2.4, gap: 4.4 });
      const s = 1 + (R.sig ? sin(R.sig * PI) * 0.3 : sin(R.t * 2) * 0.02);
      c.beginPath();
      c.moveTo(-17 * s, -3);
      c.bezierCurveTo(-17 * s, -22 * s, 17 * s, -22 * s, 17 * s, -3);
      c.quadraticCurveTo(0, 1.4, -17 * s, -3);
      c.fillStyle = T.c;
      c.fill();
      const glow = R.busy ? 0.6 + 0.4 * sin(R.t * 5) : 0.75;
      c.globalAlpha *= glow;
      ell(c, -8, -8, 3, 2.3, "#ffe9a8");
      ell(c, 2, -13, 3.6, 2.6, "#ffe9a8");
      ell(c, 10, -7, 2.5, 2, "#ffe9a8");
      c.globalAlpha = R.alpha;
    },
  },
  // Droid: balances on one wheel and is quietly proud of it.
  droid: {
    name: "Axle", what: "a one-wheeled robot", gait: "roll", arm: "#8d949e", hand: "#ffd0a8",
    back(c, R) {
      if (R.seated) return;
      c.save();
      c.translate(0, 2);
      c.rotate(R.phase * 1.6);
      ell(c, 0, 0, 6.8, 6.8, "#33363d");
      ell(c, 0, 0, 3.6, 3.6, "#aab1bb");
      for (let i = 0; i < 3; i++) stroke(c, 1.2, "#33363d", () => {
        const a = (i / 3) * PI;
        c.moveTo(cos(a) * 3.4, sin(a) * 3.4);
        c.lineTo(-cos(a) * 3.4, -sin(a) * 3.4);
      });
      c.restore();
    },
    body(c, R, T) {
      poly(c, [[-11, -23], [11, -23], [6, -3], [-6, -3]], T.c);
      poly(c, [[0, -23], [11, -23], [6, -3], [0, -3]], T.d);
      ell(c, 0, -15, 3.6, 3.6, "#fff4e2");
      ell(c, 0, -15, 2, 2, R.busy && sin(R.t * 6) > 0 ? "#ff5a3c" : "#ffb259");
    },
    head(c, R, T) {
      c.rotate(R.sig ? R.ease(R.sig) * TAU : 0);
      box(c, -13, -9, 26, 18, 9, "#eef0f3");
      box(c, -10.6, -5.6, 21.2, 11, 5.5, "#2b2e36");
      face(c, R, { gap: 5, ink: "#ffb259", mouth: false, blush: false, y: -0.2, shine: "#fff" });
      box(c, -3, -13, 6, 5, 2, T.c);
    },
  },
  // Cline: a seedling carrying its own pot around.
  cline: {
    name: "Sprig", what: "a seedling in a pot", gait: "hop", arm: "#3f9a56", hand: "#a6e3b2",
    body(c, R, T) {
      poly(c, [[-12, -17], [12, -17], [8.6, 0], [-8.6, 0]], T.c);
      box(c, -13.6, -21, 27.2, 6, 2.4, T.l);
      ell(c, 0, -20.6, 10.6, 2, "#5a3d2b");
    },
    head(c, R) {
      const grow = 1 + (R.sig ? sin(R.sig * PI) * 0.5 : 0) + (R.mood === "happy" ? 0.15 : 0) - (R.mood === "sad" || R.mood === "dead" ? 0.3 : 0);
      stroke(c, 3.4, "#3f9a56", () => {
        c.moveTo(0, 14);
        c.lineTo(0, 8);
      });
      for (const s of [-1, 1]) {
        c.save();
        c.translate(0, -9);
        c.rotate(s * (0.75 + sin(R.t * 1.9 + s) * 0.1) - R.drag * 0.4);
        ell(c, 0, -8 * grow, 4.2, 8.6 * grow, s < 0 ? "#58c274" : "#43ab60");
        c.restore();
      }
      ell(c, 0, 0, 11.6, 10.8, "#8fdba0");
      face(c, R, { y: -0.6 });
    },
  },
  // A command agent: a tin toy with a key that winds as it works.
  command: {
    name: "Tick", what: "a wind-up toy", gait: "waddle", arm: "#8a6a1c", hand: "#fff0c4",
    back(c, R, T) {
      c.save();
      c.translate(13, -12);
      c.scale(cos(R.t * (R.busy || R.walking ? 6 : 0.6) + R.sig * 20), 1);
      stroke(c, 2.4, T.dd, () => {
        c.moveTo(0, 0);
        c.lineTo(5, 0);
      });
      ell(c, 8, -3, 3.4, 3.4, T.dd);
      ell(c, 8, 3, 3.4, 3.4, T.dd);
      c.restore();
    },
    body(c, R, T) {
      torso(c, T, 24, 23, 6);
      box(c, -12, -8, 24, 3, 0, T.d);
      stroke(c, 2, "#fff8df", () => {
        c.moveTo(-4, -18);
        c.lineTo(-0.4, -15);
        c.lineTo(-4, -12);
        c.moveTo(1.6, -11.8);
        c.lineTo(5.4, -11.8);
      });
    },
    head(c, R, T) {
      ell(c, 0, 0, 13, 12, "#fff3d0");
      c.beginPath();
      c.ellipse(0, -2, 13.4, 11.4, 0, PI, TAU);
      c.fillStyle = T.c;
      c.fill();
      ell(c, 0, -13, 2.6, 2.6, T.dd);
      face(c, R, { y: 2.4 });
    },
  },
  // Unknown agents turn up with a paper bag on.
  other: {
    name: "Someone", what: "a guest with a paper bag on", gait: "walk", arm: "#6d737c", hand: "#f4d6bf",
    body(c, R, T) {
      torso(c, T);
    },
    head(c, R) {
      poly(c, [[-12, -14], [-8, -12], [-4, -15], [0, -12], [4, -15], [8, -12], [12, -14], [13, 11], [-13, 11]], "#d8b384");
      poly(c, [[5, -14], [8, -12], [12, -14], [13, 11], [6, 11]], "#c49d6d");
      face(c, R, { y: -1.6, mouth: false, blush: false });
      c.font = "700 8px system-ui, sans-serif";
      c.fillStyle = "#8a6236";
      c.textAlign = "center";
      c.fillText("?", 0, 9);
    },
  },
  // You: a person, in a hoodie, with headphones on.
  you: {
    name: "You", what: "that's you", gait: "walk", arm: "#1558b0", hand: "#f0c7a4",
    body(c, R, T) {
      torso(c, T);
      stroke(c, 1.2, "#e8f0fe", () => {
        c.moveTo(-3, -21);
        c.lineTo(-3.4, -14);
        c.moveTo(3, -21);
        c.lineTo(3.4, -14);
      });
    },
    head(c, R) {
      ell(c, 0, 0, 12.2, 12, "#f0c7a4");
      c.beginPath();
      c.moveTo(-12.6, 0);
      c.bezierCurveTo(-15, -18, 15, -19, 12.6, 0);
      c.quadraticCurveTo(9, -8, 1, -7.4);
      c.quadraticCurveTo(-8, -7, -12.6, 0);
      c.fillStyle = "#4a3428";
      c.fill();
      face(c, R, { y: 0.6 });
      stroke(c, 2.6, "#3a3f4b", () => c.arc(0, -1, 14, PI + 0.1, TAU - 0.1));
      for (const s of [-1, 1]) box(c, s * 13.4 - 2.6, -4.6, 5.2, 9.6, 2.6, "#1a73e8");
    },
  },
};

const creatureOf = (kind) => CREATURES[kind] || CREATURES.other;
export const crewName = (kind) => ({ name: creatureOf(kind).name, what: creatureOf(kind).what });

// --- the rig ---
const CHANNELS = ["lift", "lean", "sq", "hx", "hy", "ht", "lx", "ly", "rx", "ry", "gx", "gy", "drag"];
const REST = { lift: 0, lean: 0, sq: 1, hx: 0, hy: 0, ht: 0, lx: -12.5, ly: -7, rx: 12.5, ry: -7, gx: 0, gy: 0, drag: 0 };
const QUIRKS = ["look", "stretch", "sig", "hum", "sig", "look"];
const easeInOut = (k) => (k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2);

// What the current step looks like at a desk, from the tool's name.
export function actOf(step) {
  const s = (step || "").toLowerCase();
  if (/grep|search|glob|find|list|web|fetch|browse/.test(s)) return "search";
  if (/read|view|open|cat/.test(s)) return "study";
  if (/command|bash|exec|shell|terminal|test/.test(s)) return "launch";
  if (/reason|think|plan|message/.test(s)) return "ponder";
  return "type";
}

export class Puppet {
  constructor(kind, seed = Math.random()) {
    this.kind = kind;
    this.color = (KINDS[kind] || KINDS.other).color;
    this.seed = seed;
    this.t = seed * 40;
    this.scale = 1.35;
    this.pose = "sit";
    this.mood = "calm";
    this.act = null; // what a "type" pose is doing: type, study, launch, search or ponder
    this.cue = null; // a short reaction that overrides the pose: {name, until}
    this.phase = seed * 6; // the stride, advanced by distance walked, so feet never slide
    this.speed = 0;
    this.dir = 0; // -1 walks left on the screen, 1 right
    this.at = { ...REST };
    this.vel = Object.fromEntries(CHANNELS.map((k) => [k, 0]));
    this.quirk = null;
    this.nextQuirk = 3 + seed * 9;
    this.blinkAt = seed * 4;
    this.events = []; // moments the stage turns into particles
    this.glance = null; // where on the screen to look, as an offset
    this.talking = false;
    this.lead = false;
    this.dead = false;
    this.alpha = 1;
    this.beat = -1;
  }

  // React for a moment: cheer, facepalm, startle, wave or clap.
  react(name, seconds = 1.6) {
    this.cue = { name, until: this.t + seconds };
  }

  get walking() {
    return this.pose === "walk" || this.pose === "carry";
  }
  // Whether it moves enough to need the working frame rate.
  get lively() {
    return !!this.cue || !!this.quirk || this.talking || (this.pose === "type" && !this.dead);
  }

  // Where every channel wants to be right now.
  aim() {
    const t = this.t;
    const g = { ...REST };
    const seated = SEATED.has(this.pose);
    const breath = this.pose === "lounge" ? sin(t * 1.5) * 0.035 : sin(t * 2.1) * 0.014;
    g.sq = 1 + breath;
    this.hold = null;
    this.lens = false;
    this.burst = 0;
    const gait = creatureOf(this.kind).gait;
    if (this.glance) {
      g.gx = this.glance[0];
      g.gy = this.glance[1];
      g.ht = this.glance[0] * 0.03;
    }
    const cue = this.cue && this.cue.name;
    if (cue && !this.walking) return this.aimCue(g, cue, t, seated);
    switch (this.pose) {
      case "walk":
      case "carry": {
        const p = this.phase;
        g.gx = this.dir * 1.7;
        g.gy = 0.5;
        g.drag = this.dir * min(1, this.speed);
        g.lean = this.dir * 0.09;
        g.lx = -11.5 + sin(p) * 4.5;
        g.rx = 11.5 + sin(p) * 4.5;
        g.ly = -8 - max(0, sin(p)) * 3;
        g.ry = -8 - max(0, -sin(p)) * 3;
        if (gait === "bounce" || gait === "walk") g.lift = -abs(sin(p)) * (gait === "bounce" ? 4.4 : 2.4);
        if (gait === "hop") {
          const h = abs(sin(p * 0.7));
          g.lift = this.kind === "gemini" ? 0 : -h * 8;
          g.sq = 0.9 + h * 0.2;
        }
        if (gait === "waddle") {
          g.lean = sin(p) * 0.15;
          g.lift = -abs(sin(p)) * 1.8;
          g.lx = -15;
          g.rx = 15;
        }
        if (gait === "glide") {
          g.lean = this.dir * 0.24;
          g.lift = -6 + sin(t * 2.6) * 2;
          g.lx = -11 - this.dir * 4;
          g.rx = 11 - this.dir * 4;
        }
        if (gait === "roll") g.lean = this.dir * 0.2 + sin(t * 5) * 0.03;
        if (gait === "prowl") g.lift = -abs(sin(p)) * 1.2;
        if (gait === "scuttle") g.lift = -abs(sin(p * 2)) * 1.4;
        if (this.pose === "carry") {
          this.hold = "note";
          Object.assign(g, { lx: -7, ly: -15, rx: 7, ry: -15 });
        }
        break;
      }
      case "sip": {
        const k = (t % 5.4) / 5.4;
        const up = k > 0.42 && k < 0.72 ? 1 : 0;
        this.hold = "mug";
        Object.assign(g, { rx: 11 - up * 6, ry: -11 - up * 14, ht: up * -0.14 });
        if (!this.talking && up) g.gy = -1;
        break;
      }
      case "type":
        this.aimWork(g, t);
        break;
      case "chill":
        Object.assign(g, { lx: -14, ly: -29, rx: 14, ry: -29, lean: -0.07 + sin(t * 0.8) * 0.035, hy: 1 });
        break;
      case "read":
        this.hold = this.lead ? "lens" : "paper";
        Object.assign(g, { lx: -7, ly: -15, rx: 8, ry: -16, gy: 1.3, ht: 0.05 });
        if (!this.glance) g.gx = sin(t * 2.2) * 1.5;
        break;
      case "inspect": {
        this.hold = "lens";
        this.lens = true;
        Object.assign(g, { rx: 6 + sin(t * 1.4) * 5, ry: -25 + cos(t * 1.9) * 3, lx: -11, ly: -10, lean: 0.12, gx: sin(t * 1.4) * 1.6, gy: 1, hx: sin(t * 1.4) * 1.5 });
        break;
      }
      case "lounge":
        Object.assign(g, { lean: -0.2 + sin(t * 1.5) * 0.012, lx: -7, ly: -8, rx: 7, ry: -8, ht: -0.12, hy: 2, gx: 0, gy: 0 });
        break;
      case "sit":
        Object.assign(g, { lx: -7, ly: -7, rx: 7, ry: -7 });
        if (this.mood === "sad" || this.mood === "dead") Object.assign(g, { hy: 4, ht: 0.12, lean: 0.06, gy: 1.6 });
        break;
      default:
    }
    if (gait === "glide" && !seated && !this.walking) g.lift = -5 + sin(t * 1.9) * 2.2;
    if (gait === "glide" && seated && !this.dead) g.lift = -2 + sin(t * 1.6) * 1.3;
    const q = this.quirk;
    if (q) {
      const k = (t - q.start) / q.length;
      if (q.name === "look") Object.assign(g, { gx: k < 0.5 ? -2 : 2, ht: k < 0.5 ? -0.08 : 0.08 });
      if (q.name === "stretch") Object.assign(g, { lx: -13, ly: -38, rx: 13, ry: -38, sq: 1.07, ht: 0.12, lean: sin(k * TAU) * 0.08 });
      if (q.name === "hum") Object.assign(g, { ht: sin(t * 5) * 0.12, hx: sin(t * 5) * 1.6 });
      if (q.name === "sig" && this.kind === "agy") g.lift = -14 * sin(k * PI);
    }
    return g;
  }

  // At the desk, each kind of step has its own business.
  aimWork(g, t) {
    const wave = sin(t * 0.9) + sin(t * 0.53 + this.seed * 9);
    const burst = wave > -0.7 ? 1 : 0; // typing comes in bursts, with a look up in between
    const act = this.act || "type";
    if (act === "study") {
      this.hold = "book";
      Object.assign(g, { lx: -8.5, ly: -13, rx: 8.5, ry: -13, gx: sin(t * 2.4) * 1.8, gy: 1.6, hy: 1, ht: sin(t * 0.6) * 0.05 });
      this.pulse(t, 4.2, "page");
    } else if (act === "search") {
      this.hold = "lens";
      this.lens = true;
      Object.assign(g, { rx: 7 + sin(t * 1.7) * 6, ry: -22 + cos(t * 2.3) * 4, lx: -8, ly: -8, gx: sin(t * 1.7) * 2, gy: 0.8, hx: sin(t * 1.7) * 2, lean: 0.06 });
    } else if (act === "launch") {
      const k = (t % 4.6) / 4.6;
      if (k < 0.14) Object.assign(g, { rx: 12, ry: -36, sq: 1.05, gy: -1 });
      else if (k < 0.26) Object.assign(g, { rx: 6, ry: -5, sq: 0.92, hy: 2, gy: 2 });
      else Object.assign(g, { lx: 5, ly: -12, rx: -5, ry: -13, gy: 1.4, ht: sin(t * 1.8) * 0.05, lean: -0.03 });
      if (k > 0.16) this.pulse(t, 4.6, "launch");
    } else if (act === "ponder") {
      Object.assign(g, { rx: 4, ry: -22, lx: -7, ly: -10, gx: 1.6, gy: -1.8, ht: 0.12 + sin(t * 0.9) * 0.04 });
      this.pulse(t, 1.3, "thought");
    } else {
      this.burst = burst;
      if (burst) {
        const v = 12.5 + this.seed * 3;
        Object.assign(g, {
          lx: -6.5 + sin(t * 5.1) * 1.6, ly: -5.6 - max(0, sin(t * v)) * 4.4,
          rx: 6.5 + sin(t * 4.3) * 1.6, ry: -5.6 - max(0, sin(t * v + 2.4)) * 4.4,
          hy: max(0, sin(t * v * 0.5)) * 0.9, gx: sin(t * 2.7) * 1.5, gy: 1.7, lean: sin(t * 1.4) * 0.03,
        });
        this.pulse(t, 0.55, "key");
      } else Object.assign(g, { lx: -7, ly: -6, rx: 5, ry: -20, gx: -1.4, gy: -1.6, ht: -0.1 });
    }
  }

  aimCue(g, cue, t, seated) {
    if (cue === "cheer") {
      const j = abs(sin(t * 7.4));
      Object.assign(g, { lift: -j * (seated ? 6 : 12), sq: 0.93 + j * 0.13, lx: -15 + sin(t * 15) * 2, ly: -39, rx: 15 + sin(t * 15 + 2) * 2, ry: -39, gy: -1 });
    } else if (cue === "clap") {
      const k = abs(sin(t * 10)) * 5;
      Object.assign(g, { lx: -1.6 - k, ly: -20, rx: 1.6 + k, ry: -20, lift: -abs(sin(t * 5)) * 1.6 });
    } else if (cue === "wave") Object.assign(g, { rx: 16 + sin(t * 13) * 4, ry: -36, ht: 0.12, lift: -1 });
    else if (cue === "startle") Object.assign(g, { lift: -8, sq: 1.1, lx: -16, ly: -26, rx: 16, ry: -26 });
    else if (cue === "facepalm") Object.assign(g, { rx: 2.4, ry: -31, lx: -8, ly: -7, hy: 4, ht: 0.18 + sin(t * 9) * 0.03, lean: 0.08, gy: 2 });
    else if (cue === "point") Object.assign(g, { rx: 20, ry: -24, ht: 0.08, lean: 0.08, gx: 2 });
    else if (cue === "throw") {
      const k = this.cue.until - t;
      Object.assign(g, k > 0.45 ? { rx: 8, ry: -38, lean: -0.14 } : { rx: 21, ry: -20, lean: 0.16, gx: 2 });
    }
    return g;
  }

  // Report a moment once each `every` seconds.
  pulse(t, every, name) {
    const n = Math.floor(t / every);
    if (n !== this.beat) {
      if (this.beat >= 0) this.events.push(name);
      this.beat = n;
    }
  }

  step(dt) {
    this.t += dt;
    const t = this.t;
    if (this.cue && t > this.cue.until) this.cue = null;
    if (this.quirk && t > this.quirk.start + this.quirk.length) this.quirk = null;
    const calm = ["sit", "chill", "stand", "sip"].includes(this.pose) && !this.dead && this.mood !== "sleep" && this.mood !== "sad";
    if (calm && !this.quirk && !this.cue && t > this.nextQuirk) {
      const name = QUIRKS[Math.floor(Math.random() * QUIRKS.length)];
      if (!(this.pose === "sip" && name === "stretch")) {
        this.quirk = { name, start: t, length: { look: 1.6, stretch: 1.8, hum: 2.6, sig: 1.5 }[name] };
        if (name === "hum") this.events.push("note");
      }
      this.nextQuirk = t + 6 + Math.random() * 10;
    }
    if (!calm) this.quirk = null;
    const goal = this.aim();
    // A spring a little short of critical damping, so movements settle with a small overshoot.
    const steps = Math.ceil(dt / 0.017);
    const h = dt / steps;
    for (const k of CHANNELS) {
      let p = this.at[k];
      let v = this.vel[k];
      const hand = k === "lx" || k === "ly" || k === "rx" || k === "ry";
      const w = this.walking || hand ? 27 : 16;
      for (let i = 0; i < steps; i++) {
        v += ((goal[k] - p) * w * w - v * w * 1.45) * h;
        p += v * h;
      }
      this.at[k] = p;
      this.vel[k] = v;
    }
    if (t > this.blinkAt + 0.16) this.blinkAt = t + 1.8 + Math.random() * 4;
  }

  // Put it in its pose at once, for a still picture.
  settle() {
    this.at = this.aim();
    this.quirk = null;
  }

  draw(c, x, y) {
    const K = creatureOf(this.kind);
    const T = tint(this.dead ? mix(this.color, "#8b8e95", 0.72) : this.color);
    const a = this.at;
    const seated = SEATED.has(this.pose);
    const q = this.quirk;
    const sig = q && q.name === "sig" ? min(1, (this.t - q.start) / q.length) : 0;
    const R = {
      t: this.t, mood: this.cue ? { cheer: "happy", clap: "happy", wave: "happy", facepalm: "sad", startle: "hopeful" }[this.cue.name] || this.mood : this.mood,
      gx: a.gx, gy: a.gy, hy: a.hy, lean: a.lean, lx: a.lx, ly: a.ly, rx: a.rx, ry: a.ry, drag: a.drag,
      open: this.t > this.blinkAt ? 0.1 : 1, talk: this.talking ? max(0, sin(this.t * 11) * sin(this.t * 2.3 + this.seed * 6)) : 0,
      lens: this.lens, act: this.cue ? this.cue.name : this.pose === "type" ? this.act || "type" : null, burst: this.burst, busy: this.pose === "type" && !this.dead,
      sig, ease: easeInOut, seated, walking: this.walking, speed: this.walking ? min(1.4, this.speed) : 0, phase: this.phase, lead: this.lead, dead: this.dead, alpha: this.alpha,
    };
    c.save();
    c.translate(x, y);
    c.scale(this.scale, this.scale);
    c.globalAlpha = this.alpha;
    // The shadow shrinks as it leaves the floor.
    const high = 1 + min(0, a.lift) / 46;
    c.globalAlpha = this.alpha * 0.2 * high;
    ell(c, 0, 0, 14 * high, 5.2 * high, "#000");
    if (this.ring) {
      c.globalAlpha = this.alpha * 0.9;
      stroke(c, 1.8, this.ring, () => c.ellipse(0, 0, 18, 7, 0, 0, TAU));
    }
    c.globalAlpha = this.alpha;
    const legs = !seated && !["glide", "roll", "scuttle"].includes(K.gait) && this.kind !== "gemini";
    const hip = seated ? 0 : legs ? -8 : K.gait === "roll" ? -7 : K.gait === "scuttle" ? -7 : 0;
    if (legs) {
      const p = this.phase;
      for (const s of [-1, 1]) {
        const swing = this.walking ? sin(p + (s > 0 ? PI : 0)) : 0;
        const lift = this.walking ? max(0, cos(p + (s > 0 ? PI : 0))) * 4.6 : 0;
        const air = K.gait === "hop" || this.cue ? a.lift * 0.75 : 0;
        const fx = s * 5 + swing * 5 * (this.dir || 0.4);
        const fy = -1.4 - lift + air;
        limb(c, s * 4.4, hip + a.lift + 1, fx, fy - 1, s * 0.8, 4.4, T.dd);
        ell(c, fx + this.dir * 1.2, fy, 3.9, 2.2, K.gait === "waddle" ? "#f29a2e" : INK);
      }
    }
    c.translate(0, hip + a.lift);
    c.rotate(a.lean + (sig && this.kind === "agy" ? easeInOut(sig) * TAU : 0));
    c.scale(1 / Math.sqrt(max(0.2, a.sq)), a.sq);
    if (K.back) K.back(c, R, T);
    K.body(c, R, T);
    const hold = this.hold;
    const front = hold || ["cheer", "facepalm", "wave", "clap", "throw"].includes(R.act) || a.ry < -14;
    if (!K.solo && !front) this.arms(c, R, K);
    if (K.head) {
      c.save();
      c.translate(a.hx, -34 + a.hy);
      c.rotate(a.ht);
      K.head(c, R, T);
      if (this.mood === "sleep" && this.pose === "lounge") this.nightcap(c, T);
      c.restore();
    }
    if (K.front) K.front(c, R, T);
    if (hold) this.prop(c, hold, a);
    if (!K.solo && front) this.arms(c, R, K);
    c.restore();
  }

  arms(c, R, K) {
    const color = this.dead ? "#7d8087" : K.arm;
    for (const s of [-1, 1]) {
      const x = s < 0 ? R.lx : R.rx;
      const y = s < 0 ? R.ly : R.ry;
      const reach = Math.hypot(x - s * 10, y + 17);
      limb(c, s * 10, -17, x, y, s * max(0, 13 - reach) * 0.7 + s * 1.4, 4.2, color);
      if (K.claws) {
        c.beginPath();
        c.arc(x, y - 1.4, 5, -PI / 2 + 0.5, PI * 1.5 - 0.5);
        c.lineTo(x, y - 1.4);
        c.closePath();
        c.fillStyle = K.hand;
        c.fill();
      } else ell(c, x, y, 3, 3, K.hand);
    }
  }

  prop(c, hold, a) {
    const mx = (a.lx + a.rx) / 2;
    const my = (a.ly + a.ry) / 2;
    if (hold === "mug") {
      box(c, a.rx - 3.6, a.ry - 6, 7.2, 8, 1.8, "#fff");
      box(c, a.rx - 3.6, a.ry - 3, 7.2, 2.4, 0, this.color);
      stroke(c, 1.3, "#d5d9df", () => c.arc(a.rx + 4.2, a.ry - 2, 2.1, -1.4, 1.4));
    } else if (hold === "book") {
      const flip = (this.t % 4.2) / 4.2;
      const cover = shade(this.color, -0.5);
      for (const k of [-1, 1]) {
        poly(c, [[mx, my - 8.6], [mx + k * 11, my - 11.6], [mx + k * 11, my + 1], [mx, my + 4]], "#fffaf0");
        poly(c, [[mx, my - 6.4], [mx + k * 12, my - 9.4], [mx + k * 12, my + 3.4], [mx, my + 6.4]], k < 0 ? cover : shade(this.color, -0.38));
        poly(c, [[mx + k * 3.4, my - 3.4], [mx + k * 9, my - 5], [mx + k * 9, my - 3.2], [mx + k * 3.4, my - 1.6]], "#ffd566");
      }
      if (flip < 0.12) poly(c, [[mx, my - 9], [mx + cos(flip * 26) * 10, my - 15], [mx + cos(flip * 26) * 10, my - 6], [mx, my - 4]], "#fff");
    } else if (hold === "note" || hold === "paper") {
      box(c, mx - 7.5, my - 9, 15, 12, 1.6, hold === "note" ? "#fff3b0" : "#fff");
      for (let i = 0; i < 3; i++) box(c, mx - 5, my - 6.6 + i * 2.8, i === 1 ? 7 : 10, 1.1, 0.5, "#b7bcc4");
    } else if (hold === "lens") {
      const x = a.rx;
      const y = a.ry - 7;
      stroke(c, 2.6, "#8a5a2b", () => {
        c.moveTo(x, a.ry + 1);
        c.lineTo(x, y + 5);
      });
      c.globalAlpha *= 0.45;
      ell(c, x, y, 6.2, 6.2, "#bfe6ff");
      c.globalAlpha = this.alpha;
      stroke(c, 1.9, "#4b5160", () => c.arc(x, y, 6.2, 0, TAU));
      stroke(c, 1.2, "#fff", () => c.arc(x, y, 4, 3.5, 4.5));
    }
  }

  nightcap(c, T) {
    c.beginPath();
    c.moveTo(-12, -7);
    c.quadraticCurveTo(-6, -24, 15, -16 + sin(this.t * 1.5) * 1.5);
    c.quadraticCurveTo(8, -13, 11, -6);
    c.closePath();
    c.fillStyle = T.ll;
    c.fill();
    box(c, -13, -9.6, 25, 4.6, 2.3, "#fff");
    ell(c, 16, -15 + sin(this.t * 1.5) * 1.5, 2.8, 2.8, "#fff");
  }
}

// A still portrait of an agent's creature, drawn once and reused as an image.
const portraits = new Map();
export function portrait(kind, { lead = false } = {}) {
  const key = `${kind}${lead ? ":lead" : ""}`;
  if (!portraits.has(key)) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 112;
    const c = canvas.getContext("2d");
    const p = new Puppet(kind, 0.3);
    Object.assign(p, { mood: "neutral", pose: "sit", scale: 2.15, lead, blinkAt: 1e9 });
    p.settle();
    const solo = creatureOf(kind).solo;
    p.draw(c, 56, solo ? 100 : 118);
    portraits.set(key, canvas.toDataURL());
  }
  return portraits.get(key);
}
export { CLAUDE_COLOR, ell, box, poly, stroke, star, limb, face };
