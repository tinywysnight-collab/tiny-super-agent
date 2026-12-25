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

function normalizeModelKind(kind) {
  if (kind === "image" || kind === "decision" || kind === "embedding") return kind;
  return "chat";
}

export function kindLabel(kind, t) {
  if (kind === "image") return t("kindImage");
  if (kind === "decision") return t("kindDecision");
  if (kind === "embedding") return t("kindEmbedding");
  return t("kindChat");
}

export function modelSelector(agent, catalog, t, esc) {
  const select = (condition) => condition ? " selected" : "";
  const legacy = agent?.model && !agent.model_connection;
  const chatConnections = (catalog.model_connections || []).filter((c) => (c.kind || "chat") === "chat");
  const options = chatConnections.map(c =>
    '<option value="' + esc(c.id) + '"' + select(agent?.model_connection === c.id) + '>' +
    esc(c.name + " · " + c.model) + '</option>');
  return '<select name="model_connection"><option value="">' +
    esc(t("defaultModel") + " · " + catalog.default_model) + '</option>' +
    (legacy ? '<option value="legacy" selected>' + esc(agent.model) + '</option>' : "") +
    options.join("") + '</select>';
}

export function modelPolicy(agent, catalog, t, esc) {
  const allConnections = catalog.model_connections || [];
  const chatOptions = allConnections
    .filter((c) => (c.kind || "chat") === "chat")
    .map(c =>
      '<option value="' + esc(c.id) + '"' + (agent?.fallback_model_connection === c.id ? ' selected' : '') +
      '>' + esc(c.name + " · " + c.model) + '</option>');
  const imageOptions = allConnections
    .filter((c) => c.kind === "image")
    .map(c =>
      '<option value="' + esc(c.id) + '"' + (agent?.image_model_connection === c.id ? ' selected' : '') +
      '>' + esc(c.name + " · " + c.model) + '</option>');
  const enabled = Boolean(agent?.reasoning_enabled);
  const effort = agent?.reasoning_effort || "medium";
  const hasImageConn = Boolean(agent?.image_model_connection);
  const maxImgCalls = Number.isInteger(agent?.max_image_calls) ? agent.max_image_calls : 8;
  const effortOption = (value, label) =>
    '<option value="' + value + '"' + (effort === value ? ' selected' : '') + '>' + t(label) + '</option>';
  return '<details class="panel"' + (hasImageConn ? ' open' : '') + '><summary>' + t("modelPolicy") + '</summary><label class="check"><input name="reasoning_enabled" type="checkbox"' +
    (enabled ? ' checked' : '') + '>' + t("reasoningEnabled") + '</label><label>' +
    t("reasoningEffort") + '<select name="reasoning_effort"' + (enabled ? '' : ' disabled') + '>' +
    effortOption("low", "effortLow") + effortOption("medium", "effortMedium") +
    effortOption("high", "effortHigh") + effortOption("max", "effortMax") +
    '</select></label><label>' +
    t("fallbackModel") + '<select name="fallback_model_connection"><option value="">' + t("noFallback") +
    '</option>' + chatOptions.join("") + '</select></label>' +
    '<div class="agent-image-policy" data-agent-image-policy><label>' +
    t("imageModelConnection") + '<select name="image_model_connection"><option value="">' + t("noImageModel") +
    '</option>' + imageOptions.join("") + '</select></label><label>' +
    t("maxImageCalls") + '<input type="number" name="max_image_calls" min="1" max="32" step="1" required value="' +
    esc(String(maxImgCalls)) + '"' + (hasImageConn ? '' : ' disabled') + '></label>' +
    '<small class="field-hint" data-image-files-warn' + (hasImageConn ? '' : ' hidden') + '>' +
    esc(t("imageRequiresFilesNote")) + '</small></div></details>';
}

export function modelPage(catalog, admin, t, esc, icon) {
  const connections = catalog.model_connections || [];
  const pdfMode = media => media.includes("pdf_text") ? "pdf_text" : media.includes("pdf") ? "pdf" : "";
  const pdfLabels = { "": "pdfDisabled", pdf_text: "pdfExtract", pdf: "pdfOriginal" };
  const mediaSummary = (media = [], kind = "chat") =>
    kind === "decision" || kind === "embedding"
      ? t("imagesDisabled")
      : kind === "image"
      ? (media.includes("image") ? t("inputMediaImage") : t("imagesDisabled"))
      : [media.includes("image") ? t("inputMediaImage") : t("imagesDisabled"), t(pdfLabels[pdfMode(media)])].join(" · ");
  const kindChoices = [
    ["chat", "kindChat"],
    ["image", "kindImage"],
    ["decision", "kindDecision"],
    ["embedding", "kindEmbedding"],
  ];
  const protoChoices = [
    ["openai", "protocolOpenai"],
    ["anthropic", "protocolAnthropic"],
    ["gemini", "protocolGemini"],
  ];
  if (!admin) {
    const cards = connections.map(c => {
      const kind = normalizeModelKind(c.kind);
      const rates = [
        c.input_rate != null ? t("ordinaryRate") + ": " + c.input_rate : "",
        c.cached_rate != null ? t("cacheRate") + ": " + c.cached_rate : "",
        c.output_rate != null ? t("outputRate") + ": " + c.output_rate : "",
      ].filter(Boolean).join(" · ");
      const mediaList = mediaSummary(c.input_media, kind);
      const protoText = protocolLabel(c.protocol, t);
      const kindText = kindLabel(kind, t);
      const defBadge = c.is_default
        ? '<span class="model-default">' + t("defaultModel") + '</span>'
        : c.is_decision_default
          ? '<span class="model-default">' + t("defaultDecisionModel") + '</span>'
          : c.is_embedding_default
            ? '<span class="model-default">' + t("defaultEmbeddingModel") + '</span>'
            : '';
      return '<article class="panel model-card model-readonly" data-connection-kind="' + esc(kind) + '"><div class="model-readonly-head">' +
        '<span class="model-symbol">' + icon("model") + '</span><span class="model-card-info"><strong>' +
        esc(c.name) + '</strong><small>' + esc(c.model) + '</small></span>' +
        defBadge +
        '<span class="scope-badge" data-kind-badge>' + esc(kindText) + '</span>' +
        '<span class="scope-badge" data-protocol-badge>' + esc(protoText) + '</span>' +
        '<span class="scope-badge">' + t(c.configured ? "keyConfigured" : "keyNotConfigured") + '</span></div>' +
        '<dl class="connection-meta"><div><dt>' + t("modelKind") + '</dt><dd>' + esc(kindText) + '</dd></div>' +
        '<div><dt>' + t("modelProtocol") + '</dt><dd>' + esc(protoText) + '</dd></div>' +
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
    const kind = normalizeModelKind(c.kind);
    const isImage = kind === "image";
    const isDecision = kind === "decision";
    const isEmbedding = kind === "embedding";
    const locksGemini = isImage || isDecision;
    const noContext = locksGemini || isEmbedding;
    const noMedia = isDecision || isEmbedding;
    const media = Array.isArray(c.input_media) ? c.input_media : [];
    const proto = locksGemini
      ? "gemini"
      : isEmbedding
        ? (c.protocol === "gemini" ? "gemini" : "openai")
        : (c.protocol || "openai");
    const defaultUrl = PROTOCOL_DEFAULTS[proto] || PROTOCOL_DEFAULTS.openai;
    const hintKey = PROTOCOL_HINT_KEYS[proto] || "protocolUrlHintOpenai";
    const isDefChecked = isDecision
      ? Boolean(c.is_decision_default)
      : isEmbedding
        ? Boolean(c.is_embedding_default)
        : (!isImage && Boolean(c.is_default));
    const defLabelKey = isDecision
      ? "defaultDecisionModel"
      : isEmbedding
        ? "defaultEmbeddingModel"
        : "defaultModel";
    return '<form class="model-connection" data-id="' + esc(c.id || "") +
      '" data-orig-kind="' + esc(kind) +
      '" data-orig-protocol="' + esc(proto) +
      '" data-orig-url="' + esc(c.base_url || "") +
      '" data-configured="' + (c.configured ? "1" : "") + '">' +
      field("name", "name", c.name || "") +
      '<label>' + t("modelKind") + '<select name="kind">' +
      kindChoices.map(([val, key]) => '<option value="' + val + '"' + (kind === val ? ' selected' : '') + '>' + t(key) + '</option>').join("") +
      '</select><small class="field-hint" data-image-kind-note' + (isImage ? '' : ' hidden') + '>' +
      esc(t("imageProtocolLockedNote")) + '</small><small class="field-hint" data-decision-kind-note' + (isDecision ? '' : ' hidden') + '>' +
      esc(t("decisionProtocolLockedNote")) + '</small><small class="field-hint" data-embedding-kind-note' + (isEmbedding ? '' : ' hidden') + '>' +
      esc(t("embeddingProtocolNote")) + '</small></label>' +
      '<label>' + t("modelProtocol") + '<select name="protocol">' +
      protoChoices.map(([val, key]) => '<option value="' + val + '"' + (proto === val ? ' selected' : '') +
        ((locksGemini && val !== "gemini") || (isEmbedding && val === "anthropic") ? ' disabled' : '') + '>' + t(key) + '</option>').join("") +
      '</select></label>' +
      '<label>' + t("modelUrl") + '<input type="url" name="base_url" required placeholder="' + esc(defaultUrl) +
      '" value="' + esc(c.base_url || "") + '"><small class="field-hint" data-protocol-url-hint>' +
      esc(t(hintKey)) + '</small></label>' +
      field("model", "model", c.model || "") +
      '<label><span data-api-key-label>' + t(c.configured ? "replaceModelKey" : "modelKey") +
      '</span><input type="password" name="api_key" autocomplete="new-password" value=""></label>' +
      '<label data-context-window-row' + (noContext ? ' hidden' : '') + '>' + t("contextWindow") +
      '<input type="number" min="128" step="1" required name="context_window"' + (noContext ? ' disabled' : '') + ' value="' +
      esc(c.context_window ?? 128000) + '"></label>' +
      '<fieldset class="model-media-fieldset" data-media-fieldset' + (noMedia ? ' hidden' : '') + '><legend>' + t("inputMediaHeading") + '</legend>' +
      '<label class="check"><input type="checkbox" name="input_media" value="image"' + (!noMedia && media.includes("image") ? ' checked' : '') + (noMedia ? ' disabled' : '') + '>' + t("inputMediaImage") + '</label>' +
      '<small class="field-hint" data-image-media-note' + (isImage ? '' : ' hidden') + '>' + esc(t("imageInputMediaNote")) + '</small>' +
      '<div data-pdf-media-row' + (noContext ? ' hidden' : '') + '><label>' + t("inputMediaPdf") + '<select name="pdf_mode"' + (noContext ? ' disabled' : '') + '>' +
      Object.entries(pdfLabels).map(([value, key]) => '<option value="' + value + '"' +
        (pdfMode(media) === value ? ' selected' : '') + '>' + t(key) + '</option>').join("") +
      '</select></label><small class="field-hint">' + t("pdfModeHelp") + '</small></div>' +
      '</fieldset>' +
      '<details><summary>' + t("pricingOptional") + '</summary>' +
      field("input_rate", "ordinaryRate", c.input_rate ?? "", "number", false) +
      field("cached_rate", "cacheRate", c.cached_rate ?? "", "number", false) +
      field("output_rate", "outputRate", c.output_rate ?? "", "number", false) + '</details>' +
      '<label class="check" data-default-model-row' + (isImage ? ' hidden' : '') + '><input name="default" type="checkbox"' +
      (isDefChecked ? ' checked' : '') + (isImage ? ' disabled' : '') + '><span data-default-model-label>' +
      t(defLabelKey) + '</span></label><button class="primary-action">' + icon("check") + t("save") + '</button></form>';
  };
  const cards = connections.map(c => {
    const kind = normalizeModelKind(c.kind);
    const defBadge = c.is_default
      ? '<span class="model-default">' + t("defaultModel") + '</span>'
      : c.is_decision_default
        ? '<span class="model-default">' + t("defaultDecisionModel") + '</span>'
        : c.is_embedding_default
          ? '<span class="model-default">' + t("defaultEmbeddingModel") + '</span>'
          : '';
    return '<details class="panel model-card" data-connection-kind="' + esc(kind) + '"><summary><span class="model-symbol">' + icon("model") +
      '</span><span class="model-card-info"><strong>' + esc(c.name) + '</strong><small>' +
      esc(kindLabel(kind, t) + " · " + protocolLabel(c.protocol, t) + " · " + c.model + " · " + mediaSummary(c.input_media, kind)) +
      '</small></span><span class="scope-badge" data-kind-badge>' + esc(kindLabel(kind, t)) + '</span>' +
      defBadge +
      icon("chevron") + '</summary>' + form(c) + '</details>';
  });
  return '<h1>' + t("models") + '</h1>' + cards.join("") +
    '<details class="panel model-card"' + (cards.length ? '' : ' open') + '><summary>' +
    icon("plus") + t("addModel") + '</summary>' + form() + '</details>';
}
