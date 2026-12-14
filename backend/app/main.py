from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.routers import auth, budgets, categories, categorization, imports, insights, rules, transactions

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.4.0",
    description="Personal finance tracker with smart categorization and spending insights.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(categories.router)
app.include_router(transactions.router)
app.include_router(budgets.router)
app.include_router(imports.router)
app.include_router(rules.router)
app.include_router(categorization.router)
app.include_router(insights.router)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    """Liveness probe: the API process is up."""
    return {"status": "ok"}


@app.get("/health/db", tags=["health"])
def health_db(db: Session = Depends(get_db)) -> dict[str, str]:
    """Readiness probe: the API can reach the database."""
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "reachable"}
