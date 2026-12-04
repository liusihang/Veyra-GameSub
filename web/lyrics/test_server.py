"""Exercise the collaboration boundary with synthetic text and isolated storage."""
import io
import json
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
import pytest

from server import Settings, connection, create_app, dumps, lyric_cues, lyric_text, make_srt, parse_srt, seed_catalog
from reference_catalog import attach_references, original_lines, source_conflict
from context_repair import apply_plan, build_plan, context_candidates


@pytest.fixture
def env(tmp_path):
    settings = Settings(source=tmp_path, state=tmp_path / 'state', frontend=tmp_path / 'no-frontend')
    app = create_app(settings)
    audio = tmp_path / 'game.opus'
    audio.write_bytes(b'OggS' + bytes(range(64)))
    cues = [dict(id='test-1', start_ms=1000, end_ms=2000, text='Synthetic line one', translation='测试句一', uncertain=True),
            dict(id='test-2', start_ms=2500, end_ms=4000, text='Synthetic line two', translation='', uncertain=False)]
    with connection(settings) as db:
        db.execute('''INSERT INTO tracks
          (id,title,artist,duration_ms,initial_cues,cues,source_label,audio_path,uncertain_count,cue_count)
          VALUES (?,?,?,?,?,?,?,?,?,?)''',
                   ('0123abcd', 'Test recording', 'Test artist', 10000, dumps(cues), dumps(cues),
                    'Test draft', str(audio), 1, 2))
    client = TestClient(app)
    return client, settings, cues


def proposal(client, cues, revision=0, text='Corrected synthetic line'):
    new = json.loads(dumps(cues))
    new[0]['text'] = text
    response = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': revision, 'author': 'Test contributor', 'note': 'Test note', 'cues': new})
    return response, new


def login(client, settings):
    key = (settings.state / 'reviewer-key.txt').read_text().strip()
    response = client.post('/api/reviewer/login', json={'key': key})
    assert response.status_code == 200
    assert 'httponly' in response.headers['set-cookie'].lower()


def test_submission_does_not_change_current_or_original(env):
    client, settings, cues = env
    response, _ = proposal(client, cues)
    assert response.status_code == 201
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'] == cues and track['revision'] == 0
    with connection(settings) as db:
        assert json.loads(db.execute('SELECT initial_cues FROM tracks').fetchone()[0]) == cues
    assert client.get('/api/stats').json()['pending'] == 1


def test_review_requires_authentication(env):
    client, _, cues = env
    response, _ = proposal(client, cues)
    sid = response.json()['id']
    assert client.post(f'/api/submissions/{sid}/review', json={'action': 'accept'}).status_code == 401
    assert client.get('/api/export').status_code == 401
    assert client.post('/api/reviewer/login', json={'key': 'wrong-key'}).status_code == 401


def test_accept_and_export_roundtrip(env):
    client, settings, cues = env
    response, new = proposal(client, cues)
    login(client, settings)
    sid = response.json()['id']
    result = client.post(f'/api/submissions/{sid}/review', json={
        'action': 'accept', 'lyrics_checked': True, 'timing_checked': True})
    assert result.status_code == 200
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'] == new and track['revision'] == 1
    assert track['lyrics_checked'] and track['timing_checked']
    assert client.get('/api/stats').json()['completed'] == 1
    exported = client.get('/api/tracks/0123abcd/export?format=srt').text
    assert parse_srt(exported, 'test', bilingual=True)[0]['text'] == new[0]['text']
    assert '测试句一' in exported
    original = client.get('/api/tracks/0123abcd/export?format=srt&bilingual=false').text
    assert '测试句一' not in original
    archive = zipfile.ZipFile(io.BytesIO(client.get('/api/export').content))
    assert set(archive.namelist()) == {'bilingual/0123abcd.srt', 'original/0123abcd.srt', 'revisions.json'}
    assert json.loads(archive.read('revisions.json'))[0]['revision'] == 1


def test_competing_submissions_never_overwrite_new_revision(env):
    client, settings, cues = env
    first, _ = proposal(client, cues, text='First change')
    second, _ = proposal(client, cues, text='Competing change')
    login(client, settings)
    assert client.post(f'/api/submissions/{first.json()["id"]}/review', json={'action': 'accept'}).status_code == 200
    result = client.post(f'/api/submissions/{second.json()["id"]}/review', json={'action': 'accept'})
    assert result.status_code == 409
    assert client.get('/api/tracks/0123abcd').json()['cues'][0]['text'] == 'First change'
    stale, _ = proposal(client, cues, revision=0)
    assert stale.status_code == 409
    assert client.post(f'/api/submissions/{second.json()["id"]}/review', json={'action': 'reject'}).status_code == 200


def test_revert_keeps_history_and_creates_revision(env):
    client, settings, cues = env
    response, _ = proposal(client, cues)
    login(client, settings)
    sid = response.json()['id']
    client.post(f'/api/submissions/{sid}/review', json={'action': 'accept'})
    result = client.post(f'/api/submissions/{sid}/revert')
    assert result.status_code == 200 and result.json()['revision'] == 2
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'] == cues and len(track['history']) == 2
    assert client.get(f'/api/submissions/{sid}').json()['status'] == 'reverted'
    assert client.post(f'/api/submissions/{sid}/revert').status_code == 409


def test_revert_cannot_remove_later_work(env):
    client, settings, cues = env
    first, new = proposal(client, cues, text='First')
    login(client, settings)
    client.post(f'/api/submissions/{first.json()["id"]}/review', json={'action': 'accept'})
    second, _ = proposal(client, new, revision=1, text='Second')
    client.post(f'/api/submissions/{second.json()["id"]}/review', json={'action': 'accept'})
    assert client.post(f'/api/submissions/{first.json()["id"]}/revert').status_code == 409
    assert client.get('/api/tracks/0123abcd').json()['cues'][0]['text'] == 'Second'


@pytest.mark.parametrize('change', [
    {'start_ms': -10}, {'start_ms': 2000}, {'end_ms': 10001}, {'end_ms': 3000},
    {'text': '   '}, {'id': 'test-2'}, {'start_ms': 1.25},
])
def test_invalid_cues_are_rejected(env, change):
    client, _, cues = env
    new = json.loads(dumps(cues)); new[0].update(change)
    response = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'cues': new})
    assert response.status_code == 422
    assert client.get('/api/stats').json()['pending'] == 0


def test_blank_author_and_unchanged_submission_are_rejected(env):
    client, _, cues = env
    for author in ['   ', 'Tester']:
        response = client.post('/api/tracks/0123abcd/submissions', json={
            'base_revision': 0, 'author': author, 'cues': cues})
        assert response.status_code == 422


def test_foreign_origin_and_large_body_are_rejected(env):
    client, _, _ = env
    assert client.post('/api/reviewer/login', json={'key': 'test'}, headers={'Origin': 'https://elsewhere.invalid'}).status_code == 403
    assert client.post('/api/reviewer/login', content='x' * 2_000_001, headers={'Content-Type': 'application/json'}).status_code == 413


def test_audio_range_and_no_filesystem_paths_in_public_metadata(env):
    client, _, _ = env
    metadata = client.get('/api/tracks/0123abcd').json()
    assert 'audio_path' not in metadata and 'initial_cues' not in metadata
    response = client.get('/api/audio/0123abcd/original', headers={'Range': 'bytes=0-3'})
    assert response.status_code == 206 and response.content == b'OggS'
    assert client.get('/api/audio/0123abcd/vocals').status_code == 404
    assert client.get('/api/tracks/does-not-exist').status_code == 404


def test_logout_revokes_session(env):
    client, settings, _ = env
    login(client, settings)
    assert client.get('/api/reviewer/session').json()['reviewer']
    client.post('/api/reviewer/logout')
    assert not client.get('/api/reviewer/session').json()['reviewer']
    assert client.get('/api/export').status_code == 401


def test_srt_preserves_multiline_and_millisecond_precision():
    cues = [dict(id='x', start_ms=59001, end_ms=61234, text='Line one\nLine two', translation='译文', uncertain=False)]
    result = parse_srt(make_srt(cues, bilingual=True), 'x', bilingual=True)[0]
    assert result['text'] == cues[0]['text'] and result['translation'] == '译文'
    assert result['start_ms'] == 59001 and result['end_ms'] == 61234


def make_delivery(settings, monkeypatch):
    qwen = settings.source / '歌曲Qwen全量重转-2026-12-03'
    (qwen / '逐录音').mkdir(parents=True)
    (qwen / 'srt').mkdir()
    (settings.source / 'original').mkdir()
    delivery = settings.source / 'selected/srt'
    delivery.mkdir(parents=True)
    for rid in ['0123abcd', 'abcd0123']:
        metadata = dict(id=rid, title=rid, artist='Test artist', duration_seconds=10)
        (qwen / '逐录音' / f'{rid}.json').write_text(dumps(metadata))
        (qwen / 'srt' / f'{rid}.srt').write_text('1\n00:00:01,000 --> 00:00:02,000\nOld draft\n')
        (settings.source / 'original' / f'{rid}.opus').write_bytes(b'OggS')
    (delivery / '0123abcd.srt').write_text('1\n00:00:01,000 --> 00:00:10,006\n测试译词\nSelected original\n')
    (delivery.parent / 'cues.tsv').write_text('id\tcue\tstatus\tnew_start\tnew_end\n0123abcd\t1\treview\t1\t10.006\n')
    settings.subtitle_dir = delivery
    settings.sample_limit = 0
    monkeypatch.setattr('server.probe_audio_duration', lambda path: 10006)
    return delivery


def test_selected_delivery_imports_only_its_ids_and_preserves_times(tmp_path, monkeypatch):
    settings = Settings(source=tmp_path, state=tmp_path / 'state', frontend=tmp_path / 'absent')
    client = TestClient(create_app(settings))
    make_delivery(settings, monkeypatch)
    result = seed_catalog(settings)
    assert result['imported'] == 1 and result['cue_count'] == 1 and result['uncertain_cues'] == 1
    tracks = client.get('/api/tracks').json()
    assert [t['id'] for t in tracks] == ['0123abcd']
    track = client.get('/api/tracks/0123abcd').json()
    cue = track['cues'][0]
    assert cue['text'] == 'Selected original' and cue['translation'] == '测试译词'
    assert cue['end_ms'] == track['duration_ms'] == 10006
    assert cue['uncertain'] and track['baseline_id']
    assert not track['lyrics_checked'] and not track['timing_checked']


def test_selected_delivery_requires_matching_game_recording(tmp_path, monkeypatch):
    settings = Settings(source=tmp_path, state=tmp_path / 'state')
    create_app(settings)
    make_delivery(settings, monkeypatch)
    (settings.source / 'original/0123abcd.opus').unlink()
    with pytest.raises(RuntimeError, match='找不到对应游戏原音'):
        seed_catalog(settings)
    with connection(settings) as db:
        assert db.execute('SELECT count(*) FROM tracks').fetchone()[0] == 0


def test_selected_delivery_checks_review_evidence_matches_subtitles(tmp_path, monkeypatch):
    settings = Settings(source=tmp_path, state=tmp_path / 'state')
    create_app(settings)
    delivery = make_delivery(settings, monkeypatch)
    (delivery.parent / 'cues.tsv').write_text('id\tcue\tstatus\tnew_start\tnew_end\n0123abcd\t1\treview\t2\t10.006\n')
    with pytest.raises(ValueError, match='交付时间不一致'):
        seed_catalog(settings)


def test_replacing_unedited_trial_keeps_database_backup(env, monkeypatch):
    client, settings, original = env
    make_delivery(settings, monkeypatch)
    result = seed_catalog(settings, replace_unedited=True)
    assert result['backup'] and Path(result['backup']).is_file()
    import sqlite3
    with sqlite3.connect(result['backup']) as before:
        assert json.loads(before.execute('SELECT cues FROM tracks').fetchone()[0]) == original
    assert client.get('/api/tracks/0123abcd').json()['cues'][0]['text'] == 'Selected original'


def test_replacing_catalogue_cannot_discard_collaboration(env):
    client, settings, original = env
    response, _ = proposal(client, original)
    assert response.status_code == 201
    with pytest.raises(RuntimeError, match='已有提交或修订'):
        seed_catalog(settings, replace_unedited=True)
    assert client.get('/api/tracks/0123abcd').json()['cues'] == original
    assert client.get('/api/stats').json()['pending'] == 1


def test_old_browser_draft_cannot_replace_new_baseline(env, monkeypatch):
    client, settings, _ = env
    make_delivery(settings, monkeypatch)
    seed_catalog(settings, replace_unedited=True)
    track = client.get('/api/tracks/0123abcd').json()
    modified = track['cues']; modified[0]['translation'] = 'Another translation'
    body = dict(base_revision=0, author='Tester', cues=modified)
    assert client.post('/api/tracks/0123abcd/submissions', json=body).status_code == 409
    body['baseline_id'] = track['baseline_id']
    assert client.post('/api/tracks/0123abcd/submissions', json=body).status_code == 201


def voter(client, ip):
    return TestClient(client.app, client=(ip, 50000))


def vote_payload(client):
    track = client.get('/api/tracks/0123abcd').json()
    return dict(baseline_id=track['baseline_id'], revision=track['revision'],
                lyrics_checked=True, timing_checked=True)


def three_votes(client):
    body = vote_payload(client)
    for ip in ['198.51.100.1', '198.51.100.2', '198.51.100.3']:
        response = voter(client, ip).post('/api/tracks/0123abcd/votes', json=body)
        assert response.status_code == 200
    return body


def test_three_distinct_ips_confirm_current_version_everywhere(env):
    client, settings, cues = env
    body = vote_payload(client)
    for count in [1, 2, 3]:
        response = voter(client, f'198.51.100.{count}').post('/api/tracks/0123abcd/votes', json=body)
        data = response.json()
        assert data['count'] == count and data['required'] == 3
        assert data['completed'] is (count == 3)
    track = client.get('/api/tracks/0123abcd').json()
    assert track['lyrics_checked'] and track['timing_checked']
    assert track['verification_source'] == 'community' and track['vote_count'] == 3
    assert track['cues'] == cues and track['revision'] == 0
    assert client.get('/api/tracks').json()[0]['vote_count'] == 3
    stats = client.get('/api/stats').json()
    assert stats['completed'] == 1 and stats['uncertain_tracks'] == 0 and stats['uncertain_cues'] == 0
    with connection(settings) as db:
        assert db.execute('SELECT lyrics_checked FROM tracks').fetchone()[0] == 0


def test_same_ip_has_one_persistent_vote_despite_headers_cookies_and_restart(env):
    client, settings, _ = env
    body = vote_payload(client)
    for ip_header in ['203.0.113.1', '203.0.113.2', '203.0.113.3']:
        response = voter(client, '198.51.100.9').post('/api/tracks/0123abcd/votes', json=body,
            headers={'X-Forwarded-For': ip_header, 'X-Real-IP': ip_header, 'Forwarded': f'for={ip_header}'})
        assert response.json()['count'] == 1
    restarted = TestClient(create_app(settings), client=('198.51.100.9', 60000))
    status = restarted.get('/api/tracks/0123abcd/votes').json()
    assert status['count'] == 1 and status['voted'] and not status['completed']
    assert restarted.post('/api/tracks/0123abcd/votes', json=body).json()['count'] == 1


def test_equivalent_ip_representations_do_not_add_votes(env):
    client, _, _ = env
    body = vote_payload(client)
    for ip in ['198.51.100.12', '::ffff:198.51.100.12']:
        assert voter(client, ip).post('/api/tracks/0123abcd/votes', json=body).json()['count'] == 1
    for ip in ['2001:db8::1', '2001:0db8:0:0:0:0:0:1']:
        assert voter(client, ip).post('/api/tracks/0123abcd/votes', json=body).json()['count'] == 2


def test_new_revision_requires_fresh_votes_and_rejects_stale_votes(env):
    client, settings, cues = env
    old = three_votes(client)
    proposal_response, _ = proposal(client, cues)
    login(client, settings)
    assert client.post(f'/api/submissions/{proposal_response.json()["id"]}/review', json={'action': 'accept'}).status_code == 200
    actor = voter(client, '198.51.100.1')
    current = actor.get('/api/tracks/0123abcd/votes').json()
    assert current['count'] == 0 and not current['voted'] and not current['completed']
    assert client.get('/api/stats').json()['completed'] == 0
    assert actor.post('/api/tracks/0123abcd/votes', json=old).status_code == 409
    assert actor.post('/api/tracks/0123abcd/votes', json=vote_payload(client)).json()['count'] == 1
    with connection(settings) as db:
        assert db.execute('SELECT count(*) FROM track_votes').fetchone()[0] == 4


def test_baseline_changes_also_invalidate_votes(env):
    client, settings, _ = env
    actor = voter(client, '198.51.100.1')
    old = vote_payload(client)
    assert actor.post('/api/tracks/0123abcd/votes', json=old).json()['count'] == 1
    with connection(settings) as db:
        db.execute("UPDATE tracks SET baseline_id='new-baseline'")
    assert actor.get('/api/tracks/0123abcd/votes').json()['count'] == 0
    assert actor.post('/api/tracks/0123abcd/votes', json=old).status_code == 409
    assert actor.post('/api/tracks/0123abcd/votes', json=vote_payload(client)).json()['count'] == 1


def test_withdraw_only_removes_own_vote_and_updates_completion(env):
    client, _, _ = env
    body = three_votes(client)
    version = {k: body[k] for k in ['baseline_id', 'revision']}
    outsider = voter(client, '203.0.113.1')
    assert outsider.request('DELETE', '/api/tracks/0123abcd/votes', json=version).json()['count'] == 3
    actor = voter(client, '198.51.100.1')
    result = actor.request('DELETE', '/api/tracks/0123abcd/votes', json=version).json()
    assert result['count'] == 2 and not result['voted'] and not result['completed']
    assert client.get('/api/stats').json()['completed'] == 0
    assert actor.post('/api/tracks/0123abcd/votes', json=body).json()['count'] == 3


def test_withdraw_does_not_erase_maintainer_verification(env):
    client, settings, _ = env
    three_votes(client)
    with connection(settings) as db:
        db.execute('UPDATE tracks SET lyrics_checked=1,timing_checked=1')
    result = voter(client, '198.51.100.1').request('DELETE', '/api/tracks/0123abcd/votes',
        json={'baseline_id': '', 'revision': 0}).json()
    assert result['count'] == 2 and result['completed'] and result['verification_source'] == 'reviewer'


@pytest.mark.parametrize('patch', [{'lyrics_checked': False}, {'timing_checked': False}, {'ip': '203.0.113.3'}])
def test_vote_requires_both_confirmations_and_no_client_supplied_ip(env, patch):
    client, _, _ = env
    body = vote_payload(client); body.update(patch)
    assert voter(client, '198.51.100.1').post('/api/tracks/0123abcd/votes', json=body).status_code == 422
    assert client.get('/api/tracks/0123abcd/votes').json()['count'] == 0


def test_unidentifiable_ip_or_missing_lyrics_cannot_vote(env):
    client, settings, _ = env
    body = vote_payload(client)
    assert client.post('/api/tracks/0123abcd/votes', json=body).status_code == 400
    with connection(settings) as db:
        db.execute('UPDATE tracks SET cue_count=0')
    assert voter(client, '198.51.100.1').post('/api/tracks/0123abcd/votes', json=body).status_code == 422


def test_concurrent_same_ip_votes_are_atomic_and_store_no_plain_ip(env):
    from concurrent.futures import ThreadPoolExecutor
    client, settings, _ = env
    body = vote_payload(client)
    def cast(_):
        return voter(client, '198.51.100.44').post('/api/tracks/0123abcd/votes', json=body)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(cast, range(12)))
    assert all(r.status_code == 200 and r.json()['count'] == 1 for r in results)
    with connection(settings) as db:
        rows = db.execute('SELECT * FROM track_votes').fetchall()
    assert len(rows) == 1 and len(rows[0]['voter_key']) == 64
    assert '198.51.100.44' not in str(dict(rows[0]))
    assert (settings.state / 'voting-key.txt').stat().st_mode & 0o777 == 0o600


def test_community_verified_baseline_is_included_in_export(env):
    client, settings, _ = env
    three_votes(client); login(client, settings)
    archive = zipfile.ZipFile(io.BytesIO(client.get('/api/export').content))
    assert 'bilingual/0123abcd.srt' in archive.namelist()
    row = json.loads(archive.read('revisions.json'))[0]
    assert row['revision'] == 0 and row['vote_count'] == 3 and row['verification_source'] == 'community'


def test_catalogue_replacement_preserves_votes(env):
    client, settings, _ = env
    voter(client, '198.51.100.1').post('/api/tracks/0123abcd/votes', json=vote_payload(client))
    with pytest.raises(RuntimeError, match='投票'):
        seed_catalog(settings, replace_unedited=True)
    assert client.get('/api/tracks/0123abcd/votes').json()['count'] == 1


@pytest.mark.parametrize('status,flag', [('ready', False), ('repaired', False), ('review_required', True)])
def test_explicit_review_policy_uses_delivery_status_not_diagnostic_tags(tmp_path, monkeypatch, status, flag):
    settings = Settings(source=tmp_path, state=tmp_path / 'state', frontend=tmp_path / 'absent')
    client = TestClient(create_app(settings))
    delivery = make_delivery(settings, monkeypatch)
    (delivery.parent / 'summary.json').write_text(dumps({'delivery_policy': {'version': 'accepted-baseline-v3'}}))
    (delivery / '0123abcd.srt').write_text('1\n00:00:01,000 --> 00:00:10,006\n[待核] 测试译词\n[时间待核] Selected original\n')
    (delivery.parent / 'cues.tsv').write_text(f'id\tcue\tstatus\tnew_start\tnew_end\tdiagnostic_status\n0123abcd\t1\t{status}\t1\t10.006\treview\n')
    seed_catalog(settings)
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'][0]['uncertain'] is flag
    assert track['review_policy'] == 'accepted-baseline-v3'
    assert track['cues'][0]['translation'] == '测试译词'
    assert track['cues'][0]['text'] == 'Selected original'
    with connection(settings) as db:
        raw = json.loads(db.execute('SELECT cues FROM tracks').fetchone()[0])
    assert '[待核]' in raw[0]['translation']
    assert '[时间待核]' in raw[0]['text']
    assert not track['lyrics_checked'] and not track['timing_checked']


def test_internal_review_labels_are_separate_from_lyric_content():
    assert lyric_text('[待核] [时间待核] [原词待核] Keep these words') == 'Keep these words'
    assert lyric_text('【待复核】[词义待核][译词待核] 这句译词') == '这句译词'
    assert lyric_text('[歌词听辨待核]') == ''
    assert lyric_text('[反复呼喊，词句待核]') == '[反复呼喊]'
    assert lyric_text('[时间待核]\nFirst line\nSecond line') == 'First line\nSecond line'
    for actual_content in ['[Chorus] Keep singing', '[听不清的歌词]', '[无词人声]', 'We are waiting']:
        assert lyric_text(actual_content) == actual_content


def test_annotated_sources_have_clean_api_and_exports_without_changing_state(env):
    client, settings, cues = env
    annotated = json.loads(dumps(cues))
    annotated[0].update(text='[原词待核] Synthetic line one', translation='[待核][时间待核] 测试句一')
    with connection(settings) as db:
        db.execute('UPDATE tracks SET initial_cues=?,cues=?', (dumps(annotated), dumps(annotated)))
    three_votes(client)
    login(client, settings)
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'] == cues and track['revision'] == 0 and track['vote_count'] == 3
    assert track['uncertain_count'] == 1 and track['cues'][0]['uncertain'] is True
    for format in ['srt', 'lrc', 'json']:
        response = client.get(f'/api/tracks/0123abcd/export?format={format}')
        assert response.status_code == 200 and '待核' not in response.text
        assert 'Synthetic line one' in response.text
    archive = zipfile.ZipFile(io.BytesIO(client.get('/api/export').content))
    for name in ['bilingual/0123abcd.srt', 'original/0123abcd.srt']:
        assert '待核' not in archive.read(name).decode()
    with connection(settings) as db:
        stored = db.execute('SELECT initial_cues,cues,revision FROM tracks').fetchone()
    assert json.loads(stored['initial_cues']) == annotated
    assert json.loads(stored['cues']) == annotated and stored['revision'] == 0
    for payload in [cues, annotated]:
        response = client.post('/api/tracks/0123abcd/submissions', json={
            'base_revision': 0, 'author': 'Tester', 'cues': payload})
        assert response.status_code == 422 and '还没有修改' in response.json()['detail']


def test_submissions_and_history_do_not_reintroduce_internal_labels(env):
    client, settings, cues = env
    annotated = json.loads(dumps(cues))
    annotated[0]['translation'] = '[待核] 测试句一'
    with connection(settings) as db:
        db.execute('UPDATE tracks SET initial_cues=?,cues=?', (dumps(annotated), dumps(annotated)))
    response, new = proposal(client, annotated, text='[原词待核] Corrected words')
    assert response.status_code == 201
    sid = response.json()['id']
    detail = client.get(f'/api/submissions/{sid}').json()
    assert detail['base_cues'] == cues
    assert detail['cues'] == lyric_cues(new)
    with connection(settings) as db:
        saved = json.loads(db.execute('SELECT cues FROM submissions WHERE id=?', (sid,)).fetchone()[0])
    assert saved[0]['text'] == 'Corrected words' and saved[0]['translation'] == '测试句一'
    login(client, settings)
    assert client.post(f'/api/submissions/{sid}/review', json={'action': 'accept'}).status_code == 200
    assert client.post(f'/api/submissions/{sid}/revert').status_code == 200
    assert client.get('/api/tracks/0123abcd').json()['cues'] == cues


def test_submission_with_only_an_internal_label_is_not_a_lyric(env):
    client, _, cues = env
    response, _ = proposal(client, cues, text='[原词待核]')
    assert response.status_code == 422 and '缺少原语歌词' in response.json()['detail']


def test_unknown_lyric_can_be_blank_internally_and_is_not_exported_as_lyrics(env):
    client, settings, cues = env
    new = json.loads(dumps(cues))
    new[0].update(text='', translation='', uncertain=True)
    response = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'cues': new})
    assert response.status_code == 201
    login(client, settings)
    assert client.post(f'/api/submissions/{response.json()["id"]}/review', json={'action': 'accept'}).status_code == 200
    current = client.get('/api/tracks/0123abcd').json()
    assert len(current['cues']) == 2 and current['cues'][0]['text'] == ''
    assert current['cues'][0]['uncertain'] is True
    srt = client.get('/api/tracks/0123abcd/export?format=srt').text
    assert srt.startswith('1\n00:00:02,500 --> 00:00:04,000\n')
    assert 'Synthetic line two' in srt and '00:00:01,000' not in srt
    lrc = client.get('/api/tracks/0123abcd/export?format=lrc').text
    assert lrc == '[00:02.50]Synthetic line two\n'


def test_blank_lyric_without_review_flag_is_rejected(env):
    client, _, cues = env
    new = json.loads(dumps(cues)); new[0].update(text='', uncertain=False)
    assert client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'cues': new}).status_code == 422


def test_retired_empty_interval_does_not_block_editing_other_lyrics(env):
    client, settings, cues = env
    baseline = json.loads(dumps(cues))
    baseline[0].update(text='', translation='', uncertain=False)
    with connection(settings) as db:
        db.execute('UPDATE tracks SET initial_cues=?,cues=?,uncertain_count=0',
                   (dumps(baseline), dumps(baseline)))
    edited = json.loads(dumps(baseline));edited[1]['text'] = 'Another corrected line'
    result = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'cues': edited})
    assert result.status_code == 201
    login(client, settings)
    assert client.post(f'/api/submissions/{result.json()["id"]}/review', json={'action': 'accept'}).status_code == 200
    current = client.get('/api/tracks/0123abcd').json()
    assert current['cues'][0] == baseline[0] and current['uncertain_count'] == 0
    assert 'Another corrected line' in client.get('/api/tracks/0123abcd/export?format=srt').text


@pytest.mark.parametrize('change', [dict(start_ms=1100), dict(end_ms=1900), dict(translation='New orphan translation')])
def test_unflagged_empty_inheritance_requires_the_existing_interval_to_stay_unchanged(env, change):
    client, settings, cues = env
    baseline = json.loads(dumps(cues));baseline[0].update(text='', translation='', uncertain=False)
    with connection(settings) as db:
        db.execute('UPDATE tracks SET cues=?', (dumps(baseline),))
    edited = json.loads(dumps(baseline));edited[0].update(change)
    result = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'cues': edited})
    assert result.status_code == 422 and '缺少原语歌词' in result.json()['detail']


def test_curated_review_revisions_record_the_actual_method_and_author(env):
    _, settings, cues = env
    with connection(settings) as db:
        track = dict(db.execute('SELECT * FROM tracks').fetchone())
        plan = dict(tracks={'0123abcd': track}, rejected={}, author='逐句原词复核',
                    kind='manual_reference_review', reviewer_note='外部原词逐项复核，时间保持待核。',
                    notes={'0123abcd': '将同一句的后半段归回正确字幕行。'},
                    outcomes=[dict(id='0123abcd', index=0, status='candidate', old=cues[0],
                                   new={**cues[0], 'text': 'Reviewed source phrase'})])
        assert apply_plan(db, plan) == 1
        event = db.execute('SELECT * FROM submissions').fetchone()
        assert event['author'] == '逐句原词复核' and event['kind'] == 'manual_reference_review'
        assert event['note'] == plan['notes']['0123abcd']
        assert event['reviewer_note'] == plan['reviewer_note']


def test_external_lyrics_have_no_release_timestamps_or_credit_lines():
    assert original_lines('[ar:Artist]\n[00:00.00]作词：作者\n[00:02.00][00:12.00]First line\n[00:05.00]\n[00:06.00]Second line', True) == ['First line', 'Second line']
    assert original_lines('First line\n\nSecond line', False) == ['First line', 'Second line']


def test_attach_external_lyrics_preserves_game_cues_revisions_flags_and_votes(env, tmp_path):
    client, settings, cues = env
    voter(client, '198.51.100.1').post('/api/tracks/0123abcd/votes', json=vote_payload(client))
    (tmp_path / 'original.lrc').write_text('[00:55.00]First reference line\n[01:20.00]Second reference line')
    catalog = tmp_path / 'catalog.jsonl'
    catalog.write_text(dumps(dict(ids=['0123abcd'], title='Test recording', artist='Test artist',
        original=dict(file='original.lrc', source='网易云原始接口', url='https://music.163.com/song?id=123', timed=True))))
    with connection(settings) as db:
        before = dict(db.execute('SELECT * FROM tracks').fetchone())
        result = attach_references(db, catalog)
        after = dict(db.execute('SELECT * FROM tracks').fetchone())
    assert result['external_lyric_recordings'] == 1
    assert {k: v for k, v in before.items() if k not in {'reference_url', 'lyric_reference'}} == {
        k: v for k, v in after.items() if k not in {'reference_url', 'lyric_reference'}}
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'] == cues and track['revision'] == 0 and track['vote_count'] == 1
    assert not track['lyrics_checked'] and not track['timing_checked']
    assert track['lyric_reference']['source'] == '网易云音乐'
    assert track['lyric_reference']['lines'] == ['First reference line', 'Second reference line']
    assert '00:55' not in dumps(track['lyric_reference'])
    assert client.get('/api/tracks/0123abcd/export?format=srt').text == make_srt(cues, True)


def test_external_reference_catalog_validation_is_atomic(env, tmp_path):
    _, settings, _ = env
    (tmp_path / 'original.txt').write_text('A reference line')
    row = dict(ids=['0123abcd'], title='Test recording', artist='Test artist',
        original=dict(file='original.txt', source='LRCLIB', url='https://lrclib.net/api/get/123', timed=False))
    invalid = {**row, 'title': 'Another recording'}
    catalog = tmp_path / 'catalog.jsonl'
    catalog.write_text(dumps(row) + '\n' + dumps(invalid))
    with connection(settings) as db:
        with pytest.raises(ValueError, match='曲目与录音目录不一致'):
            attach_references(db, catalog)
        assert db.execute('SELECT lyric_reference FROM tracks').fetchone()[0] == ''


def test_context_gap_is_recovered_without_changing_input_cues():
    cues = [{'text': 'Left anchor'}, {'text': '[Unclear lyrics]'}, {'text': 'Right anchor'}]
    before = dumps(cues)
    result = context_candidates(cues, ['Left anchor', 'Missing source phrase', 'Right anchor'], [1])
    assert result[1]['text'] == 'Missing source phrase' and result[1]['reference_line'] == 2
    assert dumps(cues) == before


def test_multiple_context_gaps_do_not_absorb_preceding_parenthetical_adlibs():
    cues = [{'text': 'Left anchor'}, {'text': '[unclear]'}, {'text': '[unclear]'}, {'text': 'Right anchor'}]
    result = context_candidates(cues, ['Left anchor (echo)', 'First missing line', 'Second missing line', 'Right anchor'], [1, 2])
    assert result[1]['text'] == 'First missing line'
    assert result[2]['text'] == 'Second missing line'


@pytest.mark.parametrize('lines', [
    ['Left anchor', 'First possible phrase', 'Right anchor', 'Left anchor', 'Different possible phrase', 'Right anchor'],
    ['Left anchor', 'Right anchor'],
    ['Unrelated words', 'No matching context'],
])
def test_ambiguous_or_absent_reference_gap_is_not_invented(lines):
    cues = [{'text': 'Left anchor'}, {'text': '[unclear]'}, {'text': 'Right anchor'}]
    assert context_candidates(cues, lines, [1])[1]['status'] == 'unresolved'


def test_explicit_other_artist_source_header_is_rejected():
    ref = dict(title='Same Title', artists=['Correct Artist'], lines=['Other Artist - Same Title', 'Unrelated text'])
    assert source_conflict(ref)
    ref['lines'][0] = 'Correct Artist - Same Title'
    assert not source_conflict(ref)


def test_context_revision_preserves_timing_flags_baseline_and_history(env, tmp_path):
    client, settings, _ = env
    cues = [dict(id='0123abcd-0001', start_ms=1000, end_ms=2000, text='Left anchor', translation='左边', uncertain=True),
            dict(id='0123abcd-0002', start_ms=2100, end_ms=2400, text='[unclear]', translation='[听不清的歌词]', uncertain=True),
            dict(id='0123abcd-0003', start_ms=2500, end_ms=4000, text='Right anchor', translation='右边', uncertain=False)]
    reference = dict(source='Test source', url='https://example.org/source', title='Test recording', artists=['Test artist'],
                     lines=['Left anchor', 'Recovered source phrase', 'Right anchor'])
    with connection(settings) as db:
        db.execute('UPDATE tracks SET initial_cues=?,cues=?,cue_count=3,uncertain_count=2,lyric_reference=?', (dumps(cues), dumps(cues), dumps(reference)))
    three_votes(client)
    issues = [dict(id='0123abcd', title='Test recording', artist='Test artist', cue='2', review_kind='unrecognized_lyrics'),
              dict(id='0123abcd', title='Test recording', artist='Test artist', cue='1', review_kind='unresolved_timing')]
    with connection(settings) as db:
        plan = build_plan(db, issues, {}, tmp_path)
        assert [i['status'] for i in plan['outcomes']] == ['candidate', 'timing_review']
        assert apply_plan(db, plan) == 1
    track = client.get('/api/tracks/0123abcd').json()
    assert track['cues'][1]['text'] == 'Recovered source phrase' and track['cues'][1]['translation'] == ''
    assert track['cues'][1]['uncertain'] is True and track['uncertain_count'] == 2
    assert track['revision'] == 1 and track['vote_count'] == 0 and track['baseline_id'] == ''
    assert not track['lyrics_checked'] and not track['timing_checked']
    assert [(c['id'], c['start_ms'], c['end_ms']) for c in track['cues']] == [(c['id'], c['start_ms'], c['end_ms']) for c in cues]
    with connection(settings) as db:
        assert json.loads(db.execute('SELECT initial_cues FROM tracks').fetchone()[0]) == cues
        assert db.execute('SELECT COUNT(*) FROM track_votes').fetchone()[0] == 3
        event = db.execute('SELECT * FROM submissions').fetchone()
        assert event['kind'] == 'context_repair' and event['status'] == 'accepted'
        sid = event['id']
    login(client, settings)
    assert client.post(f'/api/submissions/{sid}/revert').status_code == 200
    assert client.get('/api/tracks/0123abcd').json()['cues'] == cues


def test_context_plan_cannot_overwrite_concurrent_user_changes(env, tmp_path):
    _, settings, _ = env
    with connection(settings) as db:
        plan = dict(tracks={'0123abcd': dict(db.execute('SELECT * FROM tracks').fetchone())},
                    rejected={'0123abcd': 'wrong source'}, outcomes=[])
    with connection(settings) as db:
        db.execute('UPDATE tracks SET revision=1')
    with connection(settings) as db:
        with pytest.raises(ValueError, match='已有新改动'):
            apply_plan(db, plan)
        assert db.execute('SELECT COUNT(*) FROM submissions').fetchone()[0] == 0


def test_review_policy_change_preserves_votes_but_rejects_old_edit_snapshots(env):
    client, settings, cues = env
    three_votes(client)
    refreshed = json.loads(dumps(cues));refreshed[0]['uncertain'] = False
    with connection(settings) as db:
        db.execute('UPDATE tracks SET cues=?,initial_cues=?,uncertain_count=0,review_policy=?',
                   (dumps(refreshed), dumps(refreshed), 'accepted-baseline-v3'))
    track = client.get('/api/tracks/0123abcd').json()
    assert track['revision'] == 0 and track['baseline_id'] == ''
    assert track['vote_count'] == 3 and track['lyrics_checked'] and track['timing_checked']
    assert voter(client, '198.51.100.1').get('/api/tracks/0123abcd/votes').json()['voted']
    response, modified = proposal(client, refreshed)
    assert response.status_code == 409
    result = client.post('/api/tracks/0123abcd/submissions', json={
        'base_revision': 0, 'author': 'Tester', 'review_policy': 'accepted-baseline-v3', 'cues': modified})
    assert result.status_code == 201


def test_stale_policy_submission_cannot_restore_old_review_flags(env):
    client, settings, cues = env
    response, _ = proposal(client, cues)
    with connection(settings) as db:
        db.execute("UPDATE tracks SET review_policy='accepted-baseline-v3'")
    login(client, settings)
    sid = response.json()['id']
    assert client.post(f'/api/submissions/{sid}/review', json={'action': 'accept'}).status_code == 409
    assert client.post(f'/api/submissions/{sid}/review', json={'action': 'reject'}).status_code == 200


def test_stale_policy_revert_cannot_restore_old_review_flags(env):
    client, settings, cues = env
    response, _ = proposal(client, cues)
    login(client, settings);sid = response.json()['id']
    assert client.post(f'/api/submissions/{sid}/review', json={'action': 'accept'}).status_code == 200
    with connection(settings) as db:
        db.execute("UPDATE tracks SET review_policy='accepted-baseline-v3'")
    assert client.post(f'/api/submissions/{sid}/revert').status_code == 409
