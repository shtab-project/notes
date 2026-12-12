"""Note scenarios for the MCP tools."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shtab_core.models import User
from shtab_notes.images import REFERENCE
from shtab_notes.schemas import (
    Changes,
    CreatedNote,
    NoteIn,
    NoteOut,
    NoteSummary,
    Revision,
    Visibility,
)
from shtab_notes.search import (
    CODE,
    WIKI,
    Links,
    NoteSearch,
    Results,
    SearchOptions,
    TagCount,
    WikiIndex,
)
from shtab_notes.storage import NotesStorage


@dataclass(frozen=True)
class Edit:
    note_id: UUID
    revision: int
    visibility: Visibility
    title: str | None = None
    body: str | None = None
    append: bool = False


LINK_OR_CODE = re.compile(CODE.pattern + "|" + WIKI.pattern, re.DOTALL)


def renamed_notes(entries: list[NoteOut], note: NoteIn) -> list[NoteIn]:
    before = WikiIndex(entries)
    after = WikiIndex(
        [
            n.model_copy(update={"title": note.title}) if n.id == note.id else n
            for n in entries
        ]
    )
    changed = [note]
    for entry in entries:
        source = (
            note
            if entry.id == note.id
            else NoteIn.model_validate(entry, from_attributes=True)
        )

        def rewrite(match: re.Match[str], folder: str = source.folder) -> str:
            target = match[1]
            if not target:
                return match[0]
            linked = before.resolve(target, folder)
            current = after.resolve(target, folder)
            if not linked or (current and linked.id == current.id):
                return match[0]
            title = note.title if linked.id == note.id else linked.title
            path = "/".join(filter(None, [linked.folder, title]))
            resolved = after.resolve(path, folder)
            if (
                not resolved
                or resolved.id != linked.id
                or re.search(r"[\[\]|\n]", path)
            ):
                raise ToolError("Rename would break an existing wiki link")
            return "[[/" + path + match[0][2 + len(target) :]

        updated = LINK_OR_CODE.sub(rewrite, source.body)
        if updated != source.body:
            source.body = updated
            source.updated_at = note.updated_at
            if source.id != note.id:
                changed.append(source)
    return changed


@dataclass
class NotesService:
    factory: async_sessionmaker[AsyncSession]

    async def list_notes(
        self, user_id: UUID, visibility: Visibility, query: str, limit: int
    ) -> list[NoteSummary]:
        async with self.factory() as session:
            return await NotesStorage(session, user_id, visibility).list_notes(
                query, limit
            )

    async def get(
        self, user_id: UUID, visibility: Visibility, note_id: UUID
    ) -> NoteOut:
        async with self.factory() as session:
            note = await NotesStorage(session, user_id, visibility).get(note_id)

        if not note:
            raise ToolError("Note not found")
        return note

    async def create_private(self, user_id: UUID, title: str, body: str) -> CreatedNote:
        now = datetime.now(UTC)
        note = NoteIn(
            id=uuid4(),
            title=title,
            body=body,
            folder="",
            pinned=False,
            created_at=now,
            updated_at=now,
        )

        async with self.factory.begin() as session:
            await NotesStorage(session, user_id, "private").create(note)

        return CreatedNote(id=note.id, title=note.title, visibility="private")

    def scoped(
        self, session: AsyncSession, user_id: UUID, visibility: Visibility
    ) -> NoteSearch:
        return NoteSearch(NotesStorage(session, user_id, visibility))

    async def search(self, user_id: UUID, options: SearchOptions) -> Results:
        async with self.factory() as session:
            return await self.scoped(session, user_id, options.visibility).find(options)

    async def tags(self, user_id: UUID, visibility: Visibility) -> list[TagCount]:
        async with self.factory() as session:
            return await self.scoped(session, user_id, visibility).tag_counts()

    async def folders(self, user_id: UUID, visibility: Visibility) -> list[str]:
        async with self.factory() as session:
            return await self.scoped(session, user_id, visibility).folders()

    async def links(
        self, user_id: UUID, visibility: Visibility, note_id: UUID
    ) -> Links:
        async with self.factory() as session:
            return await self.scoped(session, user_id, visibility).links(note_id)

    async def edit(self, user_id: UUID, edit: Edit) -> Revision:
        if edit.title is None and edit.body is None:
            raise ToolError("Provide a title or text")
        async with self.factory.begin() as session:
            if edit.visibility == "shared":
                actor = await session.get(User, user_id)
                if not actor or not (actor.is_admin or actor.is_trusted):
                    raise ToolError("Shared notes are read-only")
            storage = NotesStorage(session, user_id, edit.visibility)
            existing = await storage.get(edit.note_id)
            if not existing:
                raise ToolError("Note not found")
            note = NoteIn.model_validate(existing, from_attributes=True)
            note.updated_at = datetime.now(UTC)
            if edit.title is not None:
                note.title = edit.title
            if edit.body is not None:
                if edit.append:
                    note.body += (
                        "\n" if note.body and not note.body.endswith("\n") else ""
                    ) + edit.body
                else:
                    if not set(REFERENCE.findall(note.body)).issubset(
                        REFERENCE.findall(edit.body)
                    ):
                        raise ToolError(
                            "Keep existing image references when updating a note"
                        )
                    note.body = edit.body
            upsert = [note]
            if note.title != existing.title:
                snapshot = await storage.snapshot()
                upsert = renamed_notes(list(snapshot.notes), note)
            try:
                result = await storage.apply(
                    Changes(revision=edit.revision, upsert=upsert)
                )
            except HTTPException as error:
                raise ToolError(error.detail) from None
            return Revision(result.revision)
