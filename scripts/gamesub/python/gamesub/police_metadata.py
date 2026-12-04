"""Read verified radio metadata and project reported facts into HUD interface 1.

This is downstream of acoustic confirmation. Context glosses are report labels,
never verbatim subtitles. Numeric dispatch IDs and speech-context IDs stay separate.
"""
from copy import deepcopy
from functools import lru_cache
import json
from math import isfinite
from pathlib import Path
import sqlite3


VERIFIED = {'verified_event', 'verified_speech_context', 'verified_grammar_no_event_id'}
ROLES = {'dispatch_central': 'dispatcher', 'dispatch_heli': 'air_dispatch',
         'police_radio': 'officer'}


def project(document):
    """An audio shared by several rules contributes only facts common to all."""
    c = document.get('confirmed', {})
    names = {e['native_rule_name'] for e in c.get('events', []) if e.get('native_rule_name')}
    names.update(e['native_rule_name'] for e in c.get('grammar_expansions', []) if e.get('native_rule_name'))
    if len(names) <= 1:
        return _project_rule(document)
    alternatives = []
    for name in sorted(names):
        selected = dict(c)
        for key in ('events', 'grammar_expansions'):
            selected[key] = [e for e in c.get(key, []) if e.get('native_rule_name') == name]
        alternatives.append(_project_rule(dict(document, confirmed=selected)))
    return {k: v for k, v in alternatives[0].items() if all(a.get(k) == v for a in alternatives[1:])}


def _project_rule(document):
    """Only explicit native rule/context meanings and verified top-level values."""
    if document.get('metadata_status') not in VERIFIED:
        return {}
    c = document.get('confirmed', {})
    rules = {e['native_rule_name'] for e in c.get('events', []) if e.get('native_rule_name')}
    rules.update(e['native_rule_name'] for e in c.get('grammar_expansions', []) if e.get('native_rule_name'))
    context = c.get('speech_context_name', '')
    grouped = {}
    for v in c.get('parameters', []):
        if v.get('value_basis') == 'verified_original_grammar_expansion':
            grouped.setdefault(v['slot_name'], []).append(v)
    # Repeated slots can describe different people, colors or streets. Preserve
    # them in the report, but do not arbitrarily select a value for one HUD row.
    p = {n: values[0] for n, values in grouped.items()
         if len({(v.get('value_en'), v.get('value_zh')) for v in values}) == 1}

    def value(*names):
        return next((p[n].get('value_zh') or p[n].get('value_en', '') for n in names if n in p), '')

    result = {}
    lost = any(r in ('commentary: lost eyes on suspect', 'dispatch: copy unit lost visual')
               or r.startswith('commentary: lost visual ') for r in rules)
    lost |= context.startswith(('dispatch_lost_visual', 'dispatch_lost_suspect', 'dispatch_lost_subject'))
    regained = any(r.startswith('commentary: regained visual ') for r in rules)
    visual = ('dispatch: suspect spotted in location' in rules or context == 'dispatch_arrival_visual'
              or c.get('utterance_en', '').startswith('Visual ID on our '))
    if lost or regained or visual:
        result['visual'] = dict(state='lost' if lost else 'regained' if regained else 'visual', source='officer')
    if 'dispatch: suspect spotted via cctv tapes' in rules:
        result['visual'] = dict(state='reported', source='cctv')
    if any(r.startswith('dispatch: possible suspect') for r in rules):
        result['visual'] = dict(state='suspected', source='witness')
    if 'dispatch: all units stand down' in rules:
        result['clear'] = True
        result['search'] = dict(state='standdown')
    elif 'dispatch: search around suspect vehicle' in rules:
        result['search'] = dict(state='ordered')

    # A deployment address describes the deployment, not the suspect's position.
    place = value('in area', 'at location', 'specific building with address - enterable only',
                  'specific building - enterable only', 'specific building', 'building name on street',
                  'building name', 'street crossing', 'street', 'area')
    direction = value('direction bound', 'direction')
    suspect_location = lost or regained or visual or any(r.startswith((
        'commentary: suspect ', 'commentary: tracking location', 'dispatch: suspect spotted',
        'dispatch: last known location', 'dispatch: ping from')) for r in rules)
    incident_location = any(r.startswith(('dispatch: crime ', 'dispatch: reports of ')) for r in rules)
    if place and (suspect_location or incident_location):
        source = 'tracker' if any('tracker' in r or r == 'commentary: tracking location update' for r in rules) else (
            'cctv' if 'dispatch: suspect spotted via cctv tapes' in rules else
            'witness' if incident_location or 'dispatch: last known location from caller' in rules else 'officer')
        role = 'incident' if incident_location else 'destination' if any('heading to location' in r for r in rules) else 'reported'
        if 'parking structure' in p:
            place = value('parking structure') + ' · ' + place
        result['location'] = dict(place=place, source=source, role=role)
        if direction:
            result['location']['direction'] = direction
    vehicle_rules = any(r.startswith(('dispatch: suspect automobile description',
                                     'commentary: update - found suspect in a new vehicle')) for r in rules)
    vehicle = value('a automobile class', 'a road vehicle class', 'driving a road vehicle class',
                    'in a road vehicle class', 'automobile class', 'road vehicle class')
    if vehicle_rules and vehicle:
        color = value('a color', 'color', 'a vehicle adjective')
        result['mobility'] = dict(mode='car', description=color + vehicle)
        if direction:
            result['mobility']['direction'] = direction
            if 'location' not in result:
                result['location'] = dict(place='', direction=direction, source='officer', role='reported')
    for fragment, mode in [('on foot', 'foot'), ('on motorcycle', 'motorcycle'),
                           ('on bicycle', 'bicycle'), ('in aircraft', 'aircraft')]:
        if any(r in ('dispatch: suspect ' + fragment, 'commentary: suspect ' + fragment) for r in rules):
            result['mobility'] = dict(mode=mode, description={'foot': '徒步', 'motorcycle': '摩托车',
                                                            'bicycle': '自行车', 'aircraft': '航空器'}[mode])

    if 'dispatch: lost tracker ping' in rules:
        result['tracker'] = dict(active=False, state='lost', hasNewLocation=False, label='追踪器信号中断')
    elif any(r.startswith('dispatch: ping from') or r == 'dispatch: regained tracker ping' for r in rules):
        result['tracker'] = dict(active=True, state='active', hasNewLocation=bool(place), label='收到追踪器通报')
    if 'dispatch: suspect may be armed' in rules:
        result['threat'] = dict(label='可能携带武器', certainty='suspected')
    elif any(r in ('dispatch: suspect confirmed armed', 'dispatch: suspect armed and dangerous',
                    'dispatch: suspects armed and dangerous', 'dispatch: suspect confirmed heavily armed') for r in rules):
        result['threat'] = dict(label='重武装嫌犯' if 'dispatch: suspect confirmed heavily armed' in rules else '武装嫌犯', certainty='confirmed')
    if 'dispatch: suspects have split up' in rules:
        result['suspects'] = dict(state='split', label='多名嫌犯已分开')
    known = {'dispatch: suspect known - jason duval': ('jason', '杰森·杜瓦尔'),
             'dispatch: suspect known with priors - jason duval': ('jason', '杰森·杜瓦尔'),
             'dispatch: suspect known - lucia caminos': ('lucia', '露西娅·卡米诺斯'),
             'dispatch: suspect known with priors - lucia caminos': ('lucia', '露西娅·卡米诺斯')}
    for rule in rules & known.keys():
        _, name = known[rule]
        result['suspects'] = dict(state='identified', label=name, identified=True)
    clothing = [value(n) for n in ('a ethnicity presenting gender', 'suspect age', 'suspect build',
                                  'suspect height', 'a clothing full body colors', 'clothing full body type',
                                  'a clothing colors', 'clothing top type', 'clothing bottom type', 'a headgear', 'hair color')]
    if any('suspect description' in r or 'new look' in r for r in rules) and any(clothing):
        # No implicit A/B or named-character assignment from voice or pronouns.
        result['appearance'] = dict(description=' · '.join(v for v in clothing if v), subjectId='unattributed')

    deployment = None
    if any(r.startswith('dispatch: roadblock on street') for r in rules):
        deployment = dict(unit='路障', stage='ordered', label='路障部署通报' + (' · ' + place if place else ''))
    elif context.startswith('dispatch_roadblock_set'):
        deployment = dict(unit='路障', stage='on_scene', label='路障已设置')
    for stem, unit in [('swat', 'SWAT'), ('tactical', '战术单位'), ('air unit', '空中支援'),
                       ('k9 unit', '警犬单位'), ('emt', '急救'), ('fire', '消防')]:
        if f'dispatch: {stem} to location' in rules or f'dispatch: {stem} units to location' in rules:
            deployment = dict(unit=unit, stage='dispatched')
        if f'dispatch: {stem} units arriving' in rules:
            deployment = dict(unit=unit, stage='arriving')
    if deployment:
        result['deployment'] = deployment
    return result


class PoliceCatalog:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
        if self.db.execute('PRAGMA user_version').fetchone()[0] != 3:
            self.db.close()
            raise ValueError('Police metadata requires database schema 3')

    def close(self):
        self.resolve.cache_clear()
        self.db.close()

    @lru_cache(maxsize=128)
    def resolve(self, asset_ids):
        documents = []
        for aid in asset_ids:
            row = self.db.execute('SELECT metadata_json FROM audio_metadata WHERE asset_id=?', (aid,)).fetchone()
            if row is None:
                return None  # A canonical PCM alias without metadata is not independent evidence.
            d = json.loads(row[0])
            if d.get('category') not in ROLES:
                return None
            documents.append(d)
        if not documents:
            return None
        verified = all(d.get('metadata_status') in VERIFIED for d in documents)
        projections = [project(d) for d in documents]
        common = {k: v for k, v in projections[0].items() if all(p.get(k) == v for p in projections[1:])}
        first = documents[0]
        c = first.get('confirmed', {})
        a = first.get('semantic_annotation', {})
        meanings = {d.get('semantic_annotation', {}).get('meaning_zh') or
                    d.get('source_interpretation', {}).get('meaning_zh', '') for d in documents}
        roles = {ROLES[d['category']] for d in documents}
        utterances = {d.get('confirmed', {}).get('utterance_en', '') for d in documents}
        return dict(asset_id=asset_ids[0], candidate_asset_ids=list(asset_ids), confirmed=verified,
                    metadata_status=sorted({d.get('metadata_status', '') for d in documents}),
                    category=first.get('category'), event_system=first.get('event_system'),
                    event_ids=sorted({e['event_id'] for d in documents for e in d.get('confirmed', {}).get('events', [])}),
                    native_rule_hashes=sorted({h for d in documents for h in d.get('confirmed', {}).get('native_rule_hashes', [])}),
                    rule_names=sorted({e['native_rule_name'] for d in documents
                                       for e in d.get('confirmed', {}).get('grammar_expansions', []) if e.get('native_rule_name')}),
                    speech_context_hash=c.get('speech_context_hash'), speech_context_name=c.get('speech_context_name'),
                    audio_group=first.get('audio_group'), speaker_role=next(iter(roles)) if len(roles) == 1 else '',
                    parameters=c.get('parameters', []) if len(documents) == 1 else [],
                    utterance_en=next(iter(utterances)) if len(utterances) == 1 else '',
                    message_intent=a.get('message_intent'), action_phase=a.get('action_phase'),
                    meaning_zh=next(iter(meanings)) if len(meanings) == 1 else '',
                    updates=common if verified else {}, alias_metadata_agrees=all(p == projections[0] for p in projections))

    def for_track(self, lib, audio_id):
        n = lib.by_id[audio_id]
        aliases = [audio_id]
        if lib.db.execute("SELECT 1 FROM sqlite_master WHERE name='aliases'").fetchone():
            aliases += [r[0] for r in lib.db.execute('SELECT id FROM aliases WHERE n=? ORDER BY id', (n,)) if r[0] != audio_id]
        return self.resolve(tuple(aliases))


class PoliceState:
    def __init__(self):
        self.status = {}
        self.tokens = {}

    def apply(self, report):
        if not report or not report.get('confirmed'):
            return
        token = report['occurrence']
        channel = report.get('channel', '')
        if self.tokens.get(channel) == token:
            return
        self.tokens[channel] = token
        stamp = report['updatedAt']
        last = self.status.get('lastReport', {})
        if stamp < last.get('updatedAt', -1):
            return  # A slower worker cannot undo a newer report.
        delta = report.get('updates', {})
        if delta.get('clear'):
            self.status.clear()
        for k, v in delta.items():
            if k not in ('clear', 'deployment', 'identity'):
                self.status[k] = dict(v, updatedAt=stamp)
        if 'deployment' in delta:
            item = dict(delta['deployment'], updatedAt=stamp)
            old = self.status.get('deployments', [])
            self.status['deployments'] = [i for i in old if i['unit'] != item['unit']] + [item]
        # Keep the complete recognized information, even where no HUD fact is defined.
        self.status['lastReport'] = {k: deepcopy(v) for k, v in report.items() if k != 'updates'}
        if report.get('meaning_zh'):
            self.status['majorEvent'] = dict(kind='radio_report', label=report['meaning_zh'], updatedAt=stamp,
                                            speakerRole=report.get('speaker_role', ''))

    def snapshot(self):
        return deepcopy(self.status) if self.status else None


def update_from_audio_id(catalog, state, audio_id, *, confirmed, timestamp, occurrence, aliases=()):
    """Public boundary for a recognizer: IDs in, metadata and HUD snapshot out.

    timestamp uses the audio playout clock in seconds. occurrence identifies a
    particular broadcast; repeated notifications of that broadcast keep its age.
    """
    if confirmed is not True:
        return dict(report=None, status=state.snapshot())
    if not isfinite(timestamp) or timestamp < 0:
        raise ValueError('A confirmed audio ID requires a finite nonnegative playout timestamp')
    if occurrence is None:
        raise ValueError('A confirmed audio ID requires a broadcast occurrence ID')
    ids = tuple(dict.fromkeys((audio_id, *aliases)))
    metadata = catalog.resolve(ids)
    report = dict(metadata, updatedAt=timestamp, occurrence=occurrence) if metadata else None
    state.apply(report)
    return dict(report=report, status=state.snapshot())
