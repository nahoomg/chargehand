// The people in the office: one small figure with a face, arms and legs.
import { KINDS, sparkInto } from "./icons.js";
import { el, text, shade, palette } from "./svg.js";

// A small figure with a face, arms and legs. `mood` picks the eyes and mouth, `look` nudges
// the pupils, and `pose` the limbs: stand, walk, carry, sip, sit, type, chill, read, lounge.
export const SEATED = new Set(["sit", "type", "chill", "read", "lounge"]);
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
