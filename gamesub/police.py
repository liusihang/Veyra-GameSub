"""Match an English utterance against a single archive grammar, then render its reviewed Chinese."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
import csv
import re
import threading
import time

SLOT = re.compile(r'(\{[^{}]+\})')
POLICE = re.compile(r'\b(?:suspects?|units?|dispatch|visual|pursuit|officers?|police|backup|custody|dispatching|perimeter|stand down)\b')
VEHICLE_RULE = 'dispatch: suspect automobile description pt 1 - direction'
STAND_DOWN = 'dispatch: all units stand down'
LOST = {'commentary: lost eyes on suspect', 'dispatch: copy unit lost visual'}
FOUND = {'commentary: regained visual single suspect', 'commentary: regained visual two suspects',
         'commentary: regained visual multiple suspects'}


def tokens(text):
    text = text.lower().replace('’', "'").replace("'", '')
    text = re.sub(r'\b(north|south|east|west) bound\b', r'\1bound', text)
    return tuple(re.findall(r'[^\W_]+', text))


@dataclass(frozen=True)
class Line:
    uid: str
    rule: str
    pattern: tuple
    zh: str


@dataclass(frozen=True)
class Hit:
    uid: str
    rule: str
    zh: str
    slots: tuple


class Grammar:
    def __init__(self, csv_path):
        self.roots = defaultdict(list)
        self.values = defaultdict(lambda: defaultdict(list))
        with open(csv_path, encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                parts = tuple(item for s in SLOT.split(row['en']) if s
                              for item in ((s,) if s.startswith('{') else tokens(s)))
                if not parts:
                    continue
                if Counter(SLOT.findall(row['en'])) != Counter(SLOT.findall(row['zh'])):
                    raise ValueError('inconsistent placeholders: ' + row['id'])
                line = Line(row['id'], row['rule'], parts, row['zh'])
                first = None if parts[0].startswith('{') else parts[0]
                grammar = row['grammar']
                if row['root'] == '1':
                    self.roots[first].append((grammar, line))
                else:
                    self.values[grammar, row['rule']][first].append(line)

    def match(self, utterance):
        words = tokens(utterance)
        # In a mixed game track, short generic acknowledgements are weak evidence of the channel.
        if not 4 <= len(words) <= 64 or not POLICE.search(' '.join(words)):
            return None

        @lru_cache(maxsize=None)
        def slot_values(grammar, slot, pos, depth):
            if pos >= len(words) or depth >= 5:
                return ()
            options = self.values.get((grammar, slot), {})
            result = set()
            for key in (words[pos], None):
                for line in options.get(key, ()):
                    for end, zh, _ in parse(grammar, line, pos, depth + 1):
                        result.add((end, zh))
            return tuple(sorted(result))

        def parse(grammar, line, start, depth):
            states = [(start, ())]
            for atom in line.pattern:
                nxt = []
                for pos, filled in states:
                    if pos >= len(words):
                        continue
                    if atom.startswith('{'):
                        for end, value in slot_values(grammar, atom[1:-1], pos, depth):
                            nxt.append((end, filled + ((atom, value),)))
                    elif atom == words[pos]:
                        nxt.append((pos + 1, filled))
                states = nxt
                if not states:
                    break
            for end, filled in states:
                vals = defaultdict(list)
                for atom, value in filled:
                    vals[atom].append(value)
                zh = SLOT.sub(lambda m: vals[m[0]].pop(0), line.zh)
                yield end, zh, filled

        results = {}
        for key in (words[0], None):
            for grammar, line in self.roots.get(key, ()):
                for end, zh, slots in parse(grammar, line, 0, 0):
                    if end == len(words):
                        hit = Hit(line.uid, line.rule, zh, slots)
                        # Equivalent archive variants can have different rule names; require identical display.
                        signature = zh, status_update(hit)
                        results[signature] = hit
                        if len(results) > 1:
                            return None
        return next(iter(results.values()), None)


def status_update(hit):
    rule = hit.rule.lower()
    s = {k[1:-1]: v for k, v in hit.slots}
    facts = []
    if rule == STAND_DOWN:
        return '各单位撤回', (), True
    if rule in FOUND:
        headline = '恢复目视'
    elif rule in LOST or rule.startswith('commentary: lost visual '):
        headline = '失去目视'
    elif rule == VEHICLE_RULE:
        headline = '通报嫌犯车辆'
        vehicle = s.get('a automobile class') or (s.get('a color', s.get('a vehicle adjective', '')) + s.get('automobile class', ''))
        if vehicle:
            facts.append(('车辆', vehicle))
        if s.get('direction bound'):
            facts.append(('方向', s['direction bound']))
    elif rule == 'dispatch: suspect spotted in location':
        headline = '发现嫌犯'
        location = s.get('in area') or s.get('area')
        if location:
            facts.append(('地点', location.removeprefix('在')))
    else:
        headline = ''  # Other sentences may be shown, but do not change the tracking summary.
    return headline, tuple(facts), False


class Channel:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        with self.lock:
            self.caption = self.preview = self.headline = None
            self.facts = {}

    def put(self, hit, en, *, final):
        now = self.clock()
        with self.lock:
            self.preview = None
            if not hit:
                return
            line = (now, hit.zh, en, hit.uid)
            if not final:
                self.preview = line
                return
            self.caption = line
            headline, facts, close = status_update(hit)
            if close:
                self.facts.clear()
            if headline:
                self.headline = (now, headline)
            self.facts.update({key: (now, value) for key, value in facts})

    def snapshot(self):
        now = self.clock()
        with self.lock:
            preview = self.preview and now - self.preview[0] < 1.6
            line = self.preview if preview else self.caption
            line = line if line and now - line[0] < 4.5 else None
            h = self.headline if self.headline and now - self.headline[0] < 45 else None
            return {'translated_text': line[1] if line else '', 'source_text': line[2] if line else '',
                    'unit_id': line[3] if line else '', 'provisional': bool(preview),
                    'headline': h[1] if h else '', 'age': int(now-h[0]) if h else None,
                    'facts': [{'label': k, 'value': v, 'age': int(now-t)} for k,(t,v) in self.facts.items() if now-t < 45]}
