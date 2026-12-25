"""Opening the bot, registration, staff invites and tutor approval."""

import re
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, i18n
from app.config import config
from app.models import (
    LIVE,
    Area,
    Assignment,
    Child,
    Grade,
    Lesson,
    LessonStatus,
    Offer,
    OfferStatus,
    ParentProfile,
    Partner,
    Request,
    RequestStatus,
    Role,
    StaffInvite,
    Tutor,
    TutorArea,
    TutorDocument,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services.core import AppError, audit, notify, notify_staff, require

PHONE = re.compile(r"^\+?\d{9,15}$")


async def open_user(s: AsyncSession, telegram_id: int, start: str = "") -> User:
    """Find or create the person. Only the first link they ever open is remembered."""
    user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
    if user is None:
        partner_id = None
        if start and not start.startswith("staff-"):
            partner_id = await s.scalar(select(Partner.id).where(Partner.code == start, Partner.active))
        await s.execute(
            insert(User).values(telegram_id=telegram_id, partner_id=partner_id).on_conflict_do_nothing()
        )
        user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
    if telegram_id in config().admins and user.role is None:
        user.role = Role.ADMIN
        audit(s, user, "admin_from_config", f"user:{user.id}")
    return user


def set_language(user: User, language: str) -> None:
    if language not in i18n.LANGUAGES:
        raise AppError("error.not_found")
    if user.language is None:
        user.calendar = "international" if language == "en" else "ethiopian"
    user.language = language


async def create_invite(s: AsyncSession, actor: User, role: str) -> str:
    require(actor, Role.ADMIN)
    if role not in (Role.COORDINATOR, Role.ADMIN):
        raise AppError("error.not_allowed")
    token = secrets.token_urlsafe(24)
    s.add(StaffInvite(token=token, role=role, created_by=actor.id, expires_at=clock.now() + timedelta(days=2)))
    audit(s, actor, "invite_created", role)
    return f"staff-{token}"


async def use_invite(s: AsyncSession, user: User, start: str) -> None:
    invite = await s.scalar(
        select(StaffInvite).where(StaffInvite.token == start.removeprefix("staff-")).with_for_update()
    )
    if not invite or invite.used_by or invite.expires_at < clock.now():
        raise AppError("error.invite")
    if user.role is not None:
        raise AppError("error.has_role")
    user.role, invite.used_by = invite.role, user.id
    audit(s, user, "invite_used", invite.role, invited_by=invite.created_by)


async def remove_coordinator(s: AsyncSession, actor: User, user_id: int) -> None:
    require(actor, Role.ADMIN)
    user = await s.get(User, user_id)
    if not user or user.role != Role.COORDINATOR:
        raise AppError("error.not_found")
    user.role = None
    audit(s, actor, "coordinator_removed", f"user:{user_id}")


def clean_phone(text: str) -> str:
    phone = re.sub(r"[\s()-]", "", text)
    if not PHONE.match(phone):
        raise AppError("error.phone")
    return phone


async def _new_person(s: AsyncSession, user: User, role: Role, name: str, phone: str) -> None:
    await s.refresh(user, with_for_update=True)
    if user.role not in (None, role):
        raise AppError("error.has_role")
    user.role, user.name, user.phone, user.consent_at = role, name, clean_phone(phone), clock.now()


async def register_parent(s: AsyncSession, user: User, name: str, phone: str, area_id: int) -> None:
    if not await s.get(Area, area_id):
        raise AppError("error.not_found")
    await _new_person(s, user, Role.PARENT, name, phone)
    if not await s.get(ParentProfile, user.id):
        s.add(ParentProfile(user_id=user.id, area_id=area_id))
        audit(s, user, "parent_registered", f"user:{user.id}")


async def add_child(s: AsyncSession, parent: User, name: str, grade_id: int) -> Child:
    require(parent, Role.PARENT)
    if not await s.get(Grade, grade_id):
        raise AppError("error.not_found")
    child = Child(parent_id=parent.id, name=name, grade_id=grade_id)
    s.add(child)
    await s.flush()
    return child


async def own_child(s: AsyncSession, parent: User, child_id: int) -> Child:
    child = await s.get(Child, child_id)
    if not child or child.parent_id != parent.id:
        raise AppError("error.not_found")
    return child


async def set_address(s: AsyncSession, parent: User, address: str) -> None:
    require(parent, Role.PARENT)
    (await s.get(ParentProfile, parent.id)).address = address


async def register_tutor(
    s: AsyncSession, user: User, *, name: str, phone: str, subjects: list[int], grades: list[int],
    languages: list[str], areas: list[int], slots: list, bio: str, photo: str, documents: list[dict],
    video: str | None = None,
) -> None:
    """Send an application. A rejected tutor may apply again."""
    if not (subjects and grades and languages and areas and slots):
        raise AppError("error.choose_one")
    if not any(d["kind"] == "id" for d in documents) or not any(d["kind"] == "certificate" for d in documents):
        raise AppError("error.documents")
    await _new_person(s, user, Role.TUTOR, name, phone)
    tutor = await s.get(Tutor, user.id)
    if tutor and tutor.status != TutorStatus.REJECTED:
        raise AppError("error.already_applied")
    if tutor:
        for table in (TutorSubject, TutorArea, TutorDocument):
            await s.execute(delete(table).where(table.tutor_id == user.id))
    else:
        tutor = Tutor(user_id=user.id)
        s.add(tutor)
    tutor.status, tutor.submitted_at = TutorStatus.PENDING, clock.now()
    tutor.bio, tutor.photo, tutor.video = bio, photo, video
    tutor.languages, tutor.slots = languages, slots
    await s.flush()
    s.add_all(TutorSubject(tutor_id=user.id, subject_id=x, grade_id=g) for x in subjects for g in grades)
    s.add_all(TutorArea(tutor_id=user.id, area_id=x) for x in areas)
    s.add_all(TutorDocument(tutor_id=user.id, **d) for d in documents)
    audit(s, user, "tutor_applied", f"tutor:{user.id}")
    await notify_staff(s, "staff.tutor_registered", [Role.ADMIN], [[["staff.btn.review", f"ad:tutor:{user.id}"]]], name=name)


async def set_tutor_slots(s: AsyncSession, user: User, slots: list) -> None:
    require(user, Role.TUTOR)
    if not slots:
        raise AppError("error.choose_one")
    (await s.get(Tutor, user.id)).slots = slots


async def review_tutor(s: AsyncSession, actor: User, tutor_id: int, approve: bool, reason: str | None = None) -> None:
    """Approve, reject, or bring back a suspended tutor."""
    require(actor, Role.ADMIN)
    tutor = await s.get(Tutor, tutor_id, with_for_update=True)
    if not tutor or tutor.status not in (TutorStatus.PENDING, TutorStatus.SUSPENDED):
        raise AppError("error.already_done")
    if not approve and tutor.status == TutorStatus.SUSPENDED:
        raise AppError("error.already_done")
    was = tutor.status
    if approve:
        tutor.status, tutor.approved_at = TutorStatus.APPROVED, clock.now()
        tutor.suspended_at = tutor.reason = None
        notify(s, tutor_id, "tutor.approved")
        if was == TutorStatus.SUSPENDED:
            for parent_id in await _parents_of(s, tutor_id):
                notify(s, parent_id, "parent.lessons_resume")
    else:
        tutor.status, tutor.reason = TutorStatus.REJECTED, reason
        notify(s, tutor_id, "tutor.rejected", [[["btn.apply_again", "reg:tutor"]]], reason=reason)
    audit(s, actor, "tutor_approved" if approve else "tutor_rejected", f"tutor:{tutor_id}", was=was, reason=reason)


async def _parents_of(s: AsyncSession, tutor_id: int) -> list[int]:
    return list(await s.scalars(
        select(Assignment.parent_id).where(Assignment.tutor_id == tutor_id, Assignment.status.in_(LIVE)).distinct()
    ))


async def suspend_tutor(s: AsyncSession, actor: User | None, tutor_id: int, reason: str) -> None:
    """Stop offers and lessons. `actor` is None when a safety complaint does it automatically."""
    if actor:
        require(actor, Role.ADMIN)
    tutor = await s.get(Tutor, tutor_id, with_for_update=True)
    if not tutor or tutor.status != TutorStatus.APPROVED:
        if actor:
            raise AppError("error.already_done")
        return
    tutor.status, tutor.suspended_at, tutor.reason = TutorStatus.SUSPENDED, clock.now(), reason
    offers = await s.scalars(select(Offer).where(Offer.tutor_id == tutor_id, Offer.status == OfferStatus.PENDING))
    for offer in offers.all():
        # Same lock order as every other request change: request first, then its offer.
        request = await s.get(Request, offer.request_id, with_for_update=True)
        await s.refresh(offer)
        if offer.status == OfferStatus.PENDING:
            offer.status, request.status = OfferStatus.WITHDRAWN, RequestStatus.IN_REVIEW
    notify(s, tutor_id, "tutor.suspended")
    for parent_id in await _parents_of(s, tutor_id):
        notify(s, parent_id, "parent.lessons_paused")
    name = (await s.get(User, tutor_id)).name
    await notify_staff(s, "staff.tutor_suspended", name=name, reason=reason)
    audit(s, actor, "tutor_suspended", f"tutor:{tutor_id}", reason=reason)


async def next_lessons(s: AsyncSession, user: User, limit: int = 10) -> list[Lesson]:
    column = Lesson.tutor_id if user.role == Role.TUTOR else Lesson.parent_id
    return list(await s.scalars(
        select(Lesson).where(column == user.id, Lesson.status == LessonStatus.SCHEDULED, Lesson.ends_at > clock.now())
        .order_by(Lesson.starts_at).limit(limit)
    ))
