export const PROTOCOL_DEFAULTS = {
  openai: "https://api.openai.com/v1",
  anthropic: "https://api.anthropic.com",
  gemini: "https://generativelanguage.googleapis.com",
};

export const PROTOCOL_HINT_KEYS = {
  openai: "protocolUrlHintOpenai",
  anthropic: "protocolUrlHintAnthropic",
  gemini: "protocolUrlHintGemini",
};

export function protocolLabel(protocol, t) {
  if (protocol === "anthropic") return t("protocolAnthropic");
  if (protocol === "gemini") return t("protocolGemini");
  return t("protocolOpenai");
}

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

export function modelPolicy(agent, catalog, t, esc) {
  const options = (catalog.model_connections || []).map(c =>
    '<option value="' + esc(c.id) + '"' + (agent?.fallback_model_connection === c.id ? ' selected' : '') +
    '>' + esc(c.name + " · " + c.model) + '</option>');
  const enabled = Boolean(agent?.reasoning_enabled);
  const effort = agent?.reasoning_effort || "medium";
  const effortOption = (value, label) =>
    '<option value="' + value + '"' + (effort === value ? ' selected' : '') + '>' + t(label) + '</option>';
  return '<details class="panel"><summary>' + t("modelPolicy") + '</summary><label class="check"><input name="reasoning_enabled" type="checkbox"' +
    (enabled ? ' checked' : '') + '>' + t("reasoningEnabled") + '</label><label>' +
    t("reasoningEffort") + '<select name="reasoning_effort"' + (enabled ? '' : ' disabled') + '>' +
    effortOption("low", "effortLow") + effortOption("medium", "effortMedium") +
    effortOption("high", "effortHigh") + effortOption("max", "effortMax") +
    '</select></label><label>' +
    t("fallbackModel") + '<select name="fallback_model_connection"><option value="">' + t("noFallback") +
    '</option>' + options.join("") + '</select></label></details>';
}

export function modelPage(catalog, admin, t, esc, icon) {
  const connections = catalog.model_connections || [];
  const pdfMode = media => media.includes("pdf_text") ? "pdf_text" : media.includes("pdf") ? "pdf" : "";
  const pdfLabels = { "": "pdfDisabled", pdf_text: "pdfExtract", pdf: "pdfOriginal" };
  const mediaSummary = (media = []) =>
    [media.includes("image") ? t("inputMediaImage") : t("imagesDisabled"), t(pdfLabels[pdfMode(media)])].join(" · ");
  const protoChoices = [
    ["openai", "protocolOpenai"],
    ["anthropic", "protocolAnthropic"],
    ["gemini", "protocolGemini"],
  ];
  if (!admin) {
    const cards = connections.map(c => {
      const rates = [
        c.input_rate != null ? t("ordinaryRate") + ": " + c.input_rate : "",
        c.cached_rate != null ? t("cacheRate") + ": " + c.cached_rate : "",
        c.output_rate != null ? t("outputRate") + ": " + c.output_rate : "",
      ].filter(Boolean).join(" · ");
      const mediaList = mediaSummary(c.input_media);
      const protoText = protocolLabel(c.protocol, t);
      return '<article class="panel model-card model-readonly"><div class="model-readonly-head">' +
        '<span class="model-symbol">' + icon("model") + '</span><span class="model-card-info"><strong>' +
        esc(c.name) + '</strong><small>' + esc(c.model) + '</small></span>' +
        (c.is_default ? '<span class="model-default">' + t("defaultModel") + '</span>' : '') +
        '<span class="scope-badge" data-protocol-badge>' + esc(protoText) + '</span>' +
        '<span class="scope-badge">' + t(c.configured ? "keyConfigured" : "keyNotConfigured") + '</span></div>' +
        '<dl class="connection-meta"><div><dt>' + t("modelProtocol") + '</dt><dd>' + esc(protoText) + '</dd></div>' +
        '<div><dt>' + t("modelUrl") + '</dt><dd>' + esc(c.base_url) + '</dd></div>' +
        '<div><dt>' + t("contextWindow") + '</dt><dd>' + esc(String(c.context_window ?? 128000)) + '</dd></div>' +
        '<div><dt>' + t("inputMediaHeading") + '</dt><dd>' + esc(mediaList) + '</dd></div>' +
        (rates ? '<div><dt>' + t("pricingOptional") + '</dt><dd>' + esc(rates) + '</dd></div>' : '') +
        '</dl></article>';
    });
    return '<h1>' + t("models") + '</h1><p class="read-only-note">' + t("readOnlyNotice") + '</p>' +
      (cards.join("") || '<p>' + esc(t("defaultModel") + " · " + (catalog.default_model || "")) + '</p>');
  }
  const field = (name, label, value, type = "text", required = true) =>
    '<label>' + t(label) + '<input type="' + type + '" name="' + name + '"' +
    (type === "number" ? ' min="0" step="any"' : '') +
    (required ? ' required' : '') + (type === 'password' ? ' autocomplete="new-password"' : '') +
    ' value="' + esc(value) + '"></label>';
  const form = (c = {}) => {
    const media = Array.isArray(c.input_media) ? c.input_media : [];
    const proto = c.protocol || "openai";
    const defaultUrl = PROTOCOL_DEFAULTS[proto] || PROTOCOL_DEFAULTS.openai;
    const hintKey = PROTOCOL_HINT_KEYS[proto] || "protocolUrlHintOpenai";
    return '<form class="model-connection" data-id="' + esc(c.id || "") +
      '" data-orig-protocol="' + esc(proto) +
      '" data-orig-url="' + esc(c.base_url || "") +
      '" data-configured="' + (c.configured ? "1" : "") + '">' +
      field("name", "name", c.name || "") +
      '<label>' + t("modelProtocol") + '<select name="protocol">' +
      protoChoices.map(([val, key]) => '<option value="' + val + '"' + (proto === val ? ' selected' : '') + '>' + t(key) + '</option>').join("") +
      '</select></label>' +
      '<label>' + t("modelUrl") + '<input type="url" name="base_url" required placeholder="' + esc(defaultUrl) +
      '" value="' + esc(c.base_url || "") + '"><small class="field-hint" data-protocol-url-hint>' +
      esc(t(hintKey)) + '</small></label>' +
      field("model", "model", c.model || "") +
      '<label><span data-api-key-label>' + t(c.configured ? "replaceModelKey" : "modelKey") +
      '</span><input type="password" name="api_key" autocomplete="new-password" value=""></label>' +
      '<label>' + t("contextWindow") + '<input type="number" min="128" step="1" required name="context_window" value="' +
      esc(c.context_window ?? 128000) + '"></label>' +
      '<fieldset class="model-media-fieldset"><legend>' + t("inputMediaHeading") + '</legend>' +
      '<label class="check"><input type="checkbox" name="input_media" value="image"' + (media.includes("image") ? ' checked' : '') + '>' + t("inputMediaImage") + '</label>' +
      '<label>' + t("inputMediaPdf") + '<select name="pdf_mode">' +
      Object.entries(pdfLabels).map(([value, key]) => '<option value="' + value + '"' +
        (pdfMode(media) === value ? ' selected' : '') + '>' + t(key) + '</option>').join("") +
      '</select></label><small class="field-hint">' + t("pdfModeHelp") + '</small>' +
      '</fieldset>' +
      '<details><summary>' + t("pricingOptional") + '</summary>' +
      field("input_rate", "ordinaryRate", c.input_rate ?? "", "number", false) +
      field("cached_rate", "cacheRate", c.cached_rate ?? "", "number", false) +
      field("output_rate", "outputRate", c.output_rate ?? "", "number", false) + '</details>' +
      '<label class="check"><input name="default" type="checkbox"' + (c.is_default ? ' checked' : '') + '>' +
      t("defaultModel") + '</label><button class="primary-action">' + icon("check") + t("save") + '</button></form>';
  };
  const cards = connections.map(c =>
    '<details class="panel model-card"><summary><span class="model-symbol">' + icon("model") +
    '</span><span class="model-card-info"><strong>' + esc(c.name) + '</strong><small>' +
    esc(protocolLabel(c.protocol, t) + " · " + c.model + " · " + mediaSummary(c.input_media)) +
    '</small></span>' + (c.is_default ? '<span class="model-default">' + t("defaultModel") + '</span>' : '') +
    icon("chevron") + '</summary>' + form(c) + '</details>');
  return '<h1>' + t("models") + '</h1>' + cards.join("") +
    '<details class="panel model-card"' + (cards.length ? '' : ' open') + '><summary>' +
    icon("plus") + t("addModel") + '</summary>' + form() + '</details>';
}
