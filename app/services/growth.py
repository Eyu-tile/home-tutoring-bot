"""Partner links, the sign-up funnel and the free level check."""

import json
import random
import re
import secrets

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import i18n
from app.models import (
    CheckResult,
    Grade,
    Invoice,
    InvoiceStatus,
    Partner,
    Question,
    Request,
    Role,
    Subject,
    User,
)
from app.services.core import AppError, audit, require

CHECK_LENGTH = 8


async def create_partner(s: AsyncSession, actor: User, name: str) -> Partner:
    require(actor, Role.ADMIN)
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:16]
    partner = Partner(name=name, code=f"{slug or 'p'}-{secrets.token_hex(3)}")
    s.add(partner)
    await s.flush()
    audit(s, actor, "partner_created", f"partner:{partner.id}")
    return partner


async def funnel(s: AsyncSession, actor: User, partner_id: int | None = None) -> dict[str, int]:
    """People at each step. Staff and tutors are left out."""
    require(actor, Role.ADMIN)
    who = [User.role.is_(None) | (User.role == Role.PARENT)]
    if partner_id:
        who.append(User.partner_id == partner_id)

    async def count(*joins, extra=()):
        q = select(func.count(distinct(User.id))).where(*who, *extra)
        for table, on in joins:
            q = q.join(table, on)
        return await s.scalar(q)

    return {
        "opened": await count(),
        "checked": await count((CheckResult, CheckResult.user_id == User.id)),
        "registered": await count(extra=[User.role == Role.PARENT]),
        "requested": await count((Request, Request.parent_id == User.id)),
        "paid": await count((Invoice, Invoice.parent_id == User.id), extra=[Invoice.status == InvoiceStatus.PAID, Invoice.total > 0]),
    }


async def import_questions(s: AsyncSession, actor: User, raw: bytes) -> int:
    """Load level check questions from JSON. See docs/level-check.md for the format."""
    require(actor, Role.ADMIN)
    try:
        data = json.loads(raw)
        approved_by = data["approved_by"].strip()
        subjects = {x.name_en.lower(): x.id for x in await s.scalars(select(Subject))}
        grades = {x.position: x.id for x in await s.scalars(select(Grade))}
        rows = []
        for q in data["questions"]:
            sizes = {len(q["options"][lang]) for lang in i18n.LANGUAGES}
            texts = [q[f][lang] for f in ("topic", "text") for lang in i18n.LANGUAGES]
            texts += [o for lang in i18n.LANGUAGES for o in q["options"][lang]]
            if not all(isinstance(x, str) and x.strip() for x in texts):
                raise ValueError("empty text")
            if len(sizes) != 1 or not 2 <= sizes.pop() <= 6 or q["correct"] not in range(len(q["options"]["en"])):
                raise ValueError("bad options")
            rows.append(Question(subject_id=subjects[q["subject"].lower()], grade_id=grades[q["grade"]], topic=q["topic"],
                                 text=q["text"], options=q["options"], correct=q["correct"], approved_by=approved_by))
        if not approved_by or not rows:
            raise ValueError("approved_by and questions are required")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise AppError("staff.error.questions", problem=f"{type(e).__name__}: {e}") from e
    s.add_all(rows)
    audit(s, actor, "questions_imported", approved_by, count=len(rows))
    return len(rows)


async def available_checks(s: AsyncSession) -> list[tuple[Grade, Subject]]:
    """Grade and subject pairs with enough approved questions."""
    rows = await s.execute(
        select(Question.grade_id, Question.subject_id).where(Question.active)
        .group_by(Question.grade_id, Question.subject_id).having(func.count() >= CHECK_LENGTH))
    pairs = [(await s.get(Grade, g), await s.get(Subject, x)) for g, x in rows.all()]
    return sorted(pairs, key=lambda p: (p[0].position, p[1].name_en))


async def pick_questions(s: AsyncSession, grade_id: int, subject_id: int) -> list[int]:
    ids = list(await s.scalars(select(Question.id).where(
        Question.active, Question.grade_id == grade_id, Question.subject_id == subject_id)))
    if len(ids) < CHECK_LENGTH:
        raise AppError("error.not_found")
    return random.sample(ids, CHECK_LENGTH)


async def finish_check(s: AsyncSession, user: User, answers: dict[int, int]) -> tuple[CheckResult, list[dict], list[dict]]:
    """Score the answers. Returns the result with strong and weak topics."""
    questions = [await s.get(Question, q) for q in answers]
    right: dict[str, list[bool]] = {}
    topics = {}
    for q in questions:
        topics[q.topic["en"]] = q.topic
        right.setdefault(q.topic["en"], []).append(answers[q.id] == q.correct)
    weak = [topics[k] for k, v in right.items() if sum(v) * 2 <= len(v)]
    strong = [topics[k] for k, v in right.items() if sum(v) * 2 > len(v)]
    result = CheckResult(user_id=user.id, subject_id=questions[0].subject_id, grade_id=questions[0].grade_id,
                         score=sum(sum(v) for v in right.values()), total=len(questions), weak=weak)
    s.add(result)
    return result, strong, weak
