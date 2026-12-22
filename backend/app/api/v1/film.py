import hashlib
import json
import subprocess
import threading
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image
from starlette.background import BackgroundTask

from app.api.deps import get_current_user
from app.film_render import render_film, timeline
from app.workflows.film import direct

router = APIRouter()
_renderer = threading.Lock()
_plans = {}


def prepare(folder, manifest, files):
    entries = json.loads(manifest)
    if not isinstance(entries, list) or not 1 <= len(files) == len(entries) <= 12:
        raise ValueError('file count')
    items = []
    remaining = 48 * 1024 * 1024
    fingerprint = hashlib.sha256(manifest.encode())
    for index, (entry, upload) in enumerate(zip(entries, files)):
        day = date.fromisoformat(entry['date']).isoformat()
        kind = (upload.content_type or '').split('/')[0]
        if kind not in ('video', 'image'):
            raise ValueError('media type')
        path = folder / f'{index}.{"mp4" if kind == "video" else "jpg"}'
        digest = hashlib.sha256()
        with path.open('wb') as target:
            while block := upload.file.read(1024 * 1024):
                remaining -= len(block)
                if remaining < 0:
                    raise HTTPException(413, '素材合计不能超过 48 MB')
                target.write(block)
                digest.update(block)
        fingerprint.update(digest.digest())
        story = entry.get('story', '')
        if not isinstance(story, str):
            raise ValueError('invalid story')
        items.append(dict(path=path, kind=kind, date=day, story=story[:500]))
    return items, fingerprint.digest()


@router.post('/film', response_class=FileResponse)
def film(mode: Literal['week', 'month', 'custom'] = Form(...), manifest: str = Form(...),
         files: list[UploadFile] = File(...), user=Depends(get_current_user)) -> FileResponse:
    if not _renderer.acquire(blocking=False):
        raise HTTPException(429, '正在制作上一部影片，请稍后再试')
    try:
        directory = TemporaryDirectory(prefix='baize-film-')
        try:
            folder = Path(directory.name)
            try:
                items, digest = prepare(folder, manifest, files)
                cache_key = (user.id, mode, digest)
                if cache_key in _plans:
                    plan, source = _plans[cache_key], 'astra'
                else:
                    plan, source = direct(items, mode)
                    if source == 'astra':
                        if len(_plans) >= 8:
                            _plans.pop(next(iter(_plans)))
                        _plans[cache_key] = plan
            except (KeyError, TypeError, ValueError, OSError, Image.DecompressionBombError, subprocess.SubprocessError) as error:
                raise HTTPException(422, '请检查素材日期和格式，建议使用 JPG、PNG 或 MP4') from error
            output = folder / 'film.mp4'
            drawings, stickers = render_film(items, plan, output) or (0, 0)
            segments = timeline(plan)
            generated_beats = sum(beats for generated, _, beats in segments if generated)
            total_beats = sum(beats for _, _, beats in segments)
            return FileResponse(output, media_type='video/mp4', background=BackgroundTask(directory.cleanup),
                                headers={'X-Film-Source': source, 'Cache-Control': 'no-store',
                                         'X-Film-Illustrations': str(drawings), 'X-Film-Stickers': str(stickers),
                                         'X-Film-Generated-Beats': str(generated_beats),
                                         'X-Film-Total-Beats': str(total_beats)})
        except BaseException:
            directory.cleanup()
            raise
    finally:
        _renderer.release()
