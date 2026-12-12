"""Validate image uploads and bind them to their parent note."""

import re
from base64 import b64decode
from io import BytesIO
from uuid import UUID

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from shtab_notes.models import NoteImage
from shtab_notes.schemas import Changes, ImageUpload

REFERENCE = re.compile(r"\(photo:([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\)")


def decode(upload: ImageUpload) -> NoteImage:
    try:
        data = b64decode(upload.data, validate=True)
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(413, "Image exceeds 10 MiB")
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP", "GIF"]) as image:
            if image.width * image.height > 32_000_000:
                raise HTTPException(413, "Image dimensions too large")
            content_type = image.get_format_mimetype()
            image.verify()
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Invalid image") from exc
    if not content_type:
        raise HTTPException(422, "Unknown image format")
    return NoteImage(
        note_id=upload.note_id, id=upload.id, data=data, content_type=content_type
    )


async def sync_images(session: AsyncSession, changes: Changes) -> None:
    references = {
        note.id: {UUID(value) for value in REFERENCE.findall(note.body)}
        for note in changes.upsert
    }
    for upload in changes.images:
        if upload.id not in references.get(upload.note_id, set()):
            raise HTTPException(422, "Image must be referenced in an edited note")
        session.add(await run_in_threadpool(decode, upload))
    for note_id, keep in references.items():
        await session.execute(
            delete(NoteImage).where(
                NoteImage.note_id == note_id, NoteImage.id.not_in(keep)
            )
        )
    await session.flush()
