# Home tutoring bot

A Telegram bot that connects parents with checked home tutors. Parents ask for a tutor, a coordinator
assigns one, and parents get an update after every lesson. It speaks Amharic, Afaan Oromo and English.

## What phase 1 does

| Who | Can do |
| --- | --- |
| Parent | Browse first, register, add children, request a tutor, choose or refuse the tutor, see invoices, confirm lessons, report problems |
| Tutor | Apply with documents, answer job offers, see students, send the lesson form |
| Coordinator | Review requests, see suitable tutors, send offers, replace tutors, handle problems |
| Admin | All of that, plus approve tutors, set prices and rules, mark invoices paid, create partner links and QR codes |

Rules worth knowing:

- Parents pay for a calendar month in advance. The first month covers only the lessons left in it.
- The tutor sees the home address only after the parent has confirmed and an admin has marked the invoice paid.
- A lesson counts for tutor pay once the form is sent and the parent confirms, or after 48 hours without an answer.
- A reported problem puts the lesson on hold. A safety concern also suspends the tutor at once.
- The sibling discount goes to every child except the one with the highest weekly price.

## Run it

You need Docker, and a bot token from [@BotFather](https://t.me/BotFather).

1. Copy `.env.example` to `.env`.
2. Fill in `BOT_TOKEN`, a `POSTGRES_PASSWORD`, and your own Telegram ID in `ADMIN_IDS`
   ([@userinfobot](https://t.me/userinfobot) tells you your ID).
3. Start it:

```bash
docker compose up -d --build
```

**Never commit `.env` or post the token anywhere.** If it leaks, send `/revoke` to @BotFather.

## First steps in the bot

1. Send `/start` from the admin account.
2. **Lists → Areas**: add areas as `English | Amharic | Afaan Oromo`, one per line.
3. **Prices**: set a price for each grade and subject. Parents can only request what has a price.
4. **Rules → How to pay**: write your payment instructions. They appear on every invoice.
5. **Staff**: invite coordinators with a one-time link.
6. Optional: add topics under **Lists**, and [level check questions](docs/level-check.md).

## Backups

```bash
docker compose exec -T db pg_dump -U tutoring tutoring | gzip > backup-$(date +%F).sql.gz
```

Run it every day, keep copies on another machine, and test restoring one before launch.

## Develop

Tests erase their database, so they only run on one with `test` in its name.

```bash
pip install -e ".[dev]"
```

```bash
TEST_DATABASE_URL=postgresql+asyncpg://tutoring:tutoring@localhost:5432/tutoring_test pytest -n 4
```

- `app/services` holds the business rules. Every permission is checked there, not only by hiding a button.
- `app/bot` holds the screens. `ctx.py` explains how they are written.
- `app/locales` holds all text. A test fails if a language misses one.
- `app/jobs.py` runs every minute: expired offers, automatic confirmation, reminders and monthly invoices.
- After changing `app/models.py`, run `alembic revision --autogenerate -m "what changed"`.

## Known limits

- Amharic and Afaan Oromo texts are drafts. A fluent speaker must approve them before launch.
- Coordinator and admin screens are in English only.
- Tutor documents stay on Telegram's servers; the database holds only references to them.
- Payments are marked by hand, and tutor pay is worked out from the **Lessons for pay** file.
- Rescheduling, lesson reminders and ratings come in phase 2, the parent dashboard in phase 3, online payment in phase 4.
