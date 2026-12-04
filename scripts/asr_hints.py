"""Select a small ASR glossary from verified resource metadata."""
import json


def load_profiles(path):
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict) or not raw.keys() <= {'stations', 'programs', 'categories', 'resources'}:
        raise ValueError('ASR 词表只接受 stations、programs、categories、resources')
    profiles = {}
    for scope, entries in raw.items():
        if not isinstance(entries, dict):
            raise ValueError(f'{scope} 应按名称或 ID 分组')
        profiles[scope] = {}
        for key, entry in entries.items():
            if (not isinstance(entry, dict) or not entry.keys() <= {'terms', 'context'}
                    or not isinstance(entry.get('terms', []), list)
                    or not all(isinstance(term, str) and term.strip() for term in entry.get('terms', []))
                    or not isinstance(entry.get('context', ''), str)
                    or len(entry.get('context', '')) > 400):
                raise ValueError(f'ASR 词表项有误：{scope}/{key}')
            profiles[scope][key.strip().casefold()] = entry
    return profiles


def select_hints(track, profiles, mode):
    refs = track.get('refs', [])
    cats = {r.get('category') for r in refs}
    stations = {r['station'].strip().casefold() for r in refs if r.get('station')}
    programs = {r['program'].strip().casefold() for r in refs if r.get('program')}
    official = (track.get('official_program_names') or {}).get('en')
    program = official.strip().casefold() if official else next(iter(programs)) if len(programs) == 1 else ''

    scoped = [('resources', track['audio_id'].casefold())]
    if 'advert' not in cats:
        if program:
            scoped.append(('programs', program))
        if len(stations) == 1 and cats & {'banter', 'ident', 'show', 'speech', 'talk'}:
            scoped.append(('stations', next(iter(stations))))
        if len(cats) == 1 and None not in cats:
            scoped.append(('categories', next(iter(cats))))

    words, context = {}, ''
    for scope, key in scoped:
        entry = profiles.get(scope, {}).get(key, {})
        for term in entry.get('terms', []):
            words.setdefault(term.strip().casefold(), term.strip())
        context = context or entry.get('context', '').strip()

    words = list(words.values())[:12]
    if not context and words:
        names = 'Names associated with this recording: '
        for word in words:
            addition = ('; ' if not names.endswith(': ') else '') + word
            if len(names) + len(addition) + 1 > 400:
                break
            names += addition
        if not names.endswith(': '):
            context = names + '.'
    return hint_options(words if mode in ('hotwords', 'both') else [],
                        context if mode in ('context', 'both') else '')


def hint_options(words=(), context=''):
    if len(words) > 12:
        raise ValueError('单次请求最多提供 12 个热词')
    if len(context) > 400:
        raise ValueError('背景说明不能超过 400 字符')
    result = {}
    words = [term.strip() for term in words]
    if words:
        if not all(words):
            raise ValueError('热词不能为空')
        result['vocabulary'] = dict.fromkeys(words, 3)
    if context.strip():
        result['context'] = context.strip()
    return result
