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

export function modelPage(catalog, t, esc, icon) {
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
    t("defaultModel") + '</label><button class="primary-action">' + icon("check") + t("save") + '</button></form>';
  const cards = (catalog.model_connections || []).map(c =>
    '<details class="panel model-card"><summary><span class="model-symbol">' + icon("model") +
    '</span><span class="model-card-info"><strong>' + esc(c.name) + '</strong><small>' + esc(c.model) +
    '</small></span>' + (c.is_default ? '<span class="model-default">' + t("defaultModel") + '</span>' : '') +
    icon("chevron") + '</summary>' + form(c) + '</details>');
  return '<h1>' + t("models") + '</h1>' + cards.join("") +
    '<details class="panel model-card"' + (cards.length ? '' : ' open') + '><summary>' +
    icon("plus") + t("addModel") + '</summary>' + form() + '</details>';
}
