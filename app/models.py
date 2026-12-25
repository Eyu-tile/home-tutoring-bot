"""Database tables.

Money is a whole number of santim (1 birr = 100 santim). Times are stored in UTC.
Weekly times are JSON lists of [weekday, start_minute, end_minute] in local time, Monday = 0.
"""

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Role(StrEnum):
    PARENT = "parent"
    TUTOR = "tutor"
    COORDINATOR = "coordinator"
    ADMIN = "admin"


STAFF = (Role.COORDINATOR, Role.ADMIN)


class TutorStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


class RequestStatus(StrEnum):
    NEW = "new"
    IN_REVIEW = "in_review"
    OFFERED = "offered"
    TUTOR_ACCEPTED = "tutor_accepted"
    PARENT_CONFIRMED = "parent_confirmed"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


OPEN_REQUEST = [s for s in RequestStatus if s not in ("completed", "cancelled")]


class OfferStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"
    REJECTED = "rejected"  # the parent asked for another tutor
    WITHDRAWN = "withdrawn"
    ENDED = "ended"  # was accepted, and the assignment is over


class AssignmentStatus(StrEnum):
    AWAITING_PAYMENT = "awaiting_payment"
    ACTIVE = "active"
    ENDED = "ended"


LIVE = (AssignmentStatus.AWAITING_PAYMENT, AssignmentStatus.ACTIVE)


class LessonStatus(StrEnum):
    HELD = "held"  # waiting for the invoice to be paid
    SCHEDULED = "scheduled"
    REPORTED = "reported"  # form sent, waiting for the parent
    CONFIRMED = "confirmed"  # counts towards tutor pay
    DISPUTED = "disputed"
    CREDITED = "credited"  # did not count; the parent got its value back
    CANCELLED = "cancelled"  # never paid for


class InvoiceStatus(StrEnum):
    UNPAID = "unpaid"
    PAID = "paid"
    VOID = "void"


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list: JSONB, str: Text}


def fk(target: str, **kw):
    return mapped_column(ForeignKey(target), index=True, **kw)


class Id:
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Named:
    """A list entry the admin manages, with a name in each language."""

    name_en: Mapped[str]
    name_am: Mapped[str]
    name_om: Mapped[str]
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    @property
    def names(self) -> dict:
        return {"en": self.name_en, "am": self.name_am, "om": self.name_om}


class Partner(Id, Base):
    __tablename__ = "partners"
    name: Mapped[str]
    code: Mapped[str] = mapped_column(String(32), unique=True)
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class User(Id, Base):
    __tablename__ = "users"
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    role: Mapped[str | None]
    language: Mapped[str | None]
    calendar: Mapped[str] = mapped_column(server_default="international")
    name: Mapped[str | None]
    phone: Mapped[str | None]
    consent_at: Mapped[datetime | None]
    partner_id: Mapped[int | None] = fk("partners.id")


class StaffInvite(Id, Base):
    __tablename__ = "staff_invites"
    token: Mapped[str] = mapped_column(unique=True)
    role: Mapped[str]
    created_by: Mapped[int] = fk("users.id")
    used_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime]


class Area(Id, Named, Base):
    __tablename__ = "areas"


class Subject(Id, Named, Base):
    __tablename__ = "subjects"


class Grade(Id, Named, Base):
    __tablename__ = "grades"
    position: Mapped[int] = mapped_column(unique=True)


class Topic(Id, Named, Base):
    __tablename__ = "topics"
    subject_id: Mapped[int] = fk("subjects.id")
    grade_id: Mapped[int] = fk("grades.id")


class Price(Id, Base):
    """Prices are never edited: a change adds a row, and the newest row applies."""

    __tablename__ = "prices"
    grade_id: Mapped[int] = fk("grades.id")
    subject_id: Mapped[int] = fk("subjects.id")
    amount: Mapped[int] = mapped_column(CheckConstraint("amount > 0"))


class ParentProfile(Base):
    __tablename__ = "parent_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    area_id: Mapped[int] = fk("areas.id")
    address: Mapped[str | None]


class Child(Id, Base):
    __tablename__ = "children"
    parent_id: Mapped[int] = fk("users.id")
    name: Mapped[str]
    grade_id: Mapped[int] = fk("grades.id")


class Tutor(Base):
    __tablename__ = "tutors"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    status: Mapped[str] = mapped_column(server_default="pending", index=True)
    bio: Mapped[str]
    photo: Mapped[str]
    video: Mapped[str | None]
    languages: Mapped[list]
    slots: Mapped[list]
    submitted_at: Mapped[datetime]
    approved_at: Mapped[datetime | None]
    suspended_at: Mapped[datetime | None]
    reason: Mapped[str | None]


class TutorDocument(Id, Base):
    """Telegram keeps the file; only its file_id is stored, and only admins are sent it."""

    __tablename__ = "tutor_documents"
    tutor_id: Mapped[int] = fk("tutors.user_id")
    kind: Mapped[str]
    file_id: Mapped[str]
    file_type: Mapped[str]


class TutorSubject(Base):
    __tablename__ = "tutor_subjects"
    tutor_id: Mapped[int] = mapped_column(ForeignKey("tutors.user_id"), primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), primary_key=True)
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id"), primary_key=True)


class TutorArea(Base):
    __tablename__ = "tutor_areas"
    tutor_id: Mapped[int] = mapped_column(ForeignKey("tutors.user_id"), primary_key=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id"), primary_key=True)


class Request(Id, Base):
    __tablename__ = "requests"
    parent_id: Mapped[int] = fk("users.id")
    child_id: Mapped[int] = fk("children.id")
    subject_id: Mapped[int] = fk("subjects.id")
    grade_id: Mapped[int] = fk("grades.id")
    area_id: Mapped[int] = fk("areas.id")
    language: Mapped[str]
    slots: Mapped[list]
    start_date: Mapped[date] = mapped_column(Date)
    budget: Mapped[int | None]
    notes: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="new", index=True)
    reason: Mapped[str | None]
    __table_args__ = (
        Index(
            "one_open_request_per_child_subject",
            "child_id",
            "subject_id",
            unique=True,
            postgresql_where=text("status NOT IN ('completed', 'cancelled')"),
        ),
    )


class Offer(Id, Base):
    __tablename__ = "offers"
    request_id: Mapped[int] = fk("requests.id")
    tutor_id: Mapped[int] = fk("tutors.user_id")
    status: Mapped[str] = mapped_column(server_default="pending")
    expires_at: Mapped[datetime]
    __table_args__ = (
        Index(
            "one_live_offer_per_request",
            "request_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'accepted')"),
        ),
    )


class Assignment(Id, Base):
    __tablename__ = "assignments"
    request_id: Mapped[int] = fk("requests.id")
    parent_id: Mapped[int] = fk("users.id")
    child_id: Mapped[int] = fk("children.id")
    subject_id: Mapped[int] = fk("subjects.id")
    grade_id: Mapped[int] = fk("grades.id")
    tutor_id: Mapped[int] = fk("tutors.user_id")
    slots: Mapped[list]
    status: Mapped[str] = mapped_column(server_default="awaiting_payment", index=True)
    ended_at: Mapped[datetime | None]
    __table_args__ = (
        Index(
            "one_live_assignment_per_request",
            "request_id",
            unique=True,
            postgresql_where=text("status <> 'ended'"),
        ),
    )


class Invoice(Id, Base):
    """One month of lessons for one assignment, with the price fixed when it was created."""

    __tablename__ = "invoices"
    parent_id: Mapped[int] = fk("users.id")
    assignment_id: Mapped[int] = fk("assignments.id")
    period_start: Mapped[date]
    period_end: Mapped[date]
    due_date: Mapped[date]
    lessons: Mapped[int]
    unit_price: Mapped[int]
    discount: Mapped[int]
    credit: Mapped[int]
    total: Mapped[int] = mapped_column(CheckConstraint("total >= 0"))
    status: Mapped[str] = mapped_column(server_default="unpaid", index=True)
    reminded: Mapped[bool] = mapped_column(server_default=text("false"))
    paid_at: Mapped[datetime | None]
    __table_args__ = (UniqueConstraint("assignment_id", "period_start"),)

    @property
    def net(self) -> int:
        return self.lessons * self.unit_price - self.discount


class Credit(Id, Base):
    """Money owed to a parent. Added when a lesson falls through, taken off the next invoice."""

    __tablename__ = "credits"
    parent_id: Mapped[int] = fk("users.id")
    amount: Mapped[int]
    reason: Mapped[str]
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id"))


class Lesson(Id, Base):
    __tablename__ = "lessons"
    assignment_id: Mapped[int] = fk("assignments.id")
    invoice_id: Mapped[int] = fk("invoices.id")
    tutor_id: Mapped[int] = fk("tutors.user_id")
    parent_id: Mapped[int] = fk("users.id")
    starts_at: Mapped[datetime] = mapped_column(index=True)
    ends_at: Mapped[datetime]
    value: Mapped[int]  # what the parent paid for this lesson
    status: Mapped[str] = mapped_column(server_default="held", index=True)
    form_reminders: Mapped[int] = mapped_column(server_default="0")
    reported_at: Mapped[datetime | None]
    confirmed_at: Mapped[datetime | None]
    confirmed_by: Mapped[str | None]
    __table_args__ = (UniqueConstraint("assignment_id", "starts_at"),)


class LessonReport(Base):
    __tablename__ = "lesson_reports"
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    attendance: Mapped[str]
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"))
    topic_text: Mapped[str | None]
    understanding: Mapped[int | None]
    homework_done: Mapped[str | None]
    homework: Mapped[str | None]
    homework_photo: Mapped[str | None]
    score: Mapped[int | None]
    max_score: Mapped[int | None]
    is_starting: Mapped[bool] = mapped_column(server_default=text("false"))
    comment: Mapped[str | None]


class Goal(Base):
    """What a parent aims for in one subject. Kept per child, so it survives a change of tutor."""

    __tablename__ = "goals"
    child_id: Mapped[int] = mapped_column(ForeignKey("children.id"), primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), primary_key=True)
    target: Mapped[int | None] = mapped_column(CheckConstraint("target BETWEEN 1 AND 100", name="goal_target"))  # percent
    exam_date: Mapped[date | None]


class Rating(Base):
    """A parent's opinion of a tutor. Only staff see it."""

    __tablename__ = "ratings"
    assignment_id: Mapped[int] = mapped_column(ForeignKey("assignments.id"), primary_key=True)
    tutor_id: Mapped[int] = fk("tutors.user_id")
    stars: Mapped[int] = mapped_column(CheckConstraint("stars BETWEEN 1 AND 5", name="rating_stars"))
    text: Mapped[str | None]
    updated_at: Mapped[datetime]


class Complaint(Id, Base):
    __tablename__ = "complaints"
    lesson_id: Mapped[int] = fk("lessons.id")
    parent_id: Mapped[int] = fk("users.id")
    is_safety: Mapped[bool]
    text: Mapped[str]
    resolution: Mapped[str | None]
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None]


class Message(Id, Base):
    """Parent and tutor messages, kept so staff can look into a complaint."""

    __tablename__ = "messages"
    assignment_id: Mapped[int] = fk("assignments.id")
    sender_id: Mapped[int] = fk("users.id")
    text: Mapped[str]


class Question(Id, Base):
    __tablename__ = "questions"
    subject_id: Mapped[int] = fk("subjects.id")
    grade_id: Mapped[int] = fk("grades.id")
    topic: Mapped[dict]
    text: Mapped[dict]
    options: Mapped[dict]
    correct: Mapped[int]
    approved_by: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class CheckResult(Id, Base):
    __tablename__ = "check_results"
    user_id: Mapped[int] = fk("users.id")
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"))
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id"))
    score: Mapped[int]
    total: Mapped[int]
    weak: Mapped[list]


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]


class AuditLog(Id, Base):
    __tablename__ = "audit_log"
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    record: Mapped[str]
    details: Mapped[dict]


class Outbox(Id, Base):
    """Messages to send. Written in the same transaction as the change they announce."""

    __tablename__ = "outbox"
    user_id: Mapped[int] = fk("users.id")
    key: Mapped[str]
    params: Mapped[dict]
    buttons: Mapped[list]
    photo: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(server_default="0")
    done: Mapped[bool] = mapped_column(server_default=text("false"), index=True)


class FsmState(Base):
    """Half-finished forms, so a restart does not lose them."""

    __tablename__ = "fsm_states"
    key: Mapped[str] = mapped_column(primary_key=True)
    state: Mapped[str | None]
    data: Mapped[dict]
