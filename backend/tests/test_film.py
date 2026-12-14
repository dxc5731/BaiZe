import io
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.deps import get_current_user
from app.api.v1 import film
from app.film_render import timeline
from app.film_direction import apply_review, _accent
from app.main import app
from app.workflows.film import assemble, motion_design, normalize


def test_motion_inputs_are_bounded():
    design = motion_design(dict(kind='script', focus=[2, -1], colors=['pink'], path=[[1, 1]] * 15), 0)
    assert design['kind'] == 'flip' and design['focus'] == [.5, .45]
    assert len(design['path']) == 5 and len(design['colors']) == 3
    assert len(_accent('plane')) == len(_accent('ribbon')) == 36


def test_sculpture_only_accepts_bounded_animation_instructions():
    part = ['box', '#FFaa99', [1, 1, 1], [0, 4, 0], [0, 0, 0], .3, 'drop']
    invalid = [part[:-1] + ['eval'], ['script', *part[1:]], part[:4] + [[0, 9, 0], .3, 'grow']]
    design = motion_design(dict(stage='sculpture', objects=invalid + [part] * 20), 1)
    assert design['stage'] == 'sculpture' and design['objects'] == [part] * 7
    for stage in ('sculpture', '../studio', None):
        assert motion_design(dict(stage=stage, objects=invalid), 1)['stage'] == 'illustration'
    for stage in ('jelly', 'dessert'):
        assert motion_design(dict(stage=stage), 1)['stage'] == stage


def test_review_preserves_diary_and_local_paths():
    shot = dict(index=1, quoted=True, caption='手写原话', position='top', decal='sticker')
    sequence = [(False, shot, 8)]
    assert apply_review(sequence, {'fixes': [dict(index=1, caption='改写', position='bottom',
                        animation='injected', hideSticker=True, stickerSide='left')]}) == 1
    assert shot['caption'] == '手写原话' and 'animation' not in shot
    assert shot['position'] == 'bottom' and shot['stickerSide'] == 'left' and 'decal' in shot
    assert apply_review(sequence, {'fixes': [dict(index=1, hideSticker=True, conflict='action')]}) == 1
    assert 'decal' not in shot


@pytest.mark.parametrize('mode', ['week', 'month', 'custom'])
def test_incomplete_direction_preserves_observations(mode):
    items = [dict(date='2026-12-11'), dict(date='2026-12-09', story='台灯\n调了三次才亮！')]
    notes = dict(clips=[dict(index=0, reaction='云把山尖藏起来了', detail='湖面的倒影', peak=.85),
                        dict(index=1, reaction='亮了', detail='桌边台灯')])
    shot = dict(index=0, style=[], position={}, beats='快', motionDesign=dict(focus=[.2, .8], camera='rise'))
    shots = assemble(notes, dict(shots=[shot, shot, dict(index=8)]), items, mode)['shots']
    assert [shot['index'] for shot in shots] == ([0, 1] if mode == 'custom' else [1, 0])
    lake, lamp = sorted(shots, key=lambda shot: shot['index'])
    assert lake['caption'] == '云把山尖藏起来了' and lake['peak'] == .85
    assert lake['position'] == 'top' and lake['stickerSide'] == 'right'
    assert lake['motionDesign']['camera'] == 'rise'
    assert lamp['caption'] == '调了三次才亮！' and lamp['visual'] == '桌边台灯'


def test_order_and_coverage():
    plan = dict(title='一日', ending='再见', shots=[dict(index=0, caption='窗边')])
    assert normalize(plan, 1)['shots'][0]['motion'] == 'push'
    with pytest.raises(ValueError):
        normalize(plan, 2)


def test_diary_quote_follows_source_not_edit_order():
    original = '说好只挖一小勺，回过神来半杯都没啦！'
    plan = dict(title='手帐', ending='下次', shots=[
        dict(index=1, caption='快看', quote='无中生有'),
        dict(index=0, caption='甜点', after='不应追加', bridge=True, visual='草莓杯')])
    short, diary = normalize(plan, 2, [dict(story='甜品手帐\n' + original), dict(story='')])['shots']
    assert short['caption'] == '快看' and not short['quoted']
    assert diary['caption'] == original and diary['after'] == '' and diary['quoted']
    assert diary['visual'] == '草莓杯' and 'line' not in diary


@pytest.mark.parametrize('count', range(1, 13))
def test_timeline_preserves_reordered_shots_and_animation_share(count):
    shots = [dict(index=index, caption='窗台上有串脚印', after='你从哪儿溜进来的？', beats=10)
             for index in reversed(range(count))]
    plan = normalize(dict(title='小访客', ending='又来啦', shots=shots), count)
    sequence = timeline(plan)
    assert [shot['index'] for generated, shot, _ in sequence if not generated] == list(reversed(range(count)))
    assert all(4 <= beats <= 12 for _, _, beats in sequence)
    assert 3 * sum(beats for generated, _, beats in sequence if generated) >= sum(beats for _, _, beats in sequence)
    assert all(shot['after'] for generated, shot, _ in sequence if not generated)


@pytest.mark.parametrize('mode', ['week', 'month', 'custom'])
def test_local_film(monkeypatch, mode):
    monkeypatch.delenv('BAIZE_FILM_KEY', raising=False)
    picture = io.BytesIO()
    Image.new('RGB', (32, 32)).save(picture, 'PNG')
    files = [('files', ('photo.png', picture.getvalue(), 'image/png'))]
    payload = dict(mode=mode, manifest=json.dumps([{'date': '2026-12-07'}]))
    client = TestClient(app)
    url = '/api/v1/diary/film'
    assert client.post(url, data=payload, files=files).status_code == 401
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: SimpleNamespace(id='test'))
    paths = []

    def render(items, plan, output):
        assert items[0]['date'] == '2026-12-07'
        assert plan['shots'][0]['index'] == 0
        paths.append(output)
        output.write_bytes(b'fixture')

    monkeypatch.setattr(film, 'render_film', render)
    response = client.post(url, data=payload, files=files)
    assert response.content == b'fixture'
    assert response.headers['x-film-source'] == 'local'
    assert not paths[0].parent.exists()
    payload['manifest'] = '[]'
    assert client.post(url, data=payload, files=files).status_code == 422
