// Starts the dashboard, finds out who is asking, and shows their pages.
import { CAP, button, card, dialog, h, label, load, loadCap, me, send, svg, t, tg, title, toast } from "./ui.js";
import { parent } from "./parent.js";
import { tutor } from "./tutor.js";
import { admin, coordinator } from "./staff.js";

const ROLES = { parent, tutor, coordinator, admin };
const root = document.getElementById("root");
const SIDE = '<svg aria-hidden="true" viewBox="0 0 84 66"><path d="M0 0C28 0 34 10 44 33S58 66 84 66V0Z" fill="#fff"/></svg>';
let page = null; // {tabs: [[key, name, count]], show: {key: () => [elements]}}
let tab = null;
let sub = null; // a page on top of the tabs, such as the lesson form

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
  open(elements) { sub = elements; draw(); scrollTo(0, 0); },
  redraw: () => draw(),
};

function menu(className) {
  return page.tabs.map(([key, name, count]) =>
    h("button", { type: "button", class: className, "aria-current": key === tab && "page", onclick: () => nav.go(key) }, name, count > 0 && h("span.count", count)));
}

function frame(content, withMenu) {
  root.replaceChildren(h(".outer", h(".frame", h(".inner",
    h("header.top", h("span.brand", me.brand ?? ""), withMenu ? h(".notch", svg(SIDE), h("nav", { "aria-label": t("web.menu") }, menu("")), svg(SIDE)) : h("span"),
      h(".corner", me.role && button(t("web.settings"), settings))),
    h("main", content))),
  withMenu && page.tabs.length > 1 && h("nav.tabs", { "aria-label": t("web.menu") }, menu(""))));
  root.querySelector(".tabs [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
}

function draw() {
  if (sub) tg?.BackButton?.show(); else tg?.BackButton?.hide();
  frame(sub ?? page.show[tab](), !sub);
}

function message(name, text, ...buttons) {
  frame([h(".center", h(".cap", CAP.cloneNode(true)), title(name, text), h(".actions", buttons))], false);
}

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
  if (!me.role) return message(t("web.welcome"), t("web.welcome_text"), button(label("btn.find_tutor"), inChat("reg:parent"), "blue"), button(label("btn.become_tutor"), inChat("reg:tutor")));
  frame([card(t("web.loading"), { kind: "skeleton" })], false);
  return nav.refresh();
}

async function boot() {
  tg?.ready();
  tg?.expand();
  tg?.setHeaderColor?.("#ffffff");
  tg?.setBackgroundColor?.("#ffffff");
  tg?.BackButton?.onClick(() => { sub = null; draw(); });
  await loadCap().catch(() => {});
  if (!tg?.initData) {
    me.brand = "";
    return message("Open in Telegram", "This page opens from the button inside our Telegram bot.", h("a.btn.blue", { href: "/" }, "Go to our page"));
  }
  try { await start(); } catch (problem) {
    message(problem.status === 401 ? "Sign-in ended" : "Not loaded", problem.message, button("Try again", () => location.reload(), "blue"));
  }
}
boot();
