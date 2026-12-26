// The stage: everything that moves is drawn here, on one canvas over the static SVG room.
// An SVG animation makes the browser repaint the board on every frame; one canvas doesn't,
// and it draws only as often as what's happening needs (see rate()).
import { ell, box, poly, stroke, star } from "./crew.js";
import { shade } from "./svg.js";

const { sin, cos, abs, min, max, PI, hypot } = Math;
const TAU = PI * 2;

// Frames a second: someone walks or an effect plays, someone works, everyone rests.
export const RATE = { move: 30, work: 20, rest: 10 };
const SLOW_MS = 7; // a frame that takes longer to draw than this lowers the rates
const MAX_BITS = 140; // particles alive at once
const GLYPHS = ["{ }", ";", "</>", "=>", "01", "( )", "+=", "#"];

export class Stage {
  constructor(svg, scene) {
    this.scene = scene;
    this.svg = svg;
    const doc = svg.ownerDocument;
    this.win = doc.defaultView;
    this.canvas = doc.createElement("canvas");
    this.canvas.className = "crew";
    this.canvas.setAttribute("aria-hidden", "true");
    svg.after(this.canvas);
    this.c = this.canvas.getContext("2d");
    this.size = null;
    this.masks = []; // furniture that hides whoever is behind it
    this.props = []; // small moving things that belong to the room: leaves, steam, scanners
    this.scans = []; // desks whose gates run
    this.shows = []; // effects that play once: planes, the drone, emotes
    this.bits = []; // particles
    this.pointer = null;
    this.timer = 0;
    this.raf = 0;
    this.last = 0;
    this.cost = 0; // a running average of the time a frame takes to draw, in ms
    this.onScreen = true;
    new this.win.ResizeObserver(() => this.resize()).observe(svg);
    new this.win.IntersectionObserver((e) => {
      this.onScreen = e[e.length - 1].isIntersecting;
      if (this.onScreen) this.wake();
    }).observe(svg);
    svg.addEventListener("pointermove", (e) => {
      this.pointer = { x: e.offsetX, y: e.offsetY, at: performance.now() };
    });
    svg.addEventListener("pointerleave", () => (this.pointer = null));
    this.resize();
  }

  resize() {
    const w = this.svg.clientWidth || this.svg.getBoundingClientRect().width;
    const h = this.svg.clientHeight || this.svg.getBoundingClientRect().height;
    if (!w || !h) return;
    const ratio = min(2, this.win.devicePixelRatio || 1);
    this.size = { w, h, ratio };
    this.crop = null;
    this.wake();
  }
  // Cover the room only, not the empty board around it: the browser composites the whole
  // canvas on every frame, so a smaller one is cheaper. While the view pans or zooms, the
  // canvas covers everything, so it isn't resized on each frame.
  fitCanvas(k, x, y, t) {
    const { w, h, ratio } = this.size;
    const lens = `${k.toFixed(4)} ${x.toFixed(1)} ${y.toFixed(1)}`;
    if (lens !== this.lensKey) {
      this.lensKey = lens;
      this.steadyFrom = t;
    }
    let want = [0, 0, w, h];
    const room = t - this.steadyFrom > 0.6 && this.scene.bounds();
    if (room) {
      const x0 = max(0, Math.floor(room[0] * k + x));
      const y0 = max(0, Math.floor(room[1] * k + y));
      want = [x0, y0, max(1, min(w, Math.ceil(room[2] * k + x)) - x0), max(1, min(h, Math.ceil(room[3] * k + y)) - y0)];
    }
    if (this.crop && want.every((n, i) => n === this.crop[i])) return;
    this.crop = want;
    const [cx, cy, cw, ch] = want;
    this.canvas.width = Math.round(cw * ratio);
    this.canvas.height = Math.round(ch * ratio);
    Object.assign(this.canvas.style, { left: `${cx}px`, top: `${cy}px`, width: `${cw}px`, height: `${ch}px` });
  }

  // --- the frame governor ---
  get playing() {
    return this.scene.motion && this.onScreen && !this.win.document.hidden;
  }
  rate() {
    const slow = this.cost > SLOW_MS ? 0.5 : 1;
    if (this.scene.moving || this.shows.length || this.bits.some((b) => !b.soft)) return RATE.move * slow;
    if (this.scene.cat.route.length) return RATE.work * slow;
    for (const f of this.scene.figures()) if (f.puppet.lively && !f.minor) return RATE.work * slow;
    return RATE.rest * slow;
  }
  // Draw soon: at once after a change, then at the rate the room needs.
  wake() {
    if (this.raf) return;
    this.win.clearTimeout(this.timer);
    this.timer = 0;
    this.raf = this.win.requestAnimationFrame((t) => this.frame(t));
  }
  frame(t) {
    this.raf = 0;
    if (!this.size || !this.scene.layout || !this.scene.viewBox) return;
    const start = performance.now();
    const dt = this.last ? min(0.5, (t - this.last) / 1000) : 0.03;
    this.last = t;
    if (this.playing) {
      this.scene.advance(dt);
      this.step(min(0.12, dt), t);
    } else {
      this.shows.length = this.bits.length = 0;
      if (!this.scene.cat.pos) this.scene.cat.advance(0, this.scene);
      for (const f of this.scene.figures()) f.puppet.settle();
    }
    this.draw(t);
    this.cost += (performance.now() - start - this.cost) * 0.05;
    if (!this.playing) {
      this.last = 0;
      return;
    }
    // Wait out most of the gap on a timer, so the page isn't woken for frames it won't draw.
    const gap = 1000 / this.rate() - (performance.now() - start) - 9;
    if (gap < 4) this.wake();
    else if (!this.raf) this.timer = this.win.setTimeout(() => this.wake(), gap);
  }

  step(dt, now) {
    const looks = this.pointer && now - this.pointer.at < 5000 ? this.toWorld(this.pointer) : null;
    for (const f of this.scene.figures()) {
      const p = f.puppet;
      p.glance = null;
      if (looks && !p.walking && p.pose !== "type" && p.mood !== "sleep") {
        const dx = looks[0] - f.x;
        const dy = looks[1] - (f.y - 50);
        const d = hypot(dx, dy);
        if (d < 320) p.glance = [(dx / max(40, d)) * 2.2, (dy / max(40, d)) * 1.8];
      }
      p.step(dt);
      for (const name of p.events.splice(0)) this.moment(f, name);
      if (p.mood === "sleep" && p.pose === "lounge" && p.t - (p.snored || 0) > 1.5) {
        p.snored = p.t;
        this.bit({ x: f.x + 16, y: f.y - 66, vx: 7, vy: -13, life: 2.2, size: 8 + (p.t % 3), glyph: "z", color: "#8a93a5", soft: true });
      }
    }
    for (const b of this.bits) {
      b.age += dt;
      b.x += b.vx * dt;
      b.y += b.vy * dt;
      b.vy += (b.g || 0) * dt;
      b.turn += (b.spin || 0) * dt;
      if (b.floor !== undefined && b.y > b.floor) Object.assign(b, { y: b.floor, vx: b.vx * 0.5, vy: 0, g: 0, spin: 0 });
    }
    this.bits = this.bits.filter((b) => b.age < b.life);
    for (const s of this.shows) s.age += dt;
    const over = this.shows.filter((s) => s.age >= s.life);
    this.shows = this.shows.filter((s) => s.age < s.life);
    for (const s of over) if (s.done) s.done();
  }

  toWorld({ x, y }) {
    const m = this.lens;
    return m ? [(x - m.x) / m.k, (y - m.y) / m.k] : null;
  }

  draw() {
    const { c, size } = this;
    const v = this.scene.viewBox;
    // The same fit as the SVG's viewBox: whole, and centred.
    const k = min(size.w / v.w, size.h / v.h);
    const x = (size.w - v.w * k) / 2 - v.x * k;
    const y = (size.h - v.h * k) / 2 - v.y * k;
    this.lens = { k, x, y };
    this.fitCanvas(k, x, y, performance.now() / 1000);
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.clearRect(0, 0, this.canvas.width, this.canvas.height);
    c.setTransform(k * size.ratio, 0, 0, k * size.ratio, (x - this.crop[0]) * size.ratio, (y - this.crop[1]) * size.ratio);
    const t = performance.now() / 1000;
    const items = [...this.scene.figures(), ...this.props, ...this.scans];
    items.sort((a, b) => a.depth - b.depth);
    // Far to near. Furniture is already in the SVG below, so instead of drawing it again,
    // it cuts its own shape out of whoever stands behind it.
    let m = 0;
    const drawn = [];
    const hide = (until) => {
      for (; m < this.masks.length && this.masks[m].depth < until; m++) {
        const mask = this.masks[m];
        if (!drawn.some((d) => abs(d.x - mask.x) < mask.w + 30 && d.y + 4 > mask.y0 && d.y - 96 < mask.y1)) continue;
        c.globalCompositeOperation = mask.tint ? "source-atop" : "destination-out";
        c.fillStyle = mask.tint || "#000";
        c.fill(mask.path);
        c.globalCompositeOperation = "source-over";
      }
    };
    for (const item of items) {
      hide(item.depth);
      c.save();
      if (item.puppet) item.puppet.draw(c, item.x, item.y);
      else item.draw(c, t);
      c.restore();
      drawn.push(item);
    }
    hide(Infinity);
    for (const f of this.scene.figures()) if (f.cloud) this.cloud(c, f, t);
    this.drawBits(c);
    for (const s of this.shows) {
      c.save();
      s.draw(c, s.age / s.life, s.age);
      c.restore();
    }
  }

  // --- furniture that hides people ---
  readMasks(objects) {
    this.masks = [];
    for (const g of objects.children) {
      if (/\b(chair|beanbag)\b/.test(g.getAttribute("class") || "")) continue;
      const at = /translate\(([-\d.]+),([-\d.]+)\)/.exec(g.getAttribute("transform") || "");
      const [ox, oy] = at ? [Number(at[1]), Number(at[2])] : [0, 0];
      const path = new this.win.Path2D();
      let [x0, x1, y0, y1] = [1e9, -1e9, 1e9, -1e9];
      for (const shape of g.querySelectorAll("polygon")) {
        shape.getAttribute("points").split(" ").forEach((pair, i) => {
          const [px, py] = pair.split(",").map(Number);
          const [x, y] = [px + ox, py + oy];
          if (i) path.lineTo(x, y);
          else path.moveTo(x, y);
          x0 = min(x0, x);
          x1 = max(x1, x);
          y0 = min(y0, y);
          y1 = max(y1, y);
        });
        path.closePath();
      }
      if (x1 < x0) continue;
      const glass = /glass/.test(g.getAttribute("class"));
      this.masks.push({ depth: Number(g.dataset.depth) || 0, path, x: (x0 + x1) / 2, w: (x1 - x0) / 2, y0, y1, tint: glass ? "rgba(170,205,235,0.22)" : null });
    }
    this.masks.sort((a, b) => a.depth - b.depth);
  }

  // --- particles ---
  bit(b) {
    if (this.bits.length >= MAX_BITS) this.bits.shift();
    this.bits.push({ age: 0, turn: 0, vx: 0, vy: 0, ...b });
  }
  drawBits(c) {
    for (const b of this.bits) {
      const k = b.age / b.life;
      c.globalAlpha = k < 0.15 ? k / 0.15 : k > 0.6 ? (1 - k) / 0.4 : 1;
      if (b.glyph) {
        c.font = `700 ${b.size}px ui-monospace, monospace`;
        c.textAlign = "center";
        c.fillStyle = b.color;
        c.fillText(b.glyph, b.x, b.y);
      } else if (b.star) star(c, b.x, b.y, b.size * (1 - k * 0.6), 4, 0.36, b.color, b.turn);
      else if (b.paper) {
        c.save();
        c.translate(b.x, b.y);
        c.rotate(b.turn);
        c.scale(1, abs(cos(b.turn * 1.7)) * 0.8 + 0.2);
        c.fillStyle = b.color;
        c.fillRect(-b.size, -b.size * 0.6, b.size * 2, b.size * 1.2);
        c.restore();
      } else ell(c, b.x, b.y, b.size * (1 + k * (b.grow || 0)), b.size * (1 + k * (b.grow || 0)), b.color);
    }
    c.globalAlpha = 1;
  }

  // What a puppet's own moments look like around it.
  moment(f, name) {
    const { x, y } = f;
    if (name === "key") {
      const glyph = GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
      this.bit({ x: x + 6 + Math.random() * 22, y: y - 18, vx: 3, vy: -17, life: 1.5, size: 8, glyph, color: f.color, soft: true });
    } else if (name === "launch") {
      this.show(0.5, (c, k) => {
        c.globalAlpha = 1 - k;
        stroke(c, 2.4 * (1 - k) + 0.4, f.color, () => c.ellipse(x + 10, y - 6, 8 + k * 24, 4 + k * 12, 0, 0, TAU));
      }, null);
      for (let i = 0; i < 5; i++) this.bit({ x: x + 10, y: y - 10, vx: (i - 2) * 26, vy: -60 - Math.random() * 30, g: 170, life: 0.7, size: 4, star: true, color: i % 2 ? "#fbbc04" : f.color, soft: true });
    } else if (name === "thought") this.bit({ x: x + 15, y: y - 74, vx: 5, vy: -11, life: 1.6, size: 2.4, grow: 1.2, color: "#a3abba", soft: true });
    else if (name === "note") for (let i = 0; i < 3; i++) this.bit({ x: x + 14 + i * 5, y: y - 62 - i * 9, vx: 5, vy: -13, life: 1.9, size: 11, glyph: i % 2 ? "♫" : "♪", color: f.color, soft: true });
  }
  confetti(x, y, color) {
    const colors = [color, "#fbbc04", "#ea4335", "#4285f4", "#34a853", "#f29bd4"];
    for (let i = 0; i < 34; i++) {
      const a = -PI / 2 + (Math.random() - 0.5) * 1.9;
      const v = 95 + Math.random() * 120;
      this.bit({ x, y, vx: cos(a) * v, vy: sin(a) * v, g: 210, spin: (Math.random() - 0.5) * 16, life: 1.7 + Math.random() * 0.8, size: 2.6 + Math.random() * 1.8, paper: true, color: colors[i % colors.length], floor: y + 62 });
    }
  }
  puff(x, y, color, n = 9) {
    for (let i = 0; i < n; i++) {
      const a = (i / n) * TAU;
      this.bit({ x: x + cos(a) * 8, y: y + sin(a) * 4, vx: cos(a) * 24, vy: sin(a) * 9 - 24, life: 0.9 + (i % 3) * 0.2, size: 6, grow: 1.1, color });
    }
  }
  sparkle(x, y, color) {
    for (let i = 0; i < 10; i++) {
      const a = (i / 10) * TAU;
      this.bit({ x, y, vx: cos(a) * 52, vy: sin(a) * 38 - 12, spin: 3, life: 0.8, size: 6, star: true, color: i % 2 ? color : "#fbbc04" });
    }
  }

  // --- effects that play once ---
  show(life, draw, done = null) {
    this.shows.push({ age: 0, life, draw, done });
    this.wake();
  }

  // A sign over someone's head, which pops up and follows them.
  emote(actor, sign, { color = "#1b1c1f", life = 1.6 } = {}) {
    this.show(life, (c, k) => {
      const f = this.scene.figureOf(actor);
      if (!f) return;
      const s = k < 0.18 ? k / 0.18 * 1.15 : k < 0.26 ? 1.15 - (k - 0.18) * 1.9 : k > 0.86 ? (1 - k) / 0.14 : 1;
      c.translate(f.x + 25, f.y - f.puppet.scale * 60);
      c.scale(s, s);
      poly(c, [[-9, 6], [-15, 14], [-2, 10]], "#fff");
      ell(c, 0, 0, 12.5, 11.5, "#fff");
      c.font = "800 14px system-ui, sans-serif";
      c.textAlign = "center";
      c.fillStyle = color;
      c.fillText(sign, 0, 5);
    });
  }

  // A paper plane that carries a ticket along `points`, with a loop on its longest leg.
  plane(points, color, label, done) {
    const legs = points.slice(1).map((b, i) => [points[i], b, hypot(b[0] - points[i][0], b[1] - points[i][1])]);
    const longest = legs.reduce((a, b) => (b[2] > a[2] ? b : a));
    const total = legs.reduce((n, l) => n + l[2] + 90, 0);
    const at = (k) => {
      let d = k * total;
      for (const leg of legs) {
        const len = leg[2] + 90;
        if (d > len && leg !== legs[legs.length - 1]) {
          d -= len;
          continue;
        }
        const [a, b] = leg;
        const u = min(1, d / len);
        let px = a[0] + (b[0] - a[0]) * u;
        let py = a[1] + (b[1] - a[1]) * u - sin(u * PI) * (34 + leg[2] * 0.12);
        if (leg === longest && leg[2] > 130 && u > 0.34 && u < 0.62) {
          const w = ((u - 0.34) / 0.28) * TAU;
          px += sin(w) * 26 * Math.sign(b[0] - a[0] || 1);
          py -= (1 - cos(w)) * 26;
        }
        return [px, py];
      }
      return points[points.length - 1];
    };
    this.show(max(1.1, total / 330), (c, k0) => {
      const k = k0 < 0.5 ? 2 * k0 * k0 * 0.6 + k0 * 0.4 : 1 - (2 * (1 - k0) ** 2 * 0.6 + (1 - k0) * 0.4);
      const [x, y] = at(k);
      const [nx, ny] = at(min(1, k + 0.012));
      for (let i = 1; i < 11; i++) {
        const [tx, ty] = at(max(0, k - i * 0.013));
        c.globalAlpha = 0.45 * (1 - i / 11);
        ell(c, tx, ty, 1.7, 1.7, color);
      }
      c.globalAlpha = 1;
      c.save();
      c.translate(x, y);
      c.rotate(k > 0.985 ? 0 : Math.atan2(ny - y, nx - x));
      if (nx < x) c.scale(1, -1);
      poly(c, [[17, 0], [-13, -10], [-7, 0]], "#ffffff");
      poly(c, [[17, 0], [-13, 8], [-7, 0]], "#dfe5ee");
      poly(c, [[17, 0], [-7, 0], [-9, 6]], color);
      c.restore();
      if (label) this.tag(c, x, y - 21, label, color);
    }, done);
  }
  tag(c, x, y, label, color) {
    c.font = "700 10px ui-monospace, monospace";
    const w = label.length * 6.1 + 18;
    box(c, x - w / 2, y - 8, w, 16, 8, color);
    c.textAlign = "center";
    c.fillStyle = "#fff";
    c.fillText(label, x, y + 3.6);
  }

  // Work sent back: a crumpled ball that bounces from desk to desk.
  crumple(points, color) {
    const legs = points.slice(1).map((b, i) => [points[i], b]);
    this.show(legs.length * 0.85, (c, k) => {
      const i = min(legs.length - 1, Math.floor(k * legs.length));
      const u = k * legs.length - i;
      const [a, b] = legs[i];
      const x = a[0] + (b[0] - a[0]) * u;
      const y = a[1] + (b[1] - a[1]) * u - abs(sin(u * PI * 2)) * 44 * (1.3 - u);
      c.translate(x, y);
      c.rotate(k * 14);
      star(c, 0, 0, 8.6, 7, 0.78, "#fff");
      star(c, 1, 1, 5, 5, 0.6, "#d8dde6");
      ell(c, -2, -2, 1.9, 1.9, color);
    });
  }

  // Merged work: a drone fetches the crate from the desk and sets it on the pallet.
  deliver(from, to, color, label, done) {
    const home = [to[0] + 60, to[1] - 150];
    const ease = (k) => (k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2);
    const mixAt = (a, b, k, arc) => [a[0] + (b[0] - a[0]) * ease(k), a[1] + (b[1] - a[1]) * ease(k) - sin(k * PI) * arc];
    const over = [from[0], from[1] - 74];
    const above = [to[0], to[1] - 58];
    let landed = false;
    this.show(4.4, (c, k, age) => {
      let at;
      let crate = null;
      let tilt = 0;
      if (age < 1.1) {
        at = mixAt(home, over, age / 1.1, 20);
        tilt = -0.18;
      } else if (age < 1.7) {
        const u = (age - 1.1) / 0.6;
        at = [over[0], over[1] + sin(u * PI) * 28];
        crate = u > 0.5 ? [at[0], at[1] + 30] : [from[0], from[1] - 16];
      } else if (age < 3.3) {
        at = mixAt(over, above, (age - 1.7) / 1.6, 60);
        tilt = 0.2 * sin(((age - 1.7) / 1.6) * PI);
        crate = [at[0] - tilt * 22, at[1] + 30];
      } else {
        const u = min(1, (age - 3.3) / 0.28);
        if (u < 1) crate = [to[0], above[1] + 30 + (to[1] - above[1] - 30) * u * u];
        else if (!landed) {
          landed = true;
          this.puff(to[0], to[1] + 6, "#d9c7ae", 8);
          if (done) done();
        }
        at = mixAt(above, [home[0], home[1] - 30], max(0, (age - 3.5) / 0.9), 10);
        c.globalAlpha = 1 - max(0, (age - 3.9) / 0.5);
      }
      if (crate) {
        c.save();
        c.globalAlpha = 1;
        c.translate(crate[0], crate[1]);
        poly(c, [[0, -15], [15, -8], [0, -1], [-15, -8]], "#e3c49b");
        poly(c, [[-15, -8], [0, -1], [0, 14], [-15, 7]], "#c79f70");
        poly(c, [[15, -8], [0, -1], [0, 14], [15, 7]], "#b08a5e");
        poly(c, [[-4, -13], [4, -9.4], [4, -2.6], [4, -2.8], [-4, -6]], color);
        c.restore();
        if (at && age < 3.3) stroke(c, 1, "#6b7280", () => {
          c.moveTo(at[0], at[1] + 6);
          c.lineTo(crate[0], crate[1] - 12);
        });
      }
      c.translate(at[0], at[1] + sin(age * 9) * 1.2);
      c.rotate(tilt);
      for (const s of [-1, 1]) {
        stroke(c, 2.6, "#4b5160", () => {
          c.moveTo(0, 0);
          c.lineTo(s * 19, -5);
        });
        c.save();
        c.globalAlpha *= 0.5;
        ell(c, s * 19, -8, 12 * (0.55 + 0.45 * abs(sin(age * 38 + s))), 2.3, "#9aa7bd");
        c.restore();
      }
      box(c, -12, -8, 24, 15, 7, "#f4f7fb");
      box(c, -8.6, -4.6, 17.2, 7.4, 3.7, "#1c2740");
      ell(c, -3.6, -1, 1.5, 1.9, "#8fe3ff");
      ell(c, 3.6, -1, 1.5, 1.9, "#8fe3ff");
      ell(c, 0, -9, 1.6, 1.6, sin(age * 12) > 0 ? color : shade(color, 0.5));
      if (label && age < 3.3) {
        c.rotate(-tilt);
        this.tag(c, 0, -23, label, color);
      }
    });
  }

  // A failed run's own small storm.
  cloud(c, f, t) {
    const x = f.x + sin(t * 0.8) * 3;
    const y = f.y - f.puppet.scale * 62;
    c.globalAlpha = 0.8;
    for (let i = 0; i < 4; i++) {
      const k = (t * 1.3 + i * 0.27) % 1;
      stroke(c, 1.4, "#74b4e8", () => {
        c.moveTo(x - 12 + i * 8, y + 7 + k * 20);
        c.lineTo(x - 13 + i * 8, y + 11 + k * 20);
      });
    }
    c.globalAlpha = 1;
    ell(c, x - 10, y + 1, 9, 7, "#7d8697");
    ell(c, x + 10, y + 1, 9.6, 7, "#7d8697");
    ell(c, x, y - 4, 12, 9, "#8d97a8");
    if (t % 4.2 < 0.13) poly(c, [[x + 1, y + 5], [x - 5, y + 16], [x - 0.4, y + 15], [x - 3, y + 25], [x + 6, y + 12], [x + 1.6, y + 12]], "#ffd34d");
  }
}

// --- the office cat ---
// Bit naps, sits, and wanders from one good spot to the next along the same lanes as everyone.
export class Cat {
  constructor() {
    this.pos = null;
    this.route = [];
    this.via = [];
    this.mode = "nap";
    this.until = 0;
    this.phase = 0;
    this.dir = 1;
    this.spot = 0;
    this.purr = 0;
  }
  // Move along the route; true while it walks.
  advance(dt, scene) {
    const t = performance.now() / 1000;
    const spots = scene.catSpots();
    if (!this.pos) {
      this.pos = [...spots[0].at];
      this.via = spots[0].via;
      this.until = t + 14;
    }
    if (this.route.length) {
      let step = 1.05 * dt;
      while (step > 0 && this.route.length) {
        const [tx, ty] = this.route[0];
        const d = hypot(tx - this.pos[0], ty - this.pos[1]);
        const [sx] = scene.iso(...this.pos);
        const [gx] = scene.iso(tx, ty);
        if (abs(gx - sx) > 1) this.dir = Math.sign(gx - sx);
        this.phase += min(step, d) * 9;
        if (d <= step) {
          this.pos = [tx, ty];
          this.route.shift();
          step -= d;
        } else {
          this.pos = [this.pos[0] + ((tx - this.pos[0]) * step) / d, this.pos[1] + ((ty - this.pos[1]) * step) / d];
          step = 0;
        }
      }
      if (!this.route.length) {
        this.mode = "sit";
        this.until = t + 7 + Math.random() * 6;
      }
      return true;
    }
    if (t > this.until) {
      if (this.mode === "sit" && Math.random() < 0.7) {
        this.mode = "nap";
        this.until = t + 25 + Math.random() * 35;
      } else {
        this.spot = (this.spot + 1 + Math.floor(Math.random() * (spots.length - 1))) % spots.length;
        const goal = spots[this.spot];
        this.route = scene.route(this.pos, this.via, goal);
        this.via = goal.via;
        this.mode = "walk";
      }
    }
    return false;
  }
  draw(c, x, y, t) {
    const [fur, dark, pale] = ["#f0a35c", "#d9833a", "#fff3e4"];
    c.translate(x, y);
    c.scale(this.dir * 1.15, 1.15);
    c.globalAlpha = 0.18;
    ell(c, 0, 0, 13, 4.4, "#000");
    c.globalAlpha = 1;
    const head = (hx, hy, shut) => {
      poly(c, [[hx - 6.4, hy - 2], [hx - 5.4, hy - 9.4], [hx - 0.8, hy - 5.4]], dark);
      poly(c, [[hx + 6.4, hy - 2], [hx + 5.4, hy - 9.4], [hx + 0.8, hy - 5.4]], fur);
      ell(c, hx, hy, 6.9, 5.9, fur);
      ell(c, hx + 1.4, hy + 2.2, 3.6, 2.6, pale);
      if (shut) for (const s of [-1, 1]) stroke(c, 1.1, "#3a2a1e", () => c.arc(hx + 1 + s * 2.9, hy - 0.8, 1.4, 0.2, PI - 0.2));
      else for (const s of [-1, 1]) ell(c, hx + 1 + s * 2.9, hy - 0.8, 1, 1.4, "#26331f");
      ell(c, hx + 1.4, hy + 1.1, 0.9, 0.7, "#e2787a");
    };
    if (this.mode === "nap") {
      const b = 1 + sin(t * 1.6) * 0.03;
      ell(c, 0, -5.4 * b, 12, 6.4 * b, fur);
      for (const s of [-3, 1, 5]) stroke(c, 1.5, dark, () => {
        c.moveTo(s - 3, -11);
        c.quadraticCurveTo(s - 1.6, -8.6, s - 2.4, -6.6);
      });
      stroke(c, 3.6, dark, () => {
        c.moveTo(-10, -3.4);
        c.quadraticCurveTo(-4, 1.8, 5, -1.2);
      });
      head(8, -5, true);
    } else if (this.mode === "walk") {
      const p = this.phase;
      [-7, -4, 4, 7].forEach((lx, i) => stroke(c, 2.8, i % 2 ? fur : dark, () => {
        c.moveTo(lx, -6);
        c.lineTo(lx + sin(p + i * 1.7) * 3, -0.8 - max(0, cos(p + i * 1.7)) * 1.6);
      }));
      stroke(c, 3, dark, () => {
        c.moveTo(-9, -9);
        c.quadraticCurveTo(-15, -12, -14 + sin(p * 0.4) * 2, -21);
      });
      ell(c, 0, -9 - abs(sin(p)) * 0.6, 10.6, 5, fur);
      head(10, -14 - abs(sin(p)) * 0.8, false);
    } else {
      stroke(c, 3, dark, () => {
        c.moveTo(-6, -2);
        c.quadraticCurveTo(-15, -2, -14 + sin(t * 2) * 3, -9);
      });
      ell(c, -1, -7.4, 6.4, 8, fur);
      ell(c, 2, -5.4, 3, 5, pale);
      head(1.6, -17, sin(t * 0.7) > 0.8 || this.purr > t);
    }
  }
}
