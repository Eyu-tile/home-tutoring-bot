"""Starting grades and subjects. Areas and prices are entered by the admin in the bot."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SUBJECTS = [
    ("Mathematics", "ሒሳብ", "Herrega"),
    ("English", "እንግሊዝኛ", "Afaan Ingiliffaa"),
    ("Amharic", "አማርኛ", "Afaan Amaaraa"),
    ("Afaan Oromo", "አፋን ኦሮሞ", "Afaan Oromoo"),
    ("General Science", "አጠቃላይ ሳይንስ", "Saayinsii Waliigalaa"),
    ("Physics", "ፊዚክስ", "Fiiziksii"),
    ("Chemistry", "ኬሚስትሪ", "Keemistirii"),
    ("Biology", "ባዮሎጂ", "Baayoloojii"),
]


def upgrade() -> None:
    def names():
        return [sa.column(f"name_{lang}", sa.Text) for lang in ("en", "am", "om")]

    op.bulk_insert(sa.table("grades", *names(), sa.column("position", sa.Integer)), [
        {"name_en": f"Grade {n}", "name_am": f"{n}ኛ ክፍል", "name_om": f"Kutaa {n}", "position": n} for n in range(1, 13)])
    op.bulk_insert(sa.table("subjects", *names()), [
        {"name_en": en, "name_am": am, "name_om": om} for en, am, om in SUBJECTS])


def downgrade() -> None:
    op.execute("DELETE FROM subjects")
    op.execute("DELETE FROM grades")
