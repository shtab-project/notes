"""Run PostgreSQL tests only on a disposable notes_test database."""

import os
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from fastapi import FastAPI
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_notes_behavior import BOB, PRIVATE, note

from shtab_core.db import get_session_factory
from shtab_core.mcp_gateway import PluginTools
from shtab_core.models import User
from shtab_notes.mcp import register_tools
from shtab_notes.models import NoteEntry, NotesWorkspace
from shtab_notes.schemas import Changes, NoteIn
from shtab_notes.search import SearchOptions
from shtab_notes.services import Edit, NotesService
from shtab_notes.storage import NotesStorage

BASE = "/api/plugins/notes"


async def test_routes(env):
    one = note(
        "First", folder="A/B", body="test #idea #idea [[Second]] [[Missing]] `#fake`"
    )
    two = note("Second", body="[[A/B/First|read]]")
    await env.client.patch(
        PRIVATE,
        json=Changes(
            revision=0,
            upsert=[NoteIn.model_validate(one), NoteIn.model_validate(two)],
            folders=["Empty"],
        ).model_dump(mode="json"),
    )

    async def get(path):
        response = await env.client.get(BASE + path)
        assert response.status_code == 200, response.text
        return response.json()

    assert await get("/folders") == ["A", "A/B", "Empty"]
    assert await get("/tags") == [{"tag": "idea", "count": 1}]
    assert (await get("/recent?limit=1"))["total"] == 2
    result = await get(
        "/search?query=test&tags=idea&folder=A&date_from=2026-11-18&date_to=2026-11-18"
    )
    assert result["total"] == 1 and result["items"][0]["id"] == one["id"]
    assert (await get("/search?visibility=shared"))["total"] == 0
    links = await get(f"/{one['id']}/links")
    assert links["unresolved"] == ["Missing"]
    assert links["incoming"][0]["id"] == links["outgoing"][0]["id"] == two["id"]
    env.user.id = BOB
    assert (await get("/search"))["total"] == 0
    assert await get("/tags") == await get("/folders") == []
    assert (await env.client.get(f"{BASE}/{one['id']}/links")).status_code == 404


async def test_tools(env):
    app = FastAPI()
    app.dependency_overrides[get_session_factory] = lambda: env.factory
    app.state.mcp_tool_names = set()
    server = MCPServer("test")
    register_tools(PluginTools(server, app, "notes"))
    assert len(await server.list_tools()) == 10

    async def call(name, **args):
        auth = AccessToken(
            token="test", client_id="test", subject=str(env.user.id), scopes=[]
        )
        token = auth_context_var.set(AuthenticatedUser(auth))
        try:
            result = await server.call_tool("notes_" + name, args)
        finally:
            auth_context_var.reset(token)
        assert isinstance(result, CallToolResult)
        return result.structured_content

    created = await call("create", title="Memo", body="#idea")
    key = created["id"]
    assert (await call("get_tags"))["result"][0]["tag"] == "idea"
    assert (await call("get_folders"))["result"] == []
    assert (await call("get_links", note_id=key))["incoming"] == []
    version = (await call("search", query="idea"))["revision"]
    saved = await call("append", note_id=key, revision=version, body="Text")
    with pytest.raises(ToolError, match="changed"):
        await call("update", note_id=key, revision=version, title="Stale")
    await call("update", note_id=key, revision=saved["revision"], title="Edited")
    assert (await call("get", note_id=key))["body"] == "#idea\nText"
    assert (await call("recent"))["items"][0]["title"] == "Edited"
    env.user.id = BOB
    assert (await call("search", query="Text"))["total"] == 0
    with pytest.raises(ToolError, match="not found"):
        await call("append", note_id=key, revision=0, body="bad")
    with pytest.raises(ToolError, match="read-only"):
        await call("update", note_id=key, revision=0, body="bad", visibility="shared")


@pytest.mark.skipif(
    not os.environ.get("NOTES_TEST_URL"), reason="Set NOTES_TEST_URL after migration"
)
async def test_postgres_search():
    engine = create_async_engine(os.environ["NOTES_TEST_URL"])
    assert engine.url.database == "notes_test" and engine.dialect.name == "postgresql"
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = NotesService(factory)
    owner = uuid4()
    now = datetime(2026, 12, 10, tzinfo=UTC)
    photo = uuid4()
    entry = NoteIn(
        id=uuid4(),
        title="Цели",
        folder="Work/My",
        body=f"Мои цели #мысли изучаю studying [[Словарь]]\n![Фото](photo:{photo})",
        created_at=now,
        updated_at=now,
        pinned=False,
    )

    async def find(query, **options):
        return await service.search(owner, SearchOptions(query=query, **options))

    try:
        async with factory.begin() as s:
            s.add(User(id=owner, username=str(owner), name="Tester"))
            await s.flush()
            await NotesStorage(s, owner, "private").create(entry)
        for q in [
            "цель",
            "целями",
            "study",
            "цель study",
            "овари",
            "СЛОВАРЬ",
            '"мои цели"',
            "tud",
            "%",
        ]:
            assert (await find(q)).total == (0 if q in ["овари", "%"] else 1), q
        assert (
            await find("", tags=["#Мысли"], folder="Work", date_to=date(2026, 12, 10))
        ).total == 1
        assert not (await find("", date_from=date(2026, 12, 11))).total
        assert not (await find(str(photo))).total
        assert not (await find('"мои новые цели"')).total
        assert not (await find("цель", visibility="shared")).total
        assert not (await service.search(uuid4(), SearchOptions())).total
        assert "цели" in [x.lower() for x in (await find("цель")).items[0].highlights]
        lower = await service.create_private(owner, "Lower", "цели")
        assert (await find("цели")).items[0].id == entry.id
        entry.body = "updated"
        entry.folder = "Moved"
        async with factory.begin() as s:
            await NotesStorage(s, owner, "private").apply(
                Changes(revision=2, upsert=[entry], delete=[lower.id])
            )
        assert not (await find("study")).total
        assert (await find("updated", folder="Moved")).total == 1
        assert (await find("цели")).total == 1
    finally:
        async with factory.begin() as s:
            await s.execute(delete(NoteEntry).where(NoteEntry.owner_id == owner))
            await s.execute(
                delete(NotesWorkspace).where(NotesWorkspace.key == str(owner))
            )
            await s.execute(delete(User).where(User.id == owner))
        await engine.dispose()


async def test_mcp_rename_keeps_alias_and_ignores_code(env):
    source = NoteIn.model_validate(note("Journal", body="[[Old|Alias]] and `[[Old]]`"))
    target = NoteIn.model_validate(note("Old", folder="Team"))
    service = NotesService(env.factory)
    await env.client.patch(
        PRIVATE,
        json=Changes(revision=0, upsert=[source, target]).model_dump(mode="json"),
    )
    await service.edit(env.user.id, Edit(target.id, 1, "private", title="New"))
    updated = await service.get(env.user.id, "private", source.id)
    assert updated.body == "[[/Team/New|Alias]] and `[[Old]]`"
    assert (await service.links(env.user.id, "private", target.id)).incoming[
        0
    ].id == source.id
