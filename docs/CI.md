# CI

CI runs on Forgejo Actions: `.forgejo/workflows/ci.yml`, on every pull request
and on pushes to `main`.

| Job | What it runs |
|---|---|
| Lint | `ruff check backend` and `ruff format --check backend` |
| Test + migrations | `pytest`, then `alembic upgrade head` → `alembic check` → `downgrade base` → `upgrade head` |

Jobs run on **kbuild** (`runs-on: kbuild`, runner `kbuild-synchresis`), host-mode, no containers.
The test job therefore needs **PostgreSQL and Redis installed on the runner**. A
preflight step fails with a clear error if either is missing. Each run creates
its own databases (`disruptor_test_<run>`, `disruptor_mig_<run>`) owned by a
`disruptor_ci` role, and drops them at the end even if the run failed.

ZFS is never touched in CI: an autouse fixture in `backend/tests/conftest.py`
records `zfs` commands instead of running them. Mark a test `@pytest.mark.zfs`
to opt into the real binary (only on a host that has a scratch pool).

## Running the same checks locally

```bash
docker run -d --rm --name disruptor-pg -e POSTGRES_USER=disruptor_test \
  -e POSTGRES_PASSWORD=disruptor_test -e POSTGRES_DB=disruptor_test \
  -p 127.0.0.1:55432:5432 postgres:16-alpine
docker run -d --rm --name disruptor-redis -p 127.0.0.1:56379:6379 redis:7-alpine

uv venv -p 3.13 .venv && uv pip install -p .venv -r requirements.txt
.venv/bin/ruff check backend && .venv/bin/ruff format --check backend

cd backend
TEST_DATABASE_URL=postgresql+asyncpg://disruptor_test:disruptor_test@127.0.0.1:55432/disruptor_test \
TEST_REDIS_URL=redis://127.0.0.1:56379/1 \
  ../.venv/bin/pytest
```

## Schema changes

Change the models, then generate a migration and commit it alongside them:

```bash
cd backend && ../.venv/bin/alembic revision --autogenerate -m "describe change"
```

CI's `alembic check` fails if the models and migrations disagree.
