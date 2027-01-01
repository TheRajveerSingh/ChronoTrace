"use strict";

const KINDS = {
  adr: ["ADR", "ADRs"],
  meeting: ["Meeting", "Meetings"],
  jira: ["Ticket", "Tickets"],
  commit: ["Commit", "Commits"],
  slack: ["Slack", "Slack"],
  file: ["File", "Files"],
  feature: ["Feature", "Features"],
};
// Filled shapes are decisions; open ones are tickets, code and talk.
const SHAPES = {
  adr: '<rect class="solid" x="2" y="2" width="12" height="12"/>',
  meeting: '<path class="solid" d="M8 1l7 7-7 7-7-7z"/>',
  jira: '<rect x="2" y="2" width="12" height="12"/>',
  commit: '<circle cx="8" cy="8" r="6"/>',
  slack: '<path d="M1 2h14v9H7l-4 4v-4H1z"/>',
  file: '<path d="M3 1h7l3 3v11H3z"/>',
  feature: '<path d="M2 14V2h12L10 6l4 4H2"/>',
};

const $ = (id) => document.getElementById(id);
const main = $("main");
const narrow = matchMedia("(max-width: 1000px)");

/** Build an element. Text is always added as text, never as HTML. */
function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (value !== null && value !== undefined && value !== false) {
      element.setAttribute(name, value === true ? "" : value);
    }
  }
  element.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return element;
}

function shape(source) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", "shape");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = SHAPES[source]; // fixed text from the table above
  return svg;
}

// Times are stored in UTC, and shown in UTC so that everyone sees the same day.
const format = (options) => {
  const formatter = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", ...options });
  return (at) => formatter.format(new Date(at));
};
const day = format({ day: "numeric", month: "short", year: "numeric" });
const clock = format({ hour: "2-digit", minute: "2-digit" });
const plural = (n, one, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Let long file paths break after a slash instead of inside a word. */
const breakable = (text) => text.split(/(?<=\/)/).flatMap((part) => [part, h("wbr")]);

/** Commit messages are wrapped by hand at about 72 characters. Join those lines again. */
const unwrap = (text) => text.replace(/^(.{50,})\n(?=[A-Za-z(<])/gm, "$1 ")
  .replace(/^(.{50,})\n(?=[A-Za-z(<])/gm, "$1 ");

function gapText(from, to) {
  const days = Math.round((new Date(to) - new Date(from)) / 864e5);
  if (days < 30) return null;
  const months = Math.round(days / 30.44);
  if (months < 24) return `${plural(months, "month")} later`;
  return `${plural(Math.round(months / 12), "year")} later`;
}

async function get(path, params, signal) {
  let response;
  try {
    response = await fetch(`/api/${path}?${new URLSearchParams(params)}`, { signal });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("ChronoTrace has stopped. Start it again with `uv run chronotrace ui`.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

/* ---- Moving between pages ---- */

let request = 0;

const address = (name) => `/?${new URLSearchParams({ trace: name })}`;

function open(name) {
  history.pushState(null, "", name ? address(name) : "/");
  show();
}

async function show({ all = false } = {}) {
  const mine = ++request;
  const name = new URLSearchParams(location.search).get("trace");
  closeResults();
  main.setAttribute("aria-busy", "true");
  // Only mention waiting when there is a wait.
  const slow = setTimeout(() => main.replaceChildren(h("p", {}, "Following links…")), 400);
  try {
    const data = name
      ? await get("story", all ? { name, all: "" } : { name })
      : await get("home", {});
    if (mine !== request) return;
    clearTimeout(slow);
    if (name) showStory(data, name);
    else showHome(data);
  } catch (error) {
    clearTimeout(slow);
    if (mine === request) await showProblem(error.message, name, mine);
  } finally {
    clearTimeout(slow);
    if (mine === request) main.removeAttribute("aria-busy");
  }
  if (mine === request && !all) scrollTo({ top: 0, behavior: "instant" });
}

async function showProblem(message, name, mine) {
  document.title = "ChronoTrace";
  main.replaceChildren(
    h("div", { class: "intro" }, h("h1", {}, name ? `Cannot trace ${name}` : "Cannot open this"),
      h("p", {}, message)),
  );
  $("live").textContent = message;
  if (!name) return;
  const similar = await get("search", { text: name }).catch(() => []);
  if (similar.length && mine === request) {
    main.append(h("div", { class: "home" }, startList("Similar names", similar)));
  }
}

/* ---- Home ---- */

function startList(title, items) {
  return h("section", {}, h("h2", {}, title),
    h("ul", {}, items.map((item) => h("li", {},
      h("button", { onclick: () => open(item.id) }, shape(item.source),
        h("span", { class: "name" }, breakable(item.title)),
        h("span", { class: "meta" }, item.note ?? (item.at ? day(item.at) : "")))))));
}

function showHome(data) {
  document.title = "ChronoTrace";
  const counts = Object.keys(KINDS).filter((kind) => data.counts[kind])
    .map((kind) => kind === "slack"
      ? plural(data.counts[kind], "Slack message")
      : plural(data.counts[kind], ...KINDS[kind].map((word) =>
        kind === "adr" ? word : word.toLowerCase())));
  const files = data.files.map((file) => ({
    source: "file", id: file.path, title: file.path, note: plural(file.changes, "change"),
  }));
  main.replaceChildren(
    h("div", { class: "intro" }, h("h1", {}, `Why is ${data.project} the way it is?`),
      h("p", {}, `Loaded: ${counts.join(", ")}.`),
      data.since ? h("p", {}, `Only history since ${day(data.since)} is loaded.`) : null),
    h("div", { class: "home" },
      files.length ? startList("Most changed files", files) : null,
      data.decisions.length ? startList("Latest decisions", data.decisions) : null,
      data.tickets.length ? startList("Newest open tickets", data.tickets) : null),
  );
}

/* ---- Story ---- */

let story = null; // the story on screen, and its elements

const headline = (event) => (event.source === "slack" ? event.text : event.title);
const byline = (event) => [
  event.source === "slack" ? event.title : KINDS[event.source][0], event.author, event.status,
].filter(Boolean).join(" · ");

function showStory(data, asked) {
  document.title = `${data.name} · ChronoTrace`;
  const byId = new Map(data.events.map((event) => [event.id, event]));
  story = { data, asked, byId, rows: new Map(), gaps: [], hidden: new Set(), guesses: true };

  const first = data.events[0];
  const last = data.events.at(-1);
  const guessed = data.events.filter((event) => event.guess).length;
  const range = day(first.at) === day(last.at)
    ? `on ${day(first.at)}` : `from ${day(first.at)} to ${day(last.at)}`;

  story.arcs = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  story.arcs.setAttribute("class", "arcs");
  story.arcs.setAttribute("aria-hidden", "true");
  story.list = h("ol", { onkeydown: moveChoice });
  let before = null;
  for (const event of data.events) {
    const wait = h("li", { class: "gap", hidden: true });
    const row = eventRow(event);
    story.rows.set(event.id, row);
    story.gaps.push([event, wait]);
    story.list.append(wait, row);
    before = event;
  }
  story.panel = h("section", { class: "panel", "aria-label": "Details" });
  story.side = h("div", { class: "side" });

  const rest = data.total - data.events.length;
  const canShowMore = rest > 0 && data.events.length < data.most;
  main.replaceChildren(
    h("div", { class: "intro" }, h("h1", {}, breakable(data.name)),
      h("p", {}, `${plural(data.total, "event")} ${range}.`,
        guessed ? ` ${plural(guessed, "is a possible link", "are possible links")}, `
          + "not confirmed." : ""),
      data.has_reason ? null : h("p", { class: "notice" },
        "No ticket, decision or discussion explains these commits."),
      data.since ? h("p", {}, `Only history since ${day(data.since)} is loaded.`) : null),
    filters(data.events),
    h("div", { class: "trace" },
      h("div", {},
        h("div", { class: "timeline" }, story.arcs, story.list),
        rest > 0 ? h("p", { class: "gap" }, `${plural(rest, "less relevant event")} not shown.`)
          : null,
        canShowMore ? h("button", { class: "more", onclick: () => show({ all: true }) },
          "Show more") : null),
      story.side),
    openTickets(data),
  );
  if (data.python) showUses(data.name);
  resize.disconnect();
  resize.observe(story.list);
  applyFilters();

  // Begin with the oldest thing that was asked about: that is why it exists.
  const linked = [...byId.keys()].find((id) => `#${encodeURIComponent(id)}` === location.hash);
  if (linked) choose(linked, { scroll: true });
  else if (!narrow.matches) choose((data.events.find((event) => event.start) ?? first).id);
  $("live").textContent = `${data.name}: ${plural(data.events.length, "event")} shown.`;
}

function eventRow(event) {
  const slack = event.source === "slack";
  // An accepted ADR can be out of date. Point to what was decided after it.
  const later = event.source === "adr" && neighbours(event.id).some(({ other }) =>
    ["adr", "meeting"].includes(other.source) && other.at > event.at);
  return h("li", { class: "event" }, shape(event.source),
    h("button", { onclick: () => choose(event.id, { toggle: true }), "aria-pressed": "false" },
      h("time", { datetime: event.at }, day(event.at)),
      h("span", {},
        h("span", { class: slack ? "title said" : "title" }, headline(event)),
        !slack && event.text ? h("span", { class: "text" }, event.text) : null,
        h("span", { class: "meta" }, byline(event)),
        h("span", { class: "tags" },
          event.guess ? h("span", { class: "tag" }, "Possible link") : null,
          later ? h("span", { class: "tag later" }, "Discussed again later") : null))));
}

function filters(events) {
  const button = (label, icon, flip) => h("button", {
    "aria-pressed": "true",
    onclick: (click) => {
      const on = click.currentTarget.getAttribute("aria-pressed") !== "true";
      click.currentTarget.setAttribute("aria-pressed", on);
      flip(on);
      applyFilters();
    },
  }, icon, label);
  const kinds = Object.keys(KINDS)
    .map((kind) => [kind, events.filter((event) => event.source === kind).length])
    .filter(([, count]) => count);
  const guesses = events.filter((event) => event.guess).length;
  return h("div", { class: "filters", role: "group", "aria-label": "Show or hide" },
    kinds.length < 2 ? null : kinds.map(([kind, count]) =>
      button(`${KINDS[kind][1]} ${count}`, shape(kind), (on) =>
        on ? story.hidden.delete(kind) : story.hidden.add(kind))),
    guesses ? button(`Possible links ${guesses}`, null, (on) => { story.guesses = on; }) : null);
}

const visible = (event) => !story.hidden.has(event.source) && (story.guesses || !event.guess);

function applyFilters() {
  let before = null;
  for (const [event, wait] of story.gaps) {
    const on = visible(event);
    story.rows.get(event.id).hidden = !on;
    const text = on && before ? gapText(before.at, event.at) : null;
    wait.hidden = !text;
    wait.textContent = text ?? "";
    if (on) before = event;
  }
  if (story.chosen && !visible(story.byId.get(story.chosen))) choose(null);
  drawArcs();
}

/** Everything linked to an event, with the reasons. */
function neighbours(id) {
  const found = new Map();
  for (const link of story.data.links) {
    if (link.source !== id && link.target !== id) continue;
    const out = link.source === id;
    const other = story.byId.get(out ? link.target : link.source);
    if (!found.has(other.id)) found.set(other.id, { other, reasons: [], guess: true });
    const entry = found.get(other.id);
    entry.reasons.push(reason(link, out));
    entry.guess &&= link.confidence < 0.9;
  }
  return [...found.values()].sort((a, b) => a.other.at.localeCompare(b.other.at));
}

function reason(link, out) {
  if (link.kind === "REPLIES_TO") return out ? "This is a reply to it" : "Reply to this";
  if (link.kind === "SUPERSEDES") return out ? "Replaced by this" : "Replaces this";
  if (link.method === "jira_link") {
    return out ? `Jira link: this ${link.evidence} it` : `Jira link: it ${link.evidence} this`;
  }
  if (link.method === "shared_context") {
    return `Possible link: same person, at most two days apart, shared words: ${link.evidence}`;
  }
  if (link.method === "meeting_note") {
    return `Possible link: judged from what was said, “${link.evidence}”`;
  }
  return out ? `This names ${link.evidence}` : `Names ${link.evidence}`;
}

function choose(id, { toggle = false, scroll = false } = {}) {
  if (toggle && narrow.matches && id === story.chosen) id = null;
  story.chosen = id;
  const linked = new Set(id ? neighbours(id).map(({ other }) => other.id) : []);
  for (const [rowId, row] of story.rows) {
    row.classList.toggle("chosen", rowId === id);
    row.classList.toggle("linked", linked.has(rowId));
    row.querySelector("button").setAttribute("aria-pressed", rowId === id);
  }
  if (id) {
    fillPanel(story.byId.get(id));
    placePanel();
  } else {
    story.panel.remove();
  }
  history.replaceState(null, "", location.pathname + location.search
    + (id ? `#${encodeURIComponent(id)}` : ""));
  drawArcs();
  if (scroll) story.rows.get(id).scrollIntoView({ block: "center" });
}

/** Beside the timeline on a wide screen, under the chosen event on a narrow one. */
function placePanel() {
  (narrow.matches ? story.rows.get(story.chosen) : story.side).append(story.panel);
  story.panel.scrollTop = 0;
}

function goTo(id) {
  const event = story.byId.get(id);
  if (!visible(event)) { // bring back whatever was hidden
    story.hidden.clear();
    story.guesses = true;
    for (const button of main.querySelectorAll(".filters button")) {
      button.setAttribute("aria-pressed", "true");
    }
    applyFilters();
  }
  choose(id);
  const button = story.rows.get(id).querySelector("button");
  button.focus({ preventScroll: true });
  button.scrollIntoView({ block: "nearest" });
}

/** Turn the names of events in this story into buttons. */
function withLinks(text) {
  return text.split(/\b([A-Z][A-Z0-9_]*-\d+)\b/).map((part, index) => {
    const id = [`jira:${part}`, `adr:${part}`].find((key) => story.byId.has(key));
    return index % 2 && id && id !== story.chosen
      ? h("button", { onclick: () => goTo(id) }, part) : part;
  });
}

function fillPanel(event) {
  const time = event.source === "adr" ? "" : `, ${clock(event.at)} UTC`;
  const near = neighbours(event.id);
  const key = event.id.split(":")[1];
  const url = event.source === "jira" && /^https?:/.test(story.data.jira_url ?? "")
    ? `${story.data.jira_url.replace(/\/$/, "")}/browse/${encodeURIComponent(key)}` : null;
  const alone = story.data.events.filter((item) => item.start).length === 1 && event.start;
  const actions = [
    alone ? null : h("button", { onclick: () => open(event.id) }, "Trace from here"),
    url ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, "Open in Jira")
      : null,
  ].filter(Boolean);
  story.panel.replaceChildren(
    h("p", { class: "meta" }, day(event.at) + time),
    h("h2", {}, event.title),
    h("p", { class: "meta" }, byline(event)),
    event.source === "commit" ? h("p", { class: "meta" }, h("code", {}, key.slice(0, 10))) : "",
    event.text ? h("p", { class: "full" }, 
      withLinks(event.source === "commit" ? unwrap(event.text) : event.text)) : "",
    event.source === "meeting" && !event.text ? h("p", { class: "full meta" },
      "No decisions have been noted for this meeting yet. Ask your assistant to read it.") : "",
    near.length ? h("h3", {}, "Linked to") : "",
    h("ul", {}, near.map(({ other, reasons }) => h("li", {},
      h("button", { onclick: () => goTo(other.id) }, shape(other.source),
        h("span", {}, h("span", {}, headline(other)),
          h("span", { class: "meta" }, [...new Set(reasons)].join(". "))))))),
    near.length || event.start ? "" : h("p", { class: "full meta" },
      "Its link runs through an event that is not shown."),
    actions.length ? h("div", { class: "actions" }, actions) : "",
  );
}

/** Arrow keys move through the timeline. */
function moveChoice(press) {
  const step = { ArrowDown: 1, ArrowUp: -1 }[press.key];
  const row = press.target.closest(".event");
  if (!step || !row || press.target.closest(".panel")) return;
  press.preventDefault();
  const rows = [...story.rows].filter(([, item]) => !item.hidden);
  const next = rows[rows.findIndex(([, item]) => item === row) + step];
  if (next) goTo(next[0]);
}

function drawArcs() {
  const gutter = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--gutter"));
  const x = gutter - 12;
  const height = story.list.offsetHeight;
  const lines = new Map();
  for (const link of story.data.links) {
    const [a, b] = [link.source, link.target].map((id) => story.byId.get(id));
    if (!visible(a) || !visible(b)) continue;
    const key = [a.id, b.id].sort().join("|");
    const line = lines.get(key) ?? { a, b, guess: true };
    line.guess &&= link.confidence < 0.9;
    lines.set(key, line);
  }
  const middle = (event) => story.rows.get(event.id).offsetTop + 23;
  const paths = [...lines.values()].map(({ a, b, guess }) => {
    const [top, bottom] = [middle(a), middle(b)].sort((p, q) => p - q);
    // Longer links swing further out, up to the edge.
    const reach = Math.min(14 + (bottom - top) / 6, x - 4) * (4 / 3);
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", `M${x} ${top}C${x - reach} ${top} ${x - reach} ${bottom} ${x} ${bottom}`);
    const on = a.id === story.chosen || b.id === story.chosen;
    path.setAttribute("class", `${guess ? "guess" : ""} ${on ? "on" : ""}`);
    return [on, path];
  });
  story.arcs.setAttribute("height", height);
  story.arcs.replaceChildren(...paths.sort((p, q) => p[0] - q[0]).map(([, path]) => path));
}

const resize = new ResizeObserver(() => story && drawArcs());
narrow.addEventListener("change", () => story?.chosen && placePanel());

function openTickets(data) {
  if (!data.open.length) return "";
  return h("section", { class: "below" }, h("h2", {}, "Still open in the same feature"),
    h("ul", {}, data.open.map((event) => h("li", {},
      h("button", { onclick: () => (story.byId.has(event.id) ? goTo(event.id) : open(event.id)) },
        h("span", { class: "name" }, event.title),
        h("span", { class: "meta" }, `${event.status} · ${day(event.at)}`))))));
}

/* ---- What uses this file ---- */

async function showUses(name) {
  const mine = request;
  const section = h("section", { class: "below" }, h("h2", {}, "What uses this file"),
    h("p", {}, "Checking the code…"));
  main.append(section);
  let data;
  try {
    data = await get("impact", { name });
  } catch (error) {
    section.lastChild.textContent = error.message;
    return;
  }
  if (mine !== request) return;
  const list = (title, uses) => uses.total ? [
    h("h3", {}, title),
    h("ul", {}, uses.shown.map((use) => h("li", {}, h("button", { onclick: () => open(use.path) },
      h("span", { class: "name" }, breakable(`${use.path}:${use.line}`),
        use.inside ? ` in ${use.inside}` : "", use.test ? " (test)" : ""),
      h("code", { class: "name" }, use.text))))),
    uses.total > uses.shown.length
      ? h("p", { class: "meta" }, `${plural(uses.total - uses.shown.length, "more use")} not shown.`)
      : "",
  ] : [];
  const none = !(data.direct.total || data.possible.total || data.mentions.length);
  section.replaceChildren(
    section.firstChild,
    h("p", {}, none ? `No uses found at commit ${data.commit}. ` : `Checked at commit ${data.commit}. `,
      "Uses from other repositories, or by names built while the program runs, cannot be seen."),
    ...list("Used by", data.direct),
    ...list("Possibly used by", data.possible),
    ...(data.mentions.length ? [h("h3", {}, "Named in other files"),
      h("ul", {}, data.mentions.map((line) => h("li", {}, h("code", {}, line))))] : []),
    ...data.notes.map((note) => h("p", {}, note)),
  );
}

/* ---- Search ---- */

const query = $("query");
const results = $("results");
let searching = null;
let timer = 0;

function closeResults() {
  clearTimeout(timer);
  searching?.abort();
  results.hidden = true;
  query.setAttribute("aria-expanded", "false");
  query.removeAttribute("aria-activedescendant");
}

function mark(option) {
  results.querySelector("[aria-selected=true]")?.setAttribute("aria-selected", "false");
  option.setAttribute("aria-selected", "true");
  query.setAttribute("aria-activedescendant", option.id);
}

function pick(id) {
  query.value = "";
  query.blur();
  open(id);
  main.focus({ preventScroll: true });
}

async function search() {
  searching?.abort();
  const text = query.value.trim();
  if (text.length < 2) return closeResults();
  const mine = searching = new AbortController();
  let items;
  let problem = `Nothing matches “${text}”. Try fewer or shorter words.`;
  try {
    items = await get("search", { text }, mine.signal);
  } catch (error) {
    if (error.name === "AbortError") return;
    items = [];
    problem = error.message;
  }
  if (mine.signal.aborted) return;
  results.replaceChildren(...items.map((item, index) => h("li", {
    role: "option", id: `result-${index}`, "aria-selected": "false", "data-id": item.id,
    onmousemove: (move) => mark(move.currentTarget),
    onmousedown: (press) => press.preventDefault(), // keep the focus in the box
    onclick: () => pick(item.id),
  }, shape(item.source), h("span", { class: "name" }, item.title),
  h("span", { class: "meta" }, KINDS[item.source][0]
    + (item.deleted ? ", deleted" : item.at ? `, ${day(item.at)}` : "")))));
  if (items.length) mark(results.firstChild);
  else results.append(h("li", { class: "none" }, problem));
  results.dataset.text = query.value;
  results.hidden = false;
  query.setAttribute("aria-expanded", "true");
}

query.addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(search, 120);
});
query.addEventListener("focus", () => query.value && search());
query.addEventListener("blur", closeResults);
query.addEventListener("keydown", async (press) => {
  const options = [...results.querySelectorAll("[role=option]")];
  const at = options.findIndex((option) => option.getAttribute("aria-selected") === "true");
  if (press.key === "Escape") {
    if (results.hidden) query.blur();
    closeResults();
  } else if (press.key === "Enter" && query.value.trim()) {
    press.preventDefault();
    // A quick typist can press Enter before the results arrive: use the text itself.
    const fresh = !results.hidden && results.dataset.text === query.value;
    pick(fresh && at >= 0 ? options[at].dataset.id : query.value.trim());
  } else if ((press.key === "ArrowDown" || press.key === "ArrowUp") && options.length) {
    press.preventDefault();
    const step = press.key === "ArrowDown" ? 1 : -1;
    const next = options[(at + step + options.length) % options.length];
    mark(next);
    next.scrollIntoView({ block: "nearest" });
  }
});

document.addEventListener("keydown", (press) => {
  if (press.key === "/" && !press.ctrlKey && !press.metaKey && document.activeElement !== query) {
    press.preventDefault();
    query.focus();
  }
});
$("home").addEventListener("click", (click) => {
  if (click.ctrlKey || click.metaKey || click.shiftKey) return;
  click.preventDefault();
  open(null);
});
addEventListener("popstate", () => show());

show();
