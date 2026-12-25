"""Manual import API routes."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from all_togetharr.importer.manual import allowed_roots, import_items, is_allowed, scan
from all_togetharr.importer.probe import probe_file
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session


def get_prober() -> Callable[[Path], object]:
    """Return the default file prober so tests can override it."""
    return probe_file


class ManualImportItem(BaseModel):
    path: str
    title_id: int


class ManualImportBatchBody(BaseModel):
    items: list[ManualImportItem] = Field(min_length=1, max_length=100)


class ManualImportItemResponse(BaseModel):
    path: str
    name: str
    size: int
    parsed_title: str
    parsed_year: int | None
    quality: str
    suggestions: list[dict]
    already_imported: bool


class ManualImportListResponse(BaseModel):
    items: list[ManualImportItemResponse]


class ManualImportResultResponse(BaseModel):
    path: str
    title_id: int
    ok: bool
    error: str | None
    dest: str | None


class ManualImportBatchResponse(BaseModel):
    results: list[ManualImportResultResponse]


router = APIRouter(
    prefix="/api/v1/manual-import",
    tags=["manual-import"],
    dependencies=[Depends(require_role(Role.MANAGER))],
)


@router.get("", response_model=ManualImportListResponse)
def list_manual_import(
    path: Annotated[str, Query(..., description="Directory or file path to scan")],
    db: Annotated[Session, Depends(get_session)],
):
    p = Path(path)
    roots = allowed_roots(db)

    if not is_allowed(p, roots):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path is not inside a root folder or download path",
        )

    if not p.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Path does not exist",
        )

    try:
        items = scan(db, p)
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None

    return ManualImportListResponse(
        items=[ManualImportItemResponse(**i) for i in items]
    )


@router.post("", response_model=ManualImportBatchResponse)
def import_manual_items(
    body: ManualImportBatchBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    prober: Annotated[Callable[[Path], object], Depends(get_prober)],
):
    recycle_dir = request.app.state.settings.config_dir / "recycle"

    items_data = [
        {"path": item.path, "title_id": item.title_id}
        for item in body.items
    ]

    results = import_items(
        db,
        items_data,
        recycle_dir=recycle_dir,
        prober=prober,
    )

    # Commit once at the end (all successful items are already committed
    # via savepoints; this commit finalises the transaction).
    db.commit()

    return ManualImportBatchResponse(
        results=[ManualImportResultResponse(**r) for r in results]
    )
