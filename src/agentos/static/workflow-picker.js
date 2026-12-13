// A preview only. The server resolves unbound commands from the original message.
export function verificationPrefix(text) {
  return text.match(/^(?:[ \t]*\n)* {0,3}\/verify(?=\s)[^\n]*\n/i)?.[0] || "";
}

export function workflowQuery(text) {
  text = text.slice(verificationPrefix(text).length);
  const command = text.trimStart().match(/^\/[ \t]*workflow(?=\s|$)\s*/i);
  if (command) return text.trimStart().slice(command[0].length);
  const prefix = text.trimStart().match(/^\/[ \t]*([a-z]*)$/i);
  return prefix && "workflow".startsWith(prefix[1].toLowerCase()) ? "" : null;
}

export function isWorkflowRequest(text) {
  return workflowQuery(text) !== null ||
    /^\s*(?:use\s+(?:workflow\s+"|.+?\s+workflow\b)|(?:请)?(?:使用|用).+?(?:工作流|workflow))/i.test(
      text.slice(verificationPrefix(text).length));
}

const normalize = value => value.normalize("NFKC").toLowerCase().trim().replace(/\s+/gu, " ");

// Return null for a non-match or the exact task text to keep after selection.
export function remainingTask(query, name) {
  const key = normalize(name);
  if (query.startsWith('"')) {
    const end = query.indexOf('"', 1);
    if (end < 0) return key.startsWith(normalize(query.slice(1))) ? "" : null;
    const tail = query.slice(end + 1);
    return normalize(query.slice(1, end)) === key && !/^\S/.test(tail) ? tail.trimStart() : null;
  }
  // Locate the boundary in the original string, before case or whitespace folding.
  const words = key.split(" ");
  let end = 0;
  for (const match of query.matchAll(/\S+/gu)) {
    if (normalize(match[0]) !== words.shift()) break;
    end = match.index + match[0].length;
    if (!words.length) return query.slice(end).trimStart();
  }
  return key.includes(normalize(query)) ? "" : null;
}

export function workflowOptions(definitions, query, t, esc, icon) {
  const options = (definitions || []).filter(item => remainingTask(query, item.name) !== null);
  if (!options.length) {
    const message = !definitions ? "wfUnavailable" : definitions.length ? "wfNoMatch" : "wfEmpty";
    return '<div class="wf-hint" role="status">' + t(message) + '</div>';
  }
  return options.map(item => {
    const inputs = item.required_inputs.map(field => field === "text" ? t("wfTaskInput") : field);
    return '<button type="button" data-workflow-id="' + esc(item.id) + '" aria-label="' +
      esc(item.name) + '" aria-describedby="wf-hint-' + esc(item.id) + '">' +
      '<span class="wf-symbol">' + icon("workflow") + '</span><span class="mention-identity"><b>' +
      esc(item.name) + '</b><small id="wf-hint-' + esc(item.id) + '">' + esc(item.description) +
      '</small><small class="wf-required">' + esc(inputs.join(", ")) + '</small></span></button>';
  }).join("");
}
