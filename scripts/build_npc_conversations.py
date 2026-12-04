"""Build a small script-derived conversation catalog for an existing NPC pack."""
import argparse
import json
from pathlib import Path
import sqlite3


def partial(text):
    value = 0
    for byte in text.lower().encode('ascii'):
        value = ((value + byte) * 1025) & 0xffffffff
        value ^= value >> 6
    return value


def final(value):
    value = value * 9 & 0xffffffff
    return ((value ^ (value >> 11)) * 32769) & 0xffffffff


def build(database, groups, audit, output):
    db = sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro', uri=True)
    meta = dict(db.execute('SELECT key,value FROM meta'))
    tracks = {n: aid for n, aid in db.execute('SELECT n,id FROM tracks')}
    aliases = {n: canonical for n, canonical in db.execute('SELECT n,canonical_n FROM npc_audio_alias')}
    clips = {}
    for line in Path(groups).open():
        for clip in json.loads(line)['clip_texts']:
            aid = clip['audio_id']
            clips[aid] = {'context': f"{partial(clip['original_name'].rsplit('_',1)[0]):08x}",
                          'voice': clip['voice']}
    assert set(clips) == set(tracks.values())
    for n, aid in tracks.items():
        clips[aid]['acoustic_id'] = tracks[aliases.get(n, n)]
    db.close()
    contexts = {c['context'] for c in clips.values()}
    audit = Path(audit)
    rules = json.loads((audit/'decoded-ai/pso/protected-ai/0.json').read_text())
    rules = {row['Key']: row['Item'] for row in rules['root']['f1124cfc']}
    slot_numbers = {partial(f'CONVERSATION_LINE_{n}'): n for n in range(1, 17)}
    declarations = json.loads((audit/'topic-role-constraints.json').read_text())['topics']

    def leaves(node):
        result = [node['321be6c5']] if node.get('321be6c5') else []
        for child in node.get('c90a6085', []):
            result.extend(leaves(child))
        return sorted(set(result))

    topics = []
    skipped = []
    for topic in declarations:
        # The current pack's ordinary conversation templates have numbered slots.
        # Mobile/scripted-player templates are outside this resource selection.
        if not all(r['response_template'].startswith('Conversation_TopicTemplate_')
                   for r in topic['roles'].values()):
            continue
        slots = []
        supported = True
        for role, definition in topic['roles'].items():
            if not definition['speech_ruleset']:
                continue
            rule = rules.get(final(partial(definition['speech_ruleset'])))
            if rule is None:
                supported = False
                break
            for slot in rule['efc839c8']:
                if slot['Key'] not in slot_numbers:
                    supported = False
                    break
                slots.append({'number': slot_numbers[slot['Key']], 'role': role,
                              'contexts': [f'{v:08x}' for v in leaves(slot['Item'])]})
        slots.sort(key=lambda s: s['number'])
        if not supported or [s['number'] for s in slots] != list(range(1, len(slots)+1)):
            skipped.append(topic['topic'])
            continue
        if any(h in contexts for s in slots for h in s['contexts']):
            topics.append({'id': topic['topic'], 'slots': slots})
    assert topics
    document = {'version': 1, 'resource_id': meta['resource_id'],
                'audio_revision': meta['audio_revision'], 'topics': topics, 'clips': clips}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix('.building')
    tmp.write_text(json.dumps(document, ensure_ascii=False, separators=(',', ':'))+'\n')
    tmp.replace(output)
    script_contexts = {h for t in topics for s in t['slots'] for h in s['contexts']}
    summary = {'topics': len(topics), 'slots': sum(len(t['slots']) for t in topics),
               'slots_with_audio': sum(any(h in contexts for h in s['contexts']) for t in topics for s in t['slots']),
               'source_clips': len(clips), 'clips_in_script_contexts': sum(c['context'] in script_contexts for c in clips.values()),
               'skipped_nonsequential_topics': skipped, 'bytes': output.stat().st_size,
               'audio_revision': meta['audio_revision']}
    output.with_suffix('.verification.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    return summary


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('database', 'groups', 'audit', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(build(args.database, args.groups, args.audit, args.output), ensure_ascii=False))
