export function modelSelector(agent, catalog, t, esc) {
  const select = (condition) => condition ? " selected" : "";
  const legacy = agent?.model && !agent.model_connection;
  const options = (catalog.model_connections || []).map(c =>
    '<option value="' + esc(c.id) + '"' + select(agent?.model_connection === c.id) + '>' +
    esc(c.name + " · " + c.model) + '</option>');
  return '<select name="model_connection"><option value="">' +
    esc(t("defaultModel") + " · " + catalog.default_model) + '</option>' +
    (legacy ? '<option value="legacy" selected>' + esc(agent.model) + '</option>' : "") +
    options.join("") + '</select>';
}

export function modelPage(catalog, t, esc) {
  const field = (name, label, value, type = "text", required = true) =>
    '<label>' + t(label) + '<input type="' + type + '" name="' + name + '"' +
    (type === "number" ? ' min="0" step="any"' : '') +
    (required ? ' required' : '') + (type === 'password' ? ' autocomplete="new-password"' : '') +
    ' value="' + esc(value) + '"></label>';
  const form = (c = {}) => '<form class="model-connection" data-id="' + esc(c.id || "") + '">' +
    field("name", "name", c.name || "") + field("base_url", "modelUrl", c.base_url || "", "url") +
    field("model", "model", c.model || "") + field("api_key", c.configured ? "replaceModelKey" : "modelKey", "", "password", false) +
    '<details><summary>' + t("pricingOptional") + '</summary>' +
    field("input_rate", "ordinaryRate", c.input_rate ?? "", "number", false) +
    field("cached_rate", "cacheRate", c.cached_rate ?? "", "number", false) +
    field("output_rate", "outputRate", c.output_rate ?? "", "number", false) + '</details>' +
    '<label class="check"><input name="default" type="checkbox"' + (c.is_default ? ' checked' : '') + '>' +
    t("defaultModel") + '</label><button>' + t("save") + '</button></form>';
  const cards = (catalog.model_connections || []).map(c =>
    '<details class="panel"><summary>' + esc(c.name) + ' · ' + esc(c.model) +
    (c.is_default ? ' · ' + t("defaultModel") : '') + '</summary>' + form(c) + '</details>');
  return '<h2>' + t("models") + '</h2>' + cards.join("") +
    '<details class="panel"' + (cards.length ? '' : ' open') + '><summary>' + t("addModel") + '</summary>' + form() + '</details>';
}
