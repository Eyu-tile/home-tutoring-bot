// Starts the dashboard, finds out who is asking, and shows their pages.
import { art, button, card, dialog, h, icon, label, load, me, photo, poster, round, send, t, tg, toast } from "./ui.js";
import { parent } from "./parent.js";
import { tutor } from "./tutor.js";
import { admin, coordinator } from "./staff.js";

const ROLES = { parent, tutor, coordinator, admin };
const root = document.getElementById("root");
const ICON = { home: "home", today: "home", overview: "home", lessons: "book", results: "chart", pay: "wallet", payments: "wallet", students: "people", tutors: "people", offers: "mail", requests: "list", problems: "alert", partners: "link", setup: "settings" };
let page = null; // {tabs: [[key, name, count]], show: {key: () => [elements]}}
let tab = null;
let sub = null; // a page on top of the tabs, such as the lesson form: {content, word, picture, person, back}

const nav = {
  /* Read everything again and show the same tab. */
  async refresh(message) {
    sub = null;
    page = await ROLES[me.role](nav);
    if (!page.show[tab]) tab = page.tabs[0][0];
    draw();
    if (message) toast(message);
  },
  go(key) { tab = key; sub = null; draw(); scrollTo(0, 0); },
  open(content, top = {}) { sub = { content, ...top }; draw(); scrollTo(0, 0); },
  /* Buttons for the other tabs, by name. */
  places: () => page.tabs.slice(1).map(([key, name, count]) => [ICON[key], name, () => nav.go(key), count]),
  redraw: () => draw(),
};

function menu() {
  return h("nav.dock", { "aria-label": t("web.menu") }, page.tabs.map(([key, name, count]) =>
    h("button", { type: "button", "aria-current": key === tab && "page", title: name, "aria-label": count > 0 ? `${name}, ${count}` : name, onclick: () => nav.go(key) }, h("i", icon(ICON[key])), h("span", name), count > 0 && h("span.count", count))));
}
const hello = () => h("header.hello", h(".face", { "aria-hidden": "true" }, (me.name || me.brand).slice(0, 1)), h("div", h("span.soft", t("web.hello")), h("strong", me.name || me.brand)), round("settings", t("web.settings"), settings));
const hero = ({ word, picture = "cup", person }) => h("header.hero", h(".word", { "aria-hidden": "true" }, h("i", word), h("i", word)), round("back", t("web.back"), back, "dark"), person ? photo({ tutor: person.id }, person.name) : art(picture));

function show(...content) {
  root.replaceChildren(h(".page", content));
  root.querySelector(".dock [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
}
function back() {
  const own = sub?.back;
  sub = null;
  if (own) own(); else draw();
}
function draw() {
  if (sub) tg?.BackButton?.show(); else tg?.BackButton?.hide();
  if (sub?.word) return show(hero(sub), h("main", sub.content));
  if (sub) return show(h("main", sub.content));
  return show(hello(), h("main", page.show[tab]()), page.tabs.length > 1 && menu());
}
const message = (...parts) => show(h("main", poster(...parts)));

const inChat = (action) => async () => { await send("chat", { action }); toast(t("web.look_in_chat")); setTimeout(() => tg?.close(), 1200); };

async function settings() {
  const saved = await dialog(t("web.settings"), {
    fields: [
      { name: "language", label: label("btn.language"), type: "choice", value: me.lang, options: Object.entries(me.languages) },
      { name: "calendar", label: t("web.calendar"), type: "choice", value: me.calendar, options: ["ethiopian", "international"].map((x) => [x, t("calendar." + x)]) },
      ...(me.role === "parent" ? [{ name: "address", label: label("btn.address"), type: "area", value: me.address, optional: true, hint: t("web.address_hint") }] : []),
      tg?.isVersionAtLeast?.("8.0") && !tg.isFullscreen && me.role !== "parent" ? button(t("web.fullscreen"), () => tg.requestFullscreen()) : h("span", { hidden: true }),
    ],
    action: (data) => send("settings", data),
  });
  if (saved) await start();
}

async function start() {
  Object.assign(me, await load("me"));
  document.documentElement.lang = me.lang;
  document.title = me.brand;
  if (!me.role) {
    return message({ top: me.brand, ghost: t("web.public.learn"), name: t("web.public.at_home"), bar: [h("span", me.languages[me.lang]), round("settings", t("web.settings"), settings)] }, t("web.welcome_text"),
      button(label("btn.find_tutor"), inChat("reg:parent"), "main"), button(label("btn.become_tutor"), inChat("reg:tutor")));
  }
  show(card(t("web.loading"), { kind: "skeleton" }));
  return nav.refresh();
}

async function boot() {
  tg?.ready();
  tg?.expand();
  tg?.setHeaderColor?.("#ffffff");
  tg?.setBackgroundColor?.("#ffffff");
  tg?.BackButton?.onClick(back);
  if (!tg?.initData) {
    return message({ name: "Open in Telegram" }, "This page opens from the button inside our Telegram bot.", h("a.btn.main", { href: "/" }, "Go to our page"));
  }
  try { await start(); } catch (problem) {
    message({ name: problem.status === 401 ? "Sign-in ended" : "Not loaded", picture: "clock" }, problem.message, button("Try again", () => location.reload(), "main"));
  }
}
boot();
