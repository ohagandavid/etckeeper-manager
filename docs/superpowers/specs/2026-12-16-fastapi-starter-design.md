# FastAPI Starter Architecture — Design

## Intent & Why

Turn the bare `python-starter` scaffold into a clean, idiomatic Python-first
FastAPI foundation that a new project can copy. It should demonstrate one
working vertical slice across all six concerns (routes, business logic, data
models, DB access, configuration, tests) with correct tooling (Ruff, mypy,
pytest) passing cleanly, so it serves as the reference layout going forward.

## Goals

- A modular `src/` package with the app inside it (single source of truth).
- One thin, working example domain (an "Item" CRUD slice) proving every layer.
- Env-driven configuration via `pydantic-settings`.
- Async SQLAlchemy with PostgreSQL as the production default and SQLite for tests.
- Clean test suite split into unit and integration, runnable with `pytest`.

## Non-goals

- No authentication, authorization, or user management.
- No background jobs, migrations (Alembic), or multi-tenancy.
- No repository layer — services use the async session directly (YAGNI, per AGENTS.md).
- No frontend.

## Anti-goals

- A design that couples business logic to FastAPI or SQLAlchemy imports.
- Exposing SQLAlchemy ORM objects at the API boundary.
- Hardcoded configuration or secrets.

## Constraints

- Python 3.12+ (`requires-python = ">=3.12"`), uv-managed, `src/` layout.
- FastAPI + Pydantic v2; SQLAlchemy 2.x async; httpx for API tests.
- Ruff rules `E, F, I, UP, B`, line-length 88, target py312.
- mypy `strict = true`.
- pytest with `testpaths = ["tests"]`, files `test_*.py`, `addopts = "-ra"`.
- AGENTS.md: PostgreSQL as default relational DB; avoid unnecessary abstractions;
  Pydantic for validation; dependency injection for external services.

## Approaches considered

1. **Flat single-file app** (current) — rejected: no separation, unreusable.
2. **Full hexagonal with repository + unit-of-work + service interfaces** —
   rejected: over-engineered for a starter; AGENTS.md says avoid unnecessary
   abstractions.
3. **Chosen — layered package (API → services → DB) with Pydantic schemas as the
   boundary**, async SQLAlchemy, services taking the session directly. Minimal
   while still separating all six concerns.

## How (as decided)

```
src/python_starter/
├── __init__.py        # re-exports create_app + main
├── main.py            # create_app() factory; run with uvicorn
├── core/
│   └── config.py      # Settings (pydantic-settings): app name, database_url, etc.
├── db/
│   ├── base.py        # DeclarativeBase
│   ├── session.py     # async engine + session factory + get_session dependency
│   └── models/item.py # Item ORM model
├── schemas/item.py    # ItemCreate / ItemRead Pydantic models
├── services/item_service.py  # ItemService — business logic, session injected
└── api/
    └── routes/
        ├── __init__.py # api_router aggregator
        ├── health.py   # /health
        └── items.py    # Item CRUD endpoints
tests/
├── conftest.py        # fixtures: app, async client, test DB (SQLite)
├── unit/
│   ├── test_config.py
│   ├── test_schemas.py
│   └── test_item_service.py
└── integration/
    ├── test_api.py    # httpx AsyncClient against the app
    └── test_health.py
```

Key calls:

- `Settings` (pydantic-settings) reads env vars, optionally `.env` (gitignored);
  holds `app_name`, `database_url` (default `sqlite+aiosqlite://`), etc.
- DB layer builds an async engine from `settings.database_url`; a `get_session`
  async generator dependency yields an `AsyncSession` per request.
- `ItemService` methods take an `AsyncSession`; routes call the service and map
  domain errors to HTTP responses via exception handlers.
- Pydantic schemas are the only thing crossing the API boundary; ORM models stay
  internal and are mapped with `model_validate`.
- `main()` and `[project.scripts]` are unified so `python-starter` and uvicorn
  both serve the same `create_app()` app.

## What's left to the builder

- Exact function/attribute names and signatures (fixed in the plan).
- Error-class naming and message text.
- Test assertions and example item fields (fixed in the plan).

## Dependencies

- Add (direct): `pydantic-settings`, `asyncpg` (PostgreSQL), `aiosqlite` (tests).
- Keep all existing dependencies. Remove none.
