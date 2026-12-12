"""MCP tools of the Notes plugin: find, read and create notes."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from shtab_core.mcp_auth import require_mcp_user_id
from shtab_core.mcp_gateway import PluginTools
from shtab_notes.schemas import (
    CreatedNote,
    NoteOut,
    NoteSummary,
    Revision,
    Title,
    Visibility,
)
from shtab_notes.search import Limit, Links, Results, SearchOptions, Sort, TagCount
from shtab_notes.services import Edit, NotesService

Version = Annotated[int, Field(ge=0)]

READER = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CREATOR = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)


def register_tools(tools: PluginTools) -> None:
    @tools.tool("list", annotations=READER)
    async def list_notes(
        visibility: Visibility = "private",
        query: str = "",
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> list[NoteSummary]:
        """Find notes by title. Returns titles and IDs without the text."""
        service = NotesService(tools.session_factory())
        return await service.list_notes(require_mcp_user_id(), visibility, query, limit)

    @tools.tool("get", annotations=READER)
    async def get_note(note_id: UUID, visibility: Visibility = "private") -> NoteOut:
        """Read a note by ID from the chosen section."""
        service = NotesService(tools.session_factory())
        return await service.get(require_mcp_user_id(), visibility, note_id)

    @tools.tool("create", annotations=CREATOR)
    async def create_note(title: Title, body: str = "") -> CreatedNote:
        """Create a private note. The text supports Markdown."""
        service = NotesService(tools.session_factory())
        return await service.create_private(require_mcp_user_id(), title, body)

    @tools.tool("search", annotations=READER)
    async def search(
        query: str = "",
        visibility: Visibility = "private",
        tags: list[str] | None = None,
        folder: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
        sort: Sort = "relevance",
        limit: Limit = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Results:
        """Search titles, text, tags and folders. Quote literal phrases. Dates are inclusive UTC update days unless sorted by creation. Use the returned workspace revision for edits."""
        try:
            options = SearchOptions(
                query=query,
                visibility=visibility,
                tags=tags or [],
                folder=folder,
                date_from=date_from,
                date_to=date_to,
                sort=sort,
                limit=limit,
                offset=offset,
            )
        except ValidationError:
            raise ToolError("Invalid search options or date range") from None
        return await NotesService(tools.session_factory()).search(
            require_mcp_user_id(), options
        )

    @tools.tool("get_tags", annotations=READER)
    async def get_tags(visibility: Visibility = "private") -> list[TagCount]:
        """List tags and the number of notes containing each tag."""
        return await NotesService(tools.session_factory()).tags(
            require_mcp_user_id(), visibility
        )

    @tools.tool("get_folders", annotations=READER)
    async def get_folders(visibility: Visibility = "private") -> list[str]:
        """List nested folder paths including empty folders."""
        return await NotesService(tools.session_factory()).folders(
            require_mcp_user_id(), visibility
        )

    @tools.tool("get_links", annotations=READER)
    async def get_links(note_id: UUID, visibility: Visibility = "private") -> Links:
        """List incoming, outgoing and unresolved wiki links in one workspace."""
        try:
            return await NotesService(tools.session_factory()).links(
                require_mcp_user_id(), visibility, note_id
            )
        except HTTPException:
            raise ToolError("Note not found") from None

    @tools.tool("recent", annotations=READER)
    async def recent(
        visibility: Visibility = "private",
        sort: Literal["created", "updated"] = "updated",
        limit: Limit = 20,
    ) -> Results:
        """Read recently edited or created notes with short excerpts."""
        return await NotesService(tools.session_factory()).search(
            require_mcp_user_id(),
            SearchOptions(visibility=visibility, sort=sort, limit=limit),
        )

    @tools.tool("append", annotations=CREATOR)
    async def append(
        note_id: UUID,
        revision: Version,
        body: Annotated[str, Field(min_length=1)],
        visibility: Visibility = "private",
    ) -> Revision:
        """Append Markdown on a new line. Use notes_search revision. Re-read on conflict."""
        return await NotesService(tools.session_factory()).edit(
            require_mcp_user_id(),
            Edit(note_id, revision, visibility, body=body, append=True),
        )

    @tools.tool(
        "update",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def update(
        note_id: UUID,
        revision: Version,
        title: Title | None = None,
        body: str | None = None,
        visibility: Visibility = "private",
    ) -> Revision:
        """Replace title or Markdown after reading the note. Keep image markers. Supply notes_search revision and re-read on conflict."""
        return await NotesService(tools.session_factory()).edit(
            require_mcp_user_id(),
            Edit(note_id, revision, visibility, title=title, body=body),
        )
