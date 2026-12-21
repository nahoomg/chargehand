// A run's worker output as a terminal, in the run's panel (UI-PLAN §5.9).
//
// It asks /api/terminal/<run> for the lines after what it has, once a second while the
// run is active and once for a finished one, and keeps one terminal per run so reopening
// the panel or a new snapshot never starts it over. It follows the end unless the reader
// scrolls up, and can grow to fill the room.

import { h } from "./dom.js";
import { icon } from "./icons.js";

const POLL_MS = 1000;
const KEEP = 4000; // lines kept on the page
const terminals = new Map(); // run id -> Terminal

// A line as text nodes, never HTML. ANSI colours come as [colour, text] spans.
function paint(line) {
  if (!line.spans) return h("div", { class: `term-line ${line.kind}`, text: line.text || " " });
  return h("div", { class: `term-line ${line.kind}` }, ...line.spans.map(([colour, text]) => (colour ? h("span", { class: `ansi-${colour}`, text }) : text)));
}

export class Terminal {
  // The run's terminal, made once and reused.
  static of(run) {
    if (!terminals.has(run)) terminals.set(run, new Terminal(run));
    return terminals.get(run);
  }

  constructor(run) {
    this.run = run;
    this.events = 0;
    this.stderr = 0;
    this.active = false;
    this.timer = null;
    this.busy = false;
    this.read = false; // a finished run's output was read to its end
    this.pinned = true; // following the end
    this.saved = 0;
    this.screen = h("div", { class: "term-screen", role: "log", "aria-live": "off", tabindex: "0" });
    this.status = h("span", { class: "term-status", text: "Connecting…" });
    this.hint = h("p", { class: "term-hint", hidden: true, text: "Command output and the agent's own words are hidden. Start the view with `chargehand ui --show-output` to see them." });
    const grow = h("button", { class: "icon-btn", type: "button", title: "Fill the room", "aria-label": "Fill the room" }, icon("popout", 18));
    grow.addEventListener("click", () => this.el.classList.toggle("big"));
    this.el = h("section", { class: "terminal", "aria-label": `Terminal of ${run}` }, h("div", { class: "term-bar" }, h("span", { class: "term-dots" }, h("i"), h("i"), h("i")), h("span", { class: "term-title", text: run }), this.status, grow), this.screen, this.hint);
    this.screen.addEventListener("scroll", () => {
      if (!this.screen.isConnected || !this.screen.clientHeight) return; // a detached screen reads 0
      this.saved = this.screen.scrollTop;
      this.pinned = this.screen.scrollHeight - this.saved - this.screen.clientHeight < 40;
    });
    this.screen.addEventListener("keydown", (e) => e.key === "Escape" && this.el.classList.remove("big"));
  }

  // Call after the panel placed `el`: it keeps its scroll place, and polls while
  // `active`. A finished run is read to its end once, then left alone.
  follow(active) {
    this.active = active;
    this.screen.scrollTop = this.pinned ? this.screen.scrollHeight : this.saved;
    if (this.timer || this.busy || (!active && this.read)) return;
    if (!active) this.read = true;
    this.tick();
  }

  stop() {
    clearTimeout(this.timer);
    this.timer = null;
  }

  async tick() {
    this.timer = null;
    if (this.busy) return;
    this.busy = true;
    try {
      let more = true;
      while (more) {
        const reply = await fetch(`/api/terminal/${encodeURIComponent(this.run)}?events=${this.events}&stderr=${this.stderr}`);
        if (!reply.ok) throw new Error(reply.status === 404 ? "no output yet" : reply.statusText);
        const got = await reply.json();
        more = got.events_next > this.events && got.lines.length > 0 && got.events_next - this.events >= 200000;
        this.events = got.events_next;
        this.stderr = got.stderr_next;
        this.hint.hidden = got.show_output;
        this.write(got.lines);
      }
      this.status.textContent = this.active ? "live" : "finished";
      this.status.classList.toggle("live", this.active);
    } catch (e) {
      this.status.textContent = e.message;
    } finally {
      this.busy = false;
    }
    if (this.active && this.el.isConnected) this.timer = setTimeout(() => this.tick(), POLL_MS);
  }

  write(lines) {
    if (!lines.length) {
      if (!this.screen.childElementCount) this.screen.replaceChildren(h("div", { class: "term-line info", "data-placeholder": "", text: this.active ? "Waiting for the worker's first step…" : "No output." }));
      return;
    }
    if (this.screen.firstChild && this.screen.firstChild.dataset.placeholder !== undefined) this.screen.replaceChildren();
    const frag = document.createDocumentFragment();
    for (const line of lines) {
      const last = frag.lastChild || this.screen.lastChild;
      if (line.join && last && last.classList.contains("say")) last.textContent += line.text;
      else frag.append(paint(line));
    }
    this.screen.append(frag);
    while (this.screen.childElementCount > KEEP) this.screen.firstChild.remove();
    if (this.pinned) this.screen.scrollTop = this.screen.scrollHeight;
  }
}
