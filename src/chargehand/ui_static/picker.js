// The model and thinking level an agent runs with, picked in its popup (UI-PLAN §5.8).
//
// The snapshot's `models` lists, per agent, the configured model and effort, the pick and
// what it can pick from. agy lists its models; a model whose id ends in a level, such as
// gemini-4-hydrogen-high, shows as the model "Gemini 4 Hydrogen" with "High" as its
// thinking level. Other kinds take a typed name, with known aliases as suggestions, and
// their own effort values. A pick applies to the agent's next runs, not running ones.

import { h } from "./dom.js";
import { icon } from "./icons.js";

const LEVEL_NAMES = { "": "Default", none: "None", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max" };

async function post(path, body) {
  const reply = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!reply.ok) throw new Error((await reply.text()).trim() || reply.statusText);
  return reply.json();
}

function choice(label, options, value, onchange) {
  const select = h("select", { "aria-label": label, onchange: () => onchange(select.value) }, ...options.map(([v, text]) => h("option", { value: v, text, selected: v === value })));
  return h("label", { class: "field" }, h("span", { text: label }), h("span", { class: "select" }, select));
}

// The family and level a model id belongs to, among the agent's families.
function locate(families, model) {
  for (const family of families) {
    const found = family.levels.find((l) => l.id === model);
    if (found) return { family, level: found.level };
  }
  return { family: null, level: "" };
}

// The picker's nodes for one agent. `say(words, ok)` reports the outcome.
export function modelSection(offer, say) {
  if (!offer || offer.kind === "command") return [];
  const using = offer.using || {};
  const nodes = [h("div", { class: "pop-section", text: "Model" })];
  const apply = async (model, effort) => {
    try {
      await post("/api/picks", { agent: offer.agent, model, effort });
      say(model || effort ? `${offer.agent} will use ${model || "its model"}${effort ? ` at ${LEVEL_NAMES[effort] || effort}` : ""} on its next runs` : `${offer.agent} is back to chargehand.toml's model`, true);
    } catch (e) {
      say(`Couldn't pick it: ${e.message}`, false);
    }
  };

  const box = h("div", { class: "picker" });
  if (offer.lists) {
    const families = offer.families || [];
    const here = locate(families, using.model);
    if (families.length) {
      const family = here.family;
      const options = [...(family ? [] : [["", using.model ? `${using.model} (not listed)` : "Its default"]]), ...families.map((f) => [f.id, f.name])];
      box.append(choice("Model", options, family ? family.id : "", (id) => {
        const next = families.find((f) => f.id === id);
        if (!next) return apply("", "");
        // Keep the level it had, else High, else its last one.
        const same = next.levels.find((l) => l.level === here.level) || next.levels.find((l) => l.level === "high") || next.levels[next.levels.length - 1];
        apply(same.id, "");
      }));
      if (family && (family.levels.length > 1 || family.levels[0].level)) {
        // The level is part of the model's id: picking one picks that id.
        box.append(choice("Thinking", family.levels.map((l) => [l.id, LEVEL_NAMES[l.level] || l.level]), using.model, (id) => apply(id, "")));
      } else if (offer.efforts.length) {
        box.append(choice("Thinking", [["", "Default"], ...offer.efforts.map((e) => [e, LEVEL_NAMES[e] || e])], using.effort || "", (e) => apply(using.model, e)));
      }
    } else {
      box.append(h("p", { class: "pop-note", text: `No list yet. Ask ${offer.kind} which models your account has.` }));
    }
    const refresh = h("button", { class: "tonal-btn", type: "button" }, icon("sync", 18), families.length ? "Refresh the list" : "Get its models");
    refresh.addEventListener("click", async () => {
      refresh.disabled = true;
      refresh.lastChild.textContent = "Asking…";
      try {
        const found = await post("/api/models", { agent: offer.agent });
        say(`${offer.agent} offers ${found.models.length} model${found.models.length === 1 ? "" : "s"}`, true);
      } catch (e) {
        say(`Couldn't list its models: ${e.message}`, false);
        refresh.disabled = false;
        refresh.lastChild.textContent = "Try again";
      }
    });
    nodes.push(box, h("div", { class: "pop-actions" }, refresh));
  } else {
    const list = `models-${offer.agent}`;
    const input = h("input", { type: "text", list, value: using.model || "", placeholder: "its default model", spellcheck: "false", autocomplete: "off", "aria-label": "Model" });
    const save = () => input.value.trim() !== (using.model || "") && apply(input.value.trim(), using.effort || "");
    input.addEventListener("keydown", (e) => e.key === "Enter" && save());
    input.addEventListener("change", save);
    box.append(h("label", { class: "field" }, h("span", { text: "Model" }), input), h("datalist", { id: list }, ...offer.suggested.map((m) => h("option", { value: m }))));
    if (offer.efforts.length) {
      box.append(choice("Thinking", [["", "Default"], ...offer.efforts.map((e) => [e, LEVEL_NAMES[e] || e])], using.effort || "", (e) => apply(input.value.trim(), e)));
    }
    nodes.push(box);
  }
  const configured = offer.configured || {};
  const base = [configured.model || "its default model", configured.effort].filter(Boolean).join(" · ");
  nodes.push(h("p", { class: "pop-note", text: offer.pick ? `Picked here; chargehand.toml says ${base}. New runs only.` : `From chargehand.toml. A pick applies to new runs.` }));
  if (offer.pick) {
    nodes.push(h("div", { class: "pop-actions" }, h("button", { class: "tonal-btn", type: "button", onclick: () => apply("", "") }, icon("undo", 18), "Use chargehand.toml's")));
  }
  return nodes;
}
