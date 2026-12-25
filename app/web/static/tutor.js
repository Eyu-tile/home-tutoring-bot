// The tutor dashboard and the lesson form.
import { actions, ask, bar, button, card, chip, dialog, figure, form, gauge, h, label, line, lines, link, load, poster, row, send, shortcuts, soft, t, title } from "./ui.js";

export async function tutor(nav) {
  const d = await load("tutor");
  if (d.status === "pending" || d.status === "rejected") {
    const again = async () => { await send("chat", { action: "reg:tutor" }); await nav.refresh(t("web.look_in_chat")); };
    const only = () => [title(t("web.tab.today")), row(card(t(d.status === "pending" ? "web.tutor_pending" : "web.tutor_rejected"), { kind: "sun", picture: d.status === "pending" ? "clock" : "books" },
      d.status === "rejected" && actions(button(label("btn.apply_again"), again, "main"))))];
    return { tabs: [["today", t("web.tab.today")]], show: { today: only } };
  }
  const paused = d.status === "suspended";
  const act = (name, options, message) => dialog(name, options).then((done) => done && nav.refresh(message));

  const write = (x) => act(label("btn.message_parent"), {
    submit: t("web.send"), fields: [{ name: "text", label: t("web.message"), type: "area" }],
    action: (data) => send("message", { assignment: x.assignment, ...data }),
  }, t("web.sent"));
  const freeTimes = () => act(label("btn.free_times"), {
    text: t("web.free_times_text"), fields: [{ name: "slots", label: t("web.free_times"), type: "slots", value: d.slots }],
    action: (data) => send("free-times", data),
  }, t("web.saved"));
  const answer = (x, accept) => act(label(accept ? "btn.accept" : "btn.decline"), {
    text: `${x.subject}, ${x.grade}\n${x.slots}`, submit: label(accept ? "btn.accept" : "btn.decline"), kind: accept ? "main" : "main",
    action: () => send("offer", { id: x.id, accept }),
  }, t(accept ? "web.offer_accepted" : "web.offer_declined"));

  // ---------- lesson form

  async function openForm(lesson) {
    const x = await load("form", { lesson: lesson.id });
    const choices = (kind, keys) => keys.map((k) => [k, t(`${kind}.${k}`)]);
    const taught = ["topic", "topic_text", "understanding", "homework_done", "homework", "score"];
    const show = (value) => taught.forEach((name) => {
      const el = body.piece(name);
      el.hidden = ["excused", "absent"].includes(value) || (name === "topic" && !x.topics.length) || (name === "topic_text" && x.topics.length > 0 && body.topic !== "");
    });
    const body = form([
      { name: "attendance", label: t("web.was_there", { name: x.child }), type: "choice", value: "present", options: choices("attendance", ["present", "late", "absent", "excused"]), changed: (v) => { body.attendance = v; show(v); } },
      { name: "topic", label: t("web.topic"), type: "select", options: [...x.topics.map((y) => [y.id, y.name]), ["", t("web.other_topic")]], changed: (v) => { body.topic = v; show(body.attendance); } },
      { name: "topic_text", label: t(x.topics.length ? "web.other_topic" : "web.topic"), max: 200 },
      { name: "understanding", label: t("web.how_well", { name: x.child }), type: "scale", options: [1, 2, 3, 4, 5].map((n) => [n, String(n)]), ends: [t("web.not_yet"), t("web.very_well")] },
      { name: "homework_done", label: t("web.last_homework"), type: "choice", options: choices("homework", ["done", "partly", "not_done", "none"]) },
      { name: "homework", label: t("web.new_homework"), optional: true },
      { name: "score", label: t(x.first ? "web.starting_score" : "web.score_if"), placeholder: "16/20", optional: !x.first, max: 9, hint: x.first ? t("web.starting_hint") : null },
      { name: "comment", label: t("web.comment_parent"), type: "area", optional: true },
    ], t("web.send_to_parent"), async (data) => {
      await send("form", { lesson: x.id, ...data });
      const done = () => { nav.go("today"); return nav.refresh(); };
      nav.open([poster({ name: t("web.form_sent"), top: x.child }, t("web.form_sent_text", { name: x.child, hours: x.hours }), button(t("web.back"), done, "main"))], { back: done });
    });
    body.topic = String(x.topics[0]?.id ?? "");
    show("present");
    nav.open([h(".narrow", title(x.child, `${x.subject}, ${x.day}, ${x.time}`), body)], { word: x.subject });
  }

  // ---------- pieces

  const name = (x) => `${x.child}, ${x.grade}`;
  const last = (x) => (x.last ? [h("p", t("web.last_time", { topic: x.last.topic, n: x.last.understanding })), x.last.homework && h("p", `${t("web.new_homework")}: ${x.last.homework}`)] : h("p", t("web.first_lesson")));
  const place = (x) => h("p.big.wrap.pre", `${x.subject}\n${x.address ?? t("web.address_hidden")}`);
  const todayCard = (x, i) => card(`${x.digits} ${x.child}`, { kind: i ? "" : "sun", width: i ? 300 : 400, picture: i ? null : "clock", side: i ? null : chip(t("web.next")) }, h("p.soft", `${x.time}, ${x.grade}`), place(x), last(x),
    actions(x.started && button(label("btn.send_form"), () => openForm(x), "main"), button(label("btn.message_parent"), () => write(x))));
  const dueCard = (x) => card(t("web.form_to_send"), { kind: "rose", side: chip(t("web.late")) }, h("p.big", h("strong", `${x.child}, ${x.subject}`), h("br"), `${x.day}, ${x.time}`), h("p", t("web.form_counts")),
    actions(button(label("btn.send_form"), () => openForm(x), "main")));
  const offerCard = (x) => card(t("web.new_offer"), { kind: "lime", width: 420, side: chip(t("web.answer_by", { time: x.answer_by }), "warn") }, h("p.big", h("strong", `${x.subject}, ${x.grade}`), h("br"), `${x.area}, ${x.slots}`),
    h("p", t("web.offer_text", { language: x.language, date: x.start })), actions(button(label("btn.accept"), () => answer(x, true), "main"), button(label("btn.decline"), () => answer(x, false))));
  const students = () => card(label("btn.my_students"), { width: 420 }, d.students.length ? lines(d.students.map((x) => line(name(x), `${x.subject}, ${x.slots}`, growth(x)))) : soft(t("web.no_students")));
  function growth(x) {
    if (!x.paid) return chip(t("web.waiting_payment"), "warn");
    if (!x.scores.length) return chip(t("web.first_lesson_short"));
    return chip(x.scores.length > 1 ? `${x.scores[0].score} → ${x.scores.at(-1).score}` : x.scores[0].score, "good");
  }
  const m = d.month;
  const share = (n) => (m.planned ? (100 * n) / m.planned : 0);
  const month = () => card(t("web.this_month"), { kind: "wide", width: 520 }, h(".beside", gauge(share(m.confirmed), t("web.confirmed_short"), `${m.confirmed}/${m.planned}`),
    h(".stack", bar(t("web.confirmed_by_parents"), m.confirmed, share(m.confirmed)), bar(t("web.waiting_parent"), m.waiting, share(m.waiting)), bar(t("web.on_hold"), m.on_hold, share(m.on_hold)))));
  const earnings = (more) => card(t("web.earned"), { kind: "leaf", width: 340, picture: "coins" }, d.earned ? figure(d.earned, t("web.earned_for", { n: m.confirmed })) : h("p.big", t("web.share_not_set")),
    d.earned && h("p", t("web.earned_note")), more && link(t("web.see_lessons"), () => nav.go("pay")));

  // ---------- pages

  function today() {
    const words = t("web.today_text", { date: d.date, lessons: d.today.length, forms: d.due.length });
    return [ask("clock", t("web.free_times"), button(t("web.change"), freeTimes)), title(t("web.tab.today"), words),
      paused && row(card(null, { kind: "rose" }, h("p.big", t("web.tutor_paused")))),
      (d.today.length > 0 || d.due.length > 0) && row(d.today.map(todayCard), d.due.map(dueCard)),
      !d.today.length && !d.due.length && row(card(d.coming[0] ? t("web.next_is", { name: d.coming[0].child, day: d.coming[0].day, time: d.coming[0].time }) : t("web.no_lessons_tutor"), { kind: "sun", picture: "clock" })),
      shortcuts(nav.places()),
      d.offers.length > 0 && row(d.offers.map(offerCard)),
      row(month(), earnings(true)), row(students())];
  }
  const studentPage = () => [title(label("btn.my_students")), d.students.length ? row(d.students.map((x) => card(name(x), { width: 420, side: growth(x) }, h("p", x.slots), place(x), last(x), actions(button(label("btn.message_parent"), () => write(x)))))) : row(card(null, {}, soft(t("web.no_students")))),
    d.coming.length > 0 && row(card(t("web.coming"), {}, lines(d.coming.map((x) => line(`${x.day}, ${x.time}`, `${x.child}, ${x.subject}`)))))];
  const offers = () => [title(label("btn.offers"), null, button(label("btn.free_times"), freeTimes)), row(d.offers.length ? d.offers.map(offerCard) : card(null, {}, h("p", t("web.no_offers"))))];
  const state = (x) => chip(t("lesson_status." + x.status), { reported: "", confirmed: "good", disputed: "warn" }[x.status]);
  const pay = () => [title(t("web.this_month")), row(month(), earnings(false)), row(card(t("web.tab.lessons"), {}, m.lessons.length ? lines(m.lessons.map((x) => line(`${x.child}, ${x.subject}`, `${x.day}, ${x.time}`, state(x)))) : soft(t("web.no_lessons_month"))))];

  return {
    tabs: [["today", t("web.tab.today"), d.due.length], ["students", t("web.tab.students")], ["offers", t("web.tab.offers"), d.offers.length], ["pay", t("web.tab.earnings")]],
    show: { today, students: studentPage, offers, pay },
  };
}
