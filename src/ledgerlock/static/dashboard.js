import {Network, entityTypes, icon, readable, relationshipName} from "./network.js";

const $ = id => document.getElementById(id);
const sessionKey = "ledgerlock.demo";
const caseId = /^[0-9a-f]{32}$/;
const views = {
  graph: ["Network graph", "Explore how entities are connected by case evidence."],
  evidence: ["Evidence explorer", "Inspect original source records and the findings derived from them."],
  timeline: ["Run timeline", "Review the investigator’s recorded actions and outcomes."],
  review: ["Human verification", "Record a simulated outcome. No external messages are sent."],
};
const statuses = {running: "In progress", completed: "Complete", needs_review: "Review required",
  reviewed: "Review recorded", incomplete: "Incomplete"};
const modes = {deterministic: "Deterministic demo", live_ai: "Live AI",
  public_live_ai: "Public Live AI demo", model: "Model test"};
const outcomes = {potential_coordination: "Potential coordinated beneficiary changes",
  documented_arrangement: "Documented shared beneficiary", inconclusive: "Beneficiary change inconclusive"};
const sourceIcons = {supplier: "supplier", invoice: "evidence", transaction: "history", communication: "message",
  change_record: "history", arrangement: "review"};
const toolIcons = {get_invoice: "evidence", get_supplier: "supplier", find_related_invoices: "network",
  find_shared_accounts: "account", get_transaction_history: "history", inspect_communication: "message",
  check_shared_arrangement: "review", record_finding: "finding", create_verification_task: "review"};
const outcomeLabels = {confirmed: "Confirmed", contradicted: "Contradicted", inconclusive: "Inconclusive"};
const outcomeCopy = {
  confirmed: "The simulated reviewer corroborated the claim against the independent source.",
  contradicted: "The simulated source contradicted the claim under review.",
  inconclusive: "The available verification evidence was insufficient. Leave the matter open.",
};
const evidenceTypes = {
  supplier: "Supplier records", invoice: "Invoices", transaction: "Historical transactions",
  communication: "Communications", change_record: "Change records", arrangement: "Arrangement records",
  observed: "Observed findings", inferred: "Inferred findings",
};

let saved = {};
try { saved = JSON.parse(sessionStorage.getItem(sessionKey) || "{}") || {}; } catch { /* use a fresh session */ }
const state = {
  token: /^[A-Za-z0-9_-]{43}$/.test(saved.token ?? "") ? saved.token : null,
  expires: Number(saved.expires) || 0,
  recent: Array.isArray(saved.recent) ? saved.recent.filter(item => caseId.test(item?.id ?? "")) : [],
  id: null, run: null, scenario: null, scenarios: {}, available: false, publicDemo: null,
  evidence: [], findings: [], tasks: [], events: [], graph: {nodes: [], edges: []},
  after: 0, version: 0, pending: false, starting: false, view: "graph", selection: null,
};

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content != null) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function button(label, click, className = "text-button") {
  const node = element("button", label, className);
  node.type = "button";
  node.addEventListener("click", click);
  return node;
}

function pill(text, tone) {
  const node = element("span", text, "pill");
  if (tone) node.dataset.tone = tone;
  return node;
}

function formattedTime(value, timeOnly = false) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "";
  return timeOnly ? date.toLocaleTimeString() : date.toLocaleString();
}

function elapsed(ms) {
  if (ms == null) return "";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function currency(number, code = "USD") {
  try { return new Intl.NumberFormat("en-US", {style: "currency", currency: code}).format(number / 100); }
  catch { return `${number / 100} ${code}`; }
}

function showMessage(text = "", tone = "error") {
  const node = $("message");
  node.textContent = text;
  node.dataset.tone = tone;
  node.hidden = !text;
}

function remember() {
  try {
    sessionStorage.setItem(sessionKey, JSON.stringify({
      token: state.token, expires: state.expires, recent: state.recent.slice(0, 12), selected: state.id,
    }));
  } catch { /* keep the current tab's session in memory */ }
}

async function request(path, {method = "GET", body, authenticated = true} = {}) {
  const headers = {};
  if (body != null) headers["Content-Type"] = "application/json";
  if (authenticated && state.token) headers.Authorization = `Bearer ${state.token}`;
  const result = await fetch(path, {method, headers, body: body == null ? undefined : JSON.stringify(body)});
  const data = await result.json().catch(() => ({}));
  if (!result.ok) {
    const error = new Error(typeof data.detail === "string" ? data.detail : `Request failed (HTTP ${result.status}).`);
    error.status = result.status;
    throw error;
  }
  return data;
}

async function session() {
  if (state.token && Date.now() < state.expires) return;
  const result = await request("/api/sessions", {method: "POST", authenticated: false});
  state.token = result.session_token;
  state.expires = Date.now() + result.expires_in_seconds * 1000;
  state.recent = [];
  remember();
}

function applyCapabilities(capabilities) {
  state.available = capabilities.live_ai === true;
  state.publicDemo = capabilities.public_demo ?? null;
  const selector = $("mode");
  selector.querySelector('[value="live_ai"]').disabled = !state.available;
  const option = selector.querySelector('[value="public_live_ai"]');
  option.hidden = !state.publicDemo;
  option.disabled = !state.publicDemo || state.publicDemo.remaining === 0 || state.publicDemo.daily_budget_exhausted;
}

async function refreshPublicDemo() {
  try {
    applyCapabilities(await request("/api/capabilities", {authenticated: false}));
  } catch { /* retain the last known usage; the server still enforces admission */ }
}

function resetCase(id = null, scenario = null) {
  Object.assign(state, {id, scenario, run: null, evidence: [], findings: [], tasks: [], events: [],
    after: 0, graph: {nodes: [], edges: []}, selection: null, pending: Boolean(id)});
  return ++state.version;
}

function recordCase(run) {
  const item = {id: run.id, scenario: run.scenario, status: run.status, created: run.created_at};
  state.recent = [item, ...state.recent.filter(prior => prior.id !== run.id)].slice(0, 12);
  remember();
}

async function updates(version) {
  let more, status;
  do {
    const base = `/api/investigations/${state.id}`;
    const page = await request(`${base}/events?after=${state.after}&limit=100`);
    if (version !== state.version) return;
    if (page.events.length || !state.run || page.status !== state.run.status || state.pending) {
      const [run, evidence, graph, tasks] = await Promise.all([
        request(base), request(base + "/evidence"), request(base + "/graph"), request(base + "/verification-tasks"),
      ]);
      if (version !== state.version) return;
      state.events.push(...page.events);
      state.after = page.next_after;
      Object.assign(state, {run, evidence: evidence.evidence, findings: evidence.findings, graph, tasks, pending: false});
      recordCase(run);
      render();
    }
    more = page.has_more;
    status = page.status;
  } while (more && version === state.version);
  return status;
}

async function follow(version) {
  while (version === state.version) {
    if ((await updates(version)) !== "running" || version !== state.version) break;
    await new Promise(resolve => setTimeout(resolve, 900));
  }
}

async function openCase(id) {
  if (!caseId.test(id)) return;
  showMessage();
  const version = resetCase(id, state.recent.find(item => item.id === id)?.scenario);
  render();
  try {
    await follow(version);
  } catch (error) {
    if (version !== state.version) return;
    if (error.status === 401 || error.status === 404) {
      state.recent = state.recent.filter(item => item.id !== id);
      if (error.status === 401) state.expires = 0;
      resetCase();
      remember();
    }
    state.pending = false;
    showMessage(error.message);
    render();
  }
}

function selectView(view) {
  state.view = view;
  render();
}

function selectItem(kind, item) {
  state.selection = item ? {kind, item} : null;
  network.select(state.selection);
  renderInspector();
}

function sourceLabel(source) {
  return source.name || source.number || source.registry_reference || source.reference ||
    (source.sender_domain ? `Message from ${source.sender_domain}` : `${readable(source.kind)} · ${source.id}`);
}

function sourceDescription(source) {
  switch (source.kind) {
    case "supplier": return `Supplier master · ${source.registered_domain}`;
    case "invoice": return `${currency(source.amount_minor, source.currency)} · Claims beneficiary ${source.claimed_account}`;
    case "transaction": return `${currency(source.amount_minor, source.currency)} · Paid to ${source.account}`;
    case "communication": return `Sender ${source.sender_domain} · Reply-to ${source.reply_to_domain}`;
    case "change_record": return `Change decision ${readable(source.decision)} · Invoice ${source.invoice_id}`;
    case "arrangement": return `Registry result ${readable(source.status)} · Account ${source.account}`;
    default: return "Original case source";
  }
}

function openDrawer(entry) {
  const source = entry.source;
  const dialog = $("record-drawer");
  $("drawer-type").textContent = `Source record · ${readable(source.kind)}`;
  $("drawer-title").textContent = sourceLabel(source);
  const body = $("drawer-body");
  body.replaceChildren(element("p", sourceDescription(source)),
    element("p", [`Evidence ${entry.id}`, formattedTime(entry.recorded_at)].filter(Boolean).join(" · ")));
  const fields = element("dl", null, "fields");
  for (const [name, value] of Object.entries(source)) {
    if (name === "kind" || value == null) continue;
    const display = name === "amount_minor" ? currency(value, source.currency) : Array.isArray(value) ? value.join(", ") : String(value);
    fields.append(element("dt", readable(name === "amount_minor" ? "amount" : name)), element("dd", display));
  }
  body.append(fields);
  if (["invoice", "communication"].includes(source.kind)) {
    body.append(element("p", "This source contains claims. Its presence in the case does not independently verify identity or payment instructions."));
  }
  if (!dialog.open) dialog.showModal();
}

function addRefs(container, ids) {
  const references = [...new Set(ids)].map(id => state.evidence.find(entry => entry.id === id)).filter(Boolean);
  if (!references.length) {
    if (ids.length) container.append(element("p", "Source records are loading.", "muted"));
    return;
  }
  const group = element("div", null, "refs");
  for (const entry of references) {
    const link = button(sourceLabel(entry.source), () => openDrawer(entry), "ref");
    link.append(icon("chevron"));
    group.append(link);
  }
  container.append(group);
}

function guidance() {
  const {run, findings, tasks} = state;
  if (!run) return "Select a synthetic scenario to see an evidence-backed next action.";
  if (run.status === "running") return "Let the investigation collect evidence before interpreting emerging relationships.";
  if (run.status === "incomplete") return "Inspect the stop reason and collected evidence before deciding whether to run the case again.";
  if (tasks.some(task => task.status === "pending")) return "Use the contact on file to corroborate the beneficiary change. Review the cited evidence before recording a simulated outcome.";
  if (tasks.some(task => task.review?.outcome === "inconclusive")) return "Retain the unresolved status and seek independent corroboration before relying on the beneficiary claim.";
  if (tasks.length) return "Keep the simulated review outcome with its original evidence for the audit trail.";
  if (findings.some(finding => finding.code === "documented_shared_arrangement")) return "Retain the approved arrangement record and monitor for changes beyond its documented scope.";
  return "Review the evidence before making a disposition.";
}

function namesById() {
  return new Map(state.graph.nodes.map(node => [node.id, node.label]));
}

function renderInspector() {
  const body = $("inspector-body");
  body.replaceChildren();
  const selection = state.selection;
  $("inspector-title").textContent = selection ? (selection.kind === "edge" ? "Relationship detail" : "Entity detail") : "Case intelligence";
  $("inspector-subtitle").textContent = selection ? "Supporting case evidence" : "Evidence and next steps";
  if (selection) {
    const {item, kind} = selection;
    body.append(button("← Back to case intelligence", () => selectItem(null, null)));
    if (kind === "edge") {
      const names = namesById();
      body.append(element("h3", relationshipName(item)),
        pill(item.basis === "inferred" ? "Inferred relationship" : "Observed relationship", item.basis === "inferred" ? "warning" : null),
        element("p", `${names.get(item.source) ?? item.source} ${item.basis === "observed" ? "→" : "↔"} ${names.get(item.target) ?? item.target}`));
      if (item.basis === "inferred") body.append(element("p", "An evidence-backed relationship for review. It does not establish that fraud occurred."));
      addRefs(body, item.evidence_ids);
    } else {
      body.append(element("h3", item.label), pill(readable(item.kind)));
      const direct = state.evidence.filter(entry => entry.source.id === item.id).map(entry => entry.id);
      const attached = state.graph.edges.filter(edge => [edge.source, edge.target].includes(item.id));
      addRefs(body, [...direct, ...attached.flatMap(edge => edge.evidence_ids)]);
      if (!direct.length && !attached.length) body.append(element("p", "No supporting record is attached yet."));
    }
    return;
  }
  const next = element("section", null, "recommendation");
  next.append(element("h3", "Recommended next action"), element("p", guidance()));
  body.append(next);
  if (state.run?.status === "incomplete" && state.run.run.stop_reason) {
    body.append(pill(readable(state.run.run.stop_reason), "error"));
  }
  if (state.findings.length) {
    body.append(element("h3", "Key findings"));
    const prioritized = [...state.findings].sort((a, b) => Number(b.basis === "inferred") - Number(a.basis === "inferred"));
    for (const finding of prioritized.slice(0, 3)) {
      const row = element("div", null, "compact-finding");
      row.append(pill(finding.basis, finding.basis === "inferred" ? "warning" : null),
        element("h3", readable(finding.code)), element("p", finding.description));
      const supporting = element("details", null, "event-details");
      supporting.append(element("summary", `${finding.evidence_ids.length} supporting records`));
      addRefs(supporting, finding.evidence_ids);
      row.append(supporting);
      body.append(row);
    }
  }
  if (state.tasks.length) body.append(button("Open verification tasks →", () => selectView("review")));
}

function evidenceCard(label, subtitle, type, basis, populate) {
  const card = element("details", null, "evidence-card");
  const summary = element("summary");
  const content = element("div", null, "card-label");
  content.append(element("b", label), element("small", subtitle));
  summary.append(icon(type), content, pill(basis, basis === "Inferred" ? "warning" : null), icon("chevron"));
  const details = element("div", null, "card-content");
  populate(details);
  card.append(summary, details);
  return card;
}

function renderEvidence(list) {
  const query = $("evidence-search").value.trim().toLowerCase();
  const type = $("evidence-type").value;
  const matches = value => !query || value.toLowerCase().includes(query);
  const findings = state.findings.filter(item => (type === "all" || type === item.basis) &&
    matches(`${readable(item.code)} ${item.description} ${item.basis}`));
  const sources = state.evidence.filter(item => (type === "all" || type === item.source.kind) &&
    matches(`${sourceLabel(item.source)} ${sourceDescription(item.source)} ${Object.values(item.source).join(" ")}`));
  if (findings.length) {
    list.append(element("h3", "Derived findings", "list-heading"));
    for (const finding of findings) {
      list.append(evidenceCard(readable(finding.code), finding.description, "finding",
        finding.basis === "inferred" ? "Inferred" : "Observed", details => {
          details.append(element("p", `${finding.evidence_ids.length} supporting records · ${formattedTime(finding.recorded_at)}`));
          addRefs(details, finding.evidence_ids);
        }));
    }
  }
  if (sources.length) {
    list.append(element("h3", "Original source records", "list-heading"));
    for (const entry of sources) {
      list.append(evidenceCard(sourceLabel(entry.source), `${readable(entry.source.kind)} · ${sourceDescription(entry.source)}`,
        sourceIcons[entry.source.kind] ?? "evidence", "Source record", details => {
          details.append(element("p", `${readable(entry.source.kind)} · Collected ${formattedTime(entry.recorded_at)}`,
            "muted"), button("Inspect source record →", () => openDrawer(entry)));
        }));
    }
  }
  if (!list.children.length) list.append(element("p", query || type !== "all" ?
    "No evidence matches this filter." : "Evidence will appear as it is collected.", "empty"));
  return sources.length + findings.length;
}

export function groupTimeline(events) {
  const rows = [];
  let tool;
  const requests = new Map();
  for (const event of events) {
    if (event.kind === "model_request_started") {
      const row = {event, discoveries: []};
      requests.set(event.attempt, row);
      rows.push(row);
    } else if (event.kind === "model_request_completed" && requests.has(event.attempt)) {
      requests.get(event.attempt).event = event;
    } else if (event.kind === "tool_selected") {
      tool = {event, discoveries: []};
      rows.push(tool);
    } else if (["tool_execution_started", "tool_execution_completed"].includes(event.kind) && tool?.event.tool === event.tool) {
      tool.event = event;
    } else if (["evidence_discovered", "relationship_discovered", "finding_validated", "verification_task_created"].includes(event.kind)
        && tool?.event.tool === event.tool && tool.event.kind === "tool_execution_completed") {
      tool.discoveries.push(event);
    } else {
      if (event.kind === "investigation_started" || event.kind.startsWith("investigation_")) tool = null;
      rows.push({event, discoveries: []});
    }
  }
  return rows;
}

function renderTimeline(list) {
  const rows = groupTimeline(state.events);
  if (!rows.length) {
    list.append(element("p", "The run timeline will appear as activity is recorded.", "empty"));
    return 0;
  }
  const timeline = element("ol", null, "timeline");
  for (const {event, discoveries} of rows) {
    const item = element("li");
    const tone = event.status === "failed" || event.status === "rejected" ? "error"
      : event.status === "stopped" || event.status === "duplicate" ? "warning" : event.status === "ok" ? "success" : "active";
    const marker = element("span", null, "timeline-icon");
    marker.dataset.tone = tone;
    marker.append(icon(event.tool ? toolIcons[event.tool] ?? "activity" : "activity"));
    const details = element("article", null, "timeline-entry");
    const heading = element("div", null, "entry-top");
    const title = event.tool ? readable(event.tool) : readable(event.kind);
    heading.append(element("h3", title), pill(readable(event.status), tone));
    const metadata = [formattedTime(event.occurred_at, true), elapsed(event.duration_ms),
      event.tool ? event.tool : event.attempt != null ? `Attempt ${event.attempt}` : ""].filter(Boolean).join(" · ");
    details.append(heading, element("div", metadata, "event-meta"));
    if (event.summary || event.reason) details.append(element("p", event.summary || readable(event.reason)));
    const refs = [...(event.evidence_ids ?? []), ...discoveries.flatMap(discovery => discovery.evidence_ids)];
    if (refs.length || discoveries.length || Object.keys(event.arguments ?? {}).length) {
      const more = element("details", null, "event-details");
      const unique = new Set(refs).size;
      more.append(element("summary", unique ? `${unique} evidence references` : "Activity details"));
      for (const discovery of discoveries) {
        const copy = readable(discovery.kind) + (discovery.summary ? ` · ${readable(discovery.summary)}` : "");
        more.append(element("p", copy));
      }
      if (Object.keys(event.arguments ?? {}).length) {
        more.append(element("p", Object.entries(event.arguments).map(([key, value]) => `${readable(key)}: ${value}`).join(" · ")));
      }
      addRefs(more, refs);
      details.append(more);
    }
    item.append(marker, details);
    timeline.append(item);
  }
  list.append(timeline);
  return rows.length;
}

function reviewReason(task) {
  const matching = state.findings.find(finding => ["potential_coordination", "verification_required"].includes(finding.code) &&
    finding.evidence_ids.some(id => task.evidence_ids.includes(id)));
  return matching?.description ?? "Review the supporting evidence before recording a simulated outcome.";
}

function renderReviews(list) {
  if (!state.tasks.length) {
    list.append(element("p", state.run ? "No verification tasks for this case." : "Run a case to see its verification tasks.", "empty"));
    return 0;
  }
  const names = namesById();
  for (const task of state.tasks) {
    const supplier = names.get(task.supplier_id) ?? task.supplier_id;
    const row = element("article", null, "review-card");
    const title = element("div", null, "entry-top");
    title.append(element("h3", supplier), pill(task.review ? "Reviewed" : "Pending", task.review ? "success" : "warning"));
    row.append(title, element("p", reviewReason(task)),
      element("div", `Contact on file · ${task.contact_on_file}`, "review-fields"),
      element("div", `Task ${task.id.slice(0, 8)} · Created ${formattedTime(task.created_at)}`, "review-fields"));
    const supporting = element("details", null, "event-details");
    supporting.append(element("summary", `${task.evidence_ids.length} supporting records`));
    addRefs(supporting, task.evidence_ids);
    row.append(supporting);
    if (task.review) {
      const audit = element("div", null, "review-audit");
      audit.append(pill(outcomeLabels[task.review.outcome], task.review.outcome === "inconclusive" ? "warning" : null),
        element("p", outcomeCopy[task.review.outcome]),
        element("p", `Recorded ${formattedTime(task.review.recorded_at)} · Simulated reviewer ${task.review.reviewer_id.slice(0, 8)}`));
      row.append(audit);
    } else if (state.run?.status === "running") {
      row.append(element("p", "Available for review once the investigation stops."));
    } else {
      const form = element("form", null, "review-form");
      const options = element("select");
      options.setAttribute("aria-label", `Simulated outcome for ${supplier}`);
      for (const value of ["inconclusive", "confirmed", "contradicted"]) {
        const option = element("option", outcomeLabels[value]);
        option.value = value;
        options.append(option);
      }
      const submit = element("button", "Record outcome", "primary");
      const explanation = element("p", outcomeCopy.inconclusive);
      options.addEventListener("change", () => { explanation.textContent = outcomeCopy[options.value]; });
      form.append(options, submit, explanation);
      form.addEventListener("submit", async event => {
        event.preventDefault();
        submit.disabled = true;
        const id = state.id;
        const version = state.version;
        try {
          const base = `/api/investigations/${id}`;
          await request(`${base}/verification-tasks/${task.id}/review`, {method: "POST", body: {outcome: options.value}});
          const [run, tasks] = await Promise.all([request(base), request(base + "/verification-tasks")]);
          if (version !== state.version) return;
          Object.assign(state, {run, tasks});
          recordCase(run);
          render();
          showMessage("Simulated verification outcome recorded.", "success");
        } catch (error) {
          if (version === state.version) showMessage(error.message);
          submit.disabled = false;
        }
      });
      row.append(form);
    }
    list.append(row);
  }
  return state.tasks.length;
}

function renderRelationships(edges) {
  const container = $("relationships");
  container.replaceChildren();
  const names = namesById();
  for (const edge of edges) {
    const label = `${names.get(edge.source)} · ${relationshipName(edge)} · ${names.get(edge.target)}`;
    const link = button(label, () => selectItem("edge", edge), "ref");
    link.title = edge.basis;
    link.append(icon("chevron"));
    container.append(link);
  }
  if (!edges.length) container.append(element("p", "No relationships to display."));
}

const network = new Network({
  viewport: $("network"), world: $("graph-world"), nodes: $("graph-nodes"), edges: $("graph-edges"),
  empty: $("graph-empty"), zoomLabel: $("zoom-level"),
  controls: {in: $("zoom-in"), out: $("zoom-out"), fit: $("fit-graph"), reset: $("reset-graph")},
  onSelect: selectItem, onRelationships: renderRelationships,
});

function buildFilters() {
  const filters = $("entity-filters");
  for (const [id, type] of Object.entries(entityTypes)) {
    const toggle = button(null, () => {
      const enabled = toggle.getAttribute("aria-pressed") !== "true";
      toggle.setAttribute("aria-pressed", String(enabled));
      const selected = new Set([...filters.querySelectorAll("button[aria-pressed=true]")].map(item => item.dataset.entity));
      network.setTypes(selected);
      renderCount();
    }, "chip");
    toggle.dataset.entity = id;
    toggle.setAttribute("aria-pressed", String(network.types.has(id)));
    toggle.append(icon(type.icon), element("span", type.label));
    filters.append(toggle);
  }
}

function renderCount(count) {
  const label = $("panel-count");
  label.hidden = !state.run;
  label.textContent = state.view === "graph" ? `${network.positions.size} visible entities` : `${count ?? 0} items`;
}

function renderPanel() {
  const [title, description] = views[state.view];
  $("panel-title").textContent = title;
  $("panel-description").textContent = state.view === "timeline" && state.run
    ? `${modes[state.run.run.mode]} · ${description}` : description;
  $("graph-view").hidden = state.view !== "graph";
  $("evidence-tools").hidden = state.view !== "evidence";
  const list = $("list-view");
  list.hidden = state.view === "graph";
  if (state.view === "graph") {
    network.setData(state.id, state.graph, state.evidence, state.findings, state.pending || state.run?.status === "running");
    network.select(state.selection);
    renderCount();
    return;
  }
  list.replaceChildren();
  const count = state.view === "evidence" ? renderEvidence(list) : state.view === "timeline" ? renderTimeline(list) : renderReviews(list);
  renderCount(count);
}

function toneForStatus(status) {
  return {running: "active", completed: "success", reviewed: "success", needs_review: "warning", incomplete: "error"}[status] ?? "";
}

function renderOverview() {
  const run = state.run;
  const status = run?.status;
  const tone = run?.disposition === "potential_coordination" ? "error" : toneForStatus(status);
  $("case-outcome").textContent = outcomes[run?.disposition] ?? statuses[status] ??
    (state.pending || state.starting ? "Preparing investigation" : "Ready to investigate");
  $("case-description").textContent = run?.summary || (state.scenario ? state.scenarios[state.scenario]
    : "Trace beneficiary changes across suppliers, invoices and communications.");
  $("case-label").textContent = run ? `Case ${run.id.slice(0, 8).toUpperCase()}` : "Case overview";
  $("case-emblem").dataset.tone = tone;
  $("case-outcome").closest(".overview").dataset.tone = tone;
  $("run-status").textContent = statuses[status] ?? (state.pending || state.starting ? "Loading" : "Awaiting a run");
  $("run-status").dataset.tone = toneForStatus(status);
  $("run-mode").textContent = run ? [modes[run.run.mode], run.run.model, elapsed(run.run.duration_ms)].filter(Boolean).join(" · ")
    : modes[$("mode").value];
  $("operator-mode-help").hidden = state.available;
  $("provider-status").textContent = state.available || state.publicDemo ? "Live provider configured" : "Live AI unavailable for this session";
  const usage = $("public-demo-usage");
  usage.hidden = !state.publicDemo;
  usage.textContent = state.publicDemo
    ? `Public demo: ${state.publicDemo.remaining} of ${state.publicDemo.limit} runs left${state.publicDemo.daily_budget_exhausted ? " · Daily request budget reached" : ""}`
    : "";
  const pending = state.tasks.filter(task => task.status === "pending").length;
  $("start-run").disabled = state.starting || $("scenario").disabled || status === "running"
    || $("mode").selectedOptions[0]?.disabled === true;
  $("start-run").lastElementChild.textContent = state.starting && !run ? "Starting…" : "Run investigation";
  $("metric-suppliers").textContent = run ? state.graph.nodes.filter(node => node.kind === "supplier").length : "—";
  $("metric-evidence").textContent = run ? state.evidence.length : "—";
  $("metric-findings").textContent = run ? state.findings.length : "—";
  $("metric-review").textContent = run ? pending : "—";
  $("metric-review").title = run ? `${state.tasks.length} total verification tasks` : "";
  $("nav-review").hidden = !pending;
  $("nav-review").textContent = pending;
}

function render() {
  renderOverview();
  for (const node of document.querySelectorAll("[data-view]")) {
    if (node.dataset.view === state.view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  $("recent").replaceChildren();
  for (const item of state.recent) {
    const link = button(null, () => openCase(item.id));
    link.append(element("b", state.scenarios[item.scenario] ?? readable(item.scenario)),
      element("small", [item.id.slice(0, 8).toUpperCase(), statuses[item.status]].filter(Boolean).join(" · ")));
    link.title = formattedTime(item.created);
    if (item.id === state.id) link.setAttribute("aria-current", "true");
    $("recent").append(link);
  }
  if (!state.recent.length) $("recent").append(element("p", "No cases yet."));
  renderPanel();
  renderInspector();
}

$("start-form").addEventListener("submit", async event => {
  event.preventDefault();
  showMessage();
  const scenario = $("scenario").value, mode = $("mode").value;
  const version = resetCase(null, scenario);
  state.starting = true;
  state.pending = true;
  render();
  try {
    await session();
    const run = await request("/api/investigations", {method: "POST", body: {scenario, mode}});
    if (version !== state.version) return;
    Object.assign(state, {id: run.id, run});
    recordCase(run);
    if (mode === "public_live_ai") await refreshPublicDemo();
    render();
    await follow(version);
  } catch (error) {
    if (error.status === 401) state.expires = 0;
    if (version === state.version) {
      state.pending = false;
      showMessage(error.message);
    }
  } finally {
    if (mode === "public_live_ai") await refreshPublicDemo();
    state.starting = false;
    render();
  }
});

for (const node of document.querySelectorAll("[data-view]")) node.addEventListener("click", () => selectView(node.dataset.view));
$("evidence-search").addEventListener("input", renderPanel);
$("evidence-type").addEventListener("change", renderPanel);
$("mode").addEventListener("change", renderOverview);
for (const [id, label] of Object.entries(evidenceTypes)) {
  const option = element("option", label);
  option.value = id;
  $("evidence-type").append(option);
}
buildFilters();

const mobileLayout = matchMedia("(max-width: 700px)");
function setHistoryLayout() {
  document.querySelector(".rail-cases").open = !mobileLayout.matches;
}
setHistoryLayout();
mobileLayout.addEventListener("change", setHistoryLayout);

try {
  const [scenarios, capabilities] = await Promise.all([
    request("/api/scenarios", {authenticated: false}), request("/api/capabilities", {authenticated: false}),
  ]);
  $("scenario").replaceChildren();
  for (const scenario of scenarios) {
    state.scenarios[scenario.id] = scenario.title;
    const option = element("option", scenario.title);
    option.value = scenario.id;
    $("scenario").append(option);
  }
  applyCapabilities(capabilities);
  $("scenario").disabled = !scenarios.length;
  $("health").textContent = "API connected";
  if (state.token && Date.now() < state.expires && state.recent.some(item => item.id === saved.selected)) {
    void openCase(saved.selected);
  } else if (Date.now() >= state.expires) {
    state.recent = [];
  }
} catch (error) {
  $("health").textContent = "API unavailable";
  $("health").dataset.error = "true";
  showMessage(error.message);
}
render();
