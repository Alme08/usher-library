"""Public reference style catalog endpoint (``GET /api/v1/styles``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.application.reader_profile_service import ReaderProfileService
from app.core.config import get_settings
from app.domain.reader_profile import StyleOption

router = APIRouter(prefix="/api/v1/styles", tags=["styles"])

_PUBLIC_CACHE_CONTROL = "public, max-age=300"


class StyleOptionResponse(BaseModel):
    """Serialized active reference style option."""

    id: UUID
    slug: str
    display_name: str
    asset_path: str

    @classmethod
    def from_domain(cls, option: StyleOption) -> StyleOptionResponse:
        return cls(
            id=option.id,
            slug=option.slug,
            display_name=option.display_name,
            asset_path=option.asset_path,
        )


class StyleCatalogResponse(BaseModel):
    """Grouped active reference styles offered to readers."""

    handwriting_fonts: list[StyleOptionResponse]
    ink_styles: list[StyleOptionResponse]
    paper_textures: list[StyleOptionResponse]


def get_public_read_cache(request: Request) -> Any:
    """Resolve or lazily initialize the shared fail-open ``RedisPublicReadCache``."""
    cache = getattr(request.app.state, "public_cache", None)
    if cache is None:
        from app.infrastructure.public_cache import RedisPublicReadCache

        settings = get_settings()
        cache = RedisPublicReadCache(
            redis_url=settings.redis_url,
            styles_ttl_seconds=settings.styles_cache_ttl_seconds,
            profile_ttl_seconds=settings.public_profile_cache_ttl_seconds,
            annotations_ttl_seconds=settings.annotations_cache_ttl_seconds,
            timeout_seconds=settings.probe_timeout_seconds,
        )
        request.app.state.public_cache = cache
    return cache


def get_reader_profile_service(request: Request) -> ReaderProfileService:
    """Resolve or lazily initialize ``ReaderProfileService`` on ``app.state``."""
    service: ReaderProfileService | None = getattr(
        request.app.state,
        "reader_profile_service",
        None,
    )
    if service is None:
        from app.infrastructure.database import create_async_db_engine
        from app.infrastructure.profile_repository import PostgresProfileRepository

        settings = get_settings()
        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            engine = create_async_db_engine(settings.database_url)
            request.app.state.db_engine = engine

        service = ReaderProfileService(
            repository=PostgresProfileRepository(engine),
            cache=get_public_read_cache(request),
        )
        request.app.state.reader_profile_service = service
    return service


ReaderProfileServiceDep = Annotated[
    ReaderProfileService,
    Depends(get_reader_profile_service),
]


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    for raw_tag in if_none_match.split(","):
        candidate = raw_tag.strip()
        if candidate == "*" or candidate == etag or candidate == f"W/{etag}":
            return True
    return False


@router.get("", response_model=StyleCatalogResponse)
async def list_styles(
    service: ReaderProfileServiceDep,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> Response:
    """Return active handwriting fonts, ink styles, and paper textures with ETag support."""
    catalog, etag = await service.list_active_styles()
    headers = {"ETag": etag, "Cache-Control": _PUBLIC_CACHE_CONTROL}
    if _etag_matches(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    payload = StyleCatalogResponse(
        handwriting_fonts=[
            StyleOptionResponse.from_domain(item) for item in catalog.handwriting_fonts
        ],
        ink_styles=[StyleOptionResponse.from_domain(item) for item in catalog.ink_styles],
        paper_textures=[StyleOptionResponse.from_domain(item) for item in catalog.paper_textures],
    )
    return JSONResponse(content=payload.model_dump(mode="json"), headers=headers)
