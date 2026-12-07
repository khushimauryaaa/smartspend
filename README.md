# SmartSpend

![CI](https://github.com/khushimauryaaa/smartspend/actions/workflows/ci.yml/badge.svg)

A personal finance tracker with CSV statement import, smart auto-categorization, and spending insights.

**Stack:** React + TypeScript · FastAPI · PostgreSQL · SQLAlchemy 2 + Alembic · scikit-learn · Docker · GitHub Actions

> Status: **Phase 2 complete** (authentication, transactions, categories and budgets API). See the roadmap below.

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Interactive API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/health

Migrations run automatically when the API container starts.

### Try the API

Open http://localhost:8000/docs, then:

1. **POST /auth/register** to create an account (new accounts get default categories).
2. Click **Authorize** (top right) and log in with your email (as the username) and password.
3. Use **POST /transactions** to add an expense and **GET /transactions** to list, filter and search.
4. Use **PUT /budgets** to set a monthly budget and **GET /budgets** to see spent vs. remaining.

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

## API overview

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register` · `POST /auth/login` · `POST /auth/refresh` · `GET /auth/me` |
| Categories | `GET/POST /categories` · `PATCH/DELETE /categories/{id}` |
| Transactions | `GET/POST /transactions` · `GET/PATCH/DELETE /transactions/{id}` (filters: type, category, date range, text search; paginated) |
| Budgets | `PUT /budgets` (create or update) · `GET /budgets?month=` (with spent, remaining and % used) · `DELETE /budgets/{id}` |

## Project structure

```
smartspend/
├── backend/
│   ├── app/
│   │   ├── routers/      # auth, categories, transactions, budgets
│   │   ├── models.py     # SQLAlchemy models
│   │   ├── schemas.py    # request/response validation
│   │   ├── security.py   # password hashing and JWT
│   │   └── deps.py       # current-user dependency
│   ├── alembic/          # Database migrations
│   └── tests/            # pytest suite
├── docker-compose.yml    # API + PostgreSQL
└── .github/workflows/    # CI: migrations, drift check, tests
```

## Design decisions

- **Money is `Numeric(12, 2)`**, never float, so cents never drift. The API returns amounts as exact decimal strings.
- **Passwords are hashed with Argon2**; access and refresh tokens are separate JWTs with a type claim, so a refresh token cannot be used to call the API.
- **Users are isolated:** every query is scoped to the signed-in user, and other users' records return `404`, so their existence is never revealed.
- **Login does not leak which emails exist:** the same error and a dummy hash check are used for unknown emails.
- **Production safety:** with `ENVIRONMENT=production` the API refuses to start with a weak `SECRET_KEY`.
- **Duplicate-proof imports:** each imported row gets a `dedup_hash`, with a unique constraint on `(user_id, dedup_hash)`, so re-uploading a statement cannot create duplicates.
- **Data integrity in the database:** CHECK constraints (positive amounts), foreign keys with explicit delete behavior, and per-user uniqueness rules.
- **Migrations are tested:** CI applies them to real PostgreSQL and fails if the models and migrations drift apart (`alembic check`).

## Data model

`users` · `categories` · `transactions` · `budgets` · `import_batches` · `category_rules`

## Roadmap

- [x] **Phase 1:** Foundation (Docker, config, schema, migrations, CI)
- [x] **Phase 2:** Auth (JWT) + transactions, categories, budgets API
- [ ] **Phase 3:** CSV/statement import with preview and deduplication
- [ ] **Phase 4:** Smart categorization (rules + ML) and insights
- [ ] **Phase 5:** React frontend
- [ ] **Phase 6:** Analytics dashboard
- [ ] **Phase 7:** Deployment, screenshots, demo data
