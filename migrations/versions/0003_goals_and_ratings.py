"""Goals with exam dates, and parent ratings of tutors."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("goals",
        sa.Column("child_id", sa.Integer(), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("target", sa.Integer(), nullable=True),
        sa.Column("exam_date", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(["child_id"], ["children.id"], ),
        sa.ForeignKeyConstraint(["subject_id"], ["subjects.id"], ),
        sa.CheckConstraint("target BETWEEN 1 AND 100", name="goal_target"),
        sa.PrimaryKeyConstraint("child_id", "subject_id")
    )
    op.create_table("ratings",
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("tutor_id", sa.Integer(), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["assignments.id"], ),
        sa.ForeignKeyConstraint(["tutor_id"], ["tutors.user_id"], ),
        sa.CheckConstraint("stars BETWEEN 1 AND 5", name="rating_stars"),
        sa.PrimaryKeyConstraint("assignment_id")
    )
    op.create_index(op.f("ix_ratings_tutor_id"), "ratings", ["tutor_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ratings_tutor_id"), table_name="ratings")
    op.drop_table("ratings")
    op.drop_table("goals")
