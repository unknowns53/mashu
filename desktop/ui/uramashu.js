// Uramashu: open tasks by project and by the day each last changed, shaped by the optional
// add-on. Its nav item shows only while the add-on is installed and matches this Mashu.
"use strict";

const URAMASHU_DAYS = 15;
const URAMASHU_BEFORE = "before";
const URAMASHU_PHASES = ["planned", "working", "verifying", "waiting_user", "waiting_external", "blocked"];
/** How many dots one day cell shows; the rest are counted in its label. */
const URAMASHU_DOTS = 3;
/** As many hue-N classes as style.css defines. */
const URAMASHU_HUES = 8;

const ura = {
  view: "active",
  chosen: false, // the view was picked by the user, so an empty one is not switched away from
  query: "",
  rows: [],
  selected: null, // a project id
  cell: null, // a day key or URAMASHU_BEFORE, or null for the whole project
};

const uraSeg = segmented(
  [
    ["active", t("work.view.active")],
    ["dormant", t("work.view.dormant")],
  ],
  ura.view,
  (view) => {
    ura.view = view;
    ura.chosen = true;
    ura.cell = null;
    ura.selected = keepSelection(uraGroups().map((group) => group.id), ura.selected);
    renderUramashu();
  }
);
const uraList = listPane(
  uraSeg,
  h(
    "div",
    { class: "row search-row" },
    searchBox((query) => {
      ura.query = query;
      ura.cell = null;
      ura.selected = keepSelection(uraGroups().map((group) => group.id), ura.selected);
      renderUramashu();
    })
  )
);
const uraDetail = detailPane();

function uraDayKey(date) {
  return `${date.getFullYear()}-${twoDigits(date.getMonth() + 1)}-${twoDigits(date.getDate())}`;
}

/** The last URAMASHU_DAYS local days, oldest first, ending today. */
function uraDays() {
  const now = new Date();
  const days = [];
  for (let back = URAMASHU_DAYS - 1; back >= 0; back--) days.push(new Date(now.getFullYear(), now.getMonth(), now.getDate() - back));
  return days;
}

function uraCellOf(row, keys) {
  const at = instant(row.updated_at);
  if (Number.isNaN(at)) return URAMASHU_BEFORE;
  const key = uraDayKey(new Date(at));
  return keys.has(key) ? key : URAMASHU_BEFORE;
}

function uraPhase(row) {
  return URAMASHU_PHASES.includes(row.phase) ? row.phase : "none";
}

function uraDot(phase) {
  return h("span", { class: `ura-dot ${phase}`, "aria-hidden": "true" });
}

/** A colour that stays with a project across reloads, from its id. */
function uraHue(id) {
  let hash = 2166136261;
  for (const char of String(id)) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  return `hue-${(hash >>> 0) % URAMASHU_HUES}`;
}

/** The view's tasks that match the search, grouped by project, the most recently changed first. */
function uraGroups() {
  const byProject = new Map();
  for (const row of ura.rows) {
    if (row.activity !== ura.view) continue;
    if (!matches(ura.query, row.id, row.name, row.project, row.status, row.goal, row.next, row.blockers, row.questions, named("work.phase", uraPhase(row)))) continue;
    if (!byProject.has(row.project_id)) byProject.set(row.project_id, []);
    byProject.get(row.project_id).push(row);
  }
  const groups = [...byProject].map(([id, tasks]) => {
    tasks.sort((a, b) => instant(b.updated_at) - instant(a.updated_at));
    return { id, name: tasks[0].project, tasks };
  });
  return groups.sort((a, b) => instant(b.tasks[0].updated_at) - instant(a.tasks[0].updated_at));
}

function pickUramashu(id, cell = null) {
  ura.selected = id;
  ura.cell = cell;
  renderUramashu();
}

/** The date scale the rows share, kept in the scrolling list so its columns line up with theirs. */
function uraScale(days, todayKey) {
  return h(
    "div",
    { class: "ura-scale", "aria-hidden": "true" },
    h("span", { text: t("uramashu.before"), title: t("uramashu.before_title") }),
    days.map((date) => {
      const key = uraDayKey(date);
      return h("span", { class: key === todayKey ? "today" : null, title: key, text: String(date.getDate()) });
    })
  );
}

function uraCells(group, days, keys, todayKey) {
  const byCell = new Map();
  for (const row of group.tasks) {
    const key = uraCellOf(row, keys);
    if (!byCell.has(key)) byCell.set(key, []);
    byCell.get(key).push(row);
  }
  return h(
    "div",
    { class: "ura-cells" },
    [URAMASHU_BEFORE, ...days.map(uraDayKey)].map((key) => {
      const here = byCell.get(key) || [];
      const kind = `ura-cell${key === URAMASHU_BEFORE ? " before" : ""}${key === todayKey ? " today" : ""}`;
      if (!here.length) return h("span", { class: kind });
      const label = t("uramashu.cell", { project: group.name, day: key === URAMASHU_BEFORE ? t("uramashu.before") : key, n: here.length });
      return h(
        "button",
        {
          type: "button",
          class: `${kind} on`,
          title: [label, ...here.map((row) => row.name)].join("\n"),
          "data-day": key,
          "aria-label": label,
          "aria-pressed": String(group.id === ura.selected && key === ura.cell),
          on: {
            click: (event) => {
              event.stopPropagation();
              pickUramashu(group.id, group.id === ura.selected && key === ura.cell ? null : key);
              uraList.list.querySelector(`[aria-selected="true"] [data-day="${key}"]`)?.focus({ preventScroll: true });
            },
          },
        },
        here.slice(0, URAMASHU_DOTS).map((row) => uraDot(uraPhase(row)))
      );
    })
  );
}

function uraMarks(group) {
  const blockers = group.tasks.reduce((sum, row) => sum + row.blockers.length, 0);
  const questions = group.tasks.reduce((sum, row) => sum + row.questions.length, 0);
  return [
    blockers ? h("span", { class: "ura-mark blocker", text: `!${blockers}`, title: `${t("work.blockers")} ${blockers}` }) : null,
    questions ? h("span", { class: "ura-mark", text: `?${questions}`, title: `${t("work.open_questions")} ${questions}` }) : null,
    h("span", { class: "ura-count", text: String(group.tasks.length), title: t("uramashu.tasks", { n: group.tasks.length }) }),
  ];
}

/** The phases the view shows, each with its mark: the dots carry no words of their own. */
function uraLegend(groups) {
  const shown = new Set(groups.flatMap((group) => group.tasks.map(uraPhase)));
  const phases = [...URAMASHU_PHASES, "none"].filter((phase) => shown.has(phase));
  if (!phases.length) return null;
  return h(
    "div",
    { class: "ura-legend", title: t("uramashu.dot_hint") },
    phases.map((phase) => h("span", null, uraDot(phase), named("work.phase", phase)))
  );
}

function renderUramashu() {
  const groups = uraGroups();
  const days = uraDays();
  const keys = new Set(days.map(uraDayKey));
  const todayKey = uraDayKey(days[days.length - 1]);
  const current = groups.find((group) => group.id === ura.selected);
  if (ura.cell && !current?.tasks.some((row) => uraCellOf(row, keys) === ura.cell)) ura.cell = null;
  const nodes = [];
  if (groups.length) {
    nodes.push(uraScale(days, todayKey));
    nodes.push(
      h(
        "ul",
        { class: "list", role: "listbox" },
        groups.map((group) =>
          h(
            "li",
            {
              class: "item ura-row",
              role: "option",
              "aria-selected": String(group.id === ura.selected),
              "data-id": group.id,
              on: { click: () => pickUramashu(group.id) },
            },
            h(
              "div",
              { class: "ura-head" },
              h("span", { class: `ura-badge ${uraHue(group.id)}`, "aria-hidden": "true", text: ([...String(group.name || "?")][0] || "?").toUpperCase() }),
              h("span", { class: "ura-name", text: group.name }),
              uraMarks(group)
            ),
            uraCells(group, days, keys, todayKey)
          )
        )
      )
    );
    nodes.push(uraLegend(groups));
  } else {
    nodes.push(h("p", { class: "list-empty", text: ura.rows.length ? t("uramashu.empty_view") : t("uramashu.empty") }));
  }
  uraList.list.replaceChildren(...nodes.filter(Boolean));
  const picked = uraList.list.querySelector('[aria-selected="true"]');
  if (picked) picked.scrollIntoView({ block: "nearest" });
  renderUramashuDetail(groups, keys);
}

function uraTask(row) {
  const phase = uraPhase(row);
  return [
    h(
      "div",
      { class: "entry-head" },
      h("div", { class: "when" }, uraDot(phase), ` ${named("work.phase", phase)} · ${stamp(row.updated_at)}`),
      button(t("uramashu.open"), () => openTask(row.id, row.activity).catch(fail), { kind: "quiet small" })
    ),
    row.name,
    [t("work.status"), row.status],
    [t("work.next_actions"), row.next],
    [t("work.goal"), row.goal],
    [t("work.blockers"), row.blockers.join("\n")],
    [t("work.open_questions"), row.questions.join("\n")],
  ];
}

function renderUramashuDetail(groups, keys) {
  const group = groups.find((each) => each.id === ura.selected);
  if (!group) {
    uraDetail.mark(null);
    uraDetail.inner.replaceChildren();
    return;
  }
  const tasks = ura.cell ? group.tasks.filter((row) => uraCellOf(row, keys) === ura.cell) : group.tasks;
  const scope = ura.cell === URAMASHU_BEFORE ? t("uramashu.before_title") : ura.cell || t("common.all");
  uraDetail.mark(`${group.id} ${ura.cell}`);
  uraDetail.inner.replaceChildren(
    h("h1", { class: "title", text: group.name }),
    meta(named("work.view", ura.view), scope, t("uramashu.tasks", { n: tasks.length })),
    entries(tasks, uraTask)
  );
}

/** Show or hide the nav item. Any failure, as from a backend without these operations, hides it. */
async function syncUramashuNav(state) {
  const usable = (state ?? await call("uramashu.status").catch(() => null))?.usable ?? false;
  $("nav-uramashu").hidden = !usable;
  if (!usable) {
    Object.assign(ura, { rows: [], selected: null, cell: null, view: "active", chosen: false, query: "" });
    uraSeg.select(ura.view);
    uraList.pane.querySelector("[data-search]").value = "";
    uraDetail.mark(null);
    uraList.list.replaceChildren();
    uraDetail.inner.replaceChildren();
    for (const key of [...lastResults.keys()]) if (key.startsWith("uramashu.tasks ")) lastResults.delete(key);
    if (app.current === "uramashu") await show("settings");
  }
  return usable;
}

page("uramashu", {
  nav: "nav.uramashu",
  icon: "overview",
  root: h("div", { class: "page" }, uraList.pane, uraDetail.pane),
  list: uraList.list,
  selected: () => ura.selected,
  pick: (id) => pickUramashu(id),
  drawFromLast: true,
  async load() {
    const before = listIds(uraList.list);
    try {
      ura.rows = (await call("uramashu.tasks")).tasks;
    } catch (error) {
      // Removed or outdated since the nav was shown, as after the checkout was updated.
      if (!(error.reply && /^uramashu: /.test(errorText(error)))) throw error;
      await syncUramashuNav();
      return;
    }
    if (!ura.chosen && !ura.rows.some((row) => row.activity === "active") && ura.rows.some((row) => row.activity === "dormant")) {
      ura.view = "dormant";
      uraSeg.select("dormant");
    }
    const next = keepSelection(uraGroups().map((group) => group.id), ura.selected, before);
    if (ura.selected !== next) ura.cell = null;
    ura.selected = next;
    renderUramashu();
  },
});
$("nav-uramashu").hidden = true;
