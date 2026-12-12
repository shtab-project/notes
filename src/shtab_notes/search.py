"""Scoped full-text retrieval for HTTP and MCP."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Literal
from unicodedata import normalize
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import (
    Text,
    case,
    func,
    literal,
    literal_column,
    or_,
    select,
    type_coerce,
)
from sqlalchemy.dialects.postgresql import ARRAY, array

from shtab_core.config import settings
from shtab_notes.schemas import NoteOut, NoteSummary, Visibility
from shtab_notes.storage import NotesStorage, notes

Limit = Annotated[int, Field(ge=1, le=100)]
Sort = Literal["relevance", "updated", "created"]
IMAGE = re.compile(r"!\[Фото\]\(photo:[a-f0-9-]{36}\)")
CODE = re.compile(r"```.*?(?:```|$)|`[^`\n]*`", re.DOTALL)
TAG = re.compile(r"(?:^|[\s(])#([\w-]+(?:/[\w-]+)*)")
WIKI = re.compile(r"\[\[([^\[\]\n|]+)(?:\|[^\[\]\n]+)?\]\]")


class SearchOptions(BaseModel):
    visibility: Visibility = "private"
    query: str = Field(default="", max_length=512)
    tags: list[str] = Field(default_factory=list, max_length=32)
    folder: str = ""
    date_from: date | None = None
    date_to: date | None = None
    sort: Sort = "relevance"
    limit: Limit = 20
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_range(self):
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError("Invalid date range")
        if len(self.terms) > 32:
            raise ValueError("Too many search terms")
        self.tags = [
            t.strip().lstrip("#").lower() for t in self.tags if t.strip().lstrip("#")
        ]
        return self

    @property
    def terms(self) -> list[tuple[str, bool]]:
        return [
            (phrase or word, bool(phrase))
            for phrase, word in re.findall(r'"([^"]+)"|([^"\s]+)', self.query)
            if (phrase or word).strip()
        ]


class Hit(NoteSummary):
    created_at: str
    snippet: str
    highlights: list[str]
    score: float
    url: str


@dataclass(frozen=True)
class Results:
    revision: int
    total: int
    items: list[Hit]


@dataclass(frozen=True)
class TagCount:
    tag: str
    count: int


@dataclass(frozen=True)
class Links:
    incoming: list[NoteSummary]
    outgoing: list[NoteSummary]
    unresolved: list[str]


def tags(body: str) -> set[str]:
    return {x.lower() for x in TAG.findall(CODE.sub(" ", body))}


def escape_like(value: str) -> str:
    return "%" + re.sub(r"([!%_])", r"!\1", value) + "%"


def hit(note: NoteOut, options: SearchOptions, score: float, marked: str = "") -> Hit:
    body = IMAGE.sub(" ", note.body)
    words = [term for term, _ in options.terms] + re.findall(
        "\x01([^\x02]+)\x02", marked
    )
    words.extend("#" + tag for tag in options.tags)
    words = list(dict.fromkeys(words))
    location = min(
        (pos for word in words if (pos := body.lower().find(word.lower())) >= 0),
        default=0,
    )
    start = max(0, location - 65)
    snippet = (
        ("…" if start else "")
        + body[start : start + 190].strip()
        + ("…" if len(body) > start + 190 else "")
    )
    return Hit(
        id=note.id,
        title=note.title,
        folder=note.folder,
        updated_at=note.updated_at,
        created_at=note.created_at,
        snippet=snippet,
        highlights=words,
        score=score,
        url=f"{settings.public_url.rstrip('/')}/plugins/notes?note={note.id}&scope={options.visibility}",
    )


def normalized(value: str) -> str:
    return normalize("NFC", value.strip()).lower()


@dataclass
class WikiIndex:
    entries: list[NoteOut]
    titles: dict[str, list[NoteOut]] = field(default_factory=dict, init=False)
    paths: dict[str, list[NoteOut]] = field(default_factory=dict, init=False)

    def __post_init__(self):
        for note in self.entries:
            title = normalized(note.title) or "без названия"
            path = normalized(note.folder) + "/" + title if note.folder else title
            self.titles.setdefault(title, []).append(note)
            self.paths.setdefault(path, []).append(note)

    def resolve(self, raw: str, folder: str) -> NoteOut | None:
        target = normalized(raw).removeprefix("/")
        mapping = self.paths if "/" in target else self.titles
        choices = mapping.get(target) or mapping.get(target.removesuffix(".md"), [])
        if mapping is self.titles:
            nearby = [item for item in choices if item.folder == folder]
            if len(nearby) == 1:
                return nearby[0]
        return choices[0] if len(choices) == 1 else None


@dataclass
class NoteSearch:
    store: NotesStorage

    async def find(self, options: SearchOptions) -> Results:
        db = self.store.session
        state = await self.store.workspace()
        revision = state.revision if state else 0
        c = notes.c
        timestamp = c.created_at if options.sort == "created" else c.updated_at
        query = select(notes).where(self.store.scope)
        if options.folder:
            folder = options.folder.strip("/")
            query = query.where(
                or_(
                    c.folder == folder,
                    c.folder.startswith(folder + "/", autoescape=True),
                )
            )
        if options.date_from:
            query = query.where(timestamp >= options.date_from.isoformat())
        if options.date_to:
            query = query.where(
                func.substr(timestamp, 1, 10) <= options.date_to.isoformat()
            )
        if db.get_bind().dialect.name == "sqlite":
            rows = (await db.execute(query.order_by(timestamp.desc(), c.id))).mappings()
            found = []
            for row in rows:
                note = NoteOut.model_validate(row)
                content = "\n".join(
                    (note.title, note.folder, IMAGE.sub(" ", note.body))
                ).lower()
                if all(t.lower() in content for t, _ in options.terms) and tags(
                    note.body
                ).issuperset(options.tags):
                    found.append(
                        hit(
                            note,
                            options,
                            sum(
                                t.lower() in note.title.lower()
                                for t, _ in options.terms
                            ),
                        )
                    )
            if options.sort == "relevance":
                found.sort(key=lambda result: result.score, reverse=True)
            return Results(
                revision,
                len(found),
                found[options.offset : options.offset + options.limit],
            )
        if options.tags:
            query = query.where(
                type_coerce(
                    literal_column("notes_entries.search_tags"), ARRAY(Text)
                ).contains(array(options.tags, type_=Text).cast(ARRAY(Text)))
            )
        document = func.notes_text(c.title, c.folder, c.body)
        vector = literal_column("notes_entries.search_vector")
        score = literal(0.0)
        lexemes = None
        for term, exact in options.terms:
            pattern = escape_like(term)
            match = document.ilike(pattern, escape="!")
            if not exact and re.fullmatch(r"\w+", term):
                language = (
                    "russian" if re.search("[а-яё]", term, re.IGNORECASE) else "english"
                )
                token = func.plainto_tsquery(language, term)
                match = or_(match, vector.bool_op("@@")(token))
                score = score + func.ts_rank(vector, token)
                lexemes = token if lexemes is None else lexemes.op("||")(token)
            query = query.where(match)
            score = score + case(
                (c.title.ilike(pattern, escape="!"), 4.0),
                (
                    func.array_to_string(
                        literal_column("notes_entries.search_tags"), " "
                    ).ilike(pattern, escape="!"),
                    2.0,
                ),
                (c.folder.ilike(pattern, escape="!"), 1.0),
                else_=0.0,
            )
        order = [timestamp.desc(), c.id]
        if options.sort == "relevance":
            order.insert(0, score.desc())
        page = (
            query.add_columns(score.label("rank"), func.count().over().label("total"))
            .order_by(*order)
            .limit(options.limit)
            .offset(options.offset)
            .subquery()
        )
        statement = select(page)
        if lexemes is not None:
            clean = func.notes_text(page.c.title, page.c.folder, page.c.body)
            config = "StartSel=\x01,StopSel=\x02,HighlightAll=true"
            for language in ("russian", "english"):
                statement = statement.add_columns(
                    func.ts_headline(language, clean, lexemes, config).label(language)
                )
        rows = (await db.execute(statement)).mappings().all()
        total = rows[0]["total"] if rows else 0
        if not rows and options.offset:
            total = (
                await db.scalar(select(func.count()).select_from(query.subquery())) or 0
            )
        return Results(
            revision,
            total,
            [
                hit(
                    NoteOut.model_validate(row),
                    options,
                    float(row["rank"]),
                    row.get("russian", "") + row.get("english", ""),
                )
                for row in rows
            ],
        )

    async def tag_counts(self) -> list[TagCount]:
        bodies = await self.store.session.scalars(
            select(notes.c.body).where(self.store.scope)
        )
        counts = Counter(tag for body in bodies for tag in tags(body))
        return [
            TagCount(tag, counts[tag])
            for tag in sorted(counts, key=lambda t: (-counts[t], t))
        ]

    async def folders(self) -> list[str]:
        state = await self.store.workspace()
        paths = set(state.folders if state else [])
        paths.update(
            await self.store.session.scalars(
                select(notes.c.folder).distinct().where(self.store.scope)
            )
        )
        return sorted(
            {
                "/".join(path.split("/")[:i])
                for path in paths
                if path
                for i in range(1, len(path.split("/")) + 1)
            }
        )

    async def links(self, note_id: UUID) -> Links:
        rows = (
            await self.store.session.execute(select(notes).where(self.store.scope))
        ).mappings()
        entries = [NoteOut.model_validate(row) for row in rows]
        if not any(n.id == note_id for n in entries):
            raise HTTPException(404, "Note not found")
        index = WikiIndex(entries)
        incoming = []
        outgoing = []
        unresolved = []
        for n in entries:
            for raw in dict.fromkeys(WIKI.findall(CODE.sub("", n.body))):
                linked = index.resolve(raw, n.folder)
                if not linked:
                    if n.id == note_id:
                        unresolved.append(raw.strip())
                    continue
                if n.id == note_id:
                    summary = NoteSummary.model_validate(linked)
                    if summary not in outgoing:
                        outgoing.append(summary)
                elif linked.id == note_id:
                    incoming.append(NoteSummary.model_validate(n))
                    break
        return Links(incoming, outgoing, unresolved)
