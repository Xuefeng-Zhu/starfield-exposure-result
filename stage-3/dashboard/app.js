"use strict";

const byId = id => document.getElementById(id);
const fleet = document.querySelector("main");
const token = byId("token");
const filter = byId("filter");
const error = byId("error");
const note = byId("note");
const rows = byId("rows");
let pending;

function element(tag, text, id) {
  const node = document.createElement(tag);
  if (id) node.dataset.testid = id;
  if (text !== undefined) node.textContent = text;
  return node;
}

function exposureRow(item) {
  const id = "exposure-" + item.deployment_id + "/" + item.advisory_id;
  const row = element("tr", undefined, id);
  const advisory = element("td");
  advisory.append(element("code", item.advisory_id));
  const due = element("td", "Day ");
  due.append(element("span", item.fix_by, id + "-due"));
  const state = item.exploited ? "exploited" : item.overdue ? "overdue" : "open";
  const badge = element("span", state, id + "-state");
  badge.className = "badge " + state;
  const status = element("td");
  status.append(badge);
  row.append(element("td", item.deployment_id), advisory,
             element("td", item.ecosystem + " " + item.package, id + "-package"),
             element("td", item.version, id + "-version"), due, status);
  return row;
}

function lock() {
  document.body.classList.add("locked");
  fleet.hidden = true;
  rows.replaceChildren();
  for (const node of document.querySelectorAll('[data-testid^="summary-"]')) {
    node.textContent = "";
  }
}

function render(summary, page) {
  for (const field of ["day", "open_exposures", "overdue", "exploited_open", "risk"]) {
    const node = document.querySelector('[data-testid="summary-' + field.replaceAll("_", "-") + '"]');
    node.textContent = summary[field];
    node.classList.toggle("large", node.textContent.length > 7);
  }
  rows.replaceChildren(...page.exposures.map(exposureRow));
  note.hidden = !page.has_more && page.exposures.length > 0;
  note.textContent = page.has_more ? "Showing the first 50 exposures." :
    filter.value ? "No open exposures in " + filter.value + "." : "No open exposures.";
  document.body.classList.remove("locked");
  fleet.hidden = false;
}

function busy(active) {
  byId("open").disabled = byId("refresh").disabled = filter.disabled = active;
  byId("loading").hidden = !(active && fleet.hidden);
  fleet.setAttribute("aria-busy", String(active));
  if (active && !fleet.hidden) {
    rows.replaceChildren();
    note.hidden = false;
    note.textContent = "Loading exposures…";
  }
}

async function loadFleet() {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  error.hidden = true;
  busy(true);
  const options = {
    headers: {Authorization: "Bearer " + token.value},
    signal: request.signal,
    cache: "no-store"
  };

  async function read(path) {
    const response = await fetch(path, options);
    if (response.status === 401 || response.status === 403) throw new Error("denied");
    if (!response.ok) throw new Error("unavailable");
    return response.json();
  }

  try {
    // Verify ops access first. A team token may read its own exposures.
    const summary = await read("/summary");
    const query = new URLSearchParams({limit: "50"});
    if (filter.value) query.set("ecosystem", filter.value);
    const page = await read("/exposures?" + query);
    if (pending === request) render(summary, page);
  } catch (failure) {
    if (pending !== request) return;
    lock();
    error.textContent = failure.message === "denied"
      ? "Access denied. Check your ops token and try again."
      : "Couldn’t load the fleet. Check your connection and try again.";
    error.hidden = false;
  } finally {
    if (pending === request) {
      pending = undefined;
      busy(false);
    }
  }
}

byId("access").addEventListener("submit", event => {
  event.preventDefault();
  loadFleet();
});
byId("refresh").addEventListener("click", loadFleet);
filter.addEventListener("change", loadFleet);
token.addEventListener("input", () => {
  pending?.abort();
  pending = undefined;
  busy(false);
  error.hidden = true;
  lock();
});
