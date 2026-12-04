"""Clothing projection uses real verified lines; scoped merge edges use synthetic updates."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from gamesub.police_metadata import project, PoliceState
from gamesub.police_clothing import merge_clothing

RECORDS = json.loads((Path(__file__).parent/'fixtures/police_clothing_metadata.json').read_text())


class ClothingTests(unittest.TestCase):
    def test_real_garment_types_preserve_specific_names(self):
        expected = {'dress shirt': '正装衬衫', 'leggings': '紧身裤', 'a baseball hat': '棒球帽', 'costume': '扮装服'}
        found = set()
        for d in RECORDS:
            update = project(d).get('clothing')
            if not update:
                continue
            for part in update['parts'].values():
                for en, zh in expected.items():
                    if part['typeKey'] == en.removeprefix('a '):
                        self.assertEqual(part['type'], zh)
                        found.add(en)
        self.assertEqual(found, expected.keys())

    def test_real_shared_color_only_describes_tactical_vest(self):
        d = next(d for d in RECORDS if 'dark red tactical vest and mini dress' in d['confirmed'].get('utterance_en',''))
        parts = project(d)['clothing']['parts']
        self.assertEqual(parts['top']['description'], '深红色 · 战术背心')
        self.assertEqual(parts['fullBody']['description'], '迷你连衣裙')
        self.assertNotIn('colorLabel', parts['fullBody'])

    def test_pattern_is_text_and_not_a_paint_color(self):
        d = next(d for d in RECORDS if 'gang affiliated sweatshirt' in d['confirmed'].get('utterance_en',''))
        item = project(d)['clothing']['parts']['top']
        self.assertEqual(item['colorKey'], 'gang affiliated')
        self.assertEqual(item['description'], '带帮派标识的 · 运动衫')

    def test_partial_update_preserves_other_parts_and_their_clocks(self):
        a = dict(subjectId='suspect_a', parts=dict(
            top=dict(type='帽衫', typeKey='hoodie', colorLabel='红色', colorKey='red'),
            bottom=dict(type='牛仔裤', typeKey='jeans')))
        first = merge_clothing([], a, 100.)
        update = dict(subjectId='suspect_a', parts=dict(top=dict(type='正装衬衫', typeKey='dress shirt', replacement=True)))
        latest = merge_clothing(first, update, 110.)[0]['parts']
        self.assertNotIn('colorLabel', latest['top'])
        self.assertEqual(latest['top']['updatedAt'], 110.)
        self.assertEqual(latest['bottom']['updatedAt'], 100.)
        self.assertEqual(latest['bottom']['type'], '牛仔裤')
        self.assertEqual(first[0]['parts']['top']['type'], '帽衫')

    def test_unattributed_reports_never_become_a_composite_person(self):
        first = merge_clothing([], dict(subjectId='unattributed', parts=dict(top=dict(type='帽衫', typeKey='hoodie'))), 100.)
        second = merge_clothing(first, dict(subjectId='unattributed', parts=dict(bottom=dict(type='牛仔裤', typeKey='jeans'))), 110.)
        self.assertEqual(set(second[0]['parts']), {'bottom'})

    def test_two_suspects_keep_separate_parts(self):
        a = merge_clothing([], dict(subjectId='suspect_a', parts=dict(top=dict(type='帽衫', typeKey='hoodie'))), 100.)
        b = merge_clothing(a, dict(subjectId='suspect_b', parts=dict(top=dict(type='衬衫', typeKey='shirt'))), 101.)
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]['parts']['top']['type'], '帽衫')
        self.assertEqual(b[1]['parts']['top']['type'], '衬衫')

    def test_full_outfit_replacement_drops_old_separates_and_keeps_hat(self):
        old = [dict(subjectId='suspect_a', parts=dict(top=dict(type='帽衫'), bottom=dict(type='长裤'), headgear=dict(type='棒球帽', updatedAt=90.)))]
        new = merge_clothing(old, dict(subjectId='suspect_a',parts=dict(fullBody=dict(type='飞行服',typeKey='flightsuit',replacement=True))),100.)
        self.assertEqual(set(new[0]['parts']), {'fullBody','headgear'})
        self.assertEqual(new[0]['parts']['headgear']['updatedAt'], 90.)

    def test_source_only_parameters_do_not_create_clothing(self):
        d = deepcopy(RECORDS[0])
        for p in d['confirmed']['parameters']:
            p['value_basis'] = 'existing_information_table'
        self.assertNotIn('clothing', project(d))

    def test_clothing_reducer_does_not_update_on_unconfirmed_report(self):
        state = PoliceState()
        state.apply(dict(confirmed=False,updates=project(RECORDS[0]),occurrence=1,updatedAt=100.))
        self.assertIsNone(state.snapshot())


if __name__ == '__main__':
    unittest.main()
