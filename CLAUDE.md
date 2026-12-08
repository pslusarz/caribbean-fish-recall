# Caribbean Fish Recall

A spaced-repetition trainer for identifying 72 Caribbean reef fish species (grows over
time as gaps against REEF.org's gallery get found and filled -- check `SELECT COUNT(*)
FROM species` for the current count rather than trusting this number). Originally
built as a lustereczko/Cowork prototype (Python "custom tools" + a single HTML/JS blob,
SQLite only, photos as base64 data URIs); migrated to a standalone FastAPI + FastHTML app
intended for Railway deployment. See `planning/LUSTERECZKO-TO-RAILWAY-MIGRATION-GUIDE.md`
for the generalized version of that migration process, and
`planning/CURRENT-EPIC-LUSTERECZKO-MIGRATION-IN-PROGRESS.md` for the full history of how
this codebase got here (useful if something looks like it was done a certain way for a
non-obvious reason).

## Architecture

Two frameworks, each doing the job it's best at:

- **FastAPI** (`app/implementation/api.py`) serves the JSON API — the direct replacement
  for the old lustereczko custom tools (`srs_init_db`, `srs_lesson`).
- **FastHTML** (`app/implementation/main.py`) serves the page shell (`app/implementation/components/index_page.py`,
  a single-page vanilla-JS app embedded as a string) and static assets (`public/photos/*.jpg`
  via `static_path="public"`).

FastHTML's app is Starlette-based, same as FastAPI, so the API is mounted directly:
`app.mount("/api", api)`. The frontend calls `/api/*` via plain `fetch()` (see `fetchApi()`
in `index_page.py`) — no separate build step, no JS framework.

**Storage** (`app/implementation/stores/srs_store.py`): SQLAlchemy Core, not the ORM — every
query in `srs_engine.py` is raw `text()` SQL with named params and standard `ON CONFLICT`
upsert syntax, which SQLite (3.24+) and Postgres both support identically, so there's no
dialect branching anywhere except the two spots that genuinely need it (`RETURNING id` on
insert, and `postgres://` → `postgresql+psycopg://` URL rewriting). Local dev defaults to
SQLite; set `DATABASE_URL` (Railway provides this via the Postgres plugin) to target Postgres.

**Engine** (`app/implementation/srs_engine.py`): all business logic — Levenshtein spelling
grading, confusion-weighted multiple-choice distractors, spaced-repetition scheduling,
lesson composition, promotion/demotion/mastery. Pure functions of `(store, user_id, ...)` in
→ dict out; no FastAPI/HTTP concerns leak in here.

## Schema

Seven tables. The key design split: **`species` is global, `progress` is per-user.**

- `species` — static fish facts shared by everyone (name, scientific_name, size, features,
  photo_file, mnemonic). Seeded once from `app/implementation/seed_data/seed.json`.
- `progress` — everything SRS-related (level, streaks, seen/correct/wrong counts,
  next_due_at, mastered), composite PK `(user_id, fish_id)`. A user gets a zeroed row per
  species the moment they're first seen (see `ensure_user()` below) — don't assume a
  `progress` row needs to be created lazily elsewhere; every route can assume it already
  exists for any `(user_id, fish_id)` pair.
- `users` — `id` (the cookie value, a plain uuid4 hex string), `email` (nullable, unused —
  reserved for a future "send me a login link" flow), `created_at`, `last_login_at`,
  `lessons_completed`.
- `lessons` / `lesson_items` — one row per lesson attempt / per question within it.
  `lessons.user_id` scopes ownership.
- `rank_history` — score snapshots over time, also `user_id`-scoped.
- `confusion`, `photos` — **intentionally stay global**, not per-user. `confusion` is a
  seeded "these species look alike" signal (used to pick MC distractors) that also gets
  incremented whenever *any* user answers wrong and matches another fish — meaning one
  user's mistakes currently nudge distractor selection for everyone. That's a known,
  deliberate simplification, not an oversight — flagged as worth revisiting if it ever
  matters, but nobody has asked for per-user confusion tracking.

There is also a pre-multi-user `data/srs.db` (SQLite only, not part of the schema above) —
see the "Legacy single-user database" section in the handoff doc under `planning/` for
what that is and why it's still around.

## Fish groups

Every fish belongs to one group (Angelfish, Grunts, Groupers and seabasses, ...): 15
family-level types plus two leftover bins ("Other silvery fish", "One of a kind"). Each
group has a symbol, a color, a `kind` (`family` / `relatives` / `look-alikes` / `mixed bag`)
and a short text on why those fish belong together. The vocabulary follows what divers and
fish counters use (REEF's family labels, AGRRA's key fish list).

- Data: `app/implementation/seed_data/groups.json` (`groups`, `fish_groups` fish id -> group
  id, `fish_family` for fish in the two mixed-bag groups). It is **static reference data
  served from memory, not a database table** -- on purpose, so it needs no schema migration.
- Server: `app/implementation/groups.py` builds the payload; `GET /api/groups` serves it and
  deliberately skips `get_user_id` (no cookie, no user row).
- UI: `renderGroup(slotId, fishId)` in `index_page.py` draws a button (symbol, name, caret)
  that expands to the group text and the other members. It appears on intro cards, in Browse
  and in answer feedback, and **never on a question screen**, where it would give away part
  of the answer.
- A species added to `seed.json` must also be added to `fish_groups` (and to `fish_family`
  if it lands in a mixed-bag group); `app/tests/test_groups.py` fails otherwise.
- The group texts were written from general fish biology and have not been checked against a
  reference yet.

## Identity model

No accounts, no passwords. `api.py`'s `get_user_id(request, response)` dependency reads a
`fr_uid` cookie; if absent, assigns a random `uuid4().hex`, sets it as an httponly,
`samesite=lax` cookie (~5 year max-age), and calls `store.ensure_user(uid)`. Every route
depends on this. `ensure_user()` is idempotent: on an existing user it just bumps
`last_login_at`; on a brand-new user it also backfills a zeroed `progress` row per species
and logs an initial `rank_history` point.

This is a deliberate low-friction tradeoff: the cookie *is* the account, nothing is signed,
copying someone's cookie value lets you act as them. Acceptable for a personal trainer app
right now. `users.email`/`last_login_at` exist so a real "send yourself a login link, tie it
to this uuid" flow can be added later without another schema migration.

**Ownership checks matter.** `lesson_id` and `item_id` are plain incrementing integers.
`next_item()` and `submit()` both verify the requested lesson/item actually belongs to the
calling `user_id` (via a JOIN against `lessons`) before doing anything with it — never trust
a caller-supplied id alone. This was a real bug caught by the isolation tests (see below):
`start()`'s "abandon my other active lesson" cleanup was originally unscoped and would have
abandoned *every* user's active lesson every time anyone started a new one.

## SRS mechanics (the part that's easy to misremember)

Level ladder 0-4 per fish, per user. `X = 2` (in `srs_engine.py`) is the promotion/demotion
threshold: it takes **two consecutive correct answers** to climb a level, not one, and two
consecutive wrong answers to drop one.

A brand-new fish's first lesson touch is an **intro card** (`level_at_plan=0`, shown once,
doesn't affect level/streak — `is_intro` skips the whole stats-update branch except
`seen_count`). 4-8 items later in the *same* lesson, a **reinforce clone** appears
(`level_at_plan=1`, `is_reinforce=1`) — this is the fish's first real quiz. Answering it
correctly sets `streak_success=1`, which is *below* the promotion threshold, so `level`
stays 0. The second correct answer needed to actually promote has to come from a separate
encounter, scheduled via `next_due_at = now + REVIEW_GAP[1]` (15 minutes) — meaning **a
single lesson, no matter how perfectly answered, cannot move a fish off level 0**, and
therefore can't move the `score`/`mastered` stats either (those are computed from `level`,
not from accuracy). This is expected behavior, confirmed against real data, not a bug — see
the handoff doc for the conversation where this came up. It's also a UX rough edge worth
remembering: a flawless first lesson currently shows "0% rank" with no more encouraging
signal above the fold.

Lesson composition targets `TARGET_RATE = 0.70`: given the blended accuracy of everything
currently due for review, it picks a mix of new-vs-review items sized to land around a 70%
hit rate. `REVIEW_GAP` (short-term, minutes-to-hours, cram-friendly) governs when a card
resurfaces within lesson content; `DECAY_GAP` (day-scale) governs long-term forgetting —
`_decay_pass()`, run at the top of both `start()` and `stats()`, drops a fish one level per
full decay window of elapsed time (L4 away 3.5 days → L3; 5+ days → L2). It's idempotent:
each consumed window advances `last_reviewed_at` (so that column is really "decay clock
anchor", reset to now by a real review), and repeated calls never decay further than
elapsed time warrants — it used to drop a level per *call*, cascading overdue fish to 0
after a few page loads. Each pass that drops anything logs a `pre_decay` + `decay`
`rank_history` pair at the same ts; `_welcome()` sums those pairs since the user's last
lesson to tell them exactly how much they lost while away (the lesson-start screen).

Missed items get a same-lesson "encore" retry batch once the main queue is exhausted
(`is_retry=1`) — these update `lesson_items.status` but deliberately don't touch
`lessons.correct_count`/`wrong_count` or the fish's `progress` row (see the `if not is_retry`
guard throughout `submit()`). Don't "fix" this without checking `test_missed_item_gets_a_same_lesson_retry_that_does_not_affect_lesson_tally`
first — it's intentional, not an oversight.

## Known footguns (learned the hard way this project)

- **`Column(..., default=0)` is a client-side, Core-insert-time default — it is NOT a DDL
  default.** It silently does nothing against this codebase's raw `text()` INSERTs (which
  only ever list the columns they care about). Use `server_default=text("0")` instead for
  any column that should genuinely start at zero/empty regardless of which columns an
  INSERT statement lists. This bit us twice: `fish`/`lessons` columns landing as `NULL`
  instead of `0` (so `NULL + 1` stayed `NULL` forever), and `mastered_at` never actually
  being written by `submit()` despite `mastered_now` being reported correctly.
- **SQLite's `ON CONFLICT` upsert clause only follows `INSERT ... VALUES`, not
  `INSERT ... SELECT`.** `INSERT INTO progress (user_id, fish_id) SELECT :uid, id FROM
  species ON CONFLICT ... DO NOTHING` throws `near "DO": syntax error`. Loop VALUES-based
  upserts instead (see `ensure_user()`) — it's a one-time cost per new user, doesn't matter
  performance-wise.
- **`metadata.create_all()` does not migrate schemas.** It only creates tables that don't
  already exist; it will never `ALTER TABLE` to add a column to a table that predates a
  schema change. This is why the local SQLite filename is `srs2.db`, not `srs.db` — adding
  `user_id` to `lessons`/`rank_history` while a pre-existing `data/srs.db` still had those
  tables (without the column) meant every request crashed with `table lessons has no column
  named user_id`. Renaming instead of deleting/migrating both fixed it immediately and kept
  the old single-user data intact for a possible future migration. **Before this app has real
  Postgres data anyone cares about, replace this create-all-only approach with a real
  migration tool (Alembic is the standard choice) — don't keep solving schema changes by
  renaming the database file once it matters.**
- **Plain `python scripts/foo.py` puts `scripts/` on `sys.path`, not the project root** —
  `from app...` imports fail with `ModuleNotFoundError: No module named 'app'` unless the
  script explicitly does `sys.path.insert(0, str(Path(__file__).resolve().parent.parent))`
  (see the top of `reset_db.py`/`verify_db_content.py`). `start_local.sh`'s `uvicorn`
  invocation doesn't hit this because `python -m uvicorn ...` puts the *cwd* on `sys.path`,
  which plain script invocation doesn't do. Any new one-off script under `scripts/` needs
  this same bootstrap if it imports from `app`.

## Dev workflow

```bash
uv sync
./scripts/start_local.sh          # port 5002, hot-reload, kills any previous instance
uv run python scripts/reset_db.py # wipes everyone's progress + reseeds species/photos/confusion
uv run python scripts/verify_db_content.py  # quick read-only sanity check of whatever DB is active
uv run pytest app/tests/          # full test suite
uv run python scripts/smoke_test.py  # plays 7 lessons over HTTP against a LOCAL server
```

## Upgrading dependencies

`uv lock --upgrade && uv sync`, then all three checks -- the unit tests only cover SQLite,
and production is Postgres:

1. `uv run pytest app/tests/`
2. `./scripts/start_local.sh`, then `uv run python scripts/smoke_test.py` (SQLite).
3. The same smoke test against a throwaway Postgres: `initdb` a temp cluster (Homebrew
   Postgres needs `LC_ALL=en_US.UTF-8` or it dies with "postmaster became multithreaded"),
   start it on a spare port, run uvicorn on another port with `DATABASE_URL` pointing at it,
   and pass that URL to the smoke test. Stop and delete the cluster afterwards.

Then look at the page head (`curl -s localhost:5002 | head -20`): FastHTML injects its own
default scripts and stylesheet, and an upgrade can change them. `main.py` pins the official
Pico stylesheet by hand for that reason (the 2026-12 upgrade to FastHTML 0.15 would
otherwise have swapped it for a fork, and it also moved the bundled htmx from 2 to 4; the
app itself uses no htmx).

`start_local.sh` kills leftovers two ways: first by the recorded `data/server.pid` (and any
child processes of it — `uvicorn --reload` forks a child to actually serve, and the pid file
holds the *parent* reloader's pid), then by whatever's still bound to port 5002 as a
catch-all. Logs land in `data/app.log` (rotated to `.old` on each restart).

## Testing conventions

`app/tests/conftest.py` fixtures: `store` (a temp-file SQLite `SrsStore` per test, seeded
from the real `seed_data/`, via pytest's `tmp_path` — **never** `data/srs.db` or
`data/srs2.db`), `user_id`/`client` (a known user_id pre-seeded into the TestClient's cookie
jar via `store.ensure_user()`, so direct-DB "rig this precondition" helpers know which
user_id to target), and `second_user_id`/`second_client` (a second identity against the same
`store`, for isolation tests).

`create_api(store)` in `api.py` is the factory that makes this possible — it builds a fresh
FastAPI app bound to whatever store you pass it, independent of the module-level `api`
object (which is bound to the real local/production store and is what `main.py` imports).
Tests should always go through `create_api()` + a temp store, never import the module-level
`api`/`store`/`engine` directly.

When adding engine logic, prefer testing it through the HTTP layer (`TestClient` +
`create_api(store)`) over calling `SrsEngine` methods directly — the existing suite rigs
preconditions via direct DB writes (`_set_progress`/`_rig_lesson_item` in `test_lessons.py`)
specifically so assertions can still go through the real API and catch response-shape /
HTTP-layer bugs, not just engine-internals bugs.

## Deployment target

Railway, via Nixpacks (`nixpacks.toml`) + `Procfile`, mirroring the sibling `barobeaver`
project's setup. **Production only:** pushing `main` auto-deploys production. The staging
environment was spun down on 2026-10-30 to cut cost (nothing deleted, data kept) — the
`railway-deployment` skill has the exact state and the steps to bring it back.
