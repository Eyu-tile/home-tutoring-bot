// Shared pieces: building elements, asking the server, cards, forms and charts.
// Text from people is always added as text, never as HTML.

export const tg = window.Telegram?.WebApp;
export const me = { texts: {} };

export function t(key, values = {}) {
  const text = me.texts[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => values[name] ?? "");
}
// The bot's buttons start or end with an emoji; the dashboard shows the words only.
export const label = (key, values) => t(key, values).replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}.?!)]+$/gu, "");

export function h(tag, props, ...children) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name || "div");
  if (classes.length) el.className = classes.join(" ");
  if (props instanceof Node || typeof props !== "object" || props === null || Array.isArray(props)) children.unshift(props), (props = {});
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className += " " + value;
    else if (key === "value") el.value = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(3).filter((x) => x !== null && x !== undefined && x !== false && x !== ""));
  return el;
}
export function svg(markup) {
  const box = document.createElement("template");
  box.innerHTML = markup;
  return box.content.firstElementChild;
}
const plain = (text) => String(text).replace(/[&<>"]/g, (x) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[x]);

// ---------- server

async function ask(method, name, data) {
  const url = "/api/" + name + (method === "GET" && data ? "?" + new URLSearchParams(data) : "");
  const answer = await fetch(url, {
    method, headers: { Authorization: "tma " + (tg?.initData ?? ""), "Content-Type": "application/json" },
    body: method === "POST" ? JSON.stringify(data ?? {}) : undefined,
  }).catch(() => { throw new Error(t("web.error.offline")); });
  if (!answer.ok) {
    const problem = new Error((await answer.json().catch(() => ({}))).error ?? t("web.error.offline"));
    problem.status = answer.status;
    throw problem;
  }
  return answer;
}
export const load = async (name, data) => (await ask("GET", name, data)).json();
export const send = async (name, data) => (await ask("POST", name, data)).json();

const pictures = new Map();
export function photo(query, name, className = "photo") {
  const holder = h("." + className, { "aria-hidden": "true" }, name.slice(0, 1));
  const key = JSON.stringify(query);
  if (!pictures.has(key)) pictures.set(key, ask("GET", "photo", query).then((x) => x.blob()).then((x) => URL.createObjectURL(x)));
  pictures.get(key).then((src) => holder.replaceWith(h("img." + className, { src, alt: name })), () => pictures.delete(key));
  return holder;
}

export function toast(text) {
  document.querySelector(".toast")?.remove();
  const el = h(".toast", { role: "status" }, text);
  document.body.append(el);
  setTimeout(() => el.remove(), 4500);
}

// ---------- pieces

export function button(text, onclick, kind = "") {
  const el = h("button.btn", { type: "button", class: kind }, text);
  el.addEventListener("click", async () => {
    el.disabled = true;
    try { await onclick(); } catch (e) { toast(e.message); } finally { el.disabled = false; }
  });
  return el;
}
export const link = (text, onclick) => h("button.link", { type: "button", onclick }, text);
export const chip = (text, kind = "") => h("span.chip", { class: kind }, text);
export const actions = (...items) => h(".actions", ...items);
export const row = (...items) => h(".row", ...items);
export const soft = (...text) => h("p.soft", ...text);

export function card(title, { kind = "", side = null, width = null } = {}, ...body) {
  return h("section.card", { class: kind, style: width && `--w:${width}px` },
    title && h("header", h("h2", title), side), ...body);
}
export const title = (name, text, side = null, cap = false) =>
  h(".title", { class: cap ? "with-cap" : "" }, h("div", h("h1", name), text && h("p", text)), side, cap && h(".cap", CAP.cloneNode(true)));
export const figure = (value, text) => h(".figure", h("strong", value), h("span.soft", text));
export const stat = (value, text, kind = "") => card(null, { kind: "stat " + kind }, figure(value, text));
export const line = (name, text, ...side) =>
  h("li", h("div", h("strong", name), text && h("span.soft", text)), side.length > 0 && h(".side", ...side));
export const lines = (...items) => h("ul.lines", ...items);
export const pairs = (items) => h("ul.pairs", items.filter(([, value]) => value).map(([name, value]) => h("li", h("span.soft", name), h("strong", value))));
export const bar = (name, value, percent) =>
  h(".bar", h("div", h("span", name), h("strong", value)), h(".track", h("i", { style: `width:${Math.max(0, Math.min(100, percent || 0))}%` })));
export function table(columns, rows) {
  const side = (i) => (columns[i].startsWith(">") ? "right" : null);
  return h(".scroll", h("table.table", h("thead", h("tr", columns.map((x, i) => h("th", { scope: "col", class: side(i) }, x.replace(">", ""))))),
    h("tbody", rows.map((cells) => h("tr", cells.map((x, i) => h(i ? "td" : "th", { scope: i ? null : "row", class: side(i) }, x)))))));
}

export function gauge(percent, text, value) {
  const filled = Math.round(0.72 * Math.max(0, Math.min(100, percent)));
  const tick = (i) => {
    const [x, y] = [Math.sin((i * Math.PI) / 36), -Math.cos((i * Math.PI) / 36)];
    return `M${(60 + 46 * x).toFixed(1)} ${(60 + 46 * y).toFixed(1)}L${(60 + 54 * x).toFixed(1)} ${(60 + 54 * y).toFixed(1)}`;
  };
  const ticks = (from, to) => Array.from({ length: to - from }, (_, i) => tick(from + i)).join("");
  return h(".gauge", svg(`<svg aria-hidden="true" viewBox="0 0 120 120"><path d="${ticks(filled, 72)}" stroke="rgba(255,255,255,.42)" stroke-width="1.6"/><path d="${ticks(0, filled)}" stroke="#9bdcff" stroke-width="2.2"/></svg>`),
    h("div", h("span", text), h("strong", value)));
}

// Test scores over time, in percent, so tests of different lengths compare. Shows the last six.
export function chart(all, target) {
  const narrow = matchMedia("(max-width: 900px)").matches;
  const scores = all.slice(narrow ? -4 : -6);
  const [W, H, left, right] = narrow ? [340, 236, 34, 34] : [640, 256, 56, 40];
  const [top, base] = [48, H - 34];
  const low = Math.max(0, Math.min(...scores.map((x) => x.percent), target ?? 100) - 15);
  const x = (i) => (scores.length === 1 ? W / 2 : left + (i * (W - left - right)) / (scores.length - 1));
  const y = (p) => base - ((p - low) / (100 - low)) * (base - top);
  const path = "M" + scores.map((s, i) => `${x(i).toFixed(1)} ${y(s.percent).toFixed(1)}`).join("L");
  const size = narrow ? 14 : 16;
  const points = scores.map((s, i) => `<circle cx="${x(i)}" cy="${y(s.percent)}" r="7" fill="#0a3c7c" stroke="#fff" stroke-width="5"/>
<text x="${x(i)}" y="${y(s.percent) - 17}" text-anchor="middle" font-size="${size}" font-weight="700" fill="#fff" stroke="#114a8c" stroke-width="4" paint-order="stroke">${plain(s.score)}</text>
<text x="${x(i)}" y="${H - 10}" text-anchor="middle" font-size="${size - 1}" fill="#e9f4fe">${plain(s.date)}</text>`).join("");
  const goal = target ? `<path d="M8 ${y(target)}H${W - 8}" stroke="#ffd9a8" stroke-width="2" stroke-dasharray="6 6"/>` : "";
  const spoken = scores.map((s) => `${s.date}: ${s.score}`).join(", ") + (target ? `. ${t("web.goal")}: ${target}%` : "");
  return svg(`<svg class="chart" role="img" aria-label="${plain(spoken)}" viewBox="0 0 ${W} ${H}">
<path d="${path}L${x(scores.length - 1)} ${base}L${x(0)} ${base}Z" fill="rgba(143,214,255,.26)"/>${goal}<path d="M8 ${base}H${W - 8}" stroke="rgba(255,255,255,.4)"/>
<path d="${path}" fill="none" stroke="#8fd6ff" stroke-width="5" stroke-linejoin="round"/>${points}</svg>`);
}

// ---------- forms

let number = 0;
/* A field: {name, label, type, value, options: [[value, label]], optional, hint, length}
   types: text, area, choice, scale, select, date, slots */
export function field(f) {
  const id = "f" + ++number;
  const name = [f.label, f.optional && h("span.soft", ` (${t("web.optional")})`)];
  const hint = f.hint && soft(f.hint);
  if (f.type === "choice" || f.type === "scale") {
    const el = h("fieldset.field", h("legend", name), h(".options", { class: f.type === "scale" ? "equal" : "" }, f.options.map(([value, text]) =>
      h("label.option", h("input", { type: "radio", name: id, value, checked: String(value) === String(f.value), onchange: () => f.changed?.(value) }), h("span", text)))),
      f.ends && h(".ends", h("span", f.ends[0]), h("span", f.ends[1])), hint);
    return { el, read: () => el.querySelector("input:checked")?.value ?? null };
  }
  if (f.type === "select") {
    const input = select(f.options, f.value, id);
    if (f.changed) input.addEventListener("change", () => f.changed(input.value));
    return { el: h(".field", h("label", { for: id }, name), input, hint), read: () => input.value };
  }
  if (f.type === "date") {
    const [year] = me.today;
    const parts = [select(numbers(1, me.months.length === 13 ? 30 : 31), f.value?.[2]), select(me.months.map((x, i) => [i + 1, x]), f.value?.[1]), select(numbers(year, year + 2), f.value?.[0])];
    parts.forEach((x, i) => { x.setAttribute("aria-label", t(["web.day", "web.month", "web.year"][i])); x.prepend(h("option", { value: "" }, "–")); if (!f.value) x.value = ""; });
    return { el: h("fieldset.field", h("legend", name), h(".slot", parts), hint), read: () => (parts.some((x) => x.value) ? parts.map((x) => Number(x.value)).reverse() : null) };
  }
  if (f.type === "slots") return slots(f, name, hint);
  const input = h(f.type === "area" ? "textarea.input" : "input.input", { id, maxlength: f.max ?? 800, placeholder: f.placeholder, inputmode: f.inputmode, value: f.value ?? "", autocomplete: "off" });
  return { el: h(".field", h("label", { for: id }, name), input, hint), read: () => input.value.trim() || null };
}
const numbers = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => [from + i, String(from + i)]);
function select(options, value, id) {
  const el = h("select.input", { id }, options.map(([v, text]) => h("option", { value: v }, text)));
  if (value !== undefined && value !== null) el.value = value;
  return el;
}
/* Weekly times. With `length` each row is a lesson (day, start); without, a free period (day, start, end). */
function slots(f, name, hint) {
  const list = h(".stack");
  const days = me.weekdays.map((x, i) => [i, x]);
  const times = (value) => (value === undefined || me.clock.some(([m]) => m === value) ? me.clock : [...me.clock, [value, `${Math.floor(value / 60)}:${String(value % 60).padStart(2, "0")}`]]);
  const add = (value) => {
    const [day, from = 960, to = 1080] = value ?? [Math.min(6, list.children.length)];
    const boxes = [select(days, day), select(times(from), from), ...(f.length ? [] : [select(times(to), to)])];
    boxes.forEach((x, i) => x.setAttribute("aria-label", t(["web.day", "web.from", "web.until"][i])));
    const line = h(".slot", boxes, h("button.btn", { type: "button", "aria-label": t("web.remove"), onclick: () => line.remove() }, "✕"));
    line.read = () => boxes.map((x) => Number(x.value));
    list.append(line);
  };
  (f.value?.length ? f.value : [undefined]).forEach(add);
  return { el: h("fieldset.field", h("legend", name), list, h("button.link", { type: "button", onclick: () => add() }, t("web.add_time")), hint), read: () => [...list.children].map((x) => x.read()) };
}

export function form(fields, submitText, submit, { kind = "blue", extra = null } = {}) {
  const made = fields.map((f) => (f instanceof Node ? { el: f } : { ...field(f), name: f.name, optional: f.optional }));
  const error = h("p.error", { role: "alert", hidden: true });
  const save = h("button.btn", { class: kind }, submitText);
  const el = h("form", { novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    error.hidden = true;
    const data = Object.fromEntries(made.filter((x) => x.name && !x.el.hidden).map((x) => [x.name, x.read()]));
    save.disabled = true;
    try {
      if (made.some((x) => x.name && !x.optional && !x.el.hidden && data[x.name] === null)) throw new Error(t("web.error.fill"));
      await submit(data);
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
      error.scrollIntoView({ block: "nearest" });
    } finally { save.disabled = false; }
  } }, h(".fields", made.map((x) => x.el), error), actions(extra, save));
  el.piece = (name) => made.find((x) => x.name === name).el;
  return el;
}

/* A question on top of the page. Resolves once the change is saved, or with false when closed. */
export function dialog(name, { text = null, fields = [], submit = t("web.save"), kind = "blue", action = null } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const close = button(t("web.close"), () => box.close());
    const body = action ? form(fields, submit, async (data) => { await action(data); done = true; box.close(); }, { kind, extra: close }) : h("div", fields, actions(close));
    const box = h("dialog", { "aria-label": name }, h("h2", name), text && h("p.pre", { style: "margin-bottom:18px" }, text), body);
    box.addEventListener("close", () => { box.remove(); resolve(done); });
    document.body.append(box);
    box.showModal();
  });
}

export let CAP = h("span");
export async function loadCap() {
  CAP = svg(await (await fetch("/static/cap.svg")).text());
}
