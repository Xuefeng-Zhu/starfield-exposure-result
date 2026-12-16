"use strict";

const ui = {
  form: document.querySelector("#credentials"),
  token: document.querySelector("#token"),
  refresh: document.querySelector('[data-testid="dashboard-refresh"]'),
  authError: document.querySelector("#auth-error"),
  loadError: document.querySelector("#load-error"),
  loading: document.querySelector("#loading"),
  fleet: document.querySelector("#fleet"),
  ecosystem: document.querySelector("#ecosystem"),
  exposures: document.querySelector("#exposures"),
  empty: document.querySelector("#empty"),
};
const summaryFields = ["day", "open_exposures", "overdue", "exploited_open", "risk"];
const exactCounts = new Set([...summaryFields, "fix_by"]);
let activeToken = null;
let pending = null;

class AccessError extends Error {}

async function get(path, token, signal) {
  const response = await fetch(path, {
    headers: { Authorization: "Bearer " + token },
    cache: "no-store",
    signal,
  });
  if (response.status === 401 || response.status === 403) {
    throw new AccessError();
  }
  if (!response.ok) {
    throw new Error("Fleet request failed");
  }
  return JSON.parse(await response.text(), (key, value, context) => {
    if (exactCounts.has(key) && typeof value === "number") {
      return context?.source ?? String(value);
    }
    return value;
  });
}

function element(tag, classes, text, testId) {
  const result = document.createElement(tag);
  result.className = classes;
  if (text !== undefined) result.textContent = text;
  if (testId) result.dataset.testid = testId;
  return result;
}

function exposureRow(row) {
  const key = "exposure-" + row.deployment_id + "/" + row.advisory_id;
  const item = element("li", "exposure-row", undefined, key);
  const identity = document.createElement("div");
  identity.append(
    element("div", "package", row.ecosystem + " " + row.package, key + "-package"),
    element("div", "record-ids", row.deployment_id + " / " + row.advisory_id),
  );

  const version = document.createElement("div");
  version.append(element("span", "mobile-label", "Version"), element("span", "version", row.version, key + "-version"));
  const due = document.createElement("div");
  due.append(element("span", "mobile-label", "Fix by day"), element("span", "due", row.fix_by, key + "-due"));
  const state = row.exploited ? "exploited" : row.overdue ? "overdue" : "open";
  const status = document.createElement("div");
  status.append(element("span", "mobile-label", "Status"), element("span", "state " + state, state, key + "-state"));
  item.append(identity, version, due, status);
  return item;
}

function render(summary, exposures, ecosystem) {
  for (const field of summaryFields) {
    const testId = "summary-" + field.replaceAll("_", "-");
    document.querySelector('[data-testid="' + testId + '"]').textContent = summary[field];
  }
  ui.exposures.replaceChildren(...exposures.map(exposureRow));
  ui.empty.hidden = exposures.length !== 0;
  ui.empty.textContent = ecosystem ? "No open exposures in " + ecosystem + "." : "No open exposures.";
  ui.fleet.hidden = false;
}

async function load(token, opening) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  if (opening) {
    activeToken = null;
    ui.fleet.hidden = true;
    ui.refresh.disabled = true;
  }
  ui.loading.hidden = false;
  ui.authError.hidden = true;
  ui.loadError.hidden = true;
  ui.fleet.setAttribute("aria-busy", "true");
  const ecosystem = ui.ecosystem.value;
  const filters = new URLSearchParams({ limit: "50" });
  if (ecosystem) filters.set("ecosystem", ecosystem);
  try {
    const [summary, result] = await Promise.all([
      get("/summary", token, request.signal),
      get("/exposures?" + filters, token, request.signal),
    ]);
    if (pending !== request) return;
    activeToken = token;
    render(summary, result.exposures, ecosystem);
    ui.refresh.disabled = false;
  } catch (error) {
    if (pending !== request) return;
    if (error instanceof AccessError) {
      activeToken = null;
      ui.fleet.hidden = true;
      ui.authError.hidden = false;
      ui.refresh.disabled = true;
    } else {
      ui.loadError.hidden = false;
      ui.refresh.disabled = activeToken === null;
    }
  } finally {
    if (pending === request) {
      pending = null;
      ui.loading.hidden = true;
      ui.fleet.setAttribute("aria-busy", "false");
    }
  }
}

ui.form.addEventListener("submit", (event) => {
  event.preventDefault();
  load(ui.token.value, true);
});
ui.refresh.addEventListener("click", () => {
  if (activeToken !== null) load(activeToken, false);
});
ui.ecosystem.addEventListener("change", () => {
  if (activeToken !== null) load(activeToken, false);
});
