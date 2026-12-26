const NS = "http://www.w3.org/2000/svg";
const width = 900;
const height = 490;
const nodeWidth = 164;
const nodeHeight = 53;

export const entityTypes = {
  supplier: {label: "Suppliers", single: "Supplier", icon: "supplier"},
  invoice: {label: "Invoices", single: "Invoice", icon: "evidence"},
  account: {label: "Accounts", single: "Beneficiary account", icon: "account"},
  communication: {label: "Messages", single: "Communication", icon: "message"},
  record: {label: "Records", single: "Supporting record", icon: "history"},
};

const relationshipLabels = {
  account_on_file: "Account on file",
  claims_supplier: "Claims supplier",
  requests_beneficiary: "Requests payment to",
  transaction_for_supplier: "Historical payment for",
  historically_paid_account: "Previously paid to",
  communication_about_invoice: "Discusses invoice",
  change_log_for_invoice: "Records change decision",
  registry_lookup_for_account: "Registry lookup",
  covers_supplier: "Arrangement covers",
  potential_coordination: "Potential coordination",
};

export const readable = value => String(value ?? "").replaceAll("_", " ");
export const relationshipName = edge => relationshipLabels[edge.relation] ?? readable(edge.relation);
export const entityType = kind => Object.hasOwn(entityTypes, kind) ? kind : "record";

export function svg(tag, attrs = {}) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

export function icon(name, attrs = {}) {
  const node = svg("svg", {"aria-hidden": "true", ...attrs});
  node.append(svg("use", {href: `/assets/icons.svg#${name}`}));
  return node;
}

function onlySources(evidence, finding) {
  const ids = new Set(finding?.evidence_ids ?? []);
  return evidence.filter(entry => ids.has(entry.id)).map(entry => entry.source);
}

export function accountSignals(graph, evidence, findings) {
  const find = code => findings.find(finding => finding.code === code);
  const shared = onlySources(evidence, find("shared_beneficiary")).filter(source => source.kind === "invoice");
  const denied = onlySources(evidence, find("unauthorized_beneficiary_change"))
    .filter(source => source.kind === "change_record" && source.decision === "denied");
  const documented = onlySources(evidence, find("documented_shared_arrangement"))
    .filter(source => source.kind === "arrangement" && source.status === "approved");
  const unresolved = onlySources(evidence, find("verification_required")).filter(source => source.kind === "invoice");
  const signals = new Map();
  for (const node of graph.nodes.filter(item => item.kind === "account")) {
    const invoices = shared.filter(item => item.claimed_account === node.id);
    const severalSuppliers = new Set(invoices.map(item => item.supplier_id)).size > 1;
    const disputed = invoices.some(item => denied.some(record => record.invoice_id === item.id));
    if (severalSuppliers && disputed) {
      signals.set(node.id, {tone: "error", label: "Shared · unverified"});
    } else if (unresolved.some(item => item.claimed_account === node.id)) {
      signals.set(node.id, {tone: "warning", label: "Needs verification"});
    } else if (documented.some(item => item.account === node.id)) {
      signals.set(node.id, {tone: "success", label: "Documented"});
    } else if (severalSuppliers) {
      signals.set(node.id, {tone: "warning", label: "Shared beneficiary"});
    }
  }
  return signals;
}

export function selectionFocus(graph, selection) {
  if (!selection || !["node", "edge"].includes(selection.kind)) return null;
  const nodes = new Set();
  const edges = new Set();
  if (selection.kind === "edge") {
    const edge = graph.edges.find(item => item.id === selection.item.id);
    if (!edge) return null;
    nodes.add(edge.source).add(edge.target);
    edges.add(edge.id);
  } else {
    const id = selection.item.id;
    if (!graph.nodes.some(node => node.id === id)) return null;
    nodes.add(id);
    for (const edge of graph.edges) {
      if (edge.source === id || edge.target === id) {
        nodes.add(edge.source).add(edge.target);
        edges.add(edge.id);
      }
    }
  }
  return {nodes, edges};
}

export function visibleGraph(graph, types) {
  const nodes = graph.nodes.filter(item => types.has(entityType(item.kind)));
  const ids = new Set(nodes.map(node => node.id));
  return {nodes, edges: graph.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target))};
}

function layout(nodes, signals) {
  const present = Object.keys(entityTypes).filter(type => nodes.some(node => entityType(node.kind) === type));
  // Put supporting material first, then place the financial path in reading order.
  const order = ["record", "supplier", "invoice", "account", "communication"].filter(type => present.includes(type));
  // Share supporting-record and communication space when both are visible.
  const columns = order.includes("record") && order.includes("communication")
    ? [["record", "communication"], ...order.filter(type => !["record", "communication"].includes(type)).map(type => [type])]
    : order.map(type => [type]);
  const positions = new Map();
  columns.forEach((types, column) => {
    const occupants = nodes.filter(node => types.includes(entityType(node.kind)));
    if (types.includes("account")) occupants.sort((a, b) => Number(signals.has(b.id)) - Number(signals.has(a.id)));
    const x = columns.length === 1 ? width / 2 : 117 + column * (width - 234) / (columns.length - 1);
    const spacing = Math.min(105, 350 / Math.max(1, occupants.length - 1));
    occupants.forEach((node, index) => positions.set(node.id, {x, y: height / 2 + (index - (occupants.length - 1) / 2) * spacing}));
  });
  return positions;
}

function geometry(from, to) {
  const dx = to.x - from.x;
  if (Math.abs(dx) < 30) {
    const y1 = from.y, y2 = to.y, wing = from.x - 120, x = from.x - nodeWidth / 2;
    return {path: `M${x},${y1} C${wing},${y1} ${wing},${y2} ${x},${y2}`, label: {x: wing + 10, y: (y1 + y2) / 2 - 7}};
  }
  const sign = Math.sign(dx);
  const x1 = from.x + sign * nodeWidth / 2;
  const x2 = to.x - sign * (nodeWidth / 2 + 5);
  const mid = (x1 + x2) / 2;
  return {path: `M${x1},${from.y} C${mid},${from.y} ${mid},${to.y} ${x2},${to.y}`,
    label: {x: mid, y: (from.y + to.y) / 2 - 8}};
}

function interactive(node, label, select) {
  node.setAttribute("tabindex", "0");
  node.setAttribute("role", "button");
  node.setAttribute("aria-label", label);
  node.addEventListener("click", select);
  node.addEventListener("keydown", event => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    select();
  });
}

function text(x, y, value, className, attrs = {}) {
  const node = svg("text", {x, y, class: className, ...attrs});
  node.textContent = value;
  return node;
}

function nodeElement(node, point, signal, select) {
  const kind = entityType(node.kind);
  const x = point.x - nodeWidth / 2, y = point.y - nodeHeight / 2;
  const type = signal?.label || (kind === "record" ? readable(node.kind) : entityTypes[kind].single);
  const label = node.label.length > 23 ? `${node.label.slice(0, 22)}…` : node.label;
  const group = svg("g", {class: "graph-node", "data-node-id": node.id, "data-kind": kind});
  if (signal) group.dataset.tone = signal.tone;
  group.append(svg("rect", {x, y, width: nodeWidth, height: nodeHeight, rx: 8, class: "node-box"}),
    svg("rect", {x: x + 8, y: y + 11, width: 29, height: 30, rx: 6, class: "node-icon"}),
    icon(entityTypes[kind].icon, {x: x + 14, y: y + 17, width: 17, height: 17}),
    text(x + 44, y + 21, type.toUpperCase(), "node-type"),
    text(x + 44, y + 37, label, "node-title", label.length > 17 ? {textLength: 111, lengthAdjust: "spacingAndGlyphs"} : {}));
  const title = svg("title");
  title.textContent = `${type} · ${node.label}`;
  group.append(title);
  interactive(group, title.textContent, select);
  return group;
}

export class Network {
  constructor({viewport, world, nodes, edges, empty, zoomLabel, controls, onSelect, onRelationships}) {
    Object.assign(this, {viewport, world, nodes, edges, empty, zoomLabel, controls, onSelect, onRelationships});
    this.types = new Set(["supplier", "invoice", "account"]);
    this.transform = {scale: 1, x: 0, y: 0};
    this.graph = {nodes: [], edges: []};
    this.positions = new Map();
    this.caseId = null;
    this.selection = null;
    controls.in.addEventListener("click", () => this.zoom(1.22));
    controls.out.addEventListener("click", () => this.zoom(1 / 1.22));
    controls.fit.addEventListener("click", () => this.fit());
    controls.reset.addEventListener("click", () => {
      this.transform = {scale: 1, x: 0, y: 0};
      this.apply();
    });
    viewport.addEventListener("pointerdown", event => {
      if (!this.positions.size || event.button !== 0 || event.target.closest("[data-node-id], [data-edge-id]")) return;
      const point = this.point(event);
      if (!point) return;
      this.drag = {id: event.pointerId, point, x: this.transform.x, y: this.transform.y};
      viewport.setPointerCapture(event.pointerId);
      viewport.dataset.panning = "";
    });
    viewport.addEventListener("pointermove", event => {
      if (this.drag?.id !== event.pointerId) return;
      const point = this.point(event);
      if (!point) return;
      this.transform.x = this.drag.x + point.x - this.drag.point.x;
      this.transform.y = this.drag.y + point.y - this.drag.point.y;
      this.apply();
    });
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
      viewport.addEventListener(type, event => {
        if (this.drag?.id !== event.pointerId) return;
        this.drag = null;
        delete viewport.dataset.panning;
      });
    }
    viewport.addEventListener("keydown", event => {
      if (!this.positions.size || event.target !== viewport) return;
      const offset = {ArrowLeft: [30, 0], ArrowRight: [-30, 0], ArrowUp: [0, 30], ArrowDown: [0, -30]}[event.key];
      if (offset) {
        this.transform.x += offset[0];
        this.transform.y += offset[1];
        this.apply();
      } else if (event.key === "+" || event.key === "=") this.zoom(1.22);
      else if (event.key === "-") this.zoom(1 / 1.22);
      else if (event.key === "0") this.fit();
      else return;
      event.preventDefault();
    });
  }

  point(event) {
    const matrix = this.viewport.getScreenCTM();
    return matrix ? new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()) : null;
  }

  setTypes(types) {
    this.types = types;
    this.redraw(true);
  }

  setData(caseId, graph, evidence, findings, running) {
    const changed = this.caseId !== caseId || this.graph !== graph;
    const newCase = this.caseId !== caseId || !this.graph.nodes.length;
    Object.assign(this, {caseId, graph, evidence, findings, running});
    if (changed) this.redraw(newCase);
    this.updateEmpty();
  }

  updateEmpty() {
    this.empty.hidden = this.positions.size > 0;
    const title = this.running ? "Collecting evidence" : !this.caseId ? "Start an investigation"
      : this.graph.nodes.length ? "No entities match your filters" : "No connected entities yet";
    this.empty.querySelector("b").textContent = title;
    this.empty.querySelector("p").textContent = this.graph.nodes.length
      ? "Change the entity filters to show more of the network." : "Evidence-linked entities will appear here.";
    for (const button of Object.values(this.controls)) button.disabled = !this.positions.size;
  }

  redraw(fit) {
    const shown = visibleGraph(this.graph, this.types);
    const signals = accountSignals(this.graph, this.evidence ?? [], this.findings ?? []);
    this.positions = layout(shown.nodes, signals);
    this.nodes.replaceChildren();
    this.edges.replaceChildren();
    const labels = new Map(shown.nodes.map(node => [node.id, node.label]));
    const shownLabels = new Set();
    const edgeGroups = shown.edges.map(edge => {
      const from = this.positions.get(edge.source), to = this.positions.get(edge.target);
      const shape = geometry(from, to);
      const group = svg("g", {class: "graph-edge", "data-edge-id": edge.id, "data-basis": edge.basis});
      const signal = edge.relation === "requests_beneficiary" ? signals.get(edge.target) : null;
      const mainLabel = edge.basis === "inferred" || signal && !shownLabels.has(edge.target);
      if (mainLabel && signal) shownLabels.add(edge.target);
      if (signal && signal.tone !== "success") group.dataset.tone = "warning";
      const line = svg("path", {d: shape.path, class: "link-line"});
      if (edge.basis === "observed") line.setAttribute("marker-end", "url(#arrow)");
      group.append(line, svg("path", {d: shape.path, class: "link-target"}));
      if (mainLabel) group.append(text(shape.label.x, shape.label.y, relationshipName(edge), "edge-label", {"text-anchor": "middle"}));
      const title = `${labels.get(edge.source)} · ${relationshipName(edge)} · ${labels.get(edge.target)} (${edge.basis})`;
      const tooltip = svg("title");
      tooltip.textContent = title;
      group.append(tooltip);
      interactive(group, title, () => this.onSelect("edge", edge));
      return group;
    });
    this.edges.append(...edgeGroups);
    this.nodes.append(...shown.nodes.map(node => nodeElement(node, this.positions.get(node.id), signals.get(node.id),
      () => this.onSelect("node", node))));
    this.onRelationships(shown.edges);
    this.select(this.selection);
    this.updateEmpty();
    if (fit) this.fit();
    else this.apply();
  }

  select(selection) {
    this.selection = selection;
    const focus = selectionFocus(this.graph, selection);
    for (const node of this.nodes.children) {
      const isSelected = selection?.kind === "node" && node.dataset.nodeId === selection.item.id;
      node.toggleAttribute("data-selected", isSelected);
      node.toggleAttribute("data-dim", Boolean(focus && !focus.nodes.has(node.dataset.nodeId)));
      node.setAttribute("aria-pressed", String(isSelected));
    }
    for (const edge of this.edges.children) {
      const isSelected = selection?.kind === "edge" && edge.dataset.edgeId === selection.item.id;
      edge.toggleAttribute("data-related", Boolean(focus?.edges.has(edge.dataset.edgeId)));
      edge.toggleAttribute("data-dim", Boolean(focus && !focus.edges.has(edge.dataset.edgeId)));
      edge.setAttribute("aria-pressed", String(isSelected));
    }
  }

  fit() {
    if (!this.positions.size) {
      this.transform = {scale: 1, x: 0, y: 0};
      this.apply();
      return;
    }
    const bounds = this.world.getBBox();
    const scale = Math.min(1.18, (width - 36) / bounds.width, (height - 30) / bounds.height);
    this.transform = {scale, x: width / 2 - scale * (bounds.x + bounds.width / 2),
      y: height / 2 - scale * (bounds.y + bounds.height / 2)};
    this.apply();
  }

  zoom(factor) {
    if (!this.positions.size) return;
    const old = this.transform;
    const scale = Math.max(.45, Math.min(2.6, old.scale * factor));
    const ratio = scale / old.scale;
    this.transform = {scale, x: width / 2 - (width / 2 - old.x) * ratio,
      y: height / 2 - (height / 2 - old.y) * ratio};
    this.apply();
  }

  apply() {
    const {scale, x, y} = this.transform;
    this.world.setAttribute("transform", `translate(${x} ${y}) scale(${scale})`);
    this.zoomLabel.hidden = !this.positions.size;
    this.zoomLabel.textContent = `${Math.round(scale * 100)}%`;
  }
}
