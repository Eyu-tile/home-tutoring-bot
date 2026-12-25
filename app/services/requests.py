"""A request's life: parent, coordinator, tutor, then back to the parent.

Every change locks the request row first, so two people acting at once cannot both succeed.
"""

from datetime import date, timedelta

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, i18n
from app.models import (
    LIVE,
    STAFF,
    Area,
    Assignment,
    AssignmentStatus,
    Child,
    Grade,
    Offer,
    OfferStatus,
    ParentProfile,
    Request,
    RequestStatus,
    Role,
    Subject,
    Tutor,
    TutorArea,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services import billing
from app.services.core import AppError, audit, int_setting, notify, notify_staff, require
from app.services.people import own_child


async def create_request(
    s: AsyncSession, parent: User, *, child_id: int, subject_id: int, language: str, slots: list,
    start_date: date, budget: int | None = None, notes: str | None = None,
) -> Request:
    require(parent, Role.PARENT)
    child = await own_child(s, parent, child_id)
    if not slots:
        raise AppError("error.choose_one")
    if start_date < clock.today():
        raise AppError("error.past_date")
    if language not in i18n.LANGUAGES:
        raise AppError("error.not_found")
    if await billing.current_price(s, child.grade_id, subject_id) is None:
        raise AppError("error.no_price")
    profile = await s.get(ParentProfile, parent.id)
    request = Request(
        parent_id=parent.id, child_id=child.id, subject_id=subject_id, grade_id=child.grade_id,
        area_id=profile.area_id, language=language, slots=sorted(slots), start_date=start_date,
        budget=budget, notes=notes, status=RequestStatus.NEW,
    )
    try:
        async with s.begin_nested():
            s.add(request)
    except IntegrityError as e:
        raise AppError("error.duplicate_request") from e
    audit(s, parent, "request_created", f"request:{request.id}")
    await notify_staff(s, "staff.new_request", buttons=[[["staff.btn.open", f"co:req:{request.id}"]]],
                       **await describe(s, request))
    return request


async def describe(s: AsyncSession, r: Request | Assignment) -> dict:
    """Values every message about a request or assignment can use."""
    subject, grade, child = await s.get(Subject, r.subject_id), await s.get(Grade, r.grade_id), await s.get(Child, r.child_id)
    return {"subject": i18n.names(subject.names), "grade": i18n.names(grade.names), "child": child.name,
            "slots": i18n.slots(r.slots)}


async def lock(s: AsyncSession, request_id: int, *allowed: str) -> Request:
    request = await s.get(Request, request_id, with_for_update=True, populate_existing=True)
    if not request:
        raise AppError("error.not_found")
    if allowed and request.status not in allowed:
        raise AppError("error.already_done")
    return request


async def open_request(s: AsyncSession, staff: User, request_id: int) -> Request:
    require(staff, *STAFF)
    request = await lock(s, request_id)
    if request.status == RequestStatus.NEW:
        request.status = RequestStatus.IN_REVIEW
        audit(s, staff, "request_opened", f"request:{request.id}")
    return request


def fits(free: list, wanted: list) -> bool:
    """Every wanted time lies inside one of the free times."""
    return all(any(d == fd and fs <= st and en <= fe for fd, fs, fe in free) for d, st, en in wanted)


def clashes(a: list, b: list) -> bool:
    return any(d == bd and st < be and bs < en for d, st, en in a for bd, bs, be in b)


async def busy_slots(s: AsyncSession, tutor_id: int) -> list:
    """Weekly times already taken by assignments or by jobs the tutor has accepted."""
    taken = list(await s.scalars(
        select(Assignment.slots).where(Assignment.tutor_id == tutor_id, Assignment.status.in_(LIVE))
    ))
    taken += await s.scalars(
        select(Request.slots).join(Offer, Offer.request_id == Request.id).where(
            Offer.tutor_id == tutor_id, Offer.status == OfferStatus.ACCEPTED,
            Request.status == RequestStatus.TUTOR_ACCEPTED,
        )
    )
    return [slot for slots in taken for slot in slots]


async def candidates(s: AsyncSession, request: Request) -> list[Tutor]:
    """Approved tutors who can take this request and have not already turned it down."""
    tried = exists().where(
        Offer.request_id == request.id, Offer.tutor_id == Tutor.user_id,
        Offer.status.in_([OfferStatus.DECLINED, OfferStatus.REJECTED, OfferStatus.ENDED]),
    )
    tutors = await s.scalars(
        select(Tutor)
        .join(TutorSubject, TutorSubject.tutor_id == Tutor.user_id)
        .join(TutorArea, TutorArea.tutor_id == Tutor.user_id)
        .where(
            Tutor.status == TutorStatus.APPROVED,
            TutorSubject.subject_id == request.subject_id, TutorSubject.grade_id == request.grade_id,
            TutorArea.area_id == request.area_id, Tutor.languages.contains([request.language]), ~tried,
        ).order_by(Tutor.approved_at)
    )
    return [x for x in tutors.all()
            if fits(x.slots, request.slots) and not clashes(request.slots, await busy_slots(s, x.user_id))]


async def send_offer(s: AsyncSession, staff: User, request_id: int, tutor_id: int) -> Offer:
    require(staff, *STAFF)
    request = await lock(s, request_id, RequestStatus.NEW, RequestStatus.IN_REVIEW)
    if tutor_id not in [x.user_id for x in await candidates(s, request)]:
        raise AppError("staff.error.tutor_unavailable")
    offer = Offer(request_id=request.id, tutor_id=tutor_id, status=OfferStatus.PENDING,
                  expires_at=clock.now() + timedelta(hours=await int_setting(s, "offer_hours")))
    s.add(offer)
    request.status = RequestStatus.OFFERED
    await s.flush()
    # The offer names the general area only. The address waits for payment.
    info = await describe(s, request)
    del info["child"]
    notify(
        s, tutor_id, "tutor.offer",
        [[["btn.accept", f"tu:yes:{offer.id}"], ["btn.decline", f"tu:no:{offer.id}"]]],
        area=i18n.names((await s.get(Area, request.area_id)).names), language=i18n.word(f"lang.{request.language}"),
        start=i18n.date(request.start_date), expires=i18n.when(offer.expires_at), **info,
    )
    audit(s, staff, "offer_sent", f"offer:{offer.id}", request=request.id, tutor=tutor_id)
    return offer


async def _reopen(s: AsyncSession, request: Request, key: str, **params) -> None:
    request.status = RequestStatus.IN_REVIEW
    await notify_staff(s, key, buttons=[[["staff.btn.open", f"co:req:{request.id}"]]], number=request.id, **params)


async def answer_offer(s: AsyncSession, tutor_user: User, offer_id: int, accept: bool) -> None:
    require(tutor_user, Role.TUTOR)
    offer = await s.get(Offer, offer_id)
    if not offer or offer.tutor_id != tutor_user.id:
        raise AppError("error.not_found")
    # Locking the tutor too stops them accepting two clashing jobs at the same moment.
    tutor = await s.get(Tutor, tutor_user.id, with_for_update=True, populate_existing=True)
    request = await lock(s, offer.request_id)
    await s.refresh(offer)
    if offer.status != OfferStatus.PENDING:
        raise AppError("error.already_done")
    if offer.expires_at <= clock.now():
        raise AppError("error.offer_expired")
    if not accept:
        offer.status = OfferStatus.DECLINED
        await _reopen(s, request, "staff.offer_declined", name=tutor_user.name)
        audit(s, tutor_user, "offer_declined", f"offer:{offer.id}")
        return
    if tutor.status != TutorStatus.APPROVED:
        raise AppError("error.not_allowed")
    if clashes(request.slots, await busy_slots(s, tutor.user_id)):
        raise AppError("error.clash")
    offer.status, request.status = OfferStatus.ACCEPTED, RequestStatus.TUTOR_ACCEPTED
    info = await describe(s, request)
    notify(s, request.parent_id, "parent.tutor_found", [[["btn.see_tutor", f"pa:tutor:{request.id}"]]], **info)
    await notify_staff(s, "staff.offer_accepted", number=request.id, name=tutor_user.name)
    audit(s, tutor_user, "offer_accepted", f"offer:{offer.id}")


async def expire_offer(s: AsyncSession, offer_id: int) -> None:
    offer = await s.get(Offer, offer_id)
    request = await lock(s, offer.request_id)
    await s.refresh(offer)
    if offer.status == OfferStatus.PENDING and offer.expires_at <= clock.now():
        offer.status = OfferStatus.EXPIRED
        notify(s, offer.tutor_id, "tutor.offer_expired")
        await _reopen(s, request, "staff.offer_expired", name=(await s.get(User, offer.tutor_id)).name)


async def accepted_offer(s: AsyncSession, request_id: int) -> Offer | None:
    return await s.scalar(select(Offer).where(Offer.request_id == request_id, Offer.status == OfferStatus.ACCEPTED))


async def _own_request(s: AsyncSession, parent: User, request_id: int, *allowed: str) -> Request:
    request = await s.get(Request, request_id)
    if not request or request.parent_id != parent.id:
        raise AppError("error.not_found")
    return await lock(s, request_id, *allowed)


async def confirm_tutor(s: AsyncSession, parent: User, request_id: int) -> Assignment:
    """The parent says yes. Creates the assignment and its first invoice."""
    request = await _own_request(s, parent, request_id, RequestStatus.TUTOR_ACCEPTED)
    if not (await s.get(ParentProfile, parent.id)).address:
        raise AppError("error.address_needed")
    offer = await accepted_offer(s, request.id)
    if (await s.get(Tutor, offer.tutor_id)).status != TutorStatus.APPROVED:
        raise AppError("error.tutor_unavailable")
    assignment = Assignment(
        request_id=request.id, parent_id=parent.id, child_id=request.child_id, subject_id=request.subject_id,
        grade_id=request.grade_id, tutor_id=offer.tutor_id, slots=request.slots,
        status=AssignmentStatus.AWAITING_PAYMENT,
    )
    s.add(assignment)
    request.status = RequestStatus.PARENT_CONFIRMED
    await s.flush()
    audit(s, parent, "tutor_confirmed", f"assignment:{assignment.id}", request=request.id, tutor=offer.tutor_id)
    notify(s, offer.tutor_id, "tutor.parent_confirmed", **await describe(s, request))
    await billing.create_invoice(s, assignment, max(request.start_date, clock.today() + timedelta(days=1)))
    return assignment


async def refuse_tutor(s: AsyncSession, parent: User, request_id: int) -> None:
    request = await _own_request(s, parent, request_id, RequestStatus.TUTOR_ACCEPTED)
    offer = await accepted_offer(s, request.id)
    offer.status = OfferStatus.REJECTED
    notify(s, offer.tutor_id, "tutor.not_chosen", **await describe(s, request))
    await _reopen(s, request, "staff.parent_wants_another")
    audit(s, parent, "tutor_refused", f"request:{request.id}", tutor=offer.tutor_id)


async def cancel_request(s: AsyncSession, actor: User, request_id: int, reason: str) -> None:
    """Before lessons start, by the parent or staff. Running lessons are ended by staff."""
    if actor.role in STAFF:
        request = await lock(s, request_id)
    else:
        request = await _own_request(s, actor, request_id)
    if request.status not in (RequestStatus.NEW, RequestStatus.IN_REVIEW, RequestStatus.OFFERED,
                              RequestStatus.TUTOR_ACCEPTED, RequestStatus.PARENT_CONFIRMED):
        raise AppError("error.already_done")
    offer = await s.scalar(select(Offer).where(
        Offer.request_id == request.id, Offer.status.in_([OfferStatus.PENDING, OfferStatus.ACCEPTED])))
    if offer:
        offer.status = OfferStatus.WITHDRAWN
        notify(s, offer.tutor_id, "tutor.job_cancelled", **await describe(s, request))
    assignment = await live_assignment(s, request.id)
    if assignment:
        await billing.close_assignment(s, assignment)
    request.status, request.reason = RequestStatus.CANCELLED, reason
    if actor.id != request.parent_id:
        notify(s, request.parent_id, "parent.request_cancelled", reason=reason, **await describe(s, request))
    else:
        await notify_staff(s, "staff.request_cancelled", number=request.id)
    audit(s, actor, "request_cancelled", f"request:{request.id}", reason=reason)


async def live_assignment(s: AsyncSession, request_id: int) -> Assignment | None:
    return await s.scalar(select(Assignment).where(
        Assignment.request_id == request_id, Assignment.status != AssignmentStatus.ENDED))


async def end_assignment(s: AsyncSession, staff: User, request_id: int, replace: bool) -> None:
    """Finish the lessons, or stop them and look for a new tutor. Unused paid lessons become credit."""
    require(staff, *STAFF)
    request = await lock(s, request_id, RequestStatus.PARENT_CONFIRMED, RequestStatus.ACTIVE)
    assignment = await live_assignment(s, request.id)
    credit = await billing.close_assignment(s, assignment)
    (await accepted_offer(s, request.id)).status = OfferStatus.ENDED
    info = await describe(s, request)
    notify(s, assignment.tutor_id, "tutor.assignment_ended", **info)
    if replace:
        request.status = RequestStatus.IN_REVIEW
        request.start_date = max(request.start_date, clock.today())
    else:
        request.status = RequestStatus.COMPLETED
    notify(s, request.parent_id, "parent.replacing" if replace else "parent.ended", credit=i18n.money(credit), **info)
    audit(s, staff, "tutor_replaced" if replace else "assignment_completed", f"assignment:{assignment.id}", credit=credit)
