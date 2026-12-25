import asyncio

import pytest
from conftest import ALL_WEEK, SLOTS
from sqlalchemy import func, select

from app import jobs
from app.models import Assignment, Offer, Outbox, Tutor
from app.services import billing, people, requests
from app.services.core import AppError


async def fails(key, coroutine):
    with pytest.raises(AppError) as e:
        await coroutine
    assert e.value.key == key


async def test_no_offers_before_approval(s, w):
    await w.price()
    tutor = await w.tutor(approve=False)
    request = await w.request(await w.parent())
    assert await requests.candidates(s, request) == []
    await fails("staff.error.tutor_unavailable", requests.send_offer(s, await w.admin(), request.id, tutor.id))
    await people.review_tutor(s, await w.admin(), tutor.id, True)
    assert [x.user_id for x in await requests.candidates(s, request)] == [tutor.id]


@pytest.mark.parametrize("wrong", [{"subjects": [2]}, {"grades": [1]}, {"areas": [2]}, {"languages": ["en"]}, {"slots": [[0, 420, 1200]]}])
async def test_only_suitable_tutors_are_suggested(s, w, wrong):
    await w.price()
    await w.tutor(**wrong)
    assert await requests.candidates(s, await w.request(await w.parent())) == []


async def test_busy_tutor_is_not_suggested(s, w):
    await w.price()
    tutor = await w.tutor()
    await w.accepted(await w.parent(), tutor)
    assert await requests.candidates(s, await w.request(await w.parent())) == []
    free = await w.request(await w.parent(), slots=[[0, 960, 1020]])
    assert [x.user_id for x in await requests.candidates(s, free)] == [tutor.id]


async def test_declined_and_expired_offers_move_on(s, w, sm, time):
    await w.price()
    first, second = await w.tutor(), await w.tutor()
    request, admin = await w.request(await w.parent()), await w.admin()
    offer = await requests.send_offer(s, admin, request.id, first.id)
    await fails("error.already_done", requests.send_offer(s, admin, request.id, second.id))
    await requests.answer_offer(s, first, offer.id, False)
    assert request.status == "in_review"
    assert [x.user_id for x in await requests.candidates(s, request)] == [second.id]
    offer = await requests.send_offer(s, admin, request.id, second.id)
    await s.commit()
    time.go(hours=25)
    await fails("error.offer_expired", requests.answer_offer(s, second, offer.id, True))
    await s.rollback()
    await jobs.run(sm)
    await s.refresh(request)
    await s.refresh(offer)
    assert (request.status, offer.status) == ("in_review", "expired")


async def test_two_offers_at_the_same_moment(s, w, sm):
    await w.price()
    a, b = await w.tutor(), await w.tutor()
    request, admin = await w.request(await w.parent()), await w.admin()
    await s.commit()

    async def offer(tutor_id):
        async with sm.begin() as other:
            await requests.send_offer(other, admin, request.id, tutor_id)

    results = await asyncio.gather(offer(a.id), offer(b.id), return_exceptions=True)
    assert sorted(type(r).__name__ for r in results) == ["AppError", "NoneType"]
    assert await s.scalar(select(func.count()).select_from(Offer)) == 1


async def test_tutor_cannot_accept_two_clashing_jobs_at_once(s, w, sm):
    await w.price()
    tutor, admin = await w.tutor(), await w.admin()
    offers = [await requests.send_offer(s, admin, (await w.request(await w.parent())).id, tutor.id) for _ in range(2)]
    await s.commit()

    async def accept(offer_id):
        async with sm.begin() as other:
            await requests.answer_offer(other, tutor, offer_id, True)

    results = await asyncio.gather(*(accept(o.id) for o in offers), return_exceptions=True)
    assert sorted(getattr(r, "key", "ok") for r in results) == ["error.clash", "ok"]


async def test_double_tap_makes_one_assignment(s, w, sm):
    await w.price()
    parent = await w.parent()
    request = await w.accepted(parent, await w.tutor())
    await s.commit()

    async def confirm():
        async with sm.begin() as other:
            await requests.confirm_tutor(other, parent, request.id)

    results = await asyncio.gather(confirm(), confirm(), return_exceptions=True)
    assert sorted(getattr(r, "key", "ok") for r in results) == ["error.already_done", "ok"]
    assert await s.scalar(select(func.count()).select_from(Assignment)) == 1


async def test_parent_can_ask_for_another_tutor(s, w):
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    request = await w.accepted(parent, tutor)
    await requests.refuse_tutor(s, parent, request.id)
    assert request.status == "in_review"
    assert await requests.candidates(s, request) == []


async def test_address_is_needed_before_confirming(s, w):
    await w.price()
    parent = await w.parent(address=None)
    request = await w.accepted(parent, await w.tutor())
    await fails("error.address_needed", requests.confirm_tutor(s, parent, request.id))


async def test_offer_does_not_name_the_child_or_address(s, w):
    await w.price()
    await w.accepted(await w.parent(), await w.tutor())
    offer = await s.scalar(select(Outbox).where(Outbox.key == "tutor.offer"))
    assert "Sara" not in str(offer.params) and "House 5" not in str(offer.params)


async def test_families_cannot_touch_each_other(s, w):
    await w.price()
    parent, tutor, stranger, other_tutor = await w.parent(), await w.tutor(), await w.parent(), await w.tutor()
    request = await w.accepted(parent, tutor)
    for call in (requests.confirm_tutor, requests.refuse_tutor):
        await fails("error.not_found", call(s, stranger, request.id))
    await fails("error.not_found", requests.cancel_request(s, stranger, request.id, "x"))
    await fails("error.not_found", people.own_child(s, stranger, request.child_id))
    offer = await requests.accepted_offer(s, request.id)
    await fails("error.not_found", requests.answer_offer(s, other_tutor, offer.id, True))
    await fails("error.not_allowed", requests.send_offer(s, parent, request.id, tutor.id))
    await fails("error.not_allowed", billing.set_price(s, tutor, 1, 1, 100))


async def test_duplicate_request(s, w):
    await w.price()
    parent = await w.parent()
    first = await w.request(parent)
    child = await people.own_child(s, parent, first.child_id)
    await fails("error.duplicate_request", w.request(parent, child=child))
    await requests.cancel_request(s, parent, first.id, "x")
    await w.request(parent, child=child)


async def test_suspension_withdraws_offers_and_tells_parents(s, w):
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    await w.running(parent, tutor)
    waiting = await w.request(await w.parent(), slots=[[4, 900, 960]])
    offer = await requests.send_offer(s, await w.admin(), waiting.id, tutor.id)
    await people.suspend_tutor(s, await w.admin(), tutor.id, "check")
    assert (offer.status, waiting.status) == ("withdrawn", "in_review")
    assert await requests.candidates(s, waiting) == []
    assert await s.scalar(select(Outbox).where(Outbox.user_id == parent.id, Outbox.key == "parent.lessons_paused"))


async def test_staff_invites_work_once(s, w, time):
    admin = await w.admin()
    code = await people.create_invite(s, admin, "coordinator")
    first, second = await w.user(), await w.user()
    await people.use_invite(s, first, code)
    assert first.role == "coordinator"
    await fails("error.invite", people.use_invite(s, second, code))
    code = await people.create_invite(s, admin, "coordinator")
    time.go(days=3)
    await fails("error.invite", people.use_invite(s, second, code))
    await fails("error.not_allowed", people.create_invite(s, first, "admin"))


async def test_one_person_one_role(s, w):
    parent = await w.parent()
    await fails("error.has_role", people.register_tutor(
        s, parent, name="x", phone="0911234567", subjects=[1], grades=[1], languages=["en"], areas=[1], slots=ALL_WEEK, bio="x",
        photo="x", documents=[{"kind": "id", "file_id": "a", "file_type": "photo"}, {"kind": "certificate", "file_id": "a", "file_type": "photo"}]))


async def test_rejected_tutor_can_apply_again(s, w):
    tutor = await w.tutor(approve=False)
    await people.review_tutor(s, await w.admin(), tutor.id, False, "Photo is not clear")
    await people.register_tutor(s, tutor, name="D", phone="0922345678", subjects=[1], grades=[5], languages=["am"], areas=[1], slots=SLOTS,
                                bio="x", photo="p", documents=[{"kind": k, "file_id": k, "file_type": "photo"} for k in ("id", "certificate")])
    assert (await s.get(Tutor, tutor.id)).status == "pending"

