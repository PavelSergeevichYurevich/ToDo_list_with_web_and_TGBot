const $ = (selector) => document.querySelector(selector);
const all = (selector) => [...document.querySelectorAll(selector)];
const paths = {
  list: "M3 6l1 1 2-3M10 6h11M3 12l1 1 2-3M10 12h11M3 18l1 1 2-3M10 18h11",
  calendar:
    "M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2M3 10h18M8 3v4m8-4v4",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2",
  done: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 12l3 3 5-6",
  alert: "M10 4q2-3 4 0l8 14q1 3-2 3H4q-3 0-2-3ZM12 9v5m0 3v.2",
  plane: "M2 10l20-8-4 20-7-6-4 3v-6ZM7 13l9-6-5 9",
  reset: "M3 11a9 9 0 1 1 2 7M3 5v6h6",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 6 0 0 1 16 0",
  plus: "M12 4v16M4 12h16",
  search: "M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M16 16l6 6",
  edit: "M4 16L17 3q1-1 2 0l2 2q1 1 0 2L8 20l-5 1ZM15 5l4 4",
  trash: "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
};
for (const i of [...all("i"), ...$("#row").content.querySelectorAll("i")]) {
  i.innerHTML =
    '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' +
    paths[i.dataset.icon] +
    '"/></svg>';
}
let state = { tasks: [] },
  filter = "Все",
  revision = 0;
const search = $("#query"),
  editor = $("#editor"),
  form = $("form"),
  link = $("#link");
const dateKey = (d) => d.toLocaleDateString("sv-SE");
let midnightTimer;
function render() {
  const now = new Date(),
    today = dateKey(now);
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  const midnight = new Date(tomorrow);
  midnight.setHours(0, 0, 0, 0);
  clearTimeout(midnightTimer);
  midnightTimer = setTimeout(render, midnight - now);
  const pretty = now.toLocaleDateString("ru", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
  $("time").textContent = pretty[0].toUpperCase() + pretty.slice(1);
  const rows = state.tasks;
  const filters = {
    Все: () => true,
    Активные: (t) => !t.is_completed,
    Выполненные: (t) => t.is_completed,
    Сегодня: (t) => !t.is_completed && t.deadline === today,
    Просроченные: (t) => !t.is_completed && t.deadline && t.deadline < today,
  };
  const count = (name) => rows.filter(filters[name]).length;
  const done = count("Выполненные"),
    percent = rows.length ? Math.round((done / rows.length) * 100) : 0;
  const stats = [
    rows.length,
    rows.length - done,
    done,
    count("Просроченные"),
    percent + "%",
  ];
  all("strong").forEach((el, i) => (el.textContent = stats[i]));
  $("#progress").setAttribute("stroke-dasharray", percent + " 100");
  for (const b of all("[data-filter]")) {
    const active = b.dataset.filter === filter;
    b.classList.toggle("selected", active);
    b.setAttribute("aria-pressed", active);
    if (b.querySelector("b"))
      b.querySelector("b").textContent = count(b.dataset.filter);
  }
  $("h1").textContent = ["Сегодня", "Просроченные"].includes(filter)
    ? filter
    : "Мои задачи";
  const term = search.value.trim().toLowerCase();
  const visible = rows
    .filter(filters[filter])
    .filter((t) =>
      (t.title + " " + t.description).toLowerCase().includes(term),
    );
  $("#list").replaceChildren();
  for (const t of visible) {
    const row = $("#row").content.firstElementChild.cloneNode(true);
    row.querySelector(".title").textContent = t.title;
    row.querySelector(".description").textContent = t.description;
    const check = row.querySelector("input");
    check.checked = t.is_completed;
    check.onchange = () =>
      run(() =>
        change("/tasks/" + t.id, "PUT", { is_completed: check.checked }),
      );
    const date = row.querySelector(".date");
    const late = filters["Просроченные"](t);
    if (late) date.classList.add("late");
    if (filters["Сегодня"](t)) date.classList.add("today");
    date.querySelector("span").textContent = !t.deadline
      ? "Без срока"
      : t.deadline === today
        ? "Сегодня"
        : t.deadline === dateKey(tomorrow)
          ? "Завтра"
          : new Date(t.deadline + "T12:00").toLocaleDateString("ru", {
              day: "numeric",
              month: "short",
              year:
                t.deadline.slice(0, 4) === today.slice(0, 4)
                  ? undefined
                  : "numeric",
            });
    if (late) date.title = "Просрочено";
    row.querySelector('[title="Редактировать"]').onclick = () => edit(t);
    row.querySelector('[title="Удалить"]').onclick = () =>
      ask("Удалить задачу?", t.title, "Удалить", () =>
        change("/tasks/" + t.id, "DELETE"),
      );
    $("#list").append(row);
  }
  $("#empty").hidden = visible.length > 0;
  $("#empty h2").textContent = rows.length
    ? "Ничего не найдено"
    : "Задач пока нет";
  $("#empty button").textContent = rows.length
    ? "Показать все"
    : "Новая задача";
  $("#empty button").onclick = () => (rows.length ? clearFilters() : edit());
  if (state.linked && link.open) connection();
}
function clearFilters() {
  filter = "Все";
  search.value = "";
  render();
}
async function api(path, method = "GET", data) {
  const headers = { "X-TaskSync": "1", "Content-Type": "application/json" };
  if (path === "/guest" || path === "/reset")
    headers["X-Time-Zone"] =
      Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const response = await fetch("/api" + path, {
    method,
    headers,
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "Проверьте введённые данные",
    );
  return result;
}
async function run(action) {
  try {
    await action();
  } catch (e) {
    render();
    const el = $("#error");
    ($("dialog[open]") || document.body).append(el);
    el.textContent =
      e instanceof TypeError ? "Нет связи с сервером" : e.message;
    el.hidden = false;
    setTimeout(() => (el.hidden = true), 4500);
  }
}
async function refresh() {
  const id = ++revision;
  const next = await api("/tasks");
  if (revision === id) {
    state = next;
    render();
  }
}
async function change(path, method, data) {
  await api(path, method, data);
  if (path === "/reset" || path === "/tasks") clearFilters();
  await refresh();
}
function edit(t = {}) {
  $("#editor h2").textContent = t.id ? "Редактировать задачу" : "Новая задача";
  for (const key of ["title", "description", "deadline"])
    form.elements[key].value = t[key] || "";
  form.onsubmit = (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    if (!data.deadline) data.deadline = null;
    run(async () => {
      const save = $("#editor .primary");
      save.disabled = true;
      try {
        await change(
          t.id ? "/tasks/" + t.id : "/tasks",
          t.id ? "PUT" : "POST",
          data,
        );
        editor.close();
      } finally {
        save.disabled = false;
      }
    });
  };
  editor.showModal();
}
function ask(title, body, action, callback) {
  const dialog = $("#confirm");
  $("#confirm h2").textContent = title;
  $("#confirm p").textContent = body;
  $(".danger").textContent = action;
  $(".danger").onclick = () => {
    dialog.close();
    run(callback);
  };
  dialog.showModal();
}
let expiryTimer;
function connection() {
  clearTimeout(expiryTimer);
  $("#link a").removeAttribute("href");
  $("#info").textContent = state.linked
    ? "Telegram подключён. Команда /tasks покажет список задач."
    : state.available
      ? "Управляйте задачами в личном чате с ботом."
      : "Бот не настроен. Веб-версия доступна без Telegram.";
  $("#generate").hidden = !state.available || state.linked;
  $("#link a").hidden = true;
  $("#link ol").hidden = $("#link p:last-of-type").hidden = state.linked;
}
$("#telegram").onclick = () => {
  connection();
  link.showModal();
};
$("#generate").onclick = () =>
  run(async () => {
    const generate = $("#generate");
    generate.disabled = true;
    let result;
    try {
      result = await api("/link", "POST");
    } finally {
      generate.disabled = false;
    }
    if (!link.open || state.linked) return;
    expiryTimer = setTimeout(() => {
      connection();
      if (!state.linked)
        $("#info").textContent = "Срок ссылки истёк. Создайте новую ссылку.";
    }, result.expires_in * 1000);
    $("#link a").href = result.url;
    $("#generate").hidden = true;
    $("#link a").hidden = false;
  });
$("#reset").onclick = () =>
  ask(
    "Сбросить демо?",
    "Ваши задачи заменятся примерами, а Telegram отключится.",
    "Сбросить",
    () => change("/reset", "POST"),
  );
$("#add").onclick = () => edit();
all(".cancel").forEach((b) => (b.onclick = () => b.closest("dialog").close()));
all("[data-filter]").forEach(
  (b) =>
    (b.onclick = () => {
      filter = b.dataset.filter;
      render();
    }),
);
search.oninput = render;
run(async () => {
  await api("/guest", "POST");
  await refresh();
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) run(refresh);
  });
  // Stop background refresh after five idle minutes, even in a visible tab.
  let activeUntil = Date.now() + 300000;
  for (const event of ["pointerdown", "keydown", "focus"]) {
    window.addEventListener(event, () => {
      activeUntil = Date.now() + 300000;
    });
  }
  setInterval(() => {
    if (
      !document.hidden &&
      Date.now() < activeUntil &&
      state.available &&
      (state.linked || link.open)
    )
      run(refresh);
  }, 15000);
});
