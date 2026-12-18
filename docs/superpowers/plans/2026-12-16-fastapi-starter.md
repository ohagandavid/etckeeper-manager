# FastAPI Starter Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restructure the bare `python-starter` scaffold into a clean, layered FastAPI application with a working `Item` CRUD slice across routes, business logic, data models, DB access, configuration, and tests.

**Architecture:** A `src/` package with one-way dependency flow (API → services → DB), Pydantic schemas as the API boundary, async SQLAlchemy with PostgreSQL as the production default and SQLite for tests. Services take an `AsyncSession` directly (no repository layer).

**Tech Stack:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x (async), pydantic-settings, uvicorn, httpx, pytest + pytest-asyncio, Ruff, mypy (strict), uv.

**Spec:** `docs/superpowers/specs/2026-12-16-fastapi-starter-design.md`

## Global Constraints

- Python `>=3.12`; uv-managed; `src/` layout; package name `python_starter`.
- Ruff rules `E, F, I, UP, B`; `line-length = 88`; `target-version = "py312"`.
- mypy `strict = true`; checks only `src` (`files = ["src"]`).
- pytest `testpaths = ["tests"]`, `python_files = ["test_*.py"]`, `addopts = "-ra"`, `asyncio_mode = "auto"`.
- FastAPI + Pydantic v2; SQLAlchemy 2.x async; httpx `AsyncClient` + `ASGITransport` for API tests.
- ORM models never cross the API boundary; Pydantic schemas do.
- Business logic has no FastAPI or HTTP imports; DB models have no Pydantic imports.

## Review Focus

The spec is a vision document; these inputs must not break the app even though no single requirement names them:

1. `POST /items` with an empty `name` → 422 (schema `min_length=1`). Test in Task 3.
2. `POST /items` with a negative `price` → 422 (schema `ge=0`). Test in Task 3.
3. `GET /items/{id}` for a non-existent id → 404 (not a 500). Test in Task 5.
4. `GET /items/{id}` with a non-integer id → 422 (FastAPI path validation). Test in Task 5.
5. `GET /items` on an empty table → `[]` (not an error). Test in Task 5.

---

### Task 1: Dependencies and configuration

**Files:**
- Modify: `pyproject.toml`
- Modify: `.gitignore`
- Create: `src/python_starter/core/__init__.py` (empty)
- Create: `src/python_starter/core/config.py`
- Test: `tests/unit/test_config.py`

**Interfaces:**
- Produces: `class Settings(BaseSettings)` with fields `app_name: str = "My Python Application"`, `environment: str = "development"`, `database_url: str = "sqlite+aiosqlite:///./python_starter.db"`; `model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")`.
- Produces: `get_settings() -> Settings` (wrapped in `functools.lru_cache`).

- [ ] **Step 1: Write the failing test**

```python
from python_starter.core.config import Settings, get_settings


def test_settings_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.app_name == "My Python Application"
    assert s.environment == "development"
    assert s.database_url.startswith("sqlite+aiosqlite://")


def test_settings_from_env(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    s = Settings(_env_file=None)
    assert s.database_url == "postgresql+asyncpg://u:p@localhost/db"


def test_get_settings_returns_settings() -> None:
    assert isinstance(get_settings(), Settings)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/unit/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'python_starter.core.config'`

- [ ] **Step 3: Add dependencies and pyproject config**

In `pyproject.toml`, add to `[project].dependencies`: `"pydantic-settings>=2.16.0"`, `"asyncpg>=0.30.0"`, `"aiosqlite>=0.21.0"`. Add to `[dependency-groups].dev`: `"pytest-asyncio>=1.2.0"`. Add `asyncio_mode = "auto"` under `[tool.pytest.ini_options]`. Add `files = ["src"]` under `[tool.mypy]`. Add `.env` to `.gitignore`.

Run: `uv lock && uv sync`

- [ ] **Step 4: Implement `Settings` and `get_settings` in `src/python_starter/core/config.py`**

`Settings(BaseSettings)` from `pydantic_settings`, with `model_config` and the three fields listed above. `get_settings` returns a cached `Settings()`. Create the empty `core/__init__.py`.

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/unit/test_config.py -v`
Expected: PASS (3 tests)

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock .gitignore src/python_starter/core tests/unit/test_config.py
git commit -m "add configuration layer and test dependencies"
```

---

### Task 2: Database layer (base, ORM model, session)

**Files:**
- Create: `src/python_starter/db/__init__.py`
- Create: `src/python_starter/db/base.py`
- Create: `src/python_starter/db/models/__init__.py`
- Create: `src/python_starter/db/models/item.py`
- Create: `src/python_starter/db/session.py`
- Test: `tests/integration/test_db.py`

**Interfaces:**
- Consumes: `Settings.database_url` (Task 1).
- Produces: `class Base(DeclarativeBase)`.
- Produces: `class Item(Base)` with `__tablename__ = "items"`; columns `id: Mapped[int]` (primary key), `name: Mapped[str]` (`String(255)`), `price: Mapped[float]`.
- Produces: `create_engine(database_url: str) -> AsyncEngine`, `create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]` (`expire_on_commit=False`).
- Produces: `async def get_session(request: Request) -> AsyncIterator[AsyncSession]` reading `request.app.state.session_factory`; `SessionDep = Annotated[AsyncSession, Depends(get_session)]`.

- [ ] **Step 1: Write the failing test**

```python
from python_starter.db.base import Base
from python_starter.db.models import Item
from python_starter.db.session import create_engine, create_session_factory


async def test_create_tables_and_roundtrip(tmp_path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = create_session_factory(engine)
    async with factory() as session:
        session.add(Item(name="Widget", price=9.99))
        await session.commit()
    async with factory() as session:
        item = await session.get(Item, 1)
        assert item is not None
        assert item.name == "Widget"
        assert item.price == 9.99
    await engine.dispose()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/integration/test_db.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'python_starter.db'`

- [ ] **Step 3: Implement `base.py`, `models/item.py`, `session.py`**

`Base` subclasses `sqlalchemy.orm.DeclarativeBase`. `Item` uses `sqlalchemy.orm.Mapped`/`mapped_column` and `sqlalchemy.String`. `session.py` imports `AsyncEngine`, `AsyncSession`, `async_sessionmaker`, `create_async_engine` from `sqlalchemy.ext.asyncio`; `Depends`, `Request` from `fastapi`; `Annotated` from `typing`. `create_engine` returns `create_async_engine(database_url)`. `get_session` yields a session from `request.app.state.session_factory`. Create the empty `db/__init__.py` and `db/models/__init__.py` re-exporting `Item`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/integration/test_db.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/python_starter/db tests/integration/test_db.py
git commit -m "add async database layer with Item model"
```

---

### Task 3: Pydantic schemas

**Files:**
- Create: `src/python_starter/schemas/__init__.py`
- Create: `src/python_starter/schemas/item.py`
- Test: `tests/unit/test_schemas.py`

**Interfaces:**
- Produces: `class ItemCreate(BaseModel)` with `name: str = Field(min_length=1, max_length=255)`, `price: float = Field(ge=0)`.
- Produces: `class ItemRead(BaseModel)` with `model_config = ConfigDict(from_attributes=True)`; fields `id: int`, `name: str`, `price: float`.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from pydantic import ValidationError

from python_starter.schemas.item import ItemCreate, ItemRead


def test_item_create_valid() -> None:
    item = ItemCreate(name="Widget", price=9.99)
    assert item.name == "Widget"
    assert item.price == 9.99


def test_item_create_empty_name_rejected() -> None:
    with pytest.raises(ValidationError):
        ItemCreate(name="", price=1.0)


def test_item_create_negative_price_rejected() -> None:
    with pytest.raises(ValidationError):
        ItemCreate(name="Widget", price=-1.0)


def test_item_read_from_orm_attributes() -> None:
    item = ItemRead.model_validate(
        type("Item", (), {"id": 1, "name": "W", "price": 2.5})()
    )
    assert item.id == 1
    assert item.name == "W"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/unit/test_schemas.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'python_starter.schemas'`

- [ ] **Step 3: Implement `schemas/item.py`**

`ItemCreate` and `ItemRead` from `pydantic`, using `Field`, `ConfigDict`, and the exact constraints above. Create the empty `schemas/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/unit/test_schemas.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/python_starter/schemas tests/unit/test_schemas.py
git commit -m "add Pydantic item schemas"
```

---

### Task 4: Item service (business logic)

**Files:**
- Create: `src/python_starter/services/__init__.py`
- Create: `src/python_starter/services/item_service.py`
- Test: `tests/unit/test_item_service.py`

**Interfaces:**
- Consumes: `Item` (Task 2), `ItemCreate`, `ItemRead` (Task 3), `AsyncSession`.
- Produces: `class ItemNotFoundError(Exception)` taking `item_id: int`.
- Produces: `class ItemService` with `__init__(self, session: AsyncSession)`, `async create(self, data: ItemCreate) -> ItemRead`, `async get(self, item_id: int) -> ItemRead` (raises `ItemNotFoundError` when missing), `async list(self) -> list[ItemRead]`.

- [ ] **Step 1: Write the failing test**

```python
import pytest

from python_starter.db.models import Item
from python_starter.schemas.item import ItemCreate
from python_starter.services.item_service import ItemNotFoundError, ItemService


async def test_create_and_get(session) -> None:
    created = await ItemService(session).create(ItemCreate(name="Widget", price=1.5))
    assert created.id == 1
    assert created.name == "Widget"


async def test_get_missing_raises(session) -> None:
    with pytest.raises(ItemNotFoundError):
        await ItemService(session).get(999)


async def test_list_empty_and_populated(session) -> None:
    assert await ItemService(session).list() == []
    session.add(Item(name="A", price=1.0))
    await session.commit()
    assert len(await ItemService(session).list()) == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/unit/test_item_service.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'python_starter.services'`

- [ ] **Step 3: Add the `session` fixture to `tests/conftest.py`**

Create `tests/conftest.py` with a `session` async fixture: build an in-memory SQLite engine (`create_engine("sqlite+aiosqlite:///:memory:", ...)` with `StaticPool`), create tables via `Base.metadata.create_all`, yield an `AsyncSession` from `create_session_factory(engine)`, then dispose the engine.

- [ ] **Step 4: Implement `services/item_service.py`**

`ItemService` holds the session; `create` adds/commits/refreshes and returns `ItemRead.model_validate(item)`; `get` uses `session.get(Item, item_id)` and raises `ItemNotFoundError(item_id)` when `None`; `list` uses `select(Item)` and returns `[ItemRead.model_validate(i) for i in items]`. Create the empty `services/__init__.py`.

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/unit/test_item_service.py -v`
Expected: PASS (3 tests)

- [ ] **Step 6: Commit**

```bash
git add src/python_starter/services tests/unit/test_item_service.py tests/conftest.py
git commit -m "add ItemService business logic"
```

---

### Task 5: API routes and app factory

**Files:**
- Create: `src/python_starter/api/__init__.py`
- Create: `src/python_starter/api/routes/__init__.py`
- Create: `src/python_starter/api/routes/health.py`
- Create: `src/python_starter/api/routes/items.py`
- Create: `src/python_starter/main.py`
- Test: `tests/integration/test_health.py`
- Test: `tests/integration/test_api.py`

**Interfaces:**
- Consumes: `Settings`, `get_settings` (Task 1); `create_engine`, `create_session_factory`, `SessionDep` (Task 2); `ItemCreate`, `ItemRead` (Task 3); `ItemService`, `ItemNotFoundError` (Task 4).
- Produces: `create_app(settings: Settings | None = None) -> FastAPI` that sets `app.state.engine` and `app.state.session_factory` and includes `api_router`.
- Produces: `health.router` (`GET /health` → `{"status": "healthy"}`); `items.router` (`POST /items` → 201 `ItemRead`, `GET /items` → `list[ItemRead]`, `GET /items/{item_id}` → `ItemRead` or 404); `api_router` aggregating both.

- [ ] **Step 1: Write the failing tests**

```python
# tests/integration/test_health.py
async def test_health(client) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "healthy"}
```

```python
# tests/integration/test_api.py
async def test_create_item(client) -> None:
    resp = await client.post("/items", json={"name": "Widget", "price": 9.99})
    assert resp.status_code == 201
    body = resp.json()
    assert body["id"] == 1
    assert body["name"] == "Widget"


async def test_list_items_empty(client) -> None:
    resp = await client.get("/items")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_item_missing_returns_404(client) -> None:
    resp = await client.get("/items/999")
    assert resp.status_code == 404


async def test_get_item_non_integer_id_returns_422(client) -> None:
    resp = await client.get("/items/abc")
    assert resp.status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/integration/test_health.py tests/integration/test_api.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'python_starter.api'`

- [ ] **Step 3: Add `app` and `client` fixtures to `tests/conftest.py`**

`app` fixture: `create_app(Settings(database_url="sqlite+aiosqlite:///:memory:", _env_file=None))`, create tables on `app.state.engine`, yield the app, dispose the engine. `client` fixture: `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")` as an async context manager. Reuse the in-memory `StaticPool` engine approach from Task 3.

- [ ] **Step 4: Implement routes and `create_app`**

`health.py`: `router = APIRouter(tags=["health"])` with `GET /health`. `items.py`: `router = APIRouter(prefix="/items", tags=["items"])`; the three endpoints call `ItemService(session)` and map `ItemNotFoundError` to `HTTPException(404, "Item not found")`. `routes/__init__.py`: `api_router = APIRouter()` including both routers. `main.py`: `create_app` builds the engine/session factory from settings and includes `api_router`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/integration/test_health.py tests/integration/test_api.py -v`
Expected: PASS (5 tests)

- [ ] **Step 6: Commit**

```bash
git add src/python_starter/api src/python_starter/main.py tests/integration tests/conftest.py
git commit -m "add API routes and app factory"
```

---

### Task 6: Entry point, cleanup, and full verification

**Files:**
- Modify: `src/python_starter/__init__.py`
- Delete: `main.py` (root-level, superseded)
- Delete: `tests/test_example.py` (trivial example, superseded)

**Interfaces:**
- Produces: `python_starter.main: main() -> None` runs uvicorn with `uvicorn.run("python_starter.main:create_app", factory=True, host="127.0.0.1", port=8000)`. `__init__.py` re-exports `create_app` and `main` so `[project.scripts]` (`python-starter = "python_starter:main"`) keeps working.

- [ ] **Step 1: Write the failing test**

```python
def test_package_exports() -> None:
    import python_starter

    assert hasattr(python_starter, "create_app")
    assert hasattr(python_starter, "main")
```

Add this to `tests/unit/test_config.py`.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/unit/test_config.py -v`
Expected: FAIL — `AttributeError: module 'python_starter' has no attribute 'create_app'`

- [ ] **Step 3: Implement `main()` and re-export from `__init__.py`**

Add `main()` to `src/python_starter/main.py` as specified above. Change `src/python_starter/__init__.py` to `from .main import create_app, main` with `__all__ = ["create_app", "main"]`. Delete root `main.py` and `tests/test_example.py`.

- [ ] **Step 4: Run the full suite, lint, and typecheck**

Run: `uv run pytest -v` then `uv run ruff check .` then `uv run ruff format --check .` then `uv run mypy`
Expected: pytest all PASS; ruff reports no errors; `ruff format --check` reports no diffs (or format with `ruff format .` then re-check); mypy reports `Success: no issues found`.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "wire entry point and remove superseded scaffold"
```

---

## Self-Review Notes

- Spec coverage: all six concerns map to Tasks 1 (config), 2 (DB access + data models), 3 (data models), 4 (business logic), 5 (API routes), 6 (entry point/tests).
- Review Focus lines 1–2 pinned in Task 3; lines 3–5 pinned in Task 5.
- Type consistency: `SessionDep`, `ItemService`, `ItemRead`, `ItemCreate`, `Settings.database_url` are defined once and referenced identically across tasks.
