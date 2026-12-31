import assert from "node:assert/strict";
import {mkdir, writeFile} from "node:fs/promises";
import {join} from "node:path";

const [debugPort, rawAppUrl, output] = process.argv.slice(2);
if (!/^\d+$/.test(debugPort ?? "") || !rawAppUrl || !output) {
  throw new Error("Usage: node scripts/browser_smoke.mjs DEBUG_PORT LOCAL_APP_URL SCREENSHOT_DIR");
}
const appUrl = new URL(rawAppUrl);
if (!["localhost", "127.0.0.1"].includes(appUrl.hostname)) {
  throw new Error("The browser smoke only runs against a loopback LedgerLock application.");
}
await mkdir(output, {recursive: true});
const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
const target = targets.find(tab => tab.type === "page");
assert.ok(target, "Start Edge or Chromium with a fresh debugging profile.");
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener("open", resolve, {once: true});
  socket.addEventListener("error", reject, {once: true});
});
let next = 0;
const pending = new Map(), errors = [];
socket.addEventListener("message", ({data}) => {
  const message = JSON.parse(data);
  if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.text);
  const waiter = pending.get(message.id);
  if (!waiter) return;
  pending.delete(message.id);
  if (message.error) waiter.reject(new Error(JSON.stringify(message.error)));
  else waiter.resolve(message.result);
});
function cdp(method, params = {}) {
  const id = ++next;
  return new Promise((resolve, reject) => {
    pending.set(id, {resolve, reject});
    socket.send(JSON.stringify({id, method, params}));
  });
}
async function js(expression) {
  const result = await cdp("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function wait(expression, label = expression) {
  for (let i = 0; i < 140; i++) {
    if (await js(expression).catch(() => false)) return;
    await sleep(125);
  }
  throw new Error("Timed out: " + label);
}
async function click(selector) {
  return js("document.querySelector(" + JSON.stringify(selector) + ").click()");
}
async function svgSelect(selector) {
  return js("document.querySelector(" + JSON.stringify(selector) + ").dispatchEvent(new KeyboardEvent('keydown', {key:'Enter',bubbles:true}))");
}
async function value(selector, value, event = "change") {
  return js("(() => {const el = document.querySelector(" + JSON.stringify(selector) + "); el.value = " + JSON.stringify(value) + "; el.dispatchEvent(new Event(" + JSON.stringify(event) + ",{bubbles:true}));})()");
}
async function includes(selector, value) {
  await wait("document.querySelector(" + JSON.stringify(selector) + ")?.textContent.includes(" + JSON.stringify(value) + ")");
}
async function snap(name) {
  await sleep(150);
  const {data} = await cdp("Page.captureScreenshot", {format: "png", fromSurface: true});
  await writeFile(join(output, name + ".png"), Buffer.from(data, "base64"));
}
async function size(width, height) {
  await cdp("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});
  await sleep(250);
  assert.ok(await js("document.documentElement.scrollWidth <= innerWidth + 1"), "No horizontal overflow at " + width);
}
async function run(key, title, counts) {
  await value("#scenario", key);
  await click("#start-run");
  await includes("#case-outcome", title);
  await wait("document.querySelector('#metric-evidence')?.textContent === " + JSON.stringify(String(counts[1])));
  assert.deepEqual(await js("['suppliers','evidence','findings','review'].map(x => Number(document.querySelector('#metric-'+x).textContent))"), counts);
  await includes("#run-mode", "Deterministic demo");
  await includes("#provider-status", "Live AI unavailable for this session");
}
try {
  await cdp("Page.enable");
  await cdp("Runtime.enable");
  await cdp("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1080, deviceScaleFactor: 1, mobile: false});
  await cdp("Page.navigate", {url: appUrl.href});
  await includes("#health", "API connected");
  await includes("#operator-mode-help", "Live AI requires operator sign-in");
  assert.ok(await js("!document.querySelector('#operator-mode-help').hidden && document.querySelector('[value=live_ai]').disabled"));
  await run("coordinated", "Potential coordinated beneficiary changes", [2, 12, 6, 1]);
  await wait("document.querySelector('[data-node-id=SYN-UNVERIFIED-4407]')?.dataset.tone === 'error'");
  await snap("network");
  await svgSelect("[data-node-id=SYN-UNVERIFIED-4407]");
  await includes("#inspector-title", "Entity detail");
  assert.ok(await js("document.querySelectorAll('[data-dim]').length > 0 && document.querySelectorAll('[data-related]').length > 0"));
  const inferred = "[data-edge-id][data-basis=inferred]";
  const observed = "[data-edge-id][data-basis=observed]";
  await wait("document.querySelector(" + JSON.stringify(inferred) + ") && document.querySelector(" + JSON.stringify(observed) + ")");
  await svgSelect(inferred);
  await includes("#inspector-title", "Relationship detail");
  await includes("#inspector-body", "Inferred");
  assert.ok(await js("document.querySelector('#inspector-body button')"));
  const transform = () => js("document.querySelector('#graph-world').getAttribute('transform')");
  const initial = await transform();
  await click("#zoom-in");
  assert.notEqual(await transform(), initial);
  await click("#reset-graph");
  const base = await transform();
  const point = await js("(() => { const r = document.querySelector('#network').getBoundingClientRect();return {x: Math.floor(r.left+17),y:Math.floor(r.top+17)}; })()");
  await cdp("Input.dispatchMouseEvent", {type: "mousePressed", ...point, button: "left", buttons: 1, clickCount: 1});
  await cdp("Input.dispatchMouseEvent", {type: "mouseMoved", x: point.x + 50, y: point.y + 28, button: "left", buttons: 1});
  await cdp("Input.dispatchMouseEvent", {type: "mouseReleased", x: point.x + 50, y: point.y + 28, button: "left", clickCount: 1});
  assert.notEqual(await transform(), base, "drag to pan");
  await click("#fit-graph");
  assert.equal(await transform(), initial);
  await click("[data-entity=account]");
  assert.ok(await js("!document.querySelector('[data-node-id=SYN-UNVERIFIED-4407]')"));
  await click("[data-entity=account]");
  await wait("document.querySelector('[data-node-id=SYN-UNVERIFIED-4407]')");
  console.log("A network, evidence links, pan, zoom, fit, reset and filters passed.");

  await click("[data-view=evidence]");
  await value("#evidence-search", "no-case-record-matches", "input");
  await includes("#list-view", "No evidence matches");
  await value("#evidence-search", "", "input");
  await value("#evidence-type", "inferred");
  await includes("#list-view", "Derived findings");
  assert.equal(await js("document.querySelector('#list-view').textContent.includes('Original source records')"), false);
  await value("#evidence-type", "all");
  await click(".evidence-card summary");
  await snap("evidence");
  await click(".evidence-card[open] .ref");
  await wait("document.querySelector('#record-drawer').open");
  await includes("#drawer-type", "Source record");
  await snap("source-record");
  await click("#record-drawer form button");
  await wait("!document.querySelector('#record-drawer').open");
  await click("[data-view=timeline]");
  await includes("#list-view", "get_invoice");
  await includes("#panel-description", "Deterministic");
  await snap("timeline");
  await click("[data-view=review]");
  await includes("#panel-description", "No external messages are sent");
  await includes("#list-view", "Pending");
  await snap("verification");
  await value(".review-form select", "contradicted");
  await includes(".review-form", "contradicted the claim");
  await click(".review-form button");
  await includes("#run-status", "Review recorded");
  await includes(".review-audit", "Contradicted");
  await cdp("Page.reload");
  await includes("#run-status", "Review recorded");
  await click("[data-view=review]");
  await includes(".review-audit", "Contradicted");
  console.log("A evidence filters, source drawer, timeline and persisted reviewer outcome passed.");

  await run("legitimate", "Documented shared beneficiary", [2, 9, 2, 0]);
  await click("[data-view=graph]");
  await wait("document.querySelector('.graph-node[data-kind=account][data-tone=success]')");
  await click("[data-view=review]");
  await includes("#list-view", "No verification tasks");
  await run("inconclusive", "Beneficiary change inconclusive", [1, 6, 3, 1]);
  await click("[data-view=review]");
  await includes("#list-view", "Pending");
  await size(800, 1030);
  await click("[data-view=evidence]");
  assert.equal(await js("document.querySelector('[data-view=evidence]').getAttribute('aria-current')"), "page");
  await size(390, 1050);
  await click("[data-view=graph]");
  await snap("mobile");
  await click("[data-view=review]");
  await includes("#list-view", "Pending");
  console.log("B documented arrangement, C inconclusive, tablet navigation and mobile layout passed.");

  await size(1440, 1080);
  await click("#recent button:last-child");
  await includes("#case-outcome", "Potential coordinated beneficiary changes");
  await js("window.testFetch = window.fetch; window.fetch = (url, options) => options?.method === 'POST' && String(url).endsWith('/api/investigations') ? Promise.resolve(new Response(JSON.stringify({detail:'Synthetic service unavailable'}), {status:503})) : window.testFetch(url, options);");
  await click("#start-run");
  await includes("#message", "Synthetic service unavailable");
  await wait("!document.querySelector('#start-run').disabled");
  await js("window.fetch = window.testFetch; delete window.testFetch");
  assert.deepEqual(errors, [], "No uncaught frontend exceptions");
  console.log("Case history, API error message and recovery controls passed.");
} finally {
  socket.close();
}
