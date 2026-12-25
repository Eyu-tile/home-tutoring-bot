// The coordinator dashboard, and the admin dashboard on top of it. English only for now.
import { actions, bar, button, card, chip, dialog, field, form, h, line, lines, link, load, pairs, photo, row, send, shortcuts, soft, stat, t, table, tiles, title } from "./ui.js";

const w = (key, values) => t("staff.web." + key, values);

function age(minutes) {
  if (minutes < 60) return w("minutes", { n: Math.max(0, minutes) });
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? w("hours", { n: hours }) : w("days_hours", { d: Math.floor(hours / 24), h: hours % 24 });
}

function requestPages(nav, d) {
  const act = (name, options, message = w("done")) => dialog(name, options).then((done) => done && nav.refresh(message));
  const waiting = d.requests.filter((x) => ["new", "in_review"].includes(x.status));
  const offered = d.requests.filter((x) => ["offered", "tutor_accepted"].includes(x.status));
  const running = d.requests.filter((x) => ["parent_confirmed", "active"].includes(x.status));
  const late = waiting.filter((x) => x.minutes > 1440).length;
  const about = (x) => w("request_about", { id: x.id, grade: x.grade, subject: x.subject });
  let tutors = null;

  async function open(id) {
    const r = await send("staff/open", { id });
    const back = () => { nav.go("requests"); return nav.refresh(); };
    const offer = (x) => act(w("send_offer"), { text: w("send_offer_text", { name: x.name, id }), submit: w("send_offer"), action: () => send("staff/offer", { id, tutor: x.id }) }, w("offer_sent"));
    const cancel = () => act(w("cancel_request"), { text: w("cancel_text"), submit: w("cancel_request"), kind: "main", fields: [{ name: "text", label: w("reason"), type: "area" }], action: (data) => send("staff/cancel", { id, ...data }) });
    const end = (replace) => act(w(replace ? "replace" : "end"), { text: w(replace ? "replace_text" : "end_text"), submit: w(replace ? "replace" : "end"), kind: "main", action: () => send("staff/end", { id, replace }) });
    nav.open([
      title(w("request", { id }), `${r.grade}, ${r.subject}`),
      row(
        card(w("details"), { width: 420, side: chip(r.status_text, "good") }, pairs([
          [w("child"), r.child], [w("area"), r.area], [w("times"), r.slots], [w("language"), r.language], [w("start"), r.start], [w("budget"), r.budget], [w("notes"), r.notes],
          [w("parent"), r.parent], [w("phone"), r.phone], [w("address"), r.address], [w("tutor"), r.tutor],
        ]), actions(
          ["parent_confirmed", "active"].includes(r.status) && button(w("replace"), () => end(true)),
          r.status === "active" && button(w("end"), () => end(false)),
          r.status !== "active" && button(w("cancel_request"), cancel))),
        r.status === "in_review" && card(w("matching"), { kind: "sun", width: 480 }, r.tutors.length ? h("p", w("matching_text")) : h("p", w("no_match")),
          lines(r.tutors.map((x, i) => line(x.name, [w("students", { n: x.students }), x.rating && w("rating", { stars: x.rating[0], n: x.rating[1] }), x.free].filter(Boolean).join(". "),
            button(w("send_offer"), () => offer(x), i ? "" : "main"))))),
        r.history.length > 0 && card(w("history"), {}, lines(r.history.map((x) => line(x.name, w("offer_" + x.status))))),
      ),
    ], { word: r.subject, back });
  }

  function solve(x, count) {
    const name = !x.on_hold ? "close_problem" : count ? "count_lesson" : "credit_lesson";
    return act(w(name), { text: w(name + "_text"), submit: w(name), action: () => send("staff/solve", { id: x.id, count }) });
  }
  const problem = (x) => card(w(x.safety ? "safety" : "problem", { id: x.id }), { kind: x.safety ? "rose" : "", width: 460, side: chip(age(x.minutes)) },
    h("p.quote.pre", x.text), pairs([[w("lesson"), x.when], [w("attendance"), x.attendance], [w("tutor_comment"), x.comment], [w("parent"), `${x.parent}, ${x.parent_phone}`], [w("tutor"), `${x.tutor}, ${x.tutor_phone}`]]),
    actions(x.on_hold && button(w("count_lesson"), () => solve(x, true)), x.on_hold && button(w("credit_lesson"), () => solve(x, false)), !x.on_hold && button(w("close_problem"), () => solve(x, true)),
      x.request && button(w("open_request"), () => open(x.request))));

  const safety = d.problems.filter((x) => x.safety);
  const banner = () => safety.length > 0 && row(card(null, { kind: "rose banner" }, h("div", h("h2", w("safety_banner", { id: safety[0].id })), h("p", w("safety_banner_text"))), button(w("open_problem"), () => nav.go("problems"), "main")));
  const requests = () => [
    title(w("tab.requests"), w("requests_text", { n: waiting.length, late })), banner(), nav.places().length < 5 && shortcuts(nav.places()),
    row(card(w("waiting"), { kind: "wide", width: 640 }, waiting.length ? table([w("request_col"), w("child_subject"), w("area"), w("times"), w("waiting_time"), ""],
      waiting.map((x) => [String(x.id), `${x.grade}, ${x.subject}`, x.area, x.slots, chip(age(x.minutes), x.minutes > 1440 ? "warn" : ""), button(w("open"), () => open(x.id), "main")])) : soft(w("none_waiting")))),
    row(card(w("offers"), { width: 420 }, offered.length ? lines(offered.map((x) => line(about(x), x.status === "offered" ? w("sent_to", { name: x.tutor }) : w("parent_choosing", { name: x.tutor }),
      chip(x.status === "offered" ? w("left", { time: age(x.left) }) : w("with_parent"), x.status === "offered" ? "" : "good"), button(w("open"), () => open(x.id))))) : soft(w("no_offers"))),
    card(w("other_problems"), { width: 420 }, d.problems.length ? lines(d.problems.slice(0, 5).map((x) => line(w(x.safety ? "safety" : "problem", { id: x.id }), x.text.slice(0, 80), button(w("review"), () => nav.go("problems"))))) : soft(w("no_problems")))),
  ];
  const lessons = () => [title(w("tab.lessons"), w("running_text", { n: running.length })), row(card(null, {}, running.length ? lines(running.map((x) =>
    line(about(x), `${x.tutor ?? ""}, ${x.slots}`, chip(x.status_text, x.status === "active" ? "good" : "warn"), button(w("open"), () => open(x.id))))) : soft(w("none_running"))))];
  const problems = () => [title(w("tab.problems"), w("problems_text", { n: d.problems.length })), row(d.problems.length ? d.problems.map(problem) : card(null, {}, soft(w("no_problems"))))];

  function tutorPage(admin = null) {
    if (!tutors) {
      load("staff/tutors").then((x) => { tutors = x.tutors; nav.redraw(); }, (e) => { tutors = []; nav.redraw(); dialog(w("tab.tutors"), { text: e.message }); });
      return [title(w("tab.tutors"), t("web.loading"))];
    }
    const view = (x) => card(x.name, { width: 420, side: chip(w("tutor_" + x.status), x.status === "approved" ? "good" : "warn") },
      h(".beside", photo({ tutor: x.id }, x.name), h(".stack", h("span", x.phone), h("span", w("students", { n: x.students })), x.rating && h("span", w("rating", { stars: x.rating[0], n: x.rating[1] })))),
      pairs([[w("subjects"), x.subjects], [w("areas"), x.areas], [w("free"), x.free]]),
      x.comments.length > 0 && lines(x.comments.map(([stars, text]) => line(w("stars", { n: stars }), text))),
      admin?.(x));
    return [title(w("tab.tutors"), w("tutors_text", { n: tutors.filter((x) => x.status === "approved").length })), row(tutors.length ? tutors.map(view) : card(null, {}, soft(w("no_tutors"))))];
  }

  return {
    act, tutorPage,
    tabs: { requests: ["requests", w("tab.requests"), waiting.length], lessons: ["lessons", w("tab.lessons")], problems: ["problems", w("tab.problems"), d.problems.length], tutors: ["tutors", w("tab.tutors")] },
    show: { requests, lessons, problems, tutors: () => tutorPage() },
  };
}

export async function coordinator(nav) {
  const { tabs, show } = requestPages(nav, await load("staff"));
  return { tabs: Object.values(tabs), show };
}

export async function admin(nav) {
  const [d, d2] = await Promise.all([load("admin"), load("staff")]);
  const base = requestPages(nav, d2);
  const { act } = base;
  let partners = null;
  let setup = null;
  let subject = null; // chosen in the price table and the topic list
  let grade = null;

  const later = (name, path, put) => {
    load(path).then((x) => { put(x); nav.redraw(); }, (e) => dialog(name, { text: e.message }));
    return [title(name, t("web.loading"))];
  };

  // ---------- money and tutors

  const paid = (x) => act(w("record_payment"), { text: w("record_text", { id: x.id, name: x.parent, total: x.total }), submit: w("yes_paid"), action: () => send("admin/paid", { id: x.id }) }, w("paid_done"));
  const credit = (x) => act(w("add_credit"), { text: w("credit_text", { name: x.parent }), fields: [{ name: "amount", label: w("amount"), inputmode: "decimal", max: 12 }, { name: "text", label: w("reason"), type: "area" }], action: (data) => send("admin/credit", { parent: x.parent_id, ...data }) });
  const due = (x) => chip(x.days < 0 ? w("days_late", { n: -x.days }) : w("due", { date: x.due }), x.days < 0 ? "warn" : "");
  const invoices = (items) => items.length ? table([w("invoice"), w("parent"), ">" + w("lessons"), ">" + w("total"), w("due_col"), ""], items.map((x) => [String(x.id), h("span", x.parent, h("br"), h("span.soft", x.phone)), String(x.lessons), x.total, due(x),
    h(".actions", button(w("record_payment"), () => paid(x), "main"), button(w("add_credit"), () => credit(x)))])) : soft(w("no_unpaid"));
  const documents = async (x) => { await send("admin/documents", { id: x.id }); await dialog(w("documents"), { text: w("documents_sent") }); };
  const approve = (x) => act(w("approve"), { text: w("approve_text", { name: x.name }), submit: w("approve"), action: () => send("admin/approve", { id: x.id }) });
  const refuse = (x, how) => act(w(how), { text: w(how + "_text", { name: x.name }), submit: w(how), kind: "main", fields: [{ name: "text", label: w("reason"), type: "area" }], action: (data) => send("admin/" + how, { id: x.id, ...data }) });
  const review = (x) => nav.open([title(x.name, w("sent", { date: x.sent })), row(
    card(w("application"), { width: 420 }, h("p.pre.wrap", x.bio), pairs([[w("phone"), x.phone], [w("subjects"), x.subjects], [w("grades"), x.grades], [w("languages"), x.languages], [w("areas"), x.areas], [w("free"), x.free]])),
    card(w("decide"), { kind: "sun" }, h("p", w("decide_text", { n: x.documents })), actions(button(w("see_documents"), () => documents(x)), button(w("approve"), () => approve(x), "main"), button(w("reject"), () => refuse(x, "reject")))))], { word: w("application"), person: x });

  const steps = ["opened", "checked", "registered", "requested", "paid"];
  const funnel = (f) => h(".stack", steps.map((k) => bar(w("step_" + k), String(f[k]), f.opened ? (100 * f[k]) / f.opened : 0)));
  const addPartner = () => act(w("add_partner"), { fields: [{ name: "name", label: w("partner_name"), max: 80 }], action: (data) => send("admin/partner", data) });
  const file = async () => { await send("admin/lessons-file"); await dialog(w("lessons_file"), { text: w("file_sent") }); };

  const overview = () => [
    title(w("tab.overview"), w("overview_text", { families: d.families_paid, money: d.money_paid }), button(w("lessons_file"), file)),
    d2.problems.some((x) => x.safety) && row(card(null, { kind: "rose banner" }, h("div", h("h2", w("safety_banner", { id: d2.problems.find((x) => x.safety).id })), h("p", w("safety_banner_text"))), button(w("open_problem"), () => nav.go("problems"), "main"))),
    tiles(stat(d.children, w("children_learning"), "sun"), stat(d.tutors, w("approved_tutors"), "leaf"), stat(d.invoices.length, w("unpaid"), "rose"), stat(d.pending.length, w("to_approve"), "sky")),
    shortcuts(nav.places()),
    !d.share_set && row(card(null, { kind: "lime banner" }, h("div", h("h2", w("share_missing")), h("p", w("share_missing_text"))), button(w("set_share"), () => nav.go("setup"), "main"))),
    row(card(w("unpaid"), { kind: "wide", width: 640 }, invoices(d.invoices.slice(0, 6)), d.invoices.length > 6 && link(w("all_invoices"), () => nav.go("payments"))),
      card(w("to_approve"), { width: 360 }, d.pending.length ? lines(d.pending.map((x, i) => line(x.name, w("n_documents", { n: x.documents }), button(w("review"), () => review(x), i ? "" : "main")))) : soft(w("none_to_approve")))),
    row(card(w("funnel"), { kind: "wide", width: 520, side: button(w("add_partner"), addPartner) }, funnel(d.funnel)),
      card(w("tab.setup"), { width: 360 }, lines(["prices", "rules", "lists", "team"].map((k) => line(w(k), w(k + "_text"), link(w("change"), () => nav.go("setup"))))))),
  ];
  const payments = () => [title(w("tab.payments"), w("unpaid_text", { n: d.invoices.length }), button(w("lessons_file"), file)), row(card(w("unpaid"), {}, invoices(d.invoices)))];
  const tutors = () => base.tutorPage((x) => actions(button(w("documents"), () => documents(x)),
    x.status === "pending" && button(w("review"), () => review(d.pending.find((y) => y.id === x.id)), "main"), x.status === "approved" && button(w("suspend"), () => refuse(x, "suspend")), x.status === "suspended" && button(w("approve"), () => approve(x), "main")));
  const partnerPage = () => partners ? [title(w("tab.partners"), w("partners_text"), button(w("add_partner"), addPartner, "main")), row(card(w("funnel"), {}, funnel(partners.funnel))),
    row(partners.partners.map((x) => card(x.name, { width: 420 }, h(".beside", h("img.qr", { src: x.qr, alt: w("qr", { name: x.name }) }), h(".stack", h("p.wrap", x.link), h("span", button(w("copy"), () => copy(x.link))))), funnel(x.funnel))))]
    : later(w("tab.partners"), "admin/partners", (x) => { partners = x; });
  const copy = async (text) => {
    try { await navigator.clipboard.writeText(text); await dialog(w("copied"), { text }); } catch { await dialog(w("copy_yourself"), { text }); }
  };

  // ---------- set-up

  const again = async (message) => { setup = await load("admin/setup"); await nav.redraw(); if (message) await dialog(w("done"), { text: message }); };
  const change = (name, options) => dialog(name, options).then((done) => done && again());

  function priceCard() {
    const list = setup.subject.filter((x) => x.active);
    const now = list.find((x) => String(x.id) === String(subject)) ?? list[0];
    if (!now) return card(w("prices"), {}, soft(w("no_subjects")));
    const boxes = setup.grades.map((g) => ({ id: g.id, box: field({ label: g.name, inputmode: "decimal", value: setup.prices[`${g.id}:${now.id}`], max: 10 }) }));
    return card(w("prices"), { width: 520 }, h("p", w("prices_help")), field({ label: w("subject"), type: "select", value: now.id, options: list.map((x) => [x.id, x.names[0]]), changed: (v) => { subject = v; nav.redraw(); } }).el,
      h(".prices", boxes.map((x) => x.box.el)), actions(button(w("save_prices"), async () => { await send("admin/prices", { subject: now.id, prices: Object.fromEntries(boxes.map((x) => [x.id, x.box.read() ?? ""])) }); await again(w("prices_saved")); }, "main")));
  }
  const ruleCard = () => card(w("rules"), { width: 420 }, lines(setup.rules.map((x) => line(t("staff.rule." + x.key), x.value ? x.value.slice(0, 80) : w("not_set"), button(w("change"), () => act(t("staff.rule." + x.key), {
    text: x.limits ? w("limits", { low: x.limits[0], high: x.limits[1] }) : null, fields: [{ name: "value", label: w("new_value"), type: x.limits ? "text" : "area", inputmode: x.limits && "numeric", value: x.value }], action: (data) => send("admin/rule", { key: x.key, ...data }),
  }))))));
  function listCard(kind) {
    let items = setup[kind];
    let extra = {};
    const pick = [];
    if (kind === "topic") {
      const s = setup.subject.find((x) => String(x.id) === String(subject)) ?? setup.subject[0];
      const g = setup.grades.find((x) => String(x.id) === String(grade)) ?? setup.grades[0];
      if (!s || !g) return null;
      extra = { subject: s.id, grade: g.id };
      items = items.filter((x) => x.subject === s.id && x.grade === g.id);
      pick.push(field({ label: w("subject"), type: "select", value: s.id, options: setup.subject.map((x) => [x.id, x.names[0]]), changed: (v) => { subject = v; nav.redraw(); } }).el,
        field({ label: w("grade"), type: "select", value: g.id, options: setup.grades.map((x) => [x.id, x.name]), changed: (v) => { grade = v; nav.redraw(); } }).el);
    }
    const add = () => change(w("add_" + kind), { text: w("three_names"), fields: ["en", "am", "om"].map((k) => ({ name: k, label: t("lang." + k), max: 80 })), action: (data) => send("admin/list", { kind, ...extra, ...data }) });
    return card(w("list_" + kind), { width: 420, side: button(w("add"), add, "main") }, pick, items.length ? lines(items.map((x) => line(x.names[0], x.names.slice(1).join(", "), !x.active && chip(w("hidden"), "warn"),
      button(w(x.active ? "hide" : "show"), async () => { await send("admin/toggle", { kind, id: x.id }); await again(); })))) : soft(w("empty_" + kind)));
  }
  const invite = async (role) => { const { link: url } = await send("admin/invite", { role }); await dialog(w("invite_" + role), { text: w("invite_text"), fields: [h("p.quote.wrap", url), button(w("copy"), () => navigator.clipboard.writeText(url).then(() => {}, () => { throw new Error(w("copy_yourself")); }))] }); };
  const team = () => card(w("team"), { width: 420 }, setup.team.length ? lines(setup.team.map((x) => line(x.name, w("coordinator"), button(w("remove"), () => change(w("remove"), { text: w("remove_text", { name: x.name }), submit: w("remove"), kind: "main", action: () => send("admin/remove", { id: x.id }) }))))) : soft(w("no_team")),
    actions(button(w("invite_coordinator"), () => invite("coordinator"), "main"), button(w("invite_admin"), () => invite("admin"))));
  const setupPage = () => setup ? [title(w("tab.setup"), w("setup_text")), row(priceCard(), ruleCard()), row(listCard("area"), listCard("subject")), row(listCard("topic"), team())]
    : later(w("tab.setup"), "admin/setup", (x) => { setup = x; });

  return {
    tabs: [["overview", w("tab.overview")], base.tabs.requests, base.tabs.lessons, base.tabs.problems, ["tutors", w("tab.tutors"), d.pending.length], ["payments", w("tab.payments"), d.invoices.length], ["partners", w("tab.partners")], ["setup", w("tab.setup")]],
    show: { overview, ...base.show, tutors, payments, partners: partnerPage, setup: setupPage },
  };
}
