export function skillPage(releases, admin, t, esc, icon) {
  const upload = admin ? `<form id="skill-upload"><label class="skill-drop">${icon("upload")}
    <span id="skill-filename">${t("dropSkill")}</span><input type="file" id="skill-zip" name="archive" accept=".zip" required></label>
    <button class="secondary-action">${icon("eye")}${t("previewSkill")}</button><div id="skill-preview"></div></form>` : "";
  return `<h1>${t("skills")}</h1>${admin ? upload : `<p class="read-only-note">${t("readOnlyNotice")}</p>`}<h2>${t("releases")}</h2><div id="skill-releases">` +
    (releases.map(r => `<article class="row"><div><strong>${esc(r.name)} v${r.version}</strong>
      <p>${esc(r.description)}</p></div></article>`).join("") || `<p>${t("noSkills")}</p>`) + "</div>";
}

export function previewContents(bundle, t, esc, icon) {
  return `<h2>${esc(bundle.name)}</h2><p>${esc(bundle.description)}</p>` +
    Object.entries(bundle.files).map(([path, text]) =>
      `<details ${path === "SKILL.md" ? "open" : ""}><summary>${esc(path)}${bundle.scripts?.includes(path) ? ` · ${esc(t("skillSource"))}` : ""}</summary><pre>${esc(text)}</pre></details>`
    ).join("") + `<button name="publish" class="primary-action" value="${esc(bundle.digest)}">${icon("upload")}${t("publishSkill")}</button>`;
}

export function skillChoices(releases, selected, t, esc) {
  const groups = new Map();
  for (const release of releases) {
    if (!groups.has(release.name)) groups.set(release.name, []);
    groups.get(release.name).push(release);
  }
  return `<fieldset id="skill-choices"><legend>${t("skills")}</legend>` +
    ([...groups].map(([name, versions]) => {
      const pinned = versions.find(v => selected.includes(v.id));
      return `<div class="skill-choice" data-skill-name="${esc(name)}"><label class="check"><input type="checkbox" data-skill ${pinned ? "checked" : ""}>
        ${esc(name)}</label><select aria-label="${esc(name)} · ${t("releaseVersion")}">` +
        versions.map(v => `<option value="${esc(v.id)}" ${v.id === (pinned || versions[0]).id ? "selected" : ""}>v${v.version}</option>`).join("") +
        `</select><small>${esc((pinned || versions[0]).description)}</small></div>`;
    }).join("") || t("noSkills")) +
    `<p class="tool-dep-notice is-warn" data-skill-files-read-warn hidden>${esc(t("skillNeedsFilesRead"))}</p></fieldset>`;
}
