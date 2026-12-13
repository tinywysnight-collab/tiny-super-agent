// Project a single durable run into the same operations for the clock and log.
// Use declaration order for display even when receipts arrive out of order.
const calls = {
  tool_request: "tool", tool_result: "tool",
  model_request: "model", model_response: "model", model_attempt_failed: "model",
};

function identity(type, data) {
  if (type === "model") {
    const id = data.request_id || data.call_id;
    return id && JSON.stringify([type, id]);
  }
  return data.model_turn && data.id && JSON.stringify([type, data.model_turn, data.id]);
}

function legacyMatch(pending, type, data, key) {
  // Older records can lack a request ID or a tool's model turn. Never join
  // two fully identified calls, even if the name or local ID is identical.
  for (const item of pending) {
    if (calls[item.kind] !== type || (key && identity(type, item.data))) continue;
    if (type === "model") return item;
    if (item.data.id && data.id && item.data.id !== data.id) continue;
    if (item.data.model_turn && data.model_turn && item.data.model_turn !== data.model_turn) continue;
    if (item.data.name === data.name) return item;
  }
}

export function runActivity(run) {
  const rows = [], pending = new Set(), known = new Map();
  let verification, since = run.events[0]?.created;
  for (const [index, event] of run.events.entries()) {
    const {kind, data, created} = event;
    if (kind === "started") {
      pending.clear();
      since = created;
    }
    const type = calls[kind];
    const key = type && identity(type, data);
    const row = { ...event, key: run.run + "-" + index };
    if (type) {
      let item = key && known.get(key);
      if (kind.endsWith("_request")) {
        if (item) continue;
        pending.add(row);
      } else {
        item ||= legacyMatch(pending, type, data, key);
        if (item) {
          if (!pending.delete(item)) continue;
          if (key) known.set(key, item);
          item.request = item.data;
          item.result = data;
          item.kind = kind;
          item.data = { ...item.data, ...data };
          item.duration = data.duration_ms ?? Math.max(0, Math.round((created - item.created) * 1000));
          since = created;
          continue;
        }
      }
      if (key) known.set(key, row);
    }
    if (kind === "answer_verification") verification = row;
    rows.push(row);
  }
  const model = [...pending].find(item => item.kind === "model_request");
  const checking = verification?.data.status === "checking" && model?.data.stage !== "revision";
  const active = checking ? verification : model || pending.values().next().value;
  return { rows, verification, active, since };
}
