"""Bounded song presentation from confirmed game-recording timelines."""
import json


def song_metadata(encoded):
    try:
        info = json.loads(encoded or '{}')
    except (ValueError, TypeError):
        return None
    if not isinstance(info, dict) or not isinstance(info.get('categories'), list) or 'music' not in info['categories']:
        return None
    title, artist = info.get('title'), info.get('artist', '')
    if not isinstance(title, str) or not title.strip() or not isinstance(artist, str):
        return None
    return dict(title=title.strip(), artist=artist.strip(), instrumental=info.get('instrumental') is True)


def song_snapshot(metadata, cues, line, duration, offset, now):
    if not metadata or line.state != 'LOCKED' or now >= line.expires:
        return None
    position = line.pos + now - line.stamp
    if not 0 <= position <= duration:
        return None
    at = position + offset
    current = next((i for i in range(len(cues)-1, -1, -1)
                    if cues[i][0] <= at < cues[i][1]), -1)
    deadline = min(line.expires, line.stamp + duration - line.pos)
    if current >= 0:
        deadline = min(deadline, line.stamp + cues[current][1] - line.pos - offset)
    else:
        following = next((cue[0] for cue in cues if cue[0] > at), None)
        if following is not None:
            deadline = min(deadline, line.stamp + following - line.pos - offset)
    if deadline <= now:
        return None
    window = []
    if current >= 0:
        for i in range(max(0, current-1), min(len(cues), current+2)):
            a, b, original, translation, _ = cues[i]
            window.append(dict(index=i, start_seconds=a, end_seconds=b,
                               original=original or '', translation=translation or ''))
    return dict(metadata, audio_id=line.audio_id, current_index=current, cues=window,
                position_seconds=round(at, 3), playout_us=round(line.stamp*1_000_000),
                valid_until_us=round(deadline*1_000_000))


def presentation_key(music):
    if music is None:
        return None
    return (music['audio_id'], music['title'], music['artist'], music['instrumental'],
            music['current_index'], music['valid_until_us'],
            tuple((c['index'], c['start_seconds'], c['end_seconds'], c['original'], c['translation'])
                  for c in music['cues']))
