"""Offline unit and API tests for fail-open Redis public read cache and invalidation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.annotations import get_annotation_service
from app.api.auth import get_auth_service, get_auth_settings
from app.api.comments import get_comment_service
from app.api.styles import get_reader_profile_service
from app.application.annotation_service import AnnotationService, AnnotationWithOwner
from app.application.auth_service import AuthService
from app.application.comment_service import CommentService, CommentWithOwner
from app.application.reader_profile_service import (
    ReaderProfileService,
    StyleSeedSummary,
    _UnsetType,
)
from app.core.config import Settings
from app.domain.annotations import AnnotationAuthor, AnnotationKind, AnnotationRecord
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    UserRole,
    UserStatus,
)
from app.domain.comments import CommentAuthor, CommentItem, RawCommentRow
from app.domain.reader_profile import (
    PublicReaderProfile,
    ReaderProfile,
    StyleCatalog,
    StyleOption,
)
from app.infrastructure.public_cache import RedisPublicReadCache
from app.main import create_app


class _FakeAsyncRedis:
    """Minimal async Redis double supporting get/set/delete/incr and fault injection."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise ConnectionError("redis unreachable")
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:  # noqa: ARG002
        if self.fail:
            raise ConnectionError("redis unreachable")
        self.store[key] = value
        return True

    async def delete(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("redis unreachable")
        return 1 if self.store.pop(key, None) is not None else 0

    async def incr(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("redis unreachable")
        nxt = int(self.store.get(key, "0")) + 1
        self.store[key] = str(nxt)
        return nxt

    async def aclose(self) -> None:
        return None


def _style(slug: str) -> StyleOption:
    return StyleOption(
        id=uuid4(),
        slug=slug,
        display_name=slug.replace("-", " ").title(),
        asset_path=f"/styles/{slug}",
    )


@pytest.mark.asyncio
async def test_redis_public_read_cache_roundtrip_generation_invalidation_and_fail_open() -> None:
    fake_redis = _FakeAsyncRedis()
    cache = RedisPublicReadCache(redis_url="redis://unused:6379/0")
    cache._client = fake_redis  # noqa: SLF001 - inject test double

    catalog = StyleCatalog(
        handwriting_fonts=(_style("editorial-italic"),),
        ink_styles=(_style("iron-gall"),),
        paper_textures=(_style("warm-rag"),),
    )
    assert await cache.get_styles() is None
    await cache.set_styles(catalog)
    assert await cache.get_styles() == catalog

    profile = PublicReaderProfile(
        username="roderick",
        display_name="Roderick Usher",
        handwriting_font=catalog.handwriting_fonts[0],
        ink_style=catalog.ink_styles[0],
        paper_texture=catalog.paper_textures[0],
    )
    await cache.set_public_profile(profile)
    assert await cache.get_public_profile("RODERICK") == profile
    await cache.invalidate_public_profile("roderick")
    assert await cache.get_public_profile("roderick") is None

    now = datetime(2026, 12, 22, 11, 0, tzinfo=UTC)
    ann = AnnotationRecord(
        id=uuid4(),
        paragraph_id=uuid4(),
        start_offset=0,
        end_offset=6,
        selected_text="During",
        kind="note",
        body="Opening gloom.",
        created_at=now,
        updated_at=now,
        author=AnnotationAuthor(
            username="roderick",
            display_name="Roderick Usher",
            handwriting_font=catalog.handwriting_fonts[0],
            ink_style=catalog.ink_styles[0],
        ),
        comment_count=2,
    )
    await cache.set_chapter_annotations("the-fall-of-the-house-of-usher", 1, [ann])
    assert await cache.get_chapter_annotations("the-fall-of-the-house-of-usher", 1) == [ann]

    # O(1) generation bump bypasses stale cached chapter annotations immediately.
    await cache.invalidate_chapter_annotations()
    assert await cache.get_chapter_annotations("the-fall-of-the-house-of-usher", 1) is None

    # Corrupt JSON payload is treated as a safe miss.
    fake_redis.store["usher:cache:v1:styles:active"] = "{not-valid-json"
    assert await cache.get_styles() is None

    # Connection failures fail open without raising.
    fake_redis.fail = True
    assert await cache.get_styles() is None
    assert await cache.get_public_profile("roderick") is None
    assert await cache.get_chapter_annotations("the-fall-of-the-house-of-usher", 1) is None
    await cache.set_styles(catalog)
    await cache.invalidate_public_profile("roderick")
    await cache.invalidate_chapter_annotations()


@dataclass
class _UserRow:
    id: UUID
    username: str
    display_name: str
    role: UserRole = "READER"
    status: UserStatus = "active"


class _CountingCache:
    """In-memory implementation of all public cache ports with optional fault injection."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.styles: StyleCatalog | None = None
        self.profiles: dict[str, PublicReaderProfile] = {}
        self.annotations_gen: int = 0
        self.annotations: dict[tuple[int, str, int], list[AnnotationRecord]] = {}
        self.invalidated_profiles: list[str] = []

    def _check(self) -> None:
        if self.fail:
            raise RuntimeError("cache outage")

    async def get_styles(self) -> StyleCatalog | None:
        self._check()
        return self.styles

    async def set_styles(self, catalog: StyleCatalog) -> None:
        self._check()
        self.styles = catalog

    async def get_public_profile(self, username: str) -> PublicReaderProfile | None:
        self._check()
        return self.profiles.get(username)

    async def set_public_profile(self, profile: PublicReaderProfile) -> None:
        self._check()
        self.profiles[profile.username] = profile

    async def invalidate_public_profile(self, username: str) -> None:
        self._check()
        self.invalidated_profiles.append(username)
        self.profiles.pop(username, None)

    async def get_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
    ) -> list[AnnotationRecord] | None:
        self._check()
        return self.annotations.get((self.annotations_gen, slug, chapter_number))

    async def set_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
        records: Sequence[AnnotationRecord],
    ) -> None:
        self._check()
        self.annotations[(self.annotations_gen, slug, chapter_number)] = list(records)

    async def invalidate_chapter_annotations(self) -> None:
        self._check()
        self.annotations_gen += 1


class _MemoryProfileRepo:
    def __init__(self, catalog: StyleCatalog) -> None:
        self.catalog = catalog
        self.users: dict[UUID, _UserRow] = {}
        self.styles_reads = 0
        self.public_profile_reads = 0
        self.private_profile_reads = 0

    async def seed_canonical_styles(self, _seeds: Any) -> StyleSeedSummary:
        return StyleSeedSummary(1, 1, 1)

    async def list_active_styles(self) -> StyleCatalog:
        self.styles_reads += 1
        return self.catalog

    async def get_reader_profile(self, user_id: UUID) -> ReaderProfile | None:
        self.private_profile_reads += 1
        u = self.users.get(user_id)
        if u is None:
            return None
        now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
        return ReaderProfile(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,
            status=u.status,
            handwriting_font=None,
            ink_style=None,
            paper_texture=None,
            created_at=now,
            updated_at=now,
        )

    async def get_public_profile_by_username(self, username: str) -> PublicReaderProfile | None:
        self.public_profile_reads += 1
        for u in self.users.values():
            if u.username == username and u.status == "active":
                return PublicReaderProfile(
                    username=u.username,
                    display_name=u.display_name,
                    handwriting_font=None,
                    ink_style=None,
                    paper_texture=None,
                )
        return None

    async def update_reader_profile(
        self,
        user_id: UUID,
        *,
        username: str | _UnsetType,
        display_name: str | _UnsetType,
        handwriting_font_id: UUID | None | _UnsetType,  # noqa: ARG002
        ink_style_id: UUID | None | _UnsetType,  # noqa: ARG002
        paper_texture_id: UUID | None | _UnsetType,  # noqa: ARG002
        updated_at: datetime,
    ) -> ReaderProfile | None:
        u = self.users.get(user_id)
        if u is None:
            return None
        if not isinstance(username, _UnsetType):
            u.username = username
        if not isinstance(display_name, _UnsetType):
            u.display_name = display_name
        return ReaderProfile(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,
            status=u.status,
            handwriting_font=None,
            ink_style=None,
            paper_texture=None,
            created_at=updated_at,
            updated_at=updated_at,
        )

    async def record_audit_event(self, **_kwargs: Any) -> None:
        return None


class _MemoryAnnotationsAndCommentsRepo:
    def __init__(self, users: dict[UUID, _UserRow], paragraph_id: UUID) -> None:
        self.users = users
        self.paragraph_id = paragraph_id
        self.paragraph_text = "During the whole of a dull, dark, and soundless day."
        self.annotations: dict[UUID, tuple[AnnotationRecord, UUID]] = {}
        self.comments: dict[UUID, tuple[CommentItem, UUID]] = {}
        self.list_reads = 0

    def _ann_author(self, user_id: UUID) -> AnnotationAuthor:
        u = self.users[user_id]
        return AnnotationAuthor(
            username=u.username,
            display_name=u.display_name,
            handwriting_font=None,
            ink_style=None,
        )

    async def list_chapter_annotations(
        self,
        *,
        slug: str,  # noqa: ARG002
        chapter_number: int,  # noqa: ARG002
        paragraph_id: UUID | None = None,
        limit: int = 500,
    ) -> list[AnnotationRecord]:
        self.list_reads += 1
        items: list[AnnotationRecord] = []
        for rec, uid in self.annotations.values():
            if paragraph_id is not None and rec.paragraph_id != paragraph_id:
                continue
            comment_count = sum(1 for c, _ in self.comments.values() if c.annotation_id == rec.id)
            items.append(
                AnnotationRecord(
                    id=rec.id,
                    paragraph_id=rec.paragraph_id,
                    start_offset=rec.start_offset,
                    end_offset=rec.end_offset,
                    selected_text=rec.selected_text,
                    kind=rec.kind,
                    body=rec.body,
                    created_at=rec.created_at,
                    updated_at=rec.updated_at,
                    author=self._ann_author(uid),
                    comment_count=comment_count,
                )
            )
        return items[:limit]

    async def get_published_paragraph_text(self, paragraph_id: UUID) -> str | None:
        return self.paragraph_text if paragraph_id == self.paragraph_id else None

    async def create_annotation(
        self,
        *,
        paragraph_id: UUID,
        user_id: UUID,
        start_offset: int,
        end_offset: int,
        selected_text: str,
        kind: AnnotationKind,
        body: str | None,
        now: datetime,
    ) -> AnnotationRecord:
        rec = AnnotationRecord(
            id=uuid4(),
            paragraph_id=paragraph_id,
            start_offset=start_offset,
            end_offset=end_offset,
            selected_text=selected_text,
            kind=kind,
            body=body,
            created_at=now,
            updated_at=now,
            author=self._ann_author(user_id),
            comment_count=0,
        )
        self.annotations[rec.id] = (rec, user_id)
        return rec

    async def get_active_annotation_with_owner(
        self,
        annotation_id: UUID,
    ) -> AnnotationWithOwner | None:
        pair = self.annotations.get(annotation_id)
        if pair is None:
            return None
        return AnnotationWithOwner(annotation=pair[0], owner_user_id=pair[1])

    async def update_annotation_to_note(
        self,
        annotation_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> AnnotationRecord | None:
        pair = self.annotations.get(annotation_id)
        if pair is None:
            return None
        old, uid = pair
        updated = AnnotationRecord(
            id=old.id,
            paragraph_id=old.paragraph_id,
            start_offset=old.start_offset,
            end_offset=old.end_offset,
            selected_text=old.selected_text,
            kind="note",
            body=body,
            created_at=old.created_at,
            updated_at=updated_at,
            author=self._ann_author(uid),
            comment_count=old.comment_count,
        )
        self.annotations[annotation_id] = (updated, uid)
        return updated

    async def soft_delete_annotation(self, annotation_id: UUID, *, deleted_at: datetime) -> bool:  # noqa: ARG002
        return self.annotations.pop(annotation_id, None) is not None

    async def annotation_is_publicly_active(self, annotation_id: UUID) -> bool:
        return annotation_id in self.annotations

    async def list_raw_comments_for_annotation(self, annotation_id: UUID) -> list[RawCommentRow]:
        return [
            RawCommentRow(
                id=c.id,
                annotation_id=c.annotation_id,
                parent_comment_id=None,
                body=c.body,
                moderation_status="visible",
                created_at=c.created_at,
                updated_at=c.updated_at,
                deleted_at=None,
                author_active=True,
                author=c.author,
            )
            for c, _ in self.comments.values()
            if c.annotation_id == annotation_id
        ]

    async def create_comment(
        self,
        *,
        annotation_id: UUID,
        user_id: UUID,
        body: str,
        now: datetime,
    ) -> CommentItem:
        u = self.users[user_id]
        item = CommentItem(
            id=uuid4(),
            annotation_id=annotation_id,
            body=body,
            created_at=now,
            updated_at=now,
            author=CommentAuthor(
                username=u.username,
                display_name=u.display_name,
                ink_style=None,
            ),
        )
        self.comments[item.id] = (item, user_id)
        return item

    async def get_active_comment_with_owner(self, comment_id: UUID) -> CommentWithOwner | None:
        pair = self.comments.get(comment_id)
        if pair is None:
            return None
        return CommentWithOwner(
            comment=pair[0],
            owner_user_id=pair[1],
            moderation_status="visible",
        )

    async def update_comment_body(
        self,
        comment_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> CommentItem | None:
        pair = self.comments.get(comment_id)
        if pair is None:
            return None
        old, uid = pair
        updated = CommentItem(
            id=old.id,
            annotation_id=old.annotation_id,
            body=body,
            created_at=old.created_at,
            updated_at=updated_at,
            author=old.author,
        )
        self.comments[comment_id] = (updated, uid)
        return updated

    async def soft_delete_comment(self, comment_id: UUID, *, deleted_at: datetime) -> bool:  # noqa: ARG002
        return self.comments.pop(comment_id, None) is not None

    async def record_audit_event(self, **_kwargs: Any) -> None:
        return None


class _AuthUsersAdapter:
    def __init__(self, users: dict[UUID, _UserRow]) -> None:
        self._users = users

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        u = self._users.get(user_id)
        if u is None:
            return None
        return AuthenticatedUser(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,
            status=u.status,
        )

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        raise NotImplementedError

    async def record_audit_event(self, **_kwargs: Any) -> None:
        return None


class _MemSessionStore:
    def __init__(self) -> None:
        self.sessions: dict[str, SessionRecord] = {}

    async def save_login_transaction(self, tx: OidcLoginTransaction, *, ttl_seconds: int) -> None:
        return None

    async def consume_login_transaction(self, state: str) -> OidcLoginTransaction | None:
        return None

    async def save_session(self, session: SessionRecord, *, now: datetime) -> None:
        self.sessions[session.session_id] = session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        return self.sessions.get(session_id)

    async def delete_session(self, session_id: str, *, user_id: UUID | None = None) -> None:
        self.sessions.pop(session_id, None)

    async def revoke_user_sessions(self, user_id: UUID) -> int:
        return 0


class _DummyOidc:
    async def build_authorization_url(self, **_kwargs: Any) -> str:
        return "http://localhost:8080/auth"

    async def build_logout_url(self, **_kwargs: Any) -> str | None:
        return None

    async def exchange_code_and_verify_id_token(self, **_kwargs: Any) -> Any:
        raise NotImplementedError


def _make_harness():
    now = datetime(2026, 12, 22, 11, 0, tzinfo=UTC)
    catalog = StyleCatalog(
        handwriting_fonts=(_style("editorial-italic"),),
        ink_styles=(_style("iron-gall"),),
        paper_textures=(_style("warm-rag"),),
    )
    cache = _CountingCache()
    profile_repo = _MemoryProfileRepo(catalog)
    user = _UserRow(id=uuid4(), username="roderick", display_name="Roderick Usher")
    profile_repo.users[user.id] = user
    paragraph_id = uuid4()
    ann_repo = _MemoryAnnotationsAndCommentsRepo(profile_repo.users, paragraph_id)

    sessions = _MemSessionStore()
    settings = Settings(
        app_origin="http://localhost:5173",
        session_cookie_secure=False,
        rate_limit_enabled=False,
    )
    auth_service = AuthService(
        user_repository=_AuthUsersAdapter(profile_repo.users),
        session_store=sessions,
        oidc_client=_DummyOidc(),
        app_origin=settings.app_origin,
        clock=lambda: now,
    )
    profile_service = ReaderProfileService(repository=profile_repo, cache=cache, clock=lambda: now)
    annotation_service = AnnotationService(repository=ann_repo, cache=cache, clock=lambda: now)
    comment_service = CommentService(repository=ann_repo, cache=cache, clock=lambda: now)

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_reader_profile_service] = lambda: profile_service
    app.dependency_overrides[get_annotation_service] = lambda: annotation_service
    app.dependency_overrides[get_comment_service] = lambda: comment_service

    client = TestClient(app, base_url="http://localhost:5173")
    sid = f"sid-{uuid4().hex}"
    csrf = f"csrf-{uuid4().hex}"
    sessions.sessions[sid] = SessionRecord(
        session_id=sid,
        user_id=user.id,
        csrf_token=csrf,
        created_at=now,
        expires_at=now + timedelta(minutes=30),
        absolute_expires_at=now + timedelta(days=7),
    )
    client.cookies.set("usher_session", sid)
    csrf_headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": csrf}
    return client, cache, profile_repo, ann_repo, user, paragraph_id, csrf_headers


class TestPublicCacheApiBehavior:
    def test_styles_and_public_profile_cache_hit_etag_304_and_username_invalidation(self) -> None:
        client, cache, profile_repo, _ann_repo, _user, _pid, csrf_headers = _make_harness()

        # Styles: first hit populates cache, second hit skips repo, ETag 304 preserved.
        r1 = client.get("/api/v1/styles")
        assert r1.status_code == 200
        etag = r1.headers["etag"]
        assert profile_repo.styles_reads == 1

        r2 = client.get("/api/v1/styles")
        assert r2.status_code == 200
        assert profile_repo.styles_reads == 1

        r3 = client.get("/api/v1/styles", headers={"If-None-Match": etag})
        assert r3.status_code == 304
        assert profile_repo.styles_reads == 1

        # Public profile: cached on 200, never caches 404, private /me never uses public cache.
        assert client.get("/api/v1/users/roderick").status_code == 200
        assert client.get("/api/v1/users/roderick").status_code == 200
        assert profile_repo.public_profile_reads == 1

        assert client.get("/api/v1/users/missing_reader").status_code == 404
        assert "missing_reader" not in cache.profiles

        assert client.get("/api/v1/users/me").status_code == 200
        assert client.get("/api/v1/users/me").status_code == 200
        assert profile_repo.private_profile_reads == 2

        # Renaming username invalidates old & new public profile and bumps annotations generation.
        gen_before = cache.annotations_gen
        patch_res = client.patch(
            "/api/v1/users/me",
            headers=csrf_headers,
            json={"username": "roderick_ii", "display_name": "Roderick II"},
        )
        assert patch_res.status_code == 200
        assert "roderick" in cache.invalidated_profiles
        assert "roderick_ii" in cache.invalidated_profiles
        assert cache.annotations_gen == gen_before + 1

        # Old username immediately returns 404 instead of stale cached profile.
        assert client.get("/api/v1/users/roderick").status_code == 404
        new_pub = client.get("/api/v1/users/roderick_ii")
        assert new_pub.status_code == 200
        assert new_pub.json()["display_name"] == "Roderick II"

    def test_chapter_annotations_cache_invalidation_across_annotations_and_comments(self) -> None:
        client, cache, _profile_repo, ann_repo, _user, pid, csrf_headers = _make_harness()
        url = "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"

        # Default chapter fetch is cached; filtered query bypasses default chapter cache.
        assert client.get(url).json()["annotations"] == []
        assert client.get(url).json()["annotations"] == []
        assert ann_repo.list_reads == 1

        assert client.get(f"{url}?paragraph_id={pid}").status_code == 200
        assert ann_repo.list_reads == 2

        # Creating an annotation invalidates the chapter cache.
        created = client.post(
            "/api/v1/annotations",
            headers=csrf_headers,
            json={
                "paragraph_id": str(pid),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
            },
        )
        assert created.status_code == 201
        ann_id = created.json()["id"]

        after_create = client.get(url).json()["annotations"]
        assert len(after_create) == 1
        assert after_create[0]["comment_count"] == 0
        assert ann_repo.list_reads == 3

        # Creating a comment invalidates chapter cache so comment_count updates immediately.
        cmt = client.post(
            f"/api/v1/annotations/{ann_id}/comments",
            headers=csrf_headers,
            json={"body": "A keen observation."},
        )
        assert cmt.status_code == 201
        cmt_id = cmt.json()["id"]

        after_cmt = client.get(url).json()["annotations"]
        assert after_cmt[0]["comment_count"] == 1
        assert ann_repo.list_reads == 4

        # Deleting the comment invalidates chapter cache again.
        assert client.delete(f"/api/v1/comments/{cmt_id}", headers=csrf_headers).status_code == 200
        assert client.get(url).json()["annotations"][0]["comment_count"] == 0
        assert ann_repo.list_reads == 5

        # Failing cache fails open cleanly for public reads and mutations.
        cache.fail = True
        assert client.get(url).status_code == 200
        assert client.get("/api/v1/styles").status_code == 200
        assert client.get("/api/v1/users/roderick").status_code == 200
        assert (
            client.patch(
                f"/api/v1/annotations/{ann_id}",
                headers=csrf_headers,
                json={"body": "Promoted despite cache outage."},
            ).status_code
            == 200
        )
