"""Photo records stay attached to a journal entry or to an owner's upload."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.uploads import UPLOAD_ROOT
from app.models.base import PhotoRecord, Star, UploadedFile
from app.workflows.photo_memory import PhotoEncoder, analyze_photo, near_duplicate

logger = logging.getLogger(__name__)
encoder = PhotoEncoder(Path(os.getenv("BAIZE_PHOTO_MODEL_DIR") or
                            Path(__file__).resolve().parents[2] / "photo_models" / "clip"))


def _analyze_file(path):
    if not path.is_file():
        return {"status": "file_missing", "fields": {}}
    raw = path.read_bytes()
    try:
        return analyze_photo(raw, encoder)
    except Exception:
        logger.exception("Local photo model failed")
        return analyze_photo(raw, None)


async def save_photo(db: AsyncSession, owner: str, upload: UploadedFile, diary: Star | None = None):
    row = await db.get(PhotoRecord, upload.id)
    if row is None or row.analysis["status"] in {"model_unavailable", "file_missing"}:
        path = UPLOAD_ROOT / "image" / upload.filename
        analysis = await asyncio.to_thread(_analyze_file, path)
        if row is None:
            row = PhotoRecord(upload_id=upload.id, user_id=owner, analysis=analysis)
            db.add(row)
        else:
            row.analysis = analysis
    if diary:
        references = dict(row.diary_refs or {})
        references[diary.id] = {"title": diary.title, "text": (diary.original_locked or "")[:240]}
        row.diary_refs = references
    return row


async def list_photos(db: AsyncSession, owner: str, diary_id=None):
    rows = (await db.execute(
        select(PhotoRecord, UploadedFile)
        .join(UploadedFile, UploadedFile.id == PhotoRecord.upload_id)
        .where(PhotoRecord.user_id == owner, UploadedFile.user_id == owner,
               UploadedFile.deleted_at.is_(None))
        .order_by(UploadedFile.created_at.desc())
    )).all()
    output = []
    for row, file in rows:
        if diary_id and diary_id not in (row.diary_refs or {}):
            continue
        output.append((row, file))
    return output


def public_photo(row, file, diary_id=None):
    return {
        "id": row.upload_id, "url": file.url, "created_at": file.created_at,
        "diary_refs": {diary_id: row.diary_refs[diary_id]} if diary_id else (row.diary_refs or {}),
        **{k: v for k, v in row.analysis.items() if not k.endswith("_embedding") and k != "digest"},
    }


async def search_photos(rows, query: str, limit: int):
    embedding = None
    if encoder.available:
        try:
            embedding = (await asyncio.to_thread(encoder.encode_texts, [query]))[0]
        except Exception:
            logger.exception("Local photo query encoding failed")
    query = query.casefold().strip()
    ranked = []
    for row, file in rows:
        a = row.analysis
        terms = [a.get("caption", ""), str(a.get("fields", {}))]
        terms.extend(" ".join(ref.values()) for ref in (row.diary_refs or {}).values())
        exact = any(query in term.casefold() for term in terms)
        similarities = [float(np.dot(embedding, a[key])) for key in ("image_embedding", "text_embedding")
                        if embedding is not None and a.get(key)]
        image_match = similarities[0] if a.get("image_embedding") and similarities else 0
        if exact or image_match >= 0.24:
            ranked.append(((1.0 if exact else 0.0) + image_match + 0.2 * (similarities[-1] if similarities else 0),
                           row, file))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [{**public_photo(row, file), "match_score": round(score, 4)}
            for score, row, file in ranked[:limit]]


def representatives(rows, diary_id, limit):
    groups = []
    for row, file in sorted(rows, key=lambda x: x[0].analysis.get("quality", {}).get("score", 0), reverse=True):
        a = row.analysis
        if not a.get("quality", {}).get("usable"):
            continue
        if any(a["digest"] == other.analysis["digest"] or near_duplicate(
                a, other.analysis, (file.created_at - other_file.created_at).total_seconds())
               for other, other_file in groups):
            continue
        groups.append((row, file))
    return [public_photo(row, file, diary_id) for row, file in groups[:limit]]

