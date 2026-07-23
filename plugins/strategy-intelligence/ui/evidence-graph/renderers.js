const SVG_NS = "http://www.w3.org/2000/svg";

function svgElement(name, attributes = {}) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) {
    element.setAttribute(key, String(value));
  }
  return element;
}

function clear(element) {
  element.replaceChildren();
}

function emptyVisual(container, message) {
  const empty = document.createElement("div");
  empty.className = "empty-visual";
  empty.textContent = message;
  container.append(empty);
}

function activate(element, node, onSelect, onFocus) {
  element.setAttribute("tabindex", "0");
  element.setAttribute("role", "button");
  element.setAttribute("aria-label", node.aria_label || node.label || node.id);
  element.addEventListener("click", () => onSelect(node));
  element.addEventListener("dblclick", () => onFocus(node));
  element.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      onFocus(node);
    } else if (event.key === " ") {
      event.preventDefault();
      onSelect(node);
    }
  });
}

function truncate(text, maximum = 28) {
  const value = String(text || "");
  return value.length <= maximum ? value : `${value.slice(0, maximum - 1)}…`;
}

export function trustedEvidenceHref(value) {
  if (typeof value !== "string" || !value.startsWith("/source/")) return null;
  if (/[\u0000-\u001f\u007f\\]/.test(value)) return null;
  const hashIndex = value.indexOf("#");
  if (hashIndex < 0 || value.indexOf("#", hashIndex + 1) >= 0) return null;
  const pathname = value.slice(0, hashIndex);
  const rawFragment = value.slice(hashIndex + 1);
  if (!rawFragment || pathname.includes("?")) return null;
  const parts = pathname.split("/").filter(Boolean);
  if (parts.length !== 2 || parts[0] !== "source") return null;
  let fragment;
  try {
    fragment = decodeURIComponent(rawFragment);
  } catch {
    return null;
  }
  if (
    !/^rev_[a-zA-Z0-9_-]+$/.test(parts[1]) ||
    !fragment ||
    /[\u0000-\u001f\u007f]/.test(fragment)
  ) {
    return null;
  }
  return value;
}

function edgeInspectionNode(edge, response, index) {
  const evidence = Array.isArray(edge.evidence) ? edge.evidence : [];
  const temporal =
    edge.temporal && typeof edge.temporal === "object" ? edge.temporal : {};
  const provenance = edge.derived || edge.system_derived ? "derived" : "direct";
  return {
    id: edge.id || `graph-path:${index}`,
    kind: "graph_path",
    label: edge.label || edge.kind || `Graph path ${index + 1}`,
    badges: [
      edge.direction || (edge.directed ? "forward" : "both"),
      provenance,
      ...(edge.truncated || response.projection.truncated ? ["truncated"] : []),
    ],
    details: {
      source: edge.source,
      target: edge.target,
      relation: edge.kind,
      direction: edge.direction || (edge.directed ? "forward" : "both"),
      directed: Boolean(edge.directed),
      direct: Boolean(edge.direct),
      derived: Boolean(edge.derived),
      system_derived: Boolean(edge.system_derived),
      rule_id: edge.rule_id || null,
      derivation_rule_ids: edge.derivation_rule_ids || [],
      supporting_relationship_ids: edge.supporting_relationship_ids || [],
      path_relationship_ids: edge.path_relationship_ids || [],
      evidence,
      temporal,
      truncated: Boolean(edge.truncated || response.projection.truncated),
    },
  };
}

function activateEdge(element, edge, response, index, onInspect) {
  const inspection = edgeInspectionNode(edge, response, index);
  element.setAttribute("tabindex", "0");
  element.setAttribute("role", "button");
  element.setAttribute("aria-label", edge.aria_label || inspection.label);
  element.addEventListener("click", () => onInspect(inspection));
  element.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onInspect(inspection);
    }
  });
}

function renderGraphQuerySummary(container, response, handlers) {
  const graphQuery = response.metrics?.graph_query;
  if (!graphQuery || typeof graphQuery !== "object") return;
  const strip = document.createElement("section");
  strip.className = "graph-query-strip";
  strip.setAttribute("aria-label", "Graph query evidence paths");

  const summary = document.createElement("div");
  summary.className = "graph-query-summary";
  const label = document.createElement("strong");
  label.textContent = "Graph paths";
  const status = document.createElement("span");
  status.className = "badge";
  status.textContent = graphQuery.status || "unknown";
  summary.append(label, status);
  if (graphQuery.truncated) {
    const truncated = document.createElement("span");
    truncated.className = "badge badge-warning";
    truncated.textContent = "truncated";
    summary.append(truncated);
  }
  strip.append(summary);

  const paths = Array.isArray(graphQuery.final_result)
    ? graphQuery.final_result.slice(0, 8)
    : [];
  if (paths.length) {
    const list = document.createElement("div");
    list.className = "graph-path-list";
    paths.forEach((path, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "graph-path-button";
      const provenance =
        path.derived || path.system_derived ? "derived" : "direct";
      const evidenceCount = Array.isArray(path.evidence)
        ? path.evidence.length
        : 0;
      button.textContent =
        `Path ${index + 1} · ${provenance} · ${evidenceCount} evidence`;
      button.addEventListener("click", () =>
        handlers.onInspect(
          edgeInspectionNode(
            {
              ...path,
              id: path.id || `graph-query-path:${index}`,
              label: `Graph path ${index + 1}`,
              truncated: Boolean(path.truncated || graphQuery.truncated),
            },
            response,
            index,
          ),
        ),
      );
      list.append(button);
    });
    strip.append(list);
  }
  container.append(strip);
}

function renderLibrary(container, response, handlers) {
  const nodes = response.projection.nodes;

  // Multi-source filter (5B)
  if (nodes.length > 3) {
    const filterBar = document.createElement("div");
    filterBar.className = "library-filter";
    const searchInput = document.createElement("input");
    searchInput.type = "search";
    searchInput.placeholder = "Filter sources…";
    searchInput.setAttribute("aria-label", "Filter sources");
    filterBar.append(searchInput);
    container.append(filterBar);

    const grid = document.createElement("div");
    grid.className = "source-grid";
    container.append(grid);

    function renderCards(items) {
      grid.replaceChildren();
      for (const node of items) {
        grid.append(buildSourceCard(node, handlers));
      }
    }
    renderCards(nodes);
    searchInput.addEventListener("input", () => {
      const q = searchInput.value.trim().toLowerCase();
      if (!q) { renderCards(nodes); return; }
      renderCards(nodes.filter((n) =>
        (n.label || "").toLowerCase().includes(q) ||
        (n.source_kind || "").toLowerCase().includes(q),
      ));
    });
  } else {
    const grid = document.createElement("div");
    grid.className = "source-grid";
    for (const node of nodes) {
      grid.append(buildSourceCard(node, handlers));
    }
    container.append(grid);
  }

  // Low-density state: purposeful panel when library has few sources
  if (nodes.length <= 2) {
    const panel = document.createElement("div");
    panel.className = "library-warmup";
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-label", "Library status");
    const heading = document.createElement("h3");
    heading.textContent = nodes.length === 1
      ? "Library is warming up"
      : "Building cross-source connections";
    const summary = document.createElement("p");
    const sourceWord = nodes.length === 1 ? "1 source" : `${nodes.length} sources`;
    const coverage = nodes.length
      ? Math.round(Number(nodes[0].completion_ratio || 0) * 100)
      : 0;
    summary.textContent = nodes.length === 1
      ? `${sourceWord} · Ingestion coverage: ${coverage}% · Cross-source connections: available after another source is added`
      : `${sourceWord} · Cross-source connections will appear when evidence-backed overlap exists`;
    const actions = document.createElement("div");
    actions.className = "warmup-actions";
    if (nodes.length) {
      const explore = document.createElement("button");
      explore.type = "button";
      explore.textContent = "Explore concepts";
      explore.addEventListener("click", () => handlers.onFocus(nodes[0]));
      const audit = document.createElement("button");
      audit.type = "button";
      audit.textContent = "Audit source structure";
      audit.addEventListener("click", () => handlers.onFocus({ ...nodes[0], view: "structure" }));
      const evidence = document.createElement("button");
      evidence.type = "button";
      evidence.textContent = "Open source evidence";
      evidence.addEventListener("click", () => handlers.onFocus({ ...nodes[0], view: "evidence" }));
      actions.append(explore, audit, evidence);
    }
    panel.append(heading, summary, actions);
    container.append(panel);
  }
}

function buildSourceCard(node, handlers) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "source-card";
  button.dataset.state = node.state;
  button.setAttribute("aria-label", node.aria_label || node.label);

  const ring = svgElement("svg", {
    class: "progress-ring",
    viewBox: "0 0 64 64",
    "aria-hidden": "true",
  });
  const track = svgElement("circle", {
    class: "track",
    cx: 32,
    cy: 32,
    r: 25,
  });
  const circumference = 2 * Math.PI * 25;
  const value = svgElement("circle", {
    class: "value",
    cx: 32,
    cy: 32,
    r: 25,
    "stroke-dasharray": circumference,
    "stroke-dashoffset":
      circumference * (1 - Number(node.completion_ratio || 0)),
  });
  const text = svgElement("text", { x: 32, y: 35 });
  text.textContent = `${Math.round(Number(node.completion_ratio || 0) * 100)}%`;
  ring.append(track, value, text);

  const copy = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = node.label;
  const status = document.createElement("span");
  status.textContent = `${node.state} · ${node.source_kind || "source"}`;
  const yield_ = document.createElement("span");
  yield_.className = "source-yield";
  const concepts = node.concept_count ?? "–";
  const claims = node.claim_count ?? "–";
  const words = node.word_count ? ` · ${node.word_count.toLocaleString()} words` : "";
  yield_.textContent = `${concepts} concepts · ${claims} claims${words}`;
  copy.append(title, status, yield_);

  // Unresolved indicator (5A)
  if (node.unresolved_count > 0) {
    const unresolved = document.createElement("span");
    unresolved.className = "source-unresolved";
    unresolved.textContent = `${node.unresolved_count} unresolved`;
    copy.append(unresolved);
  }

  button.append(ring, copy);
  button.addEventListener("click", () => handlers.onFocus(node));
  return button;
}

function renderSourceOverview(container, response, handlers) {
  const overview = response.overview || response.projection.overview;
  if (!overview) {
    emptyVisual(container, "No overview data is available for this source.");
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "source-overview";

  // Semantic yield summary with curated labels
  const yield_ = overview.semantic_yield || {};
  const yieldLabels = {
    object_count: "Concepts",
    claim_count: "Claims",
    evidence_count: "Evidence excerpts",
    relationship_count: "Relationships",
    unresolved_count: "Unresolved",
    cross_source_object_count: "Cross-source concepts",
  };
  const summaryBar = document.createElement("div");
  summaryBar.className = "overview-yield";
  summaryBar.setAttribute("aria-label", "Semantic yield");
  for (const [key, val] of Object.entries(yield_)) {
    if (val === null || typeof val === "object") continue;
    const chip = document.createElement("span");
    chip.className = "metric-chip";
    const label = yieldLabels[key] || key.replaceAll("_", " ");
    chip.textContent = `${label}: ${val}`;
    summaryBar.append(chip);
  }
  if (summaryBar.childElementCount) wrapper.append(summaryBar);

  // Cross-source state
  const crossState = overview.cross_source_state;
  if (crossState) {
    const cross = document.createElement("p");
    cross.className = "overview-cross-source";
    const labels = {
      unavailable_one_source: "Cross-source connections: available after another source is added",
      available: "Cross-source connections: evidence-backed overlap detected",
      no_evidence_backed_overlap: "Cross-source connections: no evidence-backed overlap yet",
    };
    cross.textContent = labels[crossState] || crossState;
    wrapper.append(cross);
  }

  // Semantic clusters
  const clusters = Array.isArray(overview.clusters) ? overview.clusters : [];
  if (!clusters.length) {
    const noObjects = document.createElement("div");
    noObjects.className = "overview-empty";
    const msg = document.createElement("p");
    msg.textContent = "No semantic objects have been extracted from this source yet.";
    const actions = document.createElement("div");
    actions.className = "warmup-actions";
    const audit = document.createElement("button");
    audit.type = "button";
    audit.textContent = "Audit source structure";
    audit.addEventListener("click", () => {
      const focus = response.focus;
      handlers.onFocus({ ...focus, view: "structure" });
    });
    const evidence = document.createElement("button");
    evidence.type = "button";
    evidence.textContent = "Open source evidence";
    evidence.addEventListener("click", () => {
      const focus = response.focus;
      handlers.onFocus({ ...focus, view: "evidence" });
    });
    actions.append(audit, evidence);
    noObjects.append(msg, actions);
    wrapper.append(noObjects);
  } else {
    const grid = document.createElement("div");
    grid.className = "cluster-grid";
    for (const cluster of clusters.slice(0, 8)) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "cluster-card";
      card.setAttribute("aria-label",
        `${cluster.label || cluster.object_type || "Cluster"}: ${cluster.object_count || 0} objects`);
      const label = document.createElement("strong");
      label.textContent = cluster.label || cluster.object_type || "Concepts";
      const count = document.createElement("span");
      count.className = "cluster-count";
      count.textContent = `${cluster.object_count || 0} objects`;
      card.append(label, count);
      if (cluster.representative_excerpt) {
        const excerpt = document.createElement("blockquote");
        excerpt.textContent = cluster.representative_excerpt;
        card.append(excerpt);
      }
      // Strongest relationships
      const rels = Array.isArray(cluster.strongest_relationships) ? cluster.strongest_relationships : [];
      if (rels.length) {
        const relList = document.createElement("ul");
        relList.className = "cluster-relations";
        for (const rel of rels.slice(0, 3)) {
          const li = document.createElement("li");
          li.textContent = `${rel.from_label || rel.from_object_id} → ${rel.relation || rel.kind || "related"} → ${rel.to_label || rel.to_object_id}`;
          relList.append(li);
        }
        card.append(relList);
      }
      if (cluster.representative_object_id) {
        card.addEventListener("click", () =>
          handlers.onFocus({
            kind: "object",
            id: cluster.representative_object_id,
            object_id: cluster.representative_object_id,
            label: cluster.label || cluster.object_type || "Concept",
          }),
        );
      } else {
        card.addEventListener("click", () => handlers.onSelect(cluster));
      }
      grid.append(card);
    }
    wrapper.append(grid);
  }

  // 7A: Cross-source bridges when overlap is available
  if (crossState === "available" && overview.cross_source_bridges) {
    const bridges = Array.isArray(overview.cross_source_bridges) ? overview.cross_source_bridges : [];
    if (bridges.length) {
      const bridgeSection = document.createElement("section");
      bridgeSection.className = "cross-source-bridges";
      const heading = document.createElement("h3");
      heading.textContent = "Cross-source bridges";
      bridgeSection.append(heading);
      for (const bridge of bridges.slice(0, 6)) {
        const card = document.createElement("div");
        card.className = "bridge-card";
        const label = document.createElement("strong");
        label.textContent = bridge.label || bridge.object_id || "Shared concept";
        card.append(label);
        if (bridge.sources) {
          const srcList = document.createElement("span");
          srcList.className = "bridge-sources";
          srcList.textContent = Array.isArray(bridge.sources) ? bridge.sources.join(" · ") : bridge.sources;
          card.append(srcList);
        }
        if (bridge.object_id) {
          card.addEventListener("click", () =>
            handlers.onFocus({
              kind: "object",
              id: bridge.object_id,
              object_id: bridge.object_id,
              label: bridge.label || "Shared concept",
            }),
          );
          card.setAttribute("tabindex", "0");
          card.setAttribute("role", "button");
        }
        bridgeSection.append(card);
      }
      wrapper.append(bridgeSection);
    }
  }

  container.append(wrapper);
}

function renderEvidenceMode(container, response, handlers) {
  const evidence = response.evidence || response.projection.evidence || [];
  if (!evidence.length) {
    // Fallback: if no evidence data, show nodes as before
    const nodes = response.projection.nodes;
    if (!nodes.length) {
      emptyVisual(container, "No evidence excerpts are available for this source yet.");
      return;
    }
    renderEvidenceFallback(container, response, handlers);
    return;
  }

  const wrapper = document.createElement("div");
  wrapper.className = "evidence-list";

  // Search filter (4B)
  const filterBar = document.createElement("div");
  filterBar.className = "evidence-filter";
  const searchInput = document.createElement("input");
  searchInput.type = "search";
  searchInput.placeholder = "Filter excerpts…";
  searchInput.setAttribute("aria-label", "Filter evidence excerpts");
  const countLabel = document.createElement("span");
  countLabel.className = "evidence-count-label";
  countLabel.textContent = `${evidence.length} excerpts`;
  filterBar.append(searchInput, countLabel);
  wrapper.append(filterBar);

  const listContainer = document.createElement("div");
  listContainer.setAttribute("role", "list");
  listContainer.setAttribute("aria-label", "Source evidence excerpts");

  function renderExcerpts(items) {
    listContainer.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "evidence-empty-filter";
      empty.textContent = "No excerpts match your filter.";
      listContainer.append(empty);
      return;
    }
    for (const item of items.slice(0, 40)) {
      const card = document.createElement("article");
      card.className = "evidence-card";
      card.setAttribute("role", "listitem");

      const meta = document.createElement("div");
      meta.className = "evidence-meta";
      if (item.evidence_role) {
        const roleBadge = document.createElement("span");
        roleBadge.className = "badge";
        roleBadge.textContent = item.evidence_role;
        meta.append(roleBadge);
      }
      if (item.object_label) {
        const objBadge = document.createElement("span");
        objBadge.className = "badge badge-object";
        objBadge.textContent = item.object_label;
        meta.append(objBadge);
      }
      card.append(meta);

      if (item.exact_excerpt) {
        const excerpt = document.createElement("blockquote");
        excerpt.className = "evidence-excerpt";
        excerpt.textContent = item.exact_excerpt;
        card.append(excerpt);
      }

      if (item.section_label) {
        const section = document.createElement("span");
        section.className = "evidence-section-label";
        section.textContent = item.section_label;
        card.append(section);
      }

      // Deep-link action
      if (item.source_href) {
        const link = document.createElement("a");
        link.className = "evidence-deeplink";
        link.textContent = "Open in source";
        link.href = item.source_href;
        link.target = "_blank";
        link.rel = "noopener";
        card.append(link);
      }

      activate(card, item, handlers.onSelect, handlers.onFocus);
      listContainer.append(card);
    }
  }

  renderExcerpts(evidence);

  searchInput.addEventListener("input", () => {
    const query = searchInput.value.trim().toLowerCase();
    if (!query) {
      countLabel.textContent = `${evidence.length} excerpts`;
      renderExcerpts(evidence);
      return;
    }
    const filtered = evidence.filter((item) =>
      (item.exact_excerpt || "").toLowerCase().includes(query) ||
      (item.object_label || "").toLowerCase().includes(query) ||
      (item.section_label || "").toLowerCase().includes(query),
    );
    countLabel.textContent = `${filtered.length} of ${evidence.length} excerpts`;
    renderExcerpts(filtered);
  });

  wrapper.append(listContainer);
  container.append(wrapper);
}

function renderEvidenceFallback(container, response, handlers) {
  const nodes = response.projection.nodes;
  const wrapper = document.createElement("div");
  wrapper.className = "evidence-list";
  wrapper.setAttribute("role", "list");
  wrapper.setAttribute("aria-label", "Source evidence excerpts");
  const bySection = new Map();
  for (const node of nodes) {
    const section = node.section_label || node.parent_label || `Section ${Number(node.depth || 0) + 1}`;
    if (!bySection.has(section)) bySection.set(section, []);
    bySection.get(section).push(node);
  }
  for (const [section, items] of bySection) {
    const group = document.createElement("section");
    group.className = "evidence-section";
    const heading = document.createElement("h3");
    heading.textContent = section;
    group.append(heading);
    for (const item of items.slice(0, 12)) {
      const card = document.createElement("article");
      card.className = "evidence-card";
      card.setAttribute("role", "listitem");
      const label = document.createElement("p");
      label.className = "evidence-label";
      label.textContent = item.label || item.id;
      card.append(label);
      activate(card, item, handlers.onSelect, handlers.onFocus);
      group.append(card);
    }
    wrapper.append(group);
  }
  container.append(wrapper);
}

function renderCoverage(container, response, handlers) {
  const nodes = response.projection.nodes;
  if (!nodes.length) {
    emptyVisual(container, "No structural coverage is available yet.");
    return;
  }
  const width = 1100;
  const rowHeight = 62;
  const maxDepth = Math.max(...nodes.map((node) => Number(node.depth || 0)));
  const height = Math.max(520, (maxDepth + 1) * rowHeight + 70);
  const svg = svgElement("svg", {
    class: "coverage-map",
    viewBox: `0 0 ${width} ${height}`,
    "aria-label": "Reading-order source coverage map (structure audit view)",
  });
  const byDepth = new Map();
  for (const node of nodes) {
    const depth = Number(node.depth || 0);
    if (!byDepth.has(depth)) byDepth.set(depth, []);
    byDepth.get(depth).push(node);
  }
  const MIN_NODE_WIDTH = 64;
  for (const [depth, row] of [...byDepth.entries()].sort((a, b) => a[0] - b[0])) {
    const total = row.reduce((sum, node) => sum + Number(node.weight || 1), 0);
    const available = width - 48;
    let cursor = 24;

    // Aggregate siblings that would be below MIN_NODE_WIDTH
    const rendered = [];
    const aggregated = [];
    for (const node of row) {
      const nodeWidth = (Number(node.weight || 1) / total) * available;
      if (nodeWidth < MIN_NODE_WIDTH && row.length > 3) {
        aggregated.push(node);
      } else {
        rendered.push(node);
      }
    }

    for (const node of rendered) {
      const nodeWidth = Math.max(MIN_NODE_WIDTH, (Number(node.weight || 1) / total) * available);
      const group = svgElement("g", {
        class: "visual-node",
        "data-state": node.state,
        transform: `translate(${cursor}, ${24 + depth * rowHeight})`,
      });
      const rect = svgElement("rect", {
        class: "node-shape",
        x: 0,
        y: 0,
        width: Math.max(22, nodeWidth - 4),
        height: 42,
        rx: 7,
      });
      const title = svgElement("title");
      title.textContent = node.aria_label || node.label;
      const label = svgElement("text", { x: 9, y: 25 });
      label.textContent = truncate(node.label, Math.max(6, Math.floor(nodeWidth / 7)));
      group.append(rect, title, label);
      activate(group, node, handlers.onSelect, handlers.onFocus);
      svg.append(group);
      cursor += nodeWidth;
    }

    // Render aggregated small siblings as a single summary control
    if (aggregated.length) {
      const aggWidth = Math.max(MIN_NODE_WIDTH, (aggregated.reduce((s, n) => s + Number(n.weight || 1), 0) / total) * available);
      const group = svgElement("g", {
        class: "visual-node aggregate-node",
        "data-state": "aggregated",
        transform: `translate(${cursor}, ${24 + depth * rowHeight})`,
      });
      const rect = svgElement("rect", {
        class: "node-shape",
        x: 0,
        y: 0,
        width: Math.max(22, aggWidth - 4),
        height: 42,
        rx: 7,
      });
      const title = svgElement("title");
      title.textContent = `${aggregated.length} small sections (aggregated for legibility)`;
      const label = svgElement("text", { x: 9, y: 25 });
      label.textContent = `+${aggregated.length} sections`;
      group.append(rect, title, label);
      const aggNode = {
        id: `aggregate:depth-${depth}`,
        kind: "aggregate",
        label: `${aggregated.length} small sections at depth ${depth}`,
        aria_label: `${aggregated.length} small sections aggregated for legibility`,
        children: aggregated,
      };
      activate(group, aggNode, handlers.onSelect, handlers.onFocus);
      svg.append(group);
    }
  }
  container.append(svg);
}

function graphPositions(nodes, width, height) {
  const positions = new Map();
  if (!nodes.length) return positions;
  const focusIndex = nodes.findIndex((node) =>
    Array.isArray(node.badges) && node.badges.includes("focus"),
  );
  const focus = nodes[focusIndex >= 0 ? focusIndex : 0];
  positions.set(focus.id, { x: width / 2, y: height / 2 });
  const remaining = nodes.filter((node) => node.id !== focus.id);

  // 3A: Group by object_type into sectors
  const groups = new Map();
  for (const node of remaining) {
    const type = node.object_type || node.kind || "other";
    if (!groups.has(type)) groups.set(type, []);
    groups.get(type).push(node);
  }
  const groupEntries = [...groups.entries()];
  const sectorAngle = (Math.PI * 2) / Math.max(groupEntries.length, 1);
  const baseRadius = Math.min(width, height) * 0.33;
  const MIN_DISTANCE = 70; // 3B: collision avoidance

  groupEntries.forEach(([, groupNodes], groupIndex) => {
    const sectorStart = -Math.PI / 2 + groupIndex * sectorAngle;
    const spread = sectorAngle * 0.8;
    groupNodes.forEach((node, nodeIndex) => {
      const t = groupNodes.length === 1 ? 0.5 : nodeIndex / (groupNodes.length - 1);
      const angle = sectorStart + spread * (t - 0.5) + sectorAngle * 0.1;
      const radiusJitter = baseRadius + (nodeIndex % 3) * 28;
      let x = width / 2 + Math.cos(angle) * radiusJitter;
      let y = height / 2 + Math.sin(angle) * radiusJitter;
      // 3B: push away from existing positions if too close
      for (const [, pos] of positions) {
        const dx = x - pos.x;
        const dy = y - pos.y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        if (dist < MIN_DISTANCE && dist > 0) {
          const push = (MIN_DISTANCE - dist) / dist;
          x += dx * push;
          y += dy * push;
        }
      }
      // Clamp to viewport
      x = Math.max(50, Math.min(width - 50, x));
      y = Math.max(50, Math.min(height - 50, y));
      positions.set(node.id, { x, y });
    });
  });
  return positions;
}

const MAX_VISIBLE_CURVES = 12;

function curvePath(source, target, index, total) {
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const dist = Math.sqrt(dx * dx + dy * dy) || 1;
  // Perpendicular offset for bow, staggered by index to avoid overlap
  const offset = Math.min(dist * 0.18, 40) * (index % 2 === 0 ? 1 : -1);
  const midX = (source.x + target.x) / 2 + (-dy / dist) * offset;
  const midY = (source.y + target.y) / 2 + (dx / dist) * offset;
  return `M ${source.x} ${source.y} Q ${midX} ${midY} ${target.x} ${target.y}`;
}

function edgeWidthTier(edge) {
  const count = Array.isArray(edge.evidence)
    ? edge.evidence.length
    : edge.evidence_count || 0;
  if (count >= 4) return 3;
  if (count >= 2) return 2;
  return 1;
}

function renderGraph(container, response, handlers) {
  const nodes = response.projection.nodes;
  if (!nodes.length) {
    emptyVisual(container, "No connected knowledge is available for this focus.");
    return;
  }
  renderGraphQuerySummary(container, response, handlers);
  const width = 1100;
  const height = 620;
  const positions = graphPositions(nodes, width, height);
  const svg = svgElement("svg", {
    class: "graph-map",
    viewBox: `0 0 ${width} ${height}`,
    "aria-label": "Bounded local evidence graph",
  });
  const defs = svgElement("defs");
  const marker = svgElement("marker", {
    id: "arrow",
    viewBox: "0 0 10 10",
    refX: 8,
    refY: 5,
    markerWidth: 6,
    markerHeight: 6,
    orient: "auto-start-reverse",
  });
  marker.append(svgElement("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "#6f7b91" }));
  defs.append(marker);
  svg.append(defs);

  // Rank edges: direct evidence-backed first, then derived; cap at MAX_VISIBLE_CURVES
  const allEdges = response.projection.edges || [];
  const ranked = [...allEdges].sort((a, b) => {
    const aDerived = a.derived || a.system_derived ? 1 : 0;
    const bDerived = b.derived || b.system_derived ? 1 : 0;
    if (aDerived !== bDerived) return aDerived - bDerived;
    const aEv = Array.isArray(a.evidence) ? a.evidence.length : a.evidence_count || 0;
    const bEv = Array.isArray(b.evidence) ? b.evidence.length : b.evidence_count || 0;
    return bEv - aEv;
  });
  const visibleEdges = ranked.slice(0, MAX_VISIBLE_CURVES);
  const hiddenCount = ranked.length - visibleEdges.length;

  visibleEdges.forEach((edge, index) => {
    const source = positions.get(edge.source);
    const target = positions.get(edge.target);
    if (!source || !target) return;
    const provenance = edge.derived || edge.system_derived ? "derived" : "direct";
    const group = svgElement("g", {
      class: "graph-edge",
      "data-provenance": provenance,
      "data-direction": edge.direction || (edge.directed ? "forward" : "both"),
    });
    const tier = edgeWidthTier(edge);
    const pathD = curvePath(source, target, index, visibleEdges.length);
    const curve = svgElement("path", {
      class: "edge",
      d: pathD,
      "data-polarity": edge.polarity || "supportive",
      "stroke-width": 1 + tier * 0.7,
      "marker-end": edge.directed ? "url(#arrow)" : "",
    });
    const hitbox = svgElement("path", {
      class: "edge-hitbox",
      d: pathD,
    });
    const title = svgElement("title");
    const evidenceCount = Array.isArray(edge.evidence)
      ? edge.evidence.length
      : edge.evidence_count || 0;
    title.textContent =
      `${edge.kind}; ${edge.direction || "forward"}; ${provenance}; ` +
      `${evidenceCount} evidence; width tier ${tier}` +
      `${edge.truncated ? "; truncated" : ""}`;
    group.append(curve, hitbox, title);
    // 3D: Derived label on derived edges
    if (provenance === "derived") {
      const midX = (source.x + target.x) / 2;
      const midY = (source.y + target.y) / 2 - 8;
      const derivedLabel = svgElement("text", {
        class: "edge-derived-label",
        x: midX,
        y: midY,
        "text-anchor": "middle",
        "font-size": "9",
      });
      derivedLabel.textContent = "derived";
      group.append(derivedLabel);
    }
    activateEdge(group, edge, response, index, handlers.onInspect);
    svg.append(group);
  });

  // +N more relationships control (3F: actionable)
  if (hiddenCount > 0) {
    const moreGroup = svgElement("g", {
      class: "graph-edge more-edges",
      transform: `translate(${width - 120}, ${height - 30})`,
    });
    const moreRect = svgElement("rect", {
      class: "node-shape",
      x: 0,
      y: -14,
      width: 110,
      height: 28,
      rx: 14,
    });
    const moreText = svgElement("text", { x: 55, y: 4, "text-anchor": "middle" });
    moreText.textContent = `+${hiddenCount} more`;
    const moreTitle = svgElement("title");
    moreTitle.textContent = `Click to show ${hiddenCount} additional relationships`;
    moreGroup.append(moreRect, moreText, moreTitle);
    moreGroup.setAttribute("tabindex", "0");
    moreGroup.setAttribute("role", "button");
    moreGroup.setAttribute("aria-label", `Show ${hiddenCount} additional relationships`);
    moreGroup.addEventListener("click", () => {
      // Re-render with expanded limit
      container.replaceChildren();
      renderGraphExpanded(container, response, handlers, MAX_VISIBLE_CURVES + hiddenCount);
    });
    moreGroup.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        container.replaceChildren();
        renderGraphExpanded(container, response, handlers, MAX_VISIBLE_CURVES + hiddenCount);
      }
    });
    svg.append(moreGroup);
  }

  for (const node of nodes) {
    const position = positions.get(node.id);
    if (!position) continue;
    const group = svgElement("g", {
      class: "visual-node",
      "data-state": node.state || "current",
      transform: `translate(${position.x}, ${position.y})`,
    });
    const shape =
      node.kind === "evidence_stack"
        ? svgElement("rect", {
            class: "node-shape",
            x: -58,
            y: -25,
            width: 116,
            height: 50,
            rx: 9,
          })
        : svgElement("circle", {
            class: "node-shape",
            cx: 0,
            cy: 0,
            r: node.badges?.includes("focus") ? 42 : 33,
          });
    const title = svgElement("title");
    title.textContent = node.aria_label || node.label;
    const label = svgElement("text", {
      x: 0,
      y: node.kind === "evidence_stack" ? 4 : 52,
      "text-anchor": "middle",
    });
    label.textContent = truncate(node.label, 24);
    group.append(shape, title, label);

    // 7B: Hover preview tooltip
    if (node.excerpt || node.representative_excerpt) {
      const preview = svgElement("text", {
        class: "node-hover-preview",
        x: 0,
        y: node.kind === "evidence_stack" ? 38 : -44,
        "text-anchor": "middle",
        "font-size": "9",
        opacity: 0,
      });
      preview.textContent = truncate(node.excerpt || node.representative_excerpt, 48);
      group.append(preview);
      group.addEventListener("mouseenter", () => preview.setAttribute("opacity", "1"));
      group.addEventListener("mouseleave", () => preview.setAttribute("opacity", "0"));
    }

    activate(group, node, handlers.onSelect, handlers.onFocus);
    svg.append(group);
  }

  // Legend (3E: includes width tiers)
  const legend = svgElement("g", {
    class: "graph-legend",
    transform: "translate(16, 16)",
    "aria-label": "Graph legend",
  });
  const legendItems = [
    { label: "Direct", dash: "" },
    { label: "Derived", dash: "5 4" },
    { label: "Contradictory", dash: "7 4" },
  ];
  legendItems.forEach((item, i) => {
    const line = svgElement("line", {
      class: "edge",
      x1: 0,
      y1: i * 18,
      x2: 24,
      y2: i * 18,
      "stroke-dasharray": item.dash || "none",
    });
    const text = svgElement("text", { x: 30, y: i * 18 + 4 });
    text.textContent = item.label;
    legend.append(line, text);
  });
  // Width tier legend
  const tierY = legendItems.length * 18 + 6;
  const tierLabel = svgElement("text", { x: 0, y: tierY, "font-size": "9" });
  tierLabel.textContent = "Width = evidence count:";
  legend.append(tierLabel);
  const tiers = [
    { label: "1 (1)", w: 1.7 },
    { label: "2 (2-3)", w: 2.4 },
    { label: "3 (4+)", w: 3.1 },
  ];
  tiers.forEach((t, i) => {
    const line = svgElement("line", {
      class: "edge",
      x1: 0,
      y1: tierY + 14 + i * 14,
      x2: 24,
      y2: tierY + 14 + i * 14,
      "stroke-width": t.w,
    });
    const text = svgElement("text", { x: 30, y: tierY + 18 + i * 14, "font-size": "9" });
    text.textContent = t.label;
    legend.append(line, text);
  });
  svg.append(legend);
  container.append(svg);
}

function renderGraphExpanded(container, response, handlers, limit) {
  // Re-render graph with expanded edge limit (no +N button)
  const nodes = response.projection.nodes;
  if (!nodes.length) return;
  renderGraphQuerySummary(container, response, handlers);
  const width = 1100;
  const height = 620;
  const positions = graphPositions(nodes, width, height);
  const svg = svgElement("svg", {
    class: "graph-map",
    viewBox: `0 0 ${width} ${height}`,
    "aria-label": "Bounded local evidence graph (expanded)",
  });
  const defs = svgElement("defs");
  const marker = svgElement("marker", {
    id: "arrow",
    viewBox: "0 0 10 10",
    refX: 8,
    refY: 5,
    markerWidth: 6,
    markerHeight: 6,
    orient: "auto-start-reverse",
  });
  marker.append(svgElement("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "#6f7b91" }));
  defs.append(marker);
  svg.append(defs);

  const allEdges = response.projection.edges || [];
  const ranked = [...allEdges].sort((a, b) => {
    const aDerived = a.derived || a.system_derived ? 1 : 0;
    const bDerived = b.derived || b.system_derived ? 1 : 0;
    if (aDerived !== bDerived) return aDerived - bDerived;
    const aEv = Array.isArray(a.evidence) ? a.evidence.length : a.evidence_count || 0;
    const bEv = Array.isArray(b.evidence) ? b.evidence.length : b.evidence_count || 0;
    return bEv - aEv;
  });
  const visibleEdges = ranked.slice(0, limit);

  visibleEdges.forEach((edge, index) => {
    const source = positions.get(edge.source);
    const target = positions.get(edge.target);
    if (!source || !target) return;
    const provenance = edge.derived || edge.system_derived ? "derived" : "direct";
    const group = svgElement("g", {
      class: "graph-edge",
      "data-provenance": provenance,
    });
    const tier = edgeWidthTier(edge);
    const pathD = curvePath(source, target, index, visibleEdges.length);
    const curve = svgElement("path", {
      class: "edge",
      d: pathD,
      "stroke-width": 1 + tier * 0.7,
      "marker-end": edge.directed ? "url(#arrow)" : "",
    });
    const hitbox = svgElement("path", { class: "edge-hitbox", d: pathD });
    const title = svgElement("title");
    title.textContent = `${edge.kind}; ${provenance}; tier ${tier}`;
    group.append(curve, hitbox, title);
    if (provenance === "derived") {
      const midX = (source.x + target.x) / 2;
      const midY = (source.y + target.y) / 2 - 8;
      const dl = svgElement("text", { class: "edge-derived-label", x: midX, y: midY, "text-anchor": "middle", "font-size": "9" });
      dl.textContent = "derived";
      group.append(dl);
    }
    activateEdge(group, edge, response, index, handlers.onInspect);
    svg.append(group);
  });

  for (const node of nodes) {
    const position = positions.get(node.id);
    if (!position) continue;
    const group = svgElement("g", {
      class: "visual-node",
      "data-state": node.state || "current",
      transform: `translate(${position.x}, ${position.y})`,
    });
    const shape = node.kind === "evidence_stack"
      ? svgElement("rect", { class: "node-shape", x: -58, y: -25, width: 116, height: 50, rx: 9 })
      : svgElement("circle", { class: "node-shape", cx: 0, cy: 0, r: node.badges?.includes("focus") ? 42 : 33 });
    const title = svgElement("title");
    title.textContent = node.aria_label || node.label;
    const label = svgElement("text", { x: 0, y: node.kind === "evidence_stack" ? 4 : 52, "text-anchor": "middle" });
    label.textContent = truncate(node.label, 24);
    group.append(shape, title, label);
    activate(group, node, handlers.onSelect, handlers.onFocus);
    svg.append(group);
  }
  container.append(svg);
}

function parseDate(value) {
  const timestamp = value ? Date.parse(value) : Number.NaN;
  return Number.isFinite(timestamp) ? timestamp : null;
}

function renderTimeline(container, response, handlers) {
  const nodes = response.projection.nodes;
  if (!nodes.length) {
    emptyVisual(container, "No thinker positions are available yet.");
    return;
  }
  const width = 1100;
  const threadCount = Math.max(...nodes.map((node) => Number(node.thread_index || 0))) + 1;
  const height = Math.max(520, threadCount * 90 + 120);
  const dated = nodes.map((node) => parseDate(node.observed_at)).filter((value) => value !== null);
  const minDate = dated.length ? Math.min(...dated) : 0;
  const maxDate = dated.length ? Math.max(...dated) : minDate + 1;
  const unknownX = width - 85;
  const xFor = (node) => {
    const date = parseDate(node.observed_at);
    if (date === null) return unknownX;
    return 70 + ((date - minDate) / Math.max(maxDate - minDate, 1)) * (width - 230);
  };
  const yFor = (node) => 80 + Number(node.thread_index || 0) * 90;
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const svg = svgElement("svg", {
    class: "timeline-map",
    viewBox: `0 0 ${width} ${height}`,
    "aria-label": "Thinker position timeline",
  });
  svg.append(
    svgElement("line", {
      class: "edge",
      x1: 70,
      y1: 40,
      x2: width - 160,
      y2: 40,
    }),
  );
  const unknownLabel = svgElement("text", {
    x: unknownX,
    y: 42,
    "text-anchor": "middle",
    fill: "#9ba7ba",
    "font-size": 11,
  });
  unknownLabel.textContent = "date unknown";
  svg.append(unknownLabel);
  for (const edge of response.projection.edges) {
    const source = byId.get(edge.source);
    const target = byId.get(edge.target);
    if (!source || !target) continue;
    const line = svgElement("line", {
      class: "edge",
      "data-polarity": edge.polarity || "temporal",
      x1: xFor(source),
      y1: yFor(source),
      x2: xFor(target),
      y2: yFor(target),
    });
    const title = svgElement("title");
    title.textContent = edge.kind;
    line.append(title);
    svg.append(line);
  }
  for (const node of nodes) {
    const group = svgElement("g", {
      class: "visual-node",
      "data-state": node.state || "unprocessed",
      transform: `translate(${xFor(node)}, ${yFor(node)})`,
    });
    const circle = svgElement("circle", {
      class: "node-shape",
      cx: 0,
      cy: 0,
      r: 16,
    });
    const title = svgElement("title");
    title.textContent = node.aria_label || node.label;
    const label = svgElement("text", {
      x: 0,
      y: 35,
      "text-anchor": "middle",
    });
    label.textContent = truncate(node.label, 22);
    group.append(circle, title, label);
    activate(group, node, handlers.onSelect, handlers.onFocus);
    svg.append(group);
  }
  container.append(svg);
}

export function renderProjection(container, response, handlers) {
  clear(container);
  const kind = response.focus.kind;
  if (kind === "library") {
    renderLibrary(container, response, handlers);
  } else if (kind === "source") {
    const view = response.focus.view || "overview";
    if (view === "overview") {
      renderSourceOverview(container, response, handlers);
    } else if (view === "concepts") {
      renderGraph(container, response, handlers);
    } else if (view === "structure") {
      renderCoverage(container, response, handlers);
    } else if (view === "evidence") {
      renderEvidenceMode(container, response, handlers);
    } else {
      renderSourceOverview(container, response, handlers);
    }
  } else if (kind === "thinker") {
    renderTimeline(container, response, handlers);
  } else {
    renderGraph(container, response, handlers);
  }
}
