import { renderProjection, trustedEvidenceHref } from "/renderers.js";

const state = {
  response: null,
  history: [],
  historyIndex: -1,
  sourceView: "overview",
};

const elements = {
  canvas: document.querySelector("#evidence-canvas"),
  canvasContent: document.querySelector("#canvas-content"),
  canvasStatus: document.querySelector("#canvas-status"),
  inspector: document.querySelector("#inspector"),
  focusKind: document.querySelector("#focus-kind"),
  focusTitle: document.querySelector("#focus-title"),
  metrics: document.querySelector("#metric-chips"),
  rail: document.querySelector("#rail-content"),
  railLabel: document.querySelector(".rail-label"),
  breadcrumbs: document.querySelector("#breadcrumbs"),
  snapshot: document.querySelector("#snapshot-label"),
  form: document.querySelector("#command-form"),
  input: document.querySelector("#command-input"),
  back: document.querySelector("#history-back"),
  forward: document.querySelector("#history-forward"),
  home: document.querySelector("#library-home"),
  sourceModes: document.querySelector("#source-modes"),
};

function endpointFor(focus) {
  const query = new URLSearchParams({ kind: focus.kind || "library" });
  if (focus.id) query.set("id", focus.id);
  return `/api/focus?${query.toString()}`;
}

async function requestJSON(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: {
      Accept: "application/json",
      ...(options.headers || {}),
    },
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error?.message || `Local request failed (${response.status})`);
  }
  return payload;
}

const METRIC_REGISTRY = {
  completion_ratio: { label: "Ingestion coverage", help: "Processed source text, not knowledge completeness" },
  structural_node_count: { label: "Structural sections" },
  required_leaf_count: { label: "Leaf sections" },
  weighted_text_length: { label: "Source length" },
  concept_count: { label: "Concepts" },
  claim_count: { label: "Claims" },
  unresolved_sections: { label: "Unresolved sections" },
  selected_count: { label: "Selected" },
  excluded_count: { label: "Excluded" },
  candidate_count: { label: "Candidates" },
  signal_count: { label: "Signals" },
  path_count: { label: "Paths" },
  cross_source_state: { label: "Cross-source" },
  word_count: { label: "Words" },
  unresolved_count: { label: "Unresolved" },
  evidence_count: { label: "Evidence" },
  relationship_count: { label: "Relationships" },
};

const HIDDEN_METRICS = new Set(["weighted_text_length"]);

function metricLabel(key) {
  const entry = METRIC_REGISTRY[key];
  if (entry) return entry.label;
  return key
    .replaceAll("_", " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function metricValue(value) {
  if (typeof value === "number" && value >= 0 && value <= 1) {
    return `${Math.round(value * 100)}%`;
  }
  if (typeof value === "number") return value.toLocaleString();
  return String(value);
}

function renderMetrics(metrics) {
  elements.metrics.replaceChildren();
  for (const [key, value] of Object.entries(metrics || {})) {
    if (value === null || typeof value === "object") continue;
    if (HIDDEN_METRICS.has(key)) continue;
    const chip = document.createElement("span");
    chip.className = "metric-chip";
    const entry = METRIC_REGISTRY[key];
    chip.textContent = `${metricLabel(key)} ${metricValue(value)}`;
    if (entry?.help) chip.title = entry.help;
    elements.metrics.append(chip);
  }
}

function renderRail(rail) {
  elements.rail.replaceChildren();
  elements.railLabel.textContent = rail?.mode || "Status";
  for (const item of rail?.items || []) {
    const chip = document.createElement("span");
    chip.className = "rail-item";
    chip.dataset.state = item.state || "";
    const label =
      item.state ||
      item.kind ||
      item.signal_type ||
      item.observed_at ||
      "item";
    const value =
      item.count ??
      item.candidate_count ??
      (typeof item.fraction === "number"
        ? `${Math.round(item.fraction * 100)}%`
        : "");
    chip.textContent = value === "" ? String(label) : `${label} ${value}`;
    elements.rail.append(chip);
  }
}

function renderBreadcrumbs() {
  elements.breadcrumbs.replaceChildren();
  state.history.forEach((focus, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = focus.label || focus.kind;
    button.setAttribute(
      "aria-label",
      `${index === state.historyIndex ? "Current" : "Open"} focus ${focus.label || focus.kind}`,
    );
    button.addEventListener("click", () => navigateHistory(index));
    elements.breadcrumbs.append(button);
    if (index < state.history.length - 1) {
      elements.breadcrumbs.append(document.createTextNode("›"));
    }
  });
  elements.back.disabled = state.historyIndex <= 0;
  elements.forward.disabled =
    state.historyIndex < 0 || state.historyIndex >= state.history.length - 1;
}

const MAX_HISTORY = 50;

function rememberFocus(focus) {
  const current = state.history[state.historyIndex];
  if (current?.kind === focus.kind && current?.id === focus.id) return;
  state.history = state.history.slice(0, state.historyIndex + 1);
  state.history.push(focus);
  if (state.history.length > MAX_HISTORY) {
    state.history = state.history.slice(state.history.length - MAX_HISTORY);
  }
  state.historyIndex = state.history.length - 1;
}

async function navigateHistory(index) {
  if (index < 0 || index >= state.history.length) return;
  state.historyIndex = index;
  await loadFocus(state.history[index], { remember: false });
}

function updateSourceModes(response) {
  const isSource = response.focus.kind === "source";
  elements.sourceModes.hidden = !isSource;
  if (!isSource) return;
  const view = response.focus.view || state.sourceView;
  state.sourceView = view;
  for (const tab of elements.sourceModes.querySelectorAll(".mode-tab")) {
    const active = tab.dataset.view === view;
    tab.setAttribute("aria-pressed", String(active));
    tab.classList.toggle("active", active);
  }
}

function updateLayoutMode(response) {
  const mainGrid = document.querySelector(".main-grid");
  if (!mainGrid) return;
  const kind = response.focus.kind;
  const isLibrary = kind === "library";
  mainGrid.dataset.layout = isLibrary ? "collapsed" : "full";
}

function updateInspectorGuidance(response) {
  // Only update if inspector is in its empty/guidance state
  const emptyEl = elements.inspector.querySelector(".inspector-empty");
  if (!emptyEl) return;
  const kind = response.focus.kind;
  const view = response.focus.view || "";
  const guidance = {
    library: "Select a source to explore its knowledge",
    "source-overview": "Select a cluster to focus its concepts",
    "source-concepts": "Select a node or curve to inspect its evidence",
    "source-structure": "Select a section to audit its processing state",
    "source-evidence": "Select an excerpt to inspect its evidence",
    thinker: "Select a position to inspect its evidence",
    object: "Select a node or curve to inspect its evidence",
    retrieval: "Select a node or curve to inspect its evidence",
  };
  const key = kind === "source" ? `source-${view}` : kind;
  const hint = emptyEl.querySelector("span:last-child");
  if (hint && guidance[key]) {
    hint.textContent = guidance[key];
  }
}

function renderResponse(response) {
  state.response = response;
  try {
    elements.focusKind.textContent = response.focus.kind;
    elements.focusTitle.textContent = response.focus.label;
    elements.snapshot.textContent =
      `Local snapshot ${(response.library_snapshot?.snapshot_sha256 || "unknown").slice(0, 10)}`;
    renderMetrics(response.metrics);
    renderRail(response.rail);
    renderBreadcrumbs();
    updateSourceModes(response);
    updateInspectorGuidance(response);
    updateLayoutMode(response);
    renderProjection(elements.canvasContent, response, {
      onSelect: openInspector,
      onFocus: focusNode,
      onInspect: openInlineInspector,
    });
    elements.canvasStatus.hidden = true;
    elements.canvas.setAttribute("aria-busy", "false");
    const layoutKey = response.projection?.layout_key;
    if (layoutKey) {
      localStorage.setItem(
        `evidence-graph:${layoutKey}`,
        JSON.stringify({
          focused_at: new Date().toISOString(),
          visible_node_count: response.projection.visible_node_count,
        }),
      );
    }
  } catch (err) {
    elements.canvas.setAttribute("aria-busy", "false");
    renderError(`Rendering failed: ${err.message}`, "projection");
  }
}

async function loadFocus(focus, { remember = true } = {}) {
  elements.canvas.setAttribute("aria-busy", "true");
  elements.canvasStatus.hidden = false;
  elements.canvasStatus.textContent = "Loading visual evidence…";
  try {
    const response = await requestJSON(endpointFor(focus));
    if (remember) {
      rememberFocus({
        kind: response.focus.kind,
        id: response.focus.id,
        label: response.focus.label,
      });
    }
    renderResponse(response);
  } catch (error) {
    elements.canvasStatus.textContent = "";
    elements.canvas.setAttribute("aria-busy", "false");
    renderError(error.message);
  }
}

function renderError(message, category = "network") {
  const container = elements.canvasContent;
  container.replaceChildren();
  const wrapper = document.createElement("div");
  wrapper.className = "error-state";
  const headings = {
    source: "Source unavailable",
    projection: "Projection failed",
    evidence: "Evidence unavailable",
    network: "Connection failed",
  };
  const heading = document.createElement("h2");
  heading.textContent = headings[category] || "Something went wrong";
  const detail = document.createElement("p");
  detail.textContent = message;
  const actions = document.createElement("div");
  actions.className = "error-actions";
  const retry = document.createElement("button");
  retry.type = "button";
  retry.textContent = "Retry";
  retry.addEventListener("click", () => {
    const current = state.history[state.historyIndex];
    if (current) loadFocus(current, { remember: false });
  });
  const goHome = document.createElement("button");
  goHome.type = "button";
  goHome.textContent = "Return to Library";
  goHome.addEventListener("click", () =>
    loadFocus({ kind: "library", label: "Strategy library" }),
  );
  actions.append(retry, goHome);
  wrapper.append(heading, detail, actions);
  container.append(wrapper);
}

function focusNode(node) {
  if (node.kind === "source" && node.revision_id) {
    const view = node.view || "overview";
    state.sourceView = view;
    loadSourceView(node.revision_id, node.label, view);
  } else if (node.kind === "thinker") {
    loadFocus({ kind: "thinker", id: node.id, label: node.label });
  } else if (
    node.kind !== "evidence_stack" &&
    node.kind !== "thinker_position" &&
    node.kind !== "aggregate" &&
    !node.id.startsWith("evidence-stack:")
  ) {
    loadFocus({ kind: "object", id: node.object_id || node.id, label: node.label });
  } else {
    openInspector(node);
  }
}

async function loadSourceView(revisionId, label, view) {
  state.sourceView = view;
  elements.canvas.setAttribute("aria-busy", "true");
  elements.canvasStatus.hidden = false;
  elements.canvasStatus.textContent = "Loading visual evidence…";
  try {
    const response = await requestJSON(
      `/api/source/${encodeURIComponent(revisionId)}/coverage?view=${encodeURIComponent(view)}`,
    );
    rememberFocus({ kind: "source", id: revisionId, label });
    // Ensure the renderer knows which source view to dispatch
    response.focus.view = view;
    renderResponse(response);
  } catch (error) {
    elements.canvasStatus.textContent = "";
    elements.canvas.setAttribute("aria-busy", "false");
    renderError(error.message, "source");
  }
}

function appendInspectorValue(list, key, value) {
  if (value === null || value === "" || value === undefined) return;
  const term = document.createElement("dt");
  term.textContent = metricLabel(key);
  const detail = document.createElement("dd");
  if (typeof value === "object") {
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(value, null, 2);
    detail.append(pre);
  } else {
    detail.textContent = String(value);
  }
  list.append(term, detail);
}

function inspectorShell(node) {
  elements.inspector.replaceChildren();
  const shell = document.createElement("div");
  shell.className = "inspector-content";
  const header = document.createElement("header");
  const eyebrow = document.createElement("span");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = node.kind || "Evidence";
  const title = document.createElement("h2");
  title.textContent = node.label || node.id;
  const badges = document.createElement("div");
  badges.className = "badges";
  for (const value of node.badges || []) {
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = value;
    badges.append(badge);
  }
  header.append(eyebrow, title, badges);
  shell.append(header);
  elements.inspector.append(shell);
  return shell;
}

function appendSourceAction(container, action) {
  if (
    !action ||
    action.kind !== "open_source_evidence" ||
    action.label !== "Open source evidence"
  ) {
    return;
  }
  const href = trustedEvidenceHref(action.href);
  if (!href) return;
  const link = document.createElement("a");
  link.className = "source-action";
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = "Open source evidence";
  container.append(link);
}

function renderSourceActions(shell, actions) {
  const items = Array.isArray(actions) ? actions : [];
  if (!items.length) return;
  const container = document.createElement("div");
  container.className = "source-actions";
  items.slice(0, 4).forEach((action) => appendSourceAction(container, action));
  if (container.childElementCount) shell.append(container);
}

function renderEvidence(shell, evidence) {
  const items = Array.isArray(evidence) ? evidence.slice(0, 8) : [];
  if (!items.length) return;
  const section = document.createElement("section");
  section.className = "path-evidence";
  const title = document.createElement("h3");
  title.textContent = "Evidence";
  section.append(title);
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "evidence-card";
    const meta = document.createElement("div");
    meta.className = "evidence-meta";
    for (const value of [
      item.role,
      item.title,
      typeof item.confidence === "number"
        ? `${Math.round(item.confidence * 100)}% confidence`
        : null,
    ]) {
      if (!value) continue;
      const chip = document.createElement("span");
      chip.className = "badge";
      chip.textContent = String(value);
      meta.append(chip);
    }
    const quote = document.createElement("blockquote");
    quote.textContent = item.exact_excerpt || "Evidence excerpt unavailable.";
    card.append(meta, quote);
    appendSourceAction(card, item.action);
    section.append(card);
  }
  shell.append(section);
}

function appendPathFact(container, label, value, state = "") {
  if (value === null || value === undefined || value === "") return;
  const fact = document.createElement("span");
  fact.className = "path-fact";
  if (state) fact.dataset.state = state;
  const name = document.createElement("span");
  name.textContent = label;
  const detail = document.createElement("strong");
  detail.textContent = String(value);
  fact.append(name, detail);
  container.append(fact);
}

function renderPathInspector(shell, details) {
  const facts = document.createElement("div");
  facts.className = "path-facts";
  const provenance =
    details.derived || details.system_derived ? "derived" : "direct";
  appendPathFact(facts, "Direction", details.direction || "forward");
  appendPathFact(facts, "Provenance", provenance, provenance);
  appendPathFact(
    facts,
    "Rule",
    details.rule_id || details.derivation_rule_ids?.join(", "),
  );
  const temporal = details.temporal || {};
  appendPathFact(facts, "Valid from", temporal.valid_from);
  appendPathFact(facts, "Valid to", temporal.valid_to);
  appendPathFact(facts, "Recorded", temporal.recorded_at);
  if (details.truncated) {
    appendPathFact(facts, "Result", "truncated", "truncated");
  }
  shell.append(facts);

  const identifiers = [
    ...(details.supporting_relationship_ids || []),
    ...(details.path_relationship_ids || []),
  ].slice(0, 6);
  if (identifiers.length) {
    const support = document.createElement("div");
    support.className = "supporting-edges";
    const label = document.createElement("span");
    label.className = "subtle";
    label.textContent = "Supporting edges";
    support.append(label);
    for (const identifier of identifiers) {
      const chip = document.createElement("code");
      chip.textContent = identifier;
      support.append(chip);
    }
    shell.append(support);
  }
  renderEvidence(shell, details.evidence);
}

function renderInspectorPayload(shell, node) {
  const details = node.details || node;
  if (node.kind === "graph_path") {
    renderPathInspector(shell, details);
  } else if (node.kind === "aggregate") {
    // Aggregate node: show children summary
    const list = document.createElement("dl");
    appendInspectorValue(list, "aggregated_sections", (node.children || []).length);
    for (const child of (node.children || []).slice(0, 8)) {
      appendInspectorValue(list, child.label || child.id, child.state || "unknown");
    }
    if (list.childElementCount) shell.append(list);
  } else if (node.kind === "evidence_stack" || node.id?.startsWith("evidence-stack:")) {
    // Evidence stack template
    const list = document.createElement("dl");
    appendInspectorValue(list, "source", details.source_label || details.label);
    appendInspectorValue(list, "state", details.state);
    appendInspectorValue(list, "evidence_count", details.evidence_count);
    if (list.childElementCount) shell.append(list);
    renderEvidence(shell, node.evidence || details.evidence);
  } else {
    // Concept / structural section / generic object template
    const list = document.createElement("dl");
    const primaryKeys = ["object_type", "state", "concept_count", "claim_count",
      "completion_ratio", "depth", "weight", "section_label", "source_kind"];
    for (const key of primaryKeys) {
      if (details[key] !== undefined) appendInspectorValue(list, key, details[key]);
    }
    if (list.childElementCount) shell.append(list);
    renderEvidence(shell, node.evidence || details.evidence);

    // Collapsed technical details for remaining fields
    const remaining = Object.entries(details).filter(
      ([key]) => !primaryKeys.includes(key) && key !== "evidence" && key !== "actions",
    );
    if (remaining.length) {
      const disclosure = document.createElement("details");
      disclosure.className = "technical-details";
      const summary = document.createElement("summary");
      summary.textContent = "Technical details";
      disclosure.append(summary);
      const techList = document.createElement("dl");
      for (const [key, value] of remaining) {
        appendInspectorValue(techList, key, value);
      }
      disclosure.append(techList);
      shell.append(disclosure);
    }
  }
  renderSourceActions(shell, node.actions || details.actions);
}

function openInlineInspector(node) {
  const shell = inspectorShell(node);
  renderInspectorPayload(shell, node);
}

async function openInspector(node) {
  const shell = inspectorShell(node);
  try {
    const payload = await requestJSON(`/api/node/${encodeURIComponent(node.id)}`);
    renderInspectorPayload(shell, payload.node);
  } catch (error) {
    const message = document.createElement("span");
    message.className = "subtle";
    message.textContent = error.message;
    shell.append(message);
  }
}

async function runQuery(query) {
  elements.canvas.setAttribute("aria-busy", "true");
  elements.canvasStatus.hidden = false;
  elements.canvasStatus.textContent = "Tracing retrieval signals…";
  try {
    const response = await requestJSON("/api/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, limit: 10 }),
    });
    rememberFocus({
      kind: "retrieval",
      id: response.focus.id,
      label: response.focus.label,
    });
    renderResponse(response);
  } catch (error) {
    elements.canvasStatus.textContent = "";
    elements.canvas.setAttribute("aria-busy", "false");
    renderError(error.message);
  }
}

elements.form.addEventListener("submit", (event) => {
  event.preventDefault();
  const query = elements.input.value.trim();
  if (!query) return;
  runQuery(query);
});

elements.back.addEventListener("click", () => navigateHistory(state.historyIndex - 1));
elements.forward.addEventListener("click", () =>
  navigateHistory(state.historyIndex + 1),
);
elements.home.addEventListener("click", () =>
  loadFocus({ kind: "library", label: "Strategy library" }),
);

// Source mode tab switching
for (const tab of elements.sourceModes.querySelectorAll(".mode-tab")) {
  tab.addEventListener("click", () => {
    const current = state.history[state.historyIndex];
    if (!current || current.kind !== "source") return;
    loadSourceView(current.id, current.label, tab.dataset.view);
  });
}

// Escape key closes/collapses inspector
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    elements.inspector.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "inspector-empty";
    const icon = document.createElement("span");
    icon.className = "inspector-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = "\u25CE";
    const heading = document.createElement("h2");
    heading.textContent = "Select visual evidence";
    const hint = document.createElement("span");
    hint.textContent = "Details and exact excerpts appear here on demand.";
    empty.append(icon, heading, hint);
    elements.inspector.append(empty);
  }
});

loadFocus({ kind: "library", label: "Strategy library" });
