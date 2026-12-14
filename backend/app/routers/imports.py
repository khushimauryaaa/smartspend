"""Import a bank statement CSV: preview first, then commit. Undo removes a whole import."""

import os
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import importer
from app.categorizer import Categorizer
from app.database import get_db
from app.deps import get_current_user
from app.models import ImportBatch, Transaction, TransactionSource, User
from app.schemas import (
    ColumnMapping,
    ImportBatchOut,
    ImportPreview,
    ImportResult,
    ImportUndoResult,
    PreviewRow,
    RowError,
)

router = APIRouter(prefix="/imports", tags=["imports"])

MAX_ERRORS_SHOWN = 50
SAMPLE_ROWS = 10
HASH_CHUNK = 500


def parse_options(
    date_column: str | None = Form(default=None, description="Header of the date column (auto-detected if blank)"),
    description_column: str | None = Form(default=None),
    amount_column: str | None = Form(default=None, description="Single signed amount column"),
    debit_column: str | None = Form(default=None, description="Money-out column (use with credit_column)"),
    credit_column: str | None = Form(default=None, description="Money-in column"),
    type_column: str | None = Form(default=None, description="Column saying DR/CR for an unsigned amount"),
    date_format: str = Form(default="auto", description="auto, DD/MM/YYYY, MM/DD/YYYY, YYYY-MM-DD, ..."),
    amount_sign: str = Form(default="negative_is_expense", description="negative_is_expense or positive_is_expense"),
) -> importer.ParseOptions:
    """Optional overrides, sent as form fields next to the file. Blank means 'detect it'."""

    def clean(value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    return importer.ParseOptions(
        date_column=clean(date_column),
        description_column=clean(description_column),
        amount_column=clean(amount_column),
        debit_column=clean(debit_column),
        credit_column=clean(credit_column),
        type_column=clean(type_column),
        date_format=clean(date_format) or "auto",
        amount_sign=clean(amount_sign) or "negative_is_expense",
    )


def _load(file: UploadFile, options: importer.ParseOptions) -> tuple[str, importer.ParsedStatement]:
    data = file.file.read(importer.MAX_UPLOAD_BYTES + 1)
    if len(data) > importer.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File is too large. The limit is {importer.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
        )
    filename = os.path.basename((file.filename or "statement.csv").replace("\\", "/"))[:255] or "statement.csv"
    try:
        return filename, importer.parse_statement(data, options)
    except importer.ImportFormatError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def _existing_hashes(db: Session, user: User, hashes: list[str]) -> set[str]:
    found: set[str] = set()
    for start in range(0, len(hashes), HASH_CHUNK):
        chunk = hashes[start : start + HASH_CHUNK]
        found.update(
            db.scalars(
                select(Transaction.dedup_hash).where(Transaction.user_id == user.id, Transaction.dedup_hash.in_(chunk))
            )
        )
    return found


def _errors(parsed: importer.ParsedStatement) -> list[RowError]:
    return [RowError(line=p.line, message=p.message) for p in parsed.problems[:MAX_ERRORS_SHOWN]]


@router.post("/preview", response_model=ImportPreview)
def preview_import(
    file: UploadFile = File(..., description="A bank statement exported as CSV"),
    auto_categorize: bool = Form(default=True, description="Suggest a category for each row"),
    options: importer.ParseOptions = Depends(parse_options),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ImportPreview:
    """Show what an import would do. Nothing is saved."""
    filename, parsed = _load(file, options)
    existing = _existing_hashes(db, user, [r.dedup_hash for r in parsed.rows])

    new_rows = [r for r in parsed.rows if r.dedup_hash not in existing]
    income = sum((r.amount for r in new_rows if r.type.value == "income"), Decimal("0"))
    expense = sum((r.amount for r in new_rows if r.type.value == "expense"), Decimal("0"))
    categorizer = Categorizer.from_db(db, user) if auto_categorize else None

    def suggested(row: importer.ParsedRow) -> str | None:
        suggestion = categorizer.suggest(row.description, row.type) if categorizer else None
        return suggestion.category_name if suggestion else None

    sample = [
        PreviewRow(
            line=r.line, date=r.date, type=r.type, amount=r.amount, description=r.description,
            duplicate=r.dedup_hash in existing, suggested_category=suggested(r),
        )
        for r in parsed.rows[:SAMPLE_ROWS]
    ]  # fmt: skip
    categorizable = sum(1 for r in new_rows if suggested(r) is not None)
    return ImportPreview(
        filename=filename,
        delimiter=parsed.delimiter,
        header_line=parsed.header_line,
        date_format=parsed.date_format,
        mapping=ColumnMapping(**vars(parsed.mapping)),
        rows_total=parsed.rows_total,
        rows_new=len(new_rows),
        rows_duplicate=len(parsed.rows) - len(new_rows),
        rows_invalid=len(parsed.problems),
        rows_categorizable=categorizable,
        new_income_total=income,
        new_expense_total=expense,
        sample=sample,
        errors=_errors(parsed),
        warnings=parsed.warnings,
    )


@router.post("/commit", response_model=ImportResult, status_code=status.HTTP_201_CREATED)
def commit_import(
    response: Response,
    file: UploadFile = File(..., description="The same file and options you previewed"),
    auto_categorize: bool = Form(default=True, description="Give each new row a category automatically"),
    options: importer.ParseOptions = Depends(parse_options),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ImportResult:
    """Import the new rows. Rows already imported before are skipped; invalid rows are reported."""
    filename, parsed = _load(file, options)
    existing = _existing_hashes(db, user, [r.dedup_hash for r in parsed.rows])
    new_rows = [r for r in parsed.rows if r.dedup_hash not in existing]

    result = ImportResult(
        batch_id=None,
        filename=filename,
        rows_total=parsed.rows_total,
        imported=len(new_rows),
        skipped_duplicates=len(parsed.rows) - len(new_rows),
        skipped_invalid=len(parsed.problems),
        categorized=0,
        errors=_errors(parsed),
        warnings=parsed.warnings,
    )
    if not new_rows:
        response.status_code = status.HTTP_200_OK
        return result

    batch = ImportBatch(
        user_id=user.id,
        filename=filename,
        rows_total=parsed.rows_total,
        rows_imported=len(new_rows),
        rows_skipped=parsed.rows_total - len(new_rows),
    )
    db.add(batch)
    db.flush()  # assigns batch.id
    categorizer = Categorizer.from_db(db, user) if auto_categorize else None
    transactions = []
    for row in new_rows:
        suggestion = categorizer.suggest(row.description, row.type) if categorizer else None
        transactions.append(
            Transaction(
                user_id=user.id,
                amount=row.amount,
                type=row.type,
                category_id=suggestion.category_id if suggestion else None,
                description=row.description,
                date=row.date,
                source=TransactionSource.IMPORT,
                import_batch_id=batch.id,
                dedup_hash=row.dedup_hash,
            )
        )
    db.add_all(transactions)
    try:
        db.commit()
    except IntegrityError as exc:
        # Another request imported the same rows at the same moment; the unique index stopped it.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="These rows were just imported. Please retry.") from exc
    result.batch_id = batch.id
    result.categorized = sum(1 for t in transactions if t.category_id is not None)
    return result


@router.get("", response_model=list[ImportBatchOut])
def list_imports(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[ImportBatch]:
    """Your past imports, newest first."""
    stmt = select(ImportBatch).where(ImportBatch.user_id == user.id).order_by(ImportBatch.id.desc())
    return list(db.scalars(stmt))


@router.delete("/{batch_id}", response_model=ImportUndoResult)
def undo_import(
    batch_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> ImportUndoResult:
    """Undo an import: delete every transaction it created. The same file can then be imported again."""
    batch = db.get(ImportBatch, batch_id)
    if batch is None or batch.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Import not found")
    deleted = db.execute(
        delete(Transaction).where(Transaction.user_id == user.id, Transaction.import_batch_id == batch.id)
    ).rowcount
    db.delete(batch)
    db.commit()
    return ImportUndoResult(batch_id=batch_id, deleted=deleted)
