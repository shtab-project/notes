"""Mounts the Notes routes into the core FastAPI app."""

import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, HTTPException, Query, Response
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from shtab_core.dependencies import CurrentUser
from shtab_core.models import User
from shtab_notes.dependencies import ReadSession, SessionFactory, WriteSession
from shtab_notes.models import NoteEntry, NoteImage
from shtab_notes.schemas import (
    Changes,
    Health,
    LegacyNotes,
    NotesSnapshot,
    Publication,
    Publish,
    Revision,
    Saved,
    Visibility,
    WorkspaceView,
)
from shtab_notes.search import Limit, Links, Results, SearchOptions, TagCount
from shtab_notes.services import NotesService
from shtab_notes.storage import NotesStorage

router = APIRouter(prefix="/api/plugins/notes", tags=["notes"])


def can_edit_shared(user: User) -> bool:
    return user.is_admin or user.is_trusted


@router.get("/health", response_model=Health)
async def health(_: CurrentUser):
    return Health(plugin="notes")


@router.get("/workspace/{visibility}", response_model=WorkspaceView)
async def workspace(visibility: Visibility, user: CurrentUser, session: ReadSession):
    snapshot = await NotesStorage(session, user.id, visibility).snapshot()
    return WorkspaceView(
        revision=snapshot.revision,
        folders=snapshot.folders,
        notes=snapshot.notes,
        editable=visibility == "private" or can_edit_shared(user),
        can_publish=can_edit_shared(user),
    )


@router.patch(
    "/workspace/{visibility}", response_model=Saved, response_model_exclude_none=True
)
async def save(
    visibility: Visibility, changes: Changes, user: CurrentUser, session: WriteSession
):
    if visibility == "shared" and not can_edit_shared(user):
        raise HTTPException(403, "Shared notes are read-only")
    try:
        applied = await NotesStorage(session, user.id, visibility).apply(changes)
    except IntegrityError as exc:
        raise HTTPException(
            409, "Could not save the changes. Copy your edits before refreshing."
        ) from exc
    if not applied.published:
        return Saved(revision=applied.revision)
    author_name = user.name.strip() or user.username
    return Saved(
        revision=applied.revision,
        metadata={
            note_id: Publication(author_name=author_name, published_at=published_at)
            for note_id, published_at in applied.published.items()
        },
    )


@router.get("/{note_id}/images/{image_id}")
async def image(note_id: UUID, image_id: UUID, user: CurrentUser, session: ReadSession):
    photo = await session.scalar(
        select(NoteImage)
        .join(NoteEntry)
        .where(
            NoteImage.note_id == note_id,
            NoteImage.id == image_id,
            or_(NoteEntry.owner_id == user.id, NoteEntry.visibility == "shared"),
        )
    )
    if not photo:
        raise HTTPException(404, "Image not found")
    response = Response(content=photo.data, media_type=photo.content_type)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.post("/import", response_model=NotesSnapshot)
async def import_legacy(legacy: LegacyNotes, user: CurrentUser, session: WriteSession):
    return await NotesStorage(session, user.id, "private").import_legacy(legacy)


@router.post("/{note_id}/publish", response_model=Revision)
async def publish(
    note_id: UUID, payload: Publish, user: CurrentUser, session: WriteSession
):
    if not can_edit_shared(user):
        raise HTTPException(403, "Only admins and trusted users can publish notes")
    storage = NotesStorage(session, user.id, "private")
    return Revision(revision=await storage.publish(note_id, payload.revision))


@router.get("/search")
async def search(
    user: CurrentUser,
    factory: SessionFactory,
    options: Annotated[SearchOptions, Query()],
) -> Results:
    return await NotesService(factory).search(user.id, options)


@router.get("/tags")
async def tags(
    user: CurrentUser, factory: SessionFactory, visibility: Visibility = "private"
) -> list[TagCount]:
    return await NotesService(factory).tags(user.id, visibility)


@router.get("/folders")
async def folders(
    user: CurrentUser, factory: SessionFactory, visibility: Visibility = "private"
) -> list[str]:
    return await NotesService(factory).folders(user.id, visibility)


@router.get("/recent")
async def recent(
    user: CurrentUser,
    factory: SessionFactory,
    visibility: Visibility = "private",
    sort: Literal["created", "updated"] = "updated",
    limit: Limit = 20,
) -> Results:
    return await NotesService(factory).search(
        user.id, SearchOptions(visibility=visibility, sort=sort, limit=limit)
    )


@router.get("/{note_id}/links")
async def links(
    note_id: UUID,
    user: CurrentUser,
    factory: SessionFactory,
    visibility: Visibility = "private",
) -> Links:
    return await NotesService(factory).links(user.id, visibility, note_id)


def omit_note_queries(record: logging.LogRecord) -> bool:
    return (
        "/api/plugins/notes/" not in record.getMessage().split("?", 1)[0]
        or "?" not in record.getMessage()
    )


def register(app: FastAPI) -> None:
    logging.getLogger("uvicorn.access").addFilter(omit_note_queries)
    app.include_router(router)
