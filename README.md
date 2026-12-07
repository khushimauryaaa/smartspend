# SmartSpend
![CI](https://github.com/khushimauryaaa/smartspend/actions/workflows/ci.yml/badge.svg)


A personal finance tracker with CSV statement import, smart auto-categorization, and spending insights.

**Stack:** React + TypeScript · FastAPI · PostgreSQL · SQLAlchemy 2 + Alembic · scikit-learn · Docker · GitHub Actions

> Status: **Phase 1 complete** (backend foundation, database schema, CI). See the roadmap below.

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Interactive API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/health

Migrations run automatically when the API container starts.

### Run without Docker

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://smartspend:smartspend@localhost:5432/smartspend
alembic upgrade head
uvicorn app.main:app --reload
```

### Run the tests

```bash
cd backend
pytest
```

## Project structure

```
smartspend/
├── backend/
│   ├── app/              # FastAPI application (config, database, models, main)
│   ├── alembic/          # Database migrations
│   └── tests/            # pytest suite
├── docker-compose.yml    # API + PostgreSQL
└── .github/workflows/    # CI: migrations, drift check, tests
```

## Design decisions

- **Money is `Numeric(12, 2)`**, never float, so cents never drift.
- **Duplicate-proof imports:** each imported row gets a `dedup_hash`, with a unique constraint on `(user_id, dedup_hash)`, so re-uploading a statement cannot create duplicates.
- **Data integrity in the database:** CHECK constraints (positive amounts), foreign keys with explicit delete behavior, and per-user uniqueness rules.
- **Migrations are tested:** CI applies them to real PostgreSQL and fails if the models and migrations drift apart (`alembic check`).

## Data model

`users` · `categories` · `transactions` · `budgets` · `import_batches` · `category_rules`

## Roadmap

- [x] **Phase 1:** Foundation (Docker, config, schema, migrations, CI)
- [ ] **Phase 2:** Auth (JWT) + transactions, categories, budgets CRUD
- [ ] **Phase 3:** CSV/statement import with preview and deduplication
- [ ] **Phase 4:** Smart categorization (rules + ML) and insights
- [ ] **Phase 5:** React frontend
- [ ] **Phase 6:** Analytics dashboard
- [ ] **Phase 7:** Deployment, screenshots, demo data
