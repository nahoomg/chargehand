// The words, icons, poses and moods the view gives each run state and lead state.

export const FINAL = new Set(["integrated", "changes_requested", "conflict", "failed", "canceled"]);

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

// What the lead's state says, such as "Reviewing calc-01-a1", from Chargehand's commands.
export function leadState(lead, { inferredTag = true } = {}) {
  let words = LEAD_WORDS[lead.state] || lead.state;
  if (lead.run) words += ` ${lead.run}`;
  else if (lead.ticket) words += ` ${lead.ticket}`;
  return inferredTag && lead.inferred ? `${words} (inferred)` : words;
}

// What the lead is doing right now: the phrase its Claude Code session last reported,
// such as "Running make check", while it is fresh, else its state (UI-PLAN §2.4).
export function leadDoing(lead, options) {
  return lead.activity || leadState(lead, options);
}


// How the lead looks while in each state.
export const LEAD_MOOD = {
  planning: "thinking",
  dispatching: "focused",
  waiting: "neutral",
  reviewing: "focused",
  accepting: "happy",
  rejecting: "sad",
  reading: "focused",
  idle: "sleep",
};
export const LEAD_POSE = {
  planning: "sit",
  dispatching: "type",
  waiting: "chill",
  reviewing: "read",
  reading: "read",
  accepting: "sit",
  rejecting: "sit",
  idle: "chill",
};

// How a run's worker sits while its run is in each state.
export const RUN_POSE = {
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

// A run's worker's face, from its state and how long it has been quiet.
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

// Seconds as "42s", "3m 05s" or "1h 02m".
export function duration(seconds) {
  if (seconds === null || seconds === undefined || !isFinite(seconds)) return "–";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}
