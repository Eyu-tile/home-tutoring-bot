from datetime import UTC, date, datetime

from sqlalchemy import select
from test_flow import fails

from app import jobs
from app.models import Credit, Invoice, Request
from app.services import billing, lessons, requests
from app.services.core import set_setting

FORM = {"attendance": "present", "topic_text": "Fractions", "understanding": 4, "homework_done": "none", "score": 12, "max_score": 20}


async def test_invoice_counts_the_lessons_left_in_the_month(s, w):
    await w.price()
    a = await w.confirmed(await w.parent(), await w.tutor())
    x = await w.invoice(a)
    # January 2027, from the 2nd: Mondays 4 11 18 25 and Wednesdays 6 13 20 27
    assert (x.lessons, x.unit_price, x.discount, x.credit, x.total) == (8, 30000, 0, 0, 240000)
    assert (x.period_end, x.due_date) == (date(2027, 1, 31), date(2027, 1, 3))
    held = await w.lessons(a)
    assert {y.status for y in held} == {"held"} and sum(y.value for y in held) == x.total
    assert held[0].starts_at == datetime(2027, 1, 4, 12, tzinfo=UTC)  # 15:00 in Addis Ababa


async def test_payment_starts_lessons_once(s, w):
    await w.price()
    a = await w.confirmed(await w.parent(), await w.tutor())
    x, admin = await w.invoice(a), await w.admin()
    assert (await s.get(Request, a.request_id)).status == "parent_confirmed"
    await billing.mark_paid(s, admin, x.id)
    assert (a.status, (await s.get(Request, a.request_id)).status) == ("active", "active")
    assert {y.status for y in await w.lessons(a)} == {"scheduled"}
    await fails("error.already_done", billing.mark_paid(s, admin, x.id))


async def test_starting_late_in_the_month_uses_the_next_one(s, w, time):
    await w.price()
    time.at(datetime(2027, 1, 28, 6, tzinfo=UTC))
    x = await w.invoice(await w.confirmed(await w.parent(), await w.tutor()))
    assert (x.period_start, x.period_end, x.lessons) == (date(2027, 2, 1), date(2027, 2, 28), 8)


async def test_sibling_discount_goes_to_the_cheaper_child(s, w):
    await w.price(5, birr=300)
    await w.price(2, birr=200)
    parent, tutor = await w.parent(), await w.tutor()
    older = await w.invoice(await w.confirmed(parent, tutor, grade=5))
    younger = await w.invoice(await w.confirmed(parent, tutor, grade=2, name="Abel", slots=[[0, 960, 1020], [2, 960, 1020]]))
    assert older.discount == 0
    assert (younger.discount, younger.total) == (16000, 144000)  # 10% of 8 x 200


async def test_more_expensive_second_child_pays_in_full(s, w):
    await w.price(5, birr=300)
    await w.price(2, birr=200)
    parent, tutor = await w.parent(), await w.tutor()
    first = await w.confirmed(parent, tutor, grade=2)
    second = await w.confirmed(parent, tutor, grade=5, name="Abel", slots=[[0, 960, 1020], [2, 960, 1020]])
    assert (await w.invoice(second)).discount == 0
    assert await billing.gets_sibling_discount(s, first)  # from the first child's next invoice


async def test_same_price_gives_exactly_one_discount(s, w):
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    a = await w.confirmed(parent, tutor)
    b = await w.confirmed(parent, tutor, name="Abel", slots=[[0, 960, 1020], [2, 960, 1020]])
    assert [await billing.gets_sibling_discount(s, x) for x in (a, b)] == [False, True]


async def test_one_child_with_two_subjects_gets_no_discount(s, w):
    from app.services import people

    await w.price()
    await w.price(subject=2)
    parent, tutor = await w.parent(), await w.tutor()
    a = await w.confirmed(parent, tutor)
    child = await people.own_child(s, parent, a.child_id)
    b = await w.confirmed(parent, tutor, child=child, subject=2, slots=[[1, 900, 960]])
    assert (await w.invoice(b)).discount == 0


async def test_discount_ends_with_one_child(s, w):
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    a = await w.running(parent, tutor)
    b = await w.running(parent, tutor, name="Abel", slots=[[0, 960, 1020]])
    assert await billing.gets_sibling_discount(s, b)
    await requests.end_assignment(s, await w.admin(), a.request_id, False)
    assert not await billing.gets_sibling_discount(s, b)


async def test_price_change_leaves_old_invoices_alone(s, w):
    await w.price(birr=300)
    a = await w.confirmed(await w.parent(), await w.tutor())
    await w.price(birr=500)
    assert (await w.invoice(a)).unit_price == 30000


async def test_replacing_a_tutor_turns_unused_lessons_into_credit(s, w, time):
    await w.price()
    parent, tutor, second = await w.parent(), await w.tutor(), await w.tutor()
    a = await w.running(parent, tutor)
    time.at(datetime(2027, 1, 5, 6, tzinfo=UTC))  # one lesson has passed, seven are left
    await requests.end_assignment(s, await w.admin(), a.request_id, True)
    assert await billing.credit_balance(s, parent.id) == 7 * 30000
    offer = await requests.send_offer(s, await w.admin(), a.request_id, second.id)
    await requests.answer_offer(s, second, offer.id, True)
    b = await requests.confirm_tutor(s, parent, a.request_id)
    x = await w.invoice(b)
    # Same seven lessons, fully covered by credit, so it is settled without a payment.
    assert (x.lessons, x.credit, x.total, x.status, b.status) == (7, 210000, 0, "paid", "active")
    assert await billing.credit_balance(s, parent.id) == 0
    # The first tutor can still send the form for the lesson that took place.
    await lessons.send_form(s, tutor, (await w.lessons(a))[0].id, **FORM)


async def test_cancelling_an_unpaid_invoice_returns_its_credit(s, w):
    await w.price()
    parent = await w.parent()
    await billing.add_credit(s, await w.admin(), parent.id, 50000, "gift")
    a = await w.confirmed(parent, await w.tutor())
    x = await w.invoice(a)
    assert (x.credit, x.total, await billing.credit_balance(s, parent.id)) == (50000, 190000, 0)
    await requests.cancel_request(s, parent, a.request_id, "x")
    assert (x.status, await billing.credit_balance(s, parent.id)) == ("void", 50000)
    await fails("error.already_done", billing.mark_paid(s, await w.admin(), x.id))


async def test_lessons_missed_while_unpaid_are_credited(s, w, time):
    await w.price()
    parent = await w.parent()
    a = await w.confirmed(parent, await w.tutor())
    time.at(datetime(2027, 1, 12, 6, tzinfo=UTC))
    await billing.mark_paid(s, await w.admin(), (await w.invoice(a)).id)
    assert await billing.credit_balance(s, parent.id) == 3 * 30000
    assert [x.status for x in await w.lessons(a)].count("scheduled") == 5


async def test_uneven_amounts_add_up(s, w):
    await billing.set_price(s, await w.admin(), 5, 1, 33333)
    await set_setting(s, await w.admin(), "sibling_discount_percent", "7")
    parent, tutor = await w.parent(), await w.tutor()
    await w.confirmed(parent, tutor)
    b = await w.confirmed(parent, tutor, name="Abel", slots=[[0, 960, 1020]])
    x = await w.invoice(b)
    assert sum(y.value for y in await w.lessons(b)) == x.net


async def test_next_invoice_goes_out_once_and_only_when_paid(s, w, sm, time):
    await w.price()
    paid = await w.running(await w.parent(), await w.tutor())
    unpaid = await w.confirmed(await w.parent(), await w.tutor())
    await s.commit()

    async def count(a):
        return len((await s.scalars(select(Invoice.id).where(Invoice.assignment_id == a.id))).all())

    time.at(datetime(2027, 1, 23, 6, tzinfo=UTC))
    await jobs.run(sm)
    assert await count(paid) == 1
    time.at(datetime(2027, 1, 24, 6, tzinfo=UTC))
    await jobs.run(sm)
    await jobs.run(sm)
    assert (await count(paid), await count(unpaid)) == (2, 1)
    x = await w.invoice(paid)
    assert (x.period_start, x.period_end, x.lessons) == (date(2027, 2, 1), date(2027, 2, 28), 8)


async def test_credit_cannot_go_below_zero(s, w):
    parent = await w.parent()
    await fails("staff.error.amount", billing.add_credit(s, await w.admin(), parent.id, -100, "x"))
    assert (await s.scalars(select(Credit))).all() == []
