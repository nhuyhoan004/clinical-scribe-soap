"""Từ điển ICD-10 tra cứu được (BL-023).

Dữ liệu tham chiếu, không phải PHI — mọi tài khoản đã đăng nhập đọc được, kể cả
admin (khác với `get_accessible_note`, nơi admin bị chặn vì đó là bệnh án).
"""

from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.api.deps import CurrentUser
from src.icd.index import ICDCatalogIndex
from src.models.schemas import (
    IcdCatalogBlock,
    IcdCatalogChapter,
    IcdCatalogDetail,
    IcdCatalogNode,
    IcdCatalogSearchResult,
)

router = APIRouter(prefix="/icd", tags=["icd"])


@lru_cache(maxsize=1)
def _catalog_index() -> ICDCatalogIndex:
    return ICDCatalogIndex.ensure()


def get_icd_catalog() -> ICDCatalogIndex:
    """Dependency của FastAPI — test ghi đè bằng `app.dependency_overrides` với
    index dựng từ catalog giả, thay vì mở 15,8k mã thật cho mỗi test."""
    return _catalog_index()


Catalog = Annotated[ICDCatalogIndex, Depends(get_icd_catalog)]


@router.get("/chapters", response_model=list[IcdCatalogChapter])
def read_chapters(user: CurrentUser, catalog: Catalog) -> list[IcdCatalogChapter]:
    return [IcdCatalogChapter.model_validate(row) for row in catalog.chapters()]


@router.get("/tree", response_model=list[IcdCatalogBlock] | list[IcdCatalogNode])
def read_tree(
    user: CurrentUser,
    catalog: Catalog,
    chapter: str | None = None,
    block: str | None = None,
    group: str | None = None,
) -> list[IcdCatalogBlock] | list[IcdCatalogNode]:
    """Nạp con theo đúng một tầng — client tự leo cây bằng cách gọi lại với
    tham số của tầng dưới. Ưu tiên tham số cụ thể nhất khi có nhiều tham số."""
    if group:
        return [IcdCatalogNode.model_validate(record) for record in catalog.codes_in_group(group)]
    if block:
        return [IcdCatalogNode.model_validate(record) for record in catalog.groups_in_block(block)]
    if chapter:
        return [IcdCatalogBlock.model_validate(row) for row in catalog.blocks_in_chapter(chapter)]
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Cần ít nhất một trong các tham số: chapter, block, group",
    )


@router.get("/search", response_model=IcdCatalogSearchResult)
def search_catalog(
    user: CurrentUser,
    catalog: Catalog,
    q: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> IcdCatalogSearchResult:
    records, total = catalog.browse_search(q, limit=limit, offset=offset)
    return IcdCatalogSearchResult(
        items=[IcdCatalogNode.model_validate(record) for record in records],
        total=total,
    )


@router.get("/codes/{code}", response_model=IcdCatalogDetail)
def read_code_detail(code: str, user: CurrentUser, catalog: Catalog) -> IcdCatalogDetail:
    try:
        record = catalog.get(code)
    except KeyError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy mã ICD") from error
    return IcdCatalogDetail.model_validate(record)
