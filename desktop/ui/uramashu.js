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
    if (ura.view !== view) Object.assign(ura, { selected: null, cell: null });
    ura.view = view;
    ura.chosen = true;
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
      renderUramashu();
    })
  )
);
uraList.pane.classList.add("ura-pane");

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

/** Open a row, or one day of it; picking what is already open closes it. */
function toggleUramashu(id, cell = null) {
  const same = id === ura.selected && cell === ura.cell;
  pickUramashu(same ? null : id, same ? null : cell, { day: cell });
}

/**
 * Open a row (or none). The heading that was picked stays where it was on screen, so a long
 * detail closing above it does not carry it away, and the focus returns to the same control.
 * A click names that control in `clicked`, since a mouse click need not focus a button.
 */
function pickUramashu(id, cell = null, clicked = null) {
  const scroller = uraList.list;
  const anchorId = id ?? ura.selected;
  const rowSel = anchorId == null ? null : `.ura-row[data-id="${CSS.escape(String(anchorId))}"]`;
  const focused = scroller.contains(document.activeElement) ? document.activeElement : null;
  const day = clicked ? clicked.day : rowSel && focused?.closest(rowSel) ? focused.dataset.day : undefined;
  const before = rowSel && scroller.querySelector(`${rowSel} .ura-head`)?.getBoundingClientRect().top;
  ura.selected = id;
  ura.cell = cell;
  renderUramashu();
  const head = rowSel && scroller.querySelector(`${rowSel} .ura-head`);
  if (!head) return;
  if (before != null) scroller.scrollTop += head.getBoundingClientRect().top - before;
  head.scrollIntoView({ block: "nearest" });
  // Leave the first task visible when the picked heading was at the foot of the list.
  const first = head.closest(".ura-row").querySelector(".entry .text");
  if (first) {
    const bottom = first.getBoundingClientRect().bottom - scroller.getBoundingClientRect().bottom;
    const space = head.getBoundingClientRect().top - scroller.querySelector(".ura-scale").getBoundingClientRect().bottom;
    scroller.scrollTop += Math.max(0, Math.min(bottom + 8, space - 4));
  }
  if (clicked || focused) (day ? scroller.querySelector(`${rowSel} [data-day="${day}"]`) : head)?.focus({ preventScroll: true });
}

/** The date scale the rows share, laid on the same columns as each row's name and cells. */
function uraScale(days, todayKey) {
  return h(
    "div",
    { class: "ura-scale", "aria-hidden": "true" },
    h("span", { class: "ura-scale-gap" }),
    h(
      "div",
      { class: "ura-days" },
      h("span", { text: t("uramashu.before"), title: t("uramashu.before_title") }),
      days.map((date) => {
        const key = uraDayKey(date);
        return h("span", { class: key === todayKey ? "today" : null, title: key, text: String(date.getDate()) });
      })
    )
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
          on: { click: () => toggleUramashu(group.id, key) },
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

function uraRow(group, days, keys, todayKey) {
  const open = group.id === ura.selected;
  return h(
    "li",
    { class: `item ura-row${open ? " open" : ""}`, "data-id": group.id },
    h(
      "div",
      { class: "ura-line" },
      h(
        "button",
        { type: "button", class: "ura-head", title: group.name, "aria-expanded": String(open), on: { click: () => toggleUramashu(group.id) } },
        h("span", { class: `ura-badge ${uraHue(group.id)}`, "aria-hidden": "true", text: ([...String(group.name || "?")][0] || "?").toUpperCase() }),
        h("span", { class: "ura-name", text: group.name }),
        uraMarks(group)
      ),
      uraCells(group, days, keys, todayKey)
    ),
    open ? uraDetail(group, keys) : null
  );
}

/** Redraw the rows. It never scrolls: only a pick moves the list, so a reload leaves it in place. */
function renderUramashu() {
  const groups = uraGroups();
  const days = uraDays();
  const keys = new Set(days.map(uraDayKey));
  const todayKey = uraDayKey(days[days.length - 1]);
  const current = groups.find((group) => group.id === ura.selected);
  if (!current || (ura.cell && !current.tasks.some((row) => uraCellOf(row, keys) === ura.cell))) {
    ura.selected = null;
    ura.cell = null;
  }
  const nodes = [];
  if (groups.length) {
    nodes.push(uraScale(days, todayKey));
    nodes.push(h("ul", { class: "list" }, groups.map((group) => uraRow(group, days, keys, todayKey))));
    nodes.push(uraLegend(groups));
  } else {
    nodes.push(h("p", { class: "list-empty", text: ura.rows.length ? t("uramashu.empty_view") : t("uramashu.empty") }));
  }
  uraList.list.replaceChildren(...nodes.filter(Boolean));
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

/** The open row's tasks, or only those of the picked day. */
function uraDetail(group, keys) {
  const tasks = ura.cell ? group.tasks.filter((row) => uraCellOf(row, keys) === ura.cell) : group.tasks;
  const scope = ura.cell === URAMASHU_BEFORE ? t("uramashu.before_title") : ura.cell || t("common.all");
  return h("div", { class: "ura-detail" }, meta(scope, t("uramashu.tasks", { n: tasks.length })), entries(tasks, uraTask));
}

/** Show or hide the nav item. Any failure, as from a backend without these operations, hides it. */
async function syncUramashuNav(state) {
  const usable = (state ?? await call("uramashu.status").catch(() => null))?.usable ?? false;
  $("nav-uramashu").hidden = !usable;
  if (!usable) {
    Object.assign(ura, { rows: [], selected: null, cell: null, view: "active", chosen: false, query: "" });
    uraSeg.select(ura.view);
    uraList.pane.querySelector("[data-search]").value = "";
    uraList.list.replaceChildren();
    for (const key of [...lastResults.keys()]) if (key.startsWith("uramashu.tasks ")) lastResults.delete(key);
    if (app.current === "uramashu") await show("settings");
  }
  return usable;
}

page("uramashu", {
  nav: "nav.uramashu",
  icon: "overview",
  root: h("div", { class: "page" }, uraList.pane),
  list: uraList.list,
  selected: () => ura.selected,
  // Moving onto the row that is already open, as at either end of the list, leaves it open.
  pick: (id) => {
    if (id !== ura.selected) pickUramashu(id);
  },
  keys: {
    Escape: () => {
      if (ura.selected) pickUramashu(null);
    },
  },
  drawFromLast: true,
  async load() {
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
    renderUramashu();
  },
});
$("nav-uramashu").hidden = true;
