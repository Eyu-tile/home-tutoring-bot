// The parent dashboard.
import { actions, bar, button, card, chart, chip, dialog, figure, form, gauge, h, label, line, lines, link, load, me, pairs, photo, row, send, soft, t, title } from "./ui.js";

let child = null; // chosen child and subject, kept while moving between tabs
let subject = null;

export async function parent(nav) {
  const d = await load("parent");
  if (!d.children.some((x) => x.id === child)) child = d.children[0]?.id ?? null;
  const save = (name, data, message) => send(name, data).then(() => nav.refresh(message));
  const act = (name, options, message) => dialog(name, options).then((done) => done && nav.refresh(message));

  // ---------- questions

  const report = (lesson) => act(label("btn.problem"), {
    text: t("web.problem_text"), submit: t("web.send"), kind: "black",
    fields: [
      { name: "kind", label: t("web.problem_kind"), type: "choice", options: [["other", t("problem.other")], ["safety", t("problem.safety")]] },
      { name: "text", label: t("web.what_happened"), type: "area" },
    ],
    action: (data) => send("lesson/problem", { id: lesson.id, ...data }),
  }, t("problem.received"));
  const write = (course) => act(label("btn.message_tutor"), {
    submit: t("web.send"), fields: [{ name: "text", label: t("web.message"), type: "area" }],
    action: (data) => send("message", { assignment: course.assignment, ...data }),
  }, t("web.sent"));
  const rate = (course) => act(t("web.rate", { name: course.tutor.name }), {
    text: t("web.rate_text"), fields: [
      { name: "stars", label: t("web.stars"), type: "scale", value: course.rating?.stars, options: [1, 2, 3, 4, 5].map((x) => [x, String(x)]), ends: [t("web.stars_low"), t("web.stars_high")] },
      { name: "text", label: t("web.comment"), type: "area", value: course.rating?.text, optional: true },
    ],
    action: (data) => send("rate", { assignment: course.assignment, ...data }),
  }, t("web.thanks"));
  const replace = (course) => act(label("btn.another_tutor"), {
    text: t("web.replace_text"), submit: t("web.send"), kind: "black", fields: [{ name: "text", label: t("web.reason"), type: "area" }],
    action: (data) => send("replace", { assignment: course.assignment, ...data }),
  }, t("web.sent"));
  const goal = (course) => act(t("web.goal_and_exam"), {
    fields: [
      { name: "target", label: t("web.goal_percent"), inputmode: "numeric", value: course.target, placeholder: "85", optional: true, max: 3 },
      { name: "exam", label: t("web.exam_date"), type: "date", value: course.exam?.ymd, optional: true },
    ],
    action: (data) => send("goal", { child: course.child, subject: course.subject_id, ...data }),
  }, t("web.saved"));
  const choose = (request) => act(label("btn.choose_tutor"), {
    text: t("web.choose_text"), submit: label("btn.choose_tutor"),
    fields: d.has_address ? [] : [{ name: "address", label: label("btn.address"), type: "area", hint: t("web.address_hint") }],
    action: (data) => send("request/choose", { id: request.id, ...data }),
  }, t("web.chosen"));
  const cancel = (request) => act(label("btn.cancel_request"), {
    text: request.subject, submit: label("btn.yes_cancel"), kind: "black", action: () => send("request/cancel", { id: request.id }),
  }, t("web.cancelled"));

  async function addChild() {
    const { grades } = await load("catalogue");
    await act(label("btn.add_child"), {
      fields: [
        { name: "name", label: t("web.child_name"), max: 40 },
        { name: "grade", label: t("web.grade"), type: "select", options: grades.map((x) => [x.id, x.name]) },
      ],
      action: async (data) => { child = (await send("child", data)).id; },
    });
  }

  async function findTutor() {
    if (!d.children.length) return addChild();
    const c = await load("catalogue");
    const kid = c.children.find((x) => x.id === child);
    const options = c.subjects.filter((x) => c.prices[`${kid.grade}:${x.id}`]).map((x) => [x.id, `${x.name}, ${c.prices[`${kid.grade}:${x.id}`][1]}`]);
    if (!options.length) return dialog(label("btn.find_tutor"), { text: t("web.no_prices") });
    nav.open([h(".narrow", title(label("btn.find_tutor"), kid.name), h("section.card", form([
      { name: "subject", label: t("web.subject_price"), type: "choice", options },
      { name: "language", label: t("web.teaching_language"), type: "choice", value: me.lang, options: ["am", "om", "en"].map((x) => [x, t("lang." + x)]) },
      { name: "slots", label: t("web.lesson_times"), type: "slots", length: c.minutes, hint: t("web.lesson_length", { minutes: c.minutes }) },
      { name: "start", label: t("web.start_date"), type: "select", options: c.days },
      { name: "notes", label: t("web.notes"), type: "area", optional: true },
    ], label("btn.send_request"), async (data) => {
      await send("request", { child, ...data });
      nav.go("home");
      await nav.refresh(t("web.request_sent"));
    }, { extra: button(t("web.back"), () => nav.go("home")) })))]);
  }

  // ---------- pieces

  const kid = () => d.children.find((x) => x.id === child);
  const courses = () => d.courses.filter((x) => x.child === child);
  const course = () => courses().find((x) => x.subject_id === subject) ?? courses()[0];

  function chooser() {
    const items = [];
    if (d.children.length > 1) items.push(...d.children.map((x) => pill(x.name, x.id === child, () => { child = x.id; subject = null; nav.redraw(); })));
    if (courses().length > 1) items.push(...courses().map((x) => pill(x.subject, x === course(), () => { subject = x.subject_id; nav.redraw(); })));
    return items.length ? h(".actions", items) : null;
  }
  function pill(text, on, onclick) {
    const el = button(text, onclick, on ? "black" : "");
    el.setAttribute("aria-pressed", String(on));
    return el;
  }
  const heading = (cap) => {
    const c = course();
    const about = [kid().grade, c && (c.live ? t("web.subject_with", { subject: c.subject, name: c.tutor.name }) : c.subject)].filter(Boolean).join(", ");
    return title(kid().name, about, chooser(), cap);
  };

  function lessonDetails(x) {
    const r = x.report;
    return [
      r ? pairs([
        [t("web.attendance"), r.attendance], [t("web.topic"), r.topic], [t("web.understanding"), r.understanding && t("web.of_five", { n: r.understanding })],
        [t("web.last_homework"), r.homework_done], [t("web.new_homework"), r.homework], [t(r.starting ? "web.starting_score" : "web.score"), r.score],
      ]) : soft(t("web.no_form_yet")),
      r?.photo && photo({ lesson: r.photo }, t("web.new_homework"), "homework"),
      r?.comment && h("p.quote", r.comment),
      actions(x.status === "reported" && button(label("btn.confirm_lesson"), () => save("lesson/confirm", { id: x.id }, t("web.confirmed")), "blue"),
        button(label("btn.problem"), () => report(x))),
    ];
  }
  const state = (x) => chip(t("lesson_status." + x.status), { reported: "warn", confirmed: "blue", disputed: "warn" }[x.status]);

  function tutorFound(r) {
    return card(t("web.tutor_found", { subject: r.subject }), { kind: "ice", width: 620 },
      h(".beside", photo({ tutor: r.tutor.id }, r.tutor.name), h(".stack", h("strong.big", r.tutor.name), r.tutor.checked && h("span", chip(t("web.checked"), "blue")), h("span", r.tutor.languages))),
      pairs([[t("web.subjects"), r.tutor.subjects], [t("web.grades"), r.tutor.grades], [t("web.lesson_times"), r.slots], [t("web.price"), r.price]]),
      h("p.wrap.pre", r.tutor.bio),
      actions(button(label("btn.choose_tutor"), () => choose(r), "blue"), button(label("btn.another_tutor"), () => save("request/refuse", { id: r.id }, t("web.searching")))));
  }
  const waiting = (r) => card(r.subject, { side: chip(r.status) }, h("p", r.slots), r.waiting_payment && h("p", t("web.pay_to_start")),
    actions(r.waiting_payment && button(t("web.tab.pay"), () => nav.go("pay"), "blue"), button(label("btn.cancel_request"), () => cancel(r))));

  function scoreCard(c) {
    const last = c.scores.at(-1);
    if (!last) return card(t("web.latest_score"), {}, soft(t("web.no_scores")));
    const first = c.scores.find((x) => x.starting) ?? c.scores[0];
    const change = last.percent - first.percent;
    return card(t("web.latest_score"), {}, h(".beside", gauge(last.percent, last.date, last.score),
      h("p.big", c.scores.length < 2 ? t("web.is_starting") : change > 0 ? t("web.higher", { n: change, first: first.score }) : change < 0 ? t("web.lower", { n: -change, first: first.score }) : t("web.same", { first: first.score }))));
  }
  function goalCard(c) {
    return card(t("web.exam"), {},
      c.exam ? figure(c.exam.days === 0 ? t("web.today") : c.exam.days === 1 ? t("web.tomorrow") : t("web.days", { n: c.exam.days }), c.exam.date) : soft(t("web.no_exam")),
      c.topics > 0 && bar(t("web.topics_ready"), t("web.n_of", { n: c.ready, total: c.topics }), (100 * c.ready) / c.topics),
      c.target && h("p", t("web.goal"), ": ", h("strong", c.target + "%")),
      actions(button(c.exam || c.target ? t("web.change") : t("web.set_goal"), () => goal(c))));
  }

  // ---------- pages

  function home() {
    if (!d.children.length) return [title(t("web.welcome"), t("web.add_child_first"), null, true), row(card(label("btn.add_child"), { kind: "ice" }, h("p", t("web.add_child_text")), actions(button(label("btn.add_child"), addChild, "blue"))))];
    const mine = d.requests.filter((x) => x.child === child);
    const c = course();
    const next = c?.upcoming[0];
    const last = c?.past[0];
    const unpaid = d.invoices.filter((x) => !x.paid);
    return [
      heading(true),
      unpaid.length > 0 && row(card(null, { kind: unpaid.some((x) => x.late) ? "warn banner" : "banner" }, h("div", h("h2", t("web.unpaid", { n: unpaid.length })), h("p", `${unpaid[0].total}, ${t("web.due", { date: unpaid[0].due })}`)), button(t("web.how_to_pay"), () => nav.go("pay"), "black"))),
      c?.tutor.paused && c.live && row(card(null, { kind: "warn" }, h("p", t("web.paused")))),
      mine.length > 0 && row(mine.map((r) => (r.tutor ? tutorFound(r) : waiting(r)))),
      !c && !mine.length && row(card(label("btn.find_tutor"), { kind: "ice" }, h("p", t("web.no_lessons_text")), actions(button(label("btn.find_tutor"), findTutor, "blue")))),
      c && row(
        c.live && card(t("web.next_lesson"), { kind: "ice" }, next ? [figure(next.digits, `${next.day}, ${next.time}`), h("p", t("web.at_home", { minutes: next.minutes }))] : h("p", t("web.no_next")), actions(button(label("btn.message_tutor"), () => write(c), "blue"))),
        scoreCard(c), goalCard(c)),
      c && row(
        c.scores.length > 1 && card(t("web.scores_in", { subject: c.subject }), { kind: "wide", width: 560 }, chart(c.scores, c.target), c.target && h("p.soft", t("web.goal_line", { n: c.target }))),
        last && card(`${last.day}, ${last.time}`, { width: 340, side: state(last) }, lessonDetails(last))),
      c && row(tutorCard(c), card(t("web.more"), { width: 420 }, h("p", t("web.more_text")), actions(button(label("btn.find_tutor"), findTutor), button(label("btn.add_child"), addChild)))),
      !c && mine.length > 0 && row(card(t("web.more"), {}, actions(button(label("btn.find_tutor"), findTutor), button(label("btn.add_child"), addChild)))),
    ];
  }
  function tutorCard(c) {
    return card(t("web.your_tutor"), { width: 420 },
      h(".beside", photo({ tutor: c.tutor.id }, c.tutor.name), h(".stack", h("strong.big", c.tutor.name), c.tutor.checked && h("span", chip(t("web.checked"), "blue")), c.rating && soft(t("web.you_gave", { n: c.rating.stars })))),
      actions(c.past.some((x) => x.report) && button(t("web.rate", { name: c.tutor.name }), () => rate(c)), c.live && button(label("btn.another_tutor"), () => replace(c))));
  }

  const nothing = (text) => [d.children.length ? heading() : title(t("web.welcome")), row(card(null, {}, h("p", text), actions(button(label("btn.find_tutor"), findTutor, "blue"))))];

  function lessons() {
    const c = course();
    if (!c) return nothing(t("web.no_lessons_text"));
    const older = c.past.slice(1);
    return [heading(), row(
      card(t("web.coming"), {}, c.upcoming.length ? lines(c.upcoming.map((x) => line(x.day, x.time))) : soft(t("web.no_next"))),
      c.past[0] && card(`${c.past[0].day}, ${c.past[0].time}`, { side: state(c.past[0]) }, lessonDetails(c.past[0]))),
    older.length > 0 && row(card(t("web.earlier"), {}, lines(older.map((x) => line(x.day, x.report?.topic ?? x.report?.attendance ?? t("web.no_form_yet"), state(x),
      link(t("web.open"), () => dialog(`${x.day}, ${x.time}`, { fields: lessonDetails(x) })))))))];
  }

  function results() {
    const c = course();
    if (!c) return nothing(t("web.no_lessons_text"));
    return [heading(), row(scoreCard(c), goalCard(c)),
      c.scores.length > 1 && row(card(t("web.scores_in", { subject: c.subject }), { width: 560 }, chart(c.scores, c.target), c.target && soft(t("web.goal_line", { n: c.target })))),
      c.scores.length > 0 && row(card(t("web.all_scores"), {}, lines(c.scores.slice().reverse().map((x) => line(x.date, x.starting ? t("web.starting_score") : null, h("strong", x.score), chip(x.percent + "%", "blue"))))))];
  }

  function pay() {
    const open = d.invoices.filter((x) => !x.paid);
    const paid = d.invoices.filter((x) => x.paid);
    return [title(t("web.payments"), d.credit && t("web.credit", { amount: d.credit })),
      open.length > 0 && row(open.map((x) => card(`${x.child}, ${x.subject}`, { kind: x.late ? "warn" : "ice", side: chip(x.late ? t("web.late") : t("web.due", { date: x.due }), x.late ? "warn" : "") },
        figure(x.total, `${t("web.invoice", { n: x.id })}, ${x.period}`), h("div", x.lines.map((y) => h("p", y))), h("p.pre.wrap", h("strong", t("web.how_to_pay")), "\n", d.how)))),
      !open.length && row(card(null, {}, h("p", t("web.nothing_to_pay")))),
      paid.length > 0 && row(card(t("web.paid"), {}, lines(paid.map((x) => line(`${x.child}, ${x.subject}`, `${t("web.invoice", { n: x.id })}, ${x.period}`, h("strong", x.total), chip(t("web.paid"), "blue"))))))];
  }

  const toConfirm = d.courses.flatMap((x) => x.past).filter((x) => x.status === "reported").length;
  return {
    tabs: [["home", t("web.tab.home")], ["lessons", t("web.tab.lessons"), toConfirm], ["results", t("web.tab.results")], ["pay", t("web.tab.pay"), d.invoices.filter((x) => !x.paid).length]],
    show: { home, lessons, results, pay },
  };
}
