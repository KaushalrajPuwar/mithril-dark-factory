"use strict";

const testId = id => document.querySelector(`[data-testid="${id}"]`);
const byId = id => document.getElementById(id);
const form = byId("access");
const tokenInput = testId("dashboard-token");
const refresh = testId("dashboard-refresh");
const authError = testId("dashboard-error");
const fleet = byId("fleet");
const ecosystem = testId("exposures-ecosystem");
const search = byId("search");
const tableBody = testId("exposures");
const detail = byId("detail");
const theme = byId("theme");
const freshness = byId("freshness");
const statusButtons = document.querySelectorAll("[data-status]");
const sortButtons = document.querySelectorAll("[data-sort]");
const summaryFields = ["day", "open_exposures", "overdue", "exploited_open", "risk"];
const integerFields = new Set([...summaryFields, "opened_day", "fix_by", "accepted_until"]);
const statuses = [
  ["compound", "Exploited + overdue"],
  ["exploited", "Exploited"],
  ["exploited-accepted", "Exploited + accepted"],
  ["overdue", "Overdue"],
  ["open", "Open"],
  ["accepted", "Accepted"],
];
const ecosystems = [["plain", "Plain"], ["wren", "Wren"], ["heron", "Heron"], ["crane", "Crane"]];
const svgNamespace = "http://www.w3.org/2000/svg";

let activeToken = null;
let inFlight = null;
let snapshot = null;
let statusFilter = "all";
let sort = null;

function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  theme.setAttribute("aria-pressed", String(dark));
}

try {
  setTheme(localStorage.getItem("exposure-theme") === "dark");
} catch {
  setTheme(false);
}

theme.addEventListener("click", () => {
  const dark = theme.getAttribute("aria-pressed") !== "true";
  setTheme(dark);
  try {
    localStorage.setItem("exposure-theme", dark ? "dark" : "light");
  } catch {
    // The current tab can still change theme when storage is unavailable.
  }
});

byId("visibility").addEventListener("click", event => {
  const reveal = tokenInput.type === "password";
  tokenInput.type = reveal ? "text" : "password";
  event.currentTarget.textContent = reveal ? "Hide" : "Show";
});

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function shape(status) {
  const node = element("span", undefined, `shape ${status}`);
  node.setAttribute("aria-hidden", "true");
  return node;
}

function rectangle(parent, attributes) {
  const mark = document.createElementNS(svgNamespace, "rect");
  for (const [key, value] of Object.entries(attributes)) mark.setAttribute(key, value);
  parent.append(mark);
  return mark;
}

function statusOf(exposure) {
  if (exposure.accepted_until != null) return exposure.exploited ? "exploited-accepted" : "accepted";
  if (exposure.exploited) return exposure.overdue ? "compound" : "exploited";
  return exposure.overdue ? "overdue" : "open";
}

function deadlineText(exposure) {
  if (exposure.accepted_until != null) return `Risk accepted through day ${exposure.accepted_until}`;
  const diff = exposure.fix_by - snapshot.summary.day;
  if (diff === 0n) return "Due today";
  if (diff < 0n) return `${-diff} ${diff === -1n ? "day" : "days"} overdue`;
  return `${diff} ${diff === 1n ? "day" : "days"} left`;
}

function detailFor(exposure) {
  const status = statuses.find(([name]) => name === statusOf(exposure))[1];
  const fields = [
    ["Deployment", exposure.deployment_id],
    ["Advisory", exposure.advisory_id],
    ["Package", `${exposure.ecosystem} ${exposure.package}`],
    ["Version", exposure.version],
    ["Opened day", exposure.opened_day],
    ["Due day", `${exposure.fix_by} · ${deadlineText(exposure)}`],
    ["Status", status],
  ];
  byId("detail-fields").replaceChildren(...fields.map(([label, value]) => {
    const field = element("div");
    field.append(element("dt", label), element("dd", value));
    return field;
  }));
  detail.showModal();
}

function exposureRow(exposure) {
  const key = `exposure-${exposure.deployment_id}/${exposure.advisory_id}`;
  const row = element("tr");
  row.dataset.testid = key;
  row.classList.toggle("critical", exposure.exploited);

  const deployment = element("td", exposure.deployment_id);
  const advisory = element("td");
  const link = element("button", exposure.advisory_id, "advisory-link");
  link.type = "button";
  link.setAttribute("aria-label", `Details for ${exposure.advisory_id} on ${exposure.deployment_id}`);
  advisory.append(link);

  const packageCell = element("td", `${exposure.ecosystem} ${exposure.package}`);
  packageCell.dataset.testid = `${key}-package`;
  const version = element("td", exposure.version, "version-cell");
  version.dataset.testid = `${key}-version`;
  const due = element("td", undefined, "due-cell");
  const dueDay = element("span", exposure.fix_by);
  dueDay.dataset.testid = `${key}-due`;
  due.append(dueDay, element("span", deadlineText(exposure), "delta"));

  const stateCell = element("td");
  const label = element("span", undefined, "status-label");
  const contractState = exposure.exploited ? "exploited" : exposure.overdue ? "overdue" : "open";
  const state = element("span", contractState, "primary-state");
  state.dataset.testid = `${key}-state`;
  label.append(shape(statusOf(exposure)), state);
  if (exposure.exploited && exposure.overdue) label.append(element("span", "+ overdue"));
  if (exposure.accepted_until != null) label.append(element("span", "+ accepted"));
  stateCell.append(label);

  row.append(deployment, advisory, packageCell, version, due, stateCell);
  row.addEventListener("click", () => detailFor(exposure));
  return row;
}

function labelMark(svg, mark, text) {
  const tooltip = svg.closest("figure").querySelector("output");
  mark.setAttribute("class", `${mark.getAttribute("class")} chart-mark`);
  mark.setAttribute("tabindex", "0");
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", text);
  const show = () => {
    tooltip.textContent = text;
    tooltip.hidden = false;
  };
  const hide = () => { tooltip.hidden = true; };
  mark.addEventListener("pointerenter", show);
  mark.addEventListener("pointerleave", hide);
  mark.addEventListener("focus", show);
  mark.addEventListener("blur", hide);
}

function renderStatusChart(rows) {
  const svg = byId("status-chart");
  const legend = byId("status-legend");
  svg.replaceChildren();
  legend.replaceChildren();
  rectangle(svg, {x: 0, y: 6, width: 480, height: 12, rx: 4, class: "chart-track"});
  const groups = statuses.map(([key, label]) => [key, label, rows.filter(row => statusOf(row) === key).length]);
  const segments = groups.filter(([, , count]) => count > 0).length;
  const usableWidth = 480 - Math.max(0, segments - 1) * 2;
  let left = 0;
  for (const [key, label, count] of groups) {
    const legendItem = element("li");
    legendItem.append(shape(key), element("span", label), element("strong", count));
    legend.append(legendItem);
    if (!count) continue;
    const width = usableWidth * count / rows.length;
    const mark = rectangle(svg, {x: left, y: 6, width, height: 12, rx: 4, class: `mark-${key}`});
    labelMark(svg, mark, `${label} · ${count} of ${rows.length} displayed`);
    left += width + 2;
  }
}

function renderEcosystemChart(rows) {
  const svg = byId("ecosystem-chart");
  const legend = byId("ecosystem-legend");
  svg.replaceChildren();
  legend.replaceChildren();
  ecosystems.forEach(([value, label], index) => {
    const count = rows.filter(row => row.ecosystem === value).length;
    const line = element("li");
    line.append(element("span", label), element("strong", count));
    legend.append(line);
    const geometry = {x: 0, y: 8 + index * 25, height: 9, rx: 4};
    rectangle(svg, {...geometry, width: 320, class: "chart-track"});
    if (count) {
      const mark = rectangle(svg, {...geometry, width: 320 * count / rows.length, class: "mark-ecosystem"});
      labelMark(svg, mark, `${label} · ${count} of ${rows.length} displayed`);
    }
  });
}

function visibleRows() {
  const text = search.value.trim().toLowerCase();
  const rows = snapshot.rows.filter(exposure => {
    const state = statusOf(exposure);
    const matchesStatus = statusFilter === "all" || statusFilter === state ||
      (statusFilter === "exploited" && exposure.exploited) ||
      (statusFilter === "overdue" && exposure.overdue) ||
      (statusFilter === "accepted" && exposure.accepted_until != null);
    const matchesText = !text || [
      exposure.deployment_id, exposure.advisory_id, exposure.package, exposure.ecosystem, exposure.version,
    ].some(value => value.toLowerCase().includes(text));
    return matchesStatus && matchesText;
  });
  if (!sort) return rows;
  const sortValue = row => {
    if (sort.key === "state") return statuses.findIndex(([state]) => state === statusOf(row));
    if (sort.key === "package") return `${row.ecosystem} ${row.package}`;
    return row[sort.key];
  };
  return rows.sort((a, b) => {
    const left = sortValue(a);
    const right = sortValue(b);
    return sort.direction * (left < right ? -1 : Number(left > right));
  });
}

function renderRows() {
  if (!snapshot) return;
  const rows = visibleRows();
  tableBody.replaceChildren(...rows.map(exposureRow));
  const empty = byId("empty");
  empty.hidden = rows.length > 0;
  empty.textContent = snapshot.rows.length || search.value || statusFilter !== "all"
    ? "No exposures match these filters."
    : "No open exposures in this view.";
  for (const output of document.querySelectorAll(".chart-tooltip")) output.hidden = true;
  const displayCount = `${rows.length} displayed`;
  for (const scope of document.querySelectorAll(".chart-scope")) scope.textContent = displayCount;
  byId("register-count").textContent = snapshot.more
    ? `${displayCount} · First ${snapshot.rows.length} rows loaded`
    : `${rows.length} of ${snapshot.rows.length} rows`;
  renderStatusChart(rows);
  renderEcosystemChart(rows);
}

function clearFleet() {
  fleet.hidden = true;
  snapshot = null;
  tableBody.replaceChildren();
  for (const id of ["status-chart", "status-legend", "ecosystem-chart", "ecosystem-legend", "register-count"]) {
    byId(id).replaceChildren();
  }
  for (const key of summaryFields) testId(`summary-${key.replaceAll("_", "-")}`).textContent = "";
  if (detail.open) detail.close();
  byId("detail-fields").replaceChildren();
}

class AuthenticationError extends Error {}

async function getFleetData(path, token, signal) {
  if (!token || /[\u0000-\u001f\u007f]/.test(token)) throw new AuthenticationError();
  const bytes = new TextEncoder().encode(token);
  const wireToken = Array.from(bytes, byte => String.fromCharCode(byte)).join("");
  const response = await fetch(path, {
    cache: "no-store", credentials: "omit", headers: {Authorization: `Bearer ${wireToken}`}, signal,
  });
  if (response.status === 401 || response.status === 403) throw new AuthenticationError();
  if (!response.ok) throw new Error(`Request failed with status ${response.status}`);
  const raw = await response.text();
  return JSON.parse(raw, (key, value, context) => {
    if (typeof value === "number" && integerFields.has(key)) return BigInt(context?.source ?? value);
    return value;
  });
}

async function loadFleet(token) {
  if (inFlight) inFlight.abort();
  const controller = new AbortController();
  inFlight = controller;
  const {signal} = controller;
  authError.hidden = true;
  byId("load-error").hidden = true;
  refresh.disabled = true;
  freshness.textContent = "Reading the fleet…";
  const query = new URLSearchParams({limit: "50"});
  if (ecosystem.value) query.set("ecosystem", ecosystem.value);
  try {
    const [summary, exposures] = await Promise.all([
      getFleetData("/summary", token, signal),
      getFleetData(`/exposures?${query}`, token, signal),
    ]);
    if (signal.aborted) return;
    activeToken = token;
    snapshot = {summary, rows: exposures.exposures, more: exposures.has_more};
    for (const key of summaryFields) testId(`summary-${key.replaceAll("_", "-")}`).textContent = summary[key];
    renderRows();
    fleet.hidden = false;
    const updated = new Date();
    const time = element("time", updated.toLocaleTimeString(undefined, {hour: "2-digit", minute: "2-digit"}));
    time.dateTime = updated.toISOString();
    freshness.replaceChildren("Last updated ", time);
  } catch (error) {
    if (signal.aborted) return;
    clearFleet();
    freshness.textContent = "";
    if (error instanceof AuthenticationError) {
      authError.hidden = false;
      activeToken = null;
    } else {
      byId("load-error").hidden = false;
      activeToken = token;
    }
  } finally {
    if (inFlight === controller) {
      inFlight = null;
      refresh.disabled = activeToken === null;
    }
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  clearFleet();
  loadFleet(tokenInput.value);
});
refresh.addEventListener("click", () => loadFleet(activeToken));
ecosystem.addEventListener("change", () => {
  if (detail.open) detail.close();
  if (activeToken !== null) loadFleet(activeToken);
});
search.addEventListener("input", renderRows);
for (const button of statusButtons) {
  button.addEventListener("click", () => {
    statusFilter = button.dataset.status;
    for (const option of statusButtons) option.setAttribute("aria-pressed", String(option === button));
    renderRows();
  });
}
for (const button of sortButtons) {
  button.addEventListener("click", () => {
    const key = button.dataset.sort;
    sort = {key, direction: sort?.key === key ? -sort.direction : 1};
    for (const option of sortButtons) {
      option.closest("th").removeAttribute("aria-sort");
      option.querySelector("span").textContent = "↕";
    }
    button.closest("th").setAttribute("aria-sort", sort.direction === 1 ? "ascending" : "descending");
    button.querySelector("span").textContent = sort.direction === 1 ? "↑" : "↓";
    renderRows();
  });
}
