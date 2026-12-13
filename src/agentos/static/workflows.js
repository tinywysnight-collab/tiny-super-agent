// Preserve empty selections while drafting. Reusing the first Agent never copies its note.
export function reviewFields(form, submit = false) {
  const fields = new FormData(form);
  const notes = fields.getAll("review_instructions");
  function node(agent_id, instructions) {
    if (submit) instructions = instructions.trim();
    return instructions ? { agent_id, instructions } : agent_id;
  }
  return {
    text: fields.get("text"),
    parallel: fields.getAll("parallel").map((id, i) =>
      node(submit && !id ? fields.get("parallel") : id, notes[i])),
    verify: node(fields.get("verify"), fields.get("verify_instructions")),
  };
}

export function verifyButton(t) {
  return '<button type="button" data-insert-verify aria-label="' + t("insertVerify") +
    '" title="' + t("verifyHint") + '">/verify</button>';
}

function savedWorkflows(definitions, editor, t, esc, icon) {
  if (definitions === null) return '<p role="status">' + t("wfUnavailable") + '</p>';
  if (!definitions.length) return "";
  return '<section class="wf-library" aria-labelledby="saved-workflows">' +
    '<h2 id="saved-workflows">' + t("wfSaved") + '</h2>' +
    definitions.map(item => '<div class="wf-saved' + (editor?.id === item.id ? ' selected' : '') +
      '"><span class="wf-symbol">' + icon("workflow") + '</span><div><strong>' + esc(item.name) +
      '</strong> <small>v' + esc(item.revision) + '</small><div>' + esc(item.description) + '</div></div>' +
      (editor && item.type === "review" ? '<button type="button" data-load-workflow="' + esc(item.id) +
        '" aria-controls="workflow-definition">' + icon("edit") + t("wfLoad") + '</button>' : '') +
      '</div>').join("") + '</section>';
}

function definitionForm(editor, t, esc, icon) {
  if (!editor) return "";
  const editActions = editor.id
    ? '<button type="button" data-copy-workflow>' + icon("fileplus") + t("wfCopy") + '</button>' +
      '<button type="button" data-disable-workflow>' + icon("unlink") + t("wfDisable") + '</button>' : "";
  return '<form id="workflow-definition" aria-labelledby="wf-edit-heading">' +
    '<div class="wf-heading"><h2 id="wf-edit-heading">' +
    (editor.id ? t("wfEdit") + ' · v' + esc(editor.revision) : t("wfNew")) + '</h2>' +
    '<span role="status" id="wf-feedback">' + (editor.message ? t(editor.message) : '') + '</span></div>' +
    '<div class="wf-metadata"><label>' + t("wfName") + '<input name="name" maxlength="180" required value="' +
    esc(editor.name) + '"></label><label>' + t("wfDescription") +
    '<textarea rows="1" name="description" maxlength="1000" required>' + esc(editor.description) +
    '</textarea></label></div><div class="wf-edit-actions">' + editActions +
    '<button type="submit" class="primary-action" data-save-workflow>' + icon("check") +
    t(editor.id ? "wfUpdate" : "wfSave") + '</button></div></form>';
}

export function reviewFlow({ thread, agents, draft, definitions = [], editor, t, esc, icon, statusPill }) {
  const flow = thread?.workflow;
  const children = new Map(thread?.children.map(c => [c.thread_id, c]));
  const slots = flow ? flow.parallel.map(id => children.get(id)) : [];
  const count = flow ? slots.length : draft.parallel?.length ?? 3;
  const missing = slot => slot.status === "completed" && !slot.preview?.trim();
  const finished = slots.filter(slot => slot.status === "completed" && !missing(slot)).length;

  function node(index) {
    const verify = index === undefined;
    const label = verify ? t("wfVerifier") : t("wfReviewer") + " " + (index + 1);
    const kind = verify ? "verify" : "review";
    const heading = '<span class="wf-role">' + icon(verify ? "check" : "review") + label + '</span>';
    if (flow) {
      const agent = verify ? thread : slots[index];
      const note = verify ? flow.instructions?.verify : flow.instructions?.parallel[index];
      const detail = note ? '<span class="wf-instructions">' + esc(note) + '</span>' : '';
      const name = '<strong>' + esc(agent.agent_name) + ' · v' + esc(agent.version) + '</strong>';
      const status = statusPill(verify ? flow.verify.status : missing(agent) ? "wfNoReport" : agent.status);
      return verify
        ? '<div class="wf-node verify">' + heading + name + status + detail + '</div>'
        : '<a class="wf-node review" href="#thread/' + esc(agent.thread_id) + '">' +
          heading + name + status + detail + '</a>';
    }
    const repeat = !verify && index > 0;
    const selected = verify ? draft.verify : draft.parallel?.[index];
    const choices = agents.map(a => '<option value="' + esc(a.id) + '"' +
      ((selected?.agent_id ?? selected) === a.id ? ' selected' : '') + '>' + esc(a.name) +
      ' · v' + esc(a.version) + ' · ' + esc(a.effective_model) + '</option>').join("");
    return '<div class="wf-node ' + kind + '">' + heading + '<select name="' +
      (verify ? 'verify' : 'parallel') + '" aria-label="' + label + '"' + (repeat ? '' : ' required') +
      '><option value="">' + t(repeat ? "wfRepeat" : "wfChoose") + '</option>' + choices + '</select>' +
      '<label>' + t("wfInstructions") + '<textarea rows="2" maxlength="10000" name="' + kind +
      '_instructions" aria-label="' + label + ' · ' + t("wfInstructions") + '">' +
      esc(selected?.instructions) + '</textarea></label></div>';
  }

  const counter = flow
    ? '<small>' + finished + ' / ' + count + ' ' + t("wfDone") + '</small>'
    : '<div class="wf-count"><button type="button" data-resize-review="remove" aria-label="' +
      t("wfRemove") + '" title="' + t("wfRemove") + '"' + (count === 1 ? ' disabled' : '') + '>−</button>' +
      '<output aria-live="polite">' + count + '</output>' +
      '<button type="button" data-resize-review="add" aria-label="' + t("wfAdd") +
      '" title="' + t("wfAdd") + '">+</button></div>';
  const layout = count > 3 ? "group" : "slots-" + count;
  const diagram = '<section class="review-flow ' + layout + '" aria-label="' + t("wfTitle") + '">' +
    '<div class="wf-caption"><b>' + t(flow && count === 1 ? "wfSingle" : flow ? "wfParallel" : "wfCount") +
    '</b>' + counter + '</div><div class="wf-branches">' +
    Array.from({ length: count }, (_, i) => node(i)).join("") + '</div>' +
    '<div class="wf-join"><span>' + t(count === 1 ? "wfAfter" : "wfJoin") + '</span></div>' + node() + '</section>';
  if (flow) return diagram;
  return '<div class="wf-workspace"><div class="wf-heading"><h1>' + t("workflows") + '</h1>' +
    (editor ? '<button type="button" data-new-workflow>' + icon("plus") + t("wfNew") + '</button>' : '') +
    '</div>' + savedWorkflows(definitions, editor, t, esc, icon) + definitionForm(editor, t, esc, icon) +
    '<form id="review-workflow"><h2>' + t("wfTitle") + '</h2><p>' + t("wfIntro") + '</p>' + diagram +
    '<p id="wf-checks">' + t("wfChecks") + '</p><div class="wf-once"><label>' + t("wfRequest") +
    '<textarea name="text" required maxlength="11010" rows="3" aria-describedby="wf-checks" placeholder="' +
    t("wfExample") + '">' + esc(draft.text) + '</textarea></label><div class="wf-actions">' + verifyButton(t) + '<small>' +
    (editor ? t("wfRunOnly") + ' ' : '') + t("wfScope") +
    '</small><button type="submit">' + icon("review") + t("wfRun") + '</button></div></div></form></div>';
}
