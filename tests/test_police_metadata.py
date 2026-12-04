"""Post-recognition contract: actual asset IDs -> verified information -> HUD values."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from gamesub.config import Config
from gamesub.fingerprint import Evidence, Match
from gamesub.live import Display, Engine
from gamesub.police_metadata import PoliceCatalog, PoliceState, project, update_from_audio_id
from gamesub import veyra_worker as worker


FIXTURE = Path(__file__).parent/'fixtures/police_metadata.json'
RECORDS = {d['asset_id']: d for d in json.loads(FIXTURE.read_text())['records']}
PARKING = 'audio_22842000_0fc22407'
ROADBLOCK = 'audio_7b360000_14bf6057'
PIT = ('audio_669422000_01e4e227', 'audio_669422000_1ffaf338', 'audio_669422000_10f301ae')
MODEL = 'audio_750e8000_0e8501d0'
GREY_MODEL = 'audio_100417000_15601731'
CLASS = 'audio_10947000_076ce909'


def database(path, records=RECORDS.values()):
    with sqlite3.connect(path) as db:
        db.executescript('PRAGMA user_version=3; CREATE TABLE audio_metadata(asset_id TEXT PRIMARY KEY,metadata_json TEXT);')
        db.executemany('INSERT INTO audio_metadata VALUES(?,?)',
                       [(d['asset_id'], json.dumps(d, ensure_ascii=False)) for d in records])


class PoliceMetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)/'metadata.sqlite'
        database(self.path)
        self.catalog = PoliceCatalog(self.path)
        self.state = PoliceState()

    def tearDown(self):
        self.catalog.close()
        self.tmp.cleanup()

    def report(self, aid, at=100., occurrence=1, **extra):
        return dict(self.catalog.resolve((aid,)), updatedAt=at, occurrence=occurrence, **extra)

    def test_real_id_keeps_both_event_numbers_and_verified_parameters(self):
        r = self.report(PARKING)
        self.assertEqual(r['event_ids'], [249, 395])
        self.assertEqual([p['slot_name'] for p in r['parameters']], ['suspect', 'parking structure', 'street'])
        self.state.apply(r)
        s = self.state.snapshot()
        self.assertEqual(s['visual']['state'], 'lost')
        self.assertEqual(s['location']['place'], '立体停车场 · 西北6号大街')
        self.assertNotIn('search', s)
        self.assertNotIn('suspects', s)

    def test_official_name_correction_reaches_parameters_gloss_and_hud_without_changing_source(self):
        from scripts.repair_police_official_names import TABLE_SQL
        aid = 'audio_10947000_06045881'
        original = deepcopy(RECORDS[aid])
        parameter = original['confirmed']['parameters'][1]
        self.catalog.close()
        with sqlite3.connect(self.path) as db:
            db.execute(TABLE_SQL)
            db.execute('INSERT INTO official_parameter_translations VALUES(?,?,?,?,?,?)',
                (parameter['slot_name'],parameter['value_en'],'繁缕街上的鲍威尔建材',
                 json.dumps([parameter['value_zh']]), json.dumps([dict(table_id='data.rpf@19be010',label_hash='7ba9eb6a')]),
                 'official_name_component_match'))
        self.catalog = PoliceCatalog(self.path)
        report = self.report(aid)
        self.assertEqual(report['updates']['location']['place'], '繁缕街上的鲍威尔建材')
        self.assertEqual(report['parameters'][1]['original_value_zh'], parameter['value_zh'])
        self.assertIn('繁缕街上的鲍威尔建材', report['meaning_zh'])
        self.assertEqual(report['utterance_en'], original['confirmed']['utterance_en'])
        self.assertEqual(report['event_ids'], [403])
        stored = json.loads(self.catalog.db.execute('SELECT metadata_json FROM audio_metadata WHERE asset_id=?',(aid,)).fetchone()[0])
        self.assertEqual(stored, original)

    def test_vehicle_model_class_and_paint_are_separate_verified_values(self):
        m = self.report(MODEL)['updates']['mobility']
        self.assertEqual(m['description'], '冒险家女妖')
        self.assertEqual(m['modelKey'], 'bravado banshee')
        self.assertNotIn('colorKey', m)
        m = self.report(CLASS)['updates']['mobility']
        self.assertEqual(m['description'], '卡车')
        self.assertEqual((m['colorKey'], m['colorLabel']), ('red', '红色'))
        self.assertNotIn('model', m)
        m = self.report(GREY_MODEL)['updates']['mobility']
        self.assertEqual((m['description'], m['colorKey']), ('冒险家女妖', 'grey'))

    def test_separate_vehicle_reports_merge_without_refreshing_old_paint(self):
        self.state.apply(self.report(CLASS))
        self.state.apply(self.report(MODEL, at=104., occurrence=2))
        m = self.state.snapshot()['mobility']
        self.assertEqual((m['model'], m['vehicleClass'], m['colorKey']), ('冒险家女妖', '卡车', 'red'))
        self.assertEqual((m['modelUpdatedAt'], m['colorKeyUpdatedAt'], m['updatedAt']), (104., 100., 100.))
        # State projection does not infer a model's class from external car lore.
        self.state.apply(self.report(MODEL, at=110., occurrence=3))
        self.assertEqual(self.state.snapshot()['mobility']['updatedAt'], 100.)

    def test_vehicle_replacement_or_conflicting_description_clears_old_details(self):
        for aid in ('audio_557f1000_0b10bfa1', 'audio_100417000_00b9d653',
                    'audio_101f9000_0a3e31ab'):
            self.state = PoliceState()
            self.state.apply(self.report(GREY_MODEL))
            self.state.apply(self.report(aid, at=104., occurrence=2))
            m = self.state.snapshot()['mobility']
            if aid == 'audio_557f1000_0b10bfa1':
                self.assertEqual(m['model'], '贝飞特迪布达')
                self.assertNotIn('colorKey', m)
            else:
                self.assertNotIn('model', m)
                self.assertNotEqual(m['colorKey'], 'grey')
            self.assertEqual(m['updatedAt'], 104.)

    def test_non_hue_color_descriptors_and_vehicle_condition_stay_distinct(self):
        m = self.report('audio_11835000_1e64e392')['updates']['mobility']
        self.assertEqual((m['colorKey'], m['description']), ('brightly colored', '鲜艳的 · 贝飞特迪布达'))
        m = self.report('audio_18278000_04d64fcc')['updates']['mobility']
        self.assertEqual((m['colorKey'], m['description']), ('multi-colored', '多色 · 旅行车'))

    def test_explicit_new_vehicle_clears_model_even_when_class_and_color_match(self):
        changed = 'audio_100417000_00b9d653'
        self.state.apply(self.report(changed))
        self.state.apply(self.report(MODEL, at=104., occurrence=2))
        self.assertIn('model', self.state.snapshot()['mobility'])
        self.state.apply(self.report(changed, at=108., occurrence=3))
        m = self.state.snapshot()['mobility']
        self.assertNotIn('model', m)
        self.assertEqual(m['colorKey'], 'red')
        self.assertEqual(m['vehicleClass'], '经典跑车')

    def test_other_vehicle_categories_keep_native_subclasses(self):
        for aid, mode, label in [('audio_100417000_1174fc5d', 'motorcycle', '四轮全地形车'),
                                 ('audio_10947000_1bd74e28', 'bicycle', '踏板车'),
                                 ('audio_10947000_0e943ea5', 'aircraft', '水上飞机'),
                                 ('audio_1014af000_04cfd104', 'boat', '风扇推进平底船'),
                                 ('audio_100417000_0140a0d3', 'car', '军用车辆')]:
            m = self.report(aid)['updates']['mobility']
            self.assertEqual((m['mode'], m['description']), (mode, label))

    def test_missing_vehicle_values_do_not_invent_a_model_or_hue(self):
        d = deepcopy(RECORDS[CLASS])
        d['confirmed']['parameters'] = []
        m = project(d)['mobility']
        self.assertEqual(m['description'], '未知车辆')
        self.assertNotIn('model', m)
        self.assertNotIn('colorKey', m)
        d['confirmed']['parameters'] = deepcopy(RECORDS[MODEL]['confirmed']['parameters'])
        d['confirmed']['parameters'][0]['value_basis'] = 'existing_information_table'
        self.assertNotIn('model', project(d)['mobility'])

    def test_on_foot_clears_previous_vehicle_and_paint(self):
        self.state.apply(self.report(GREY_MODEL))
        self.state.apply(self.report('audio_1026a3000_08d545d6', at=104., occurrence=2))
        m = self.state.snapshot()['mobility']
        self.assertEqual((m['mode'], m['description']), ('foot', '徒步'))
        self.assertNotIn('model', m)
        self.assertNotIn('colorKey', m)

    def test_long_model_keeps_native_era_without_guessing_a_year(self):
        m = self.report('audio_18a3f000_19df2c62')['updates']['mobility']
        self.assertEqual(m['description'], '1980年代 · 绝致Declasse 500')

    def test_public_confirmed_id_boundary_and_provisional_rejection(self):
        result = update_from_audio_id(self.catalog, self.state, PARKING,
                                      confirmed=True, timestamp=100., occurrence='broadcast-1')
        self.assertEqual(result['report']['event_ids'], [249, 395])
        self.assertEqual(result['status']['visual']['state'], 'lost')
        with patch.object(self.catalog, 'resolve', side_effect=AssertionError('provisional lookup')):
            tentative = update_from_audio_id(self.catalog, self.state, PIT[0],
                                            confirmed=False, timestamp=101., occurrence='candidate-1')
        self.assertIsNone(tentative['report'])
        self.assertEqual(tentative['status'], result['status'])
        with self.assertRaises(ValueError):
            update_from_audio_id(self.catalog, self.state, PIT[0],
                                 confirmed=True, timestamp=float('nan'), occurrence='bad')

    def test_player_and_ped_group_both_map_radio_without_character_identity(self):
        for aid in (PIT[0], 'audio_306966000_01e4e227'):
            r = self.report(aid)
            self.assertEqual(r['event_system'], 'SpeechContext')
            self.assertEqual(r['event_ids'], [])
            self.assertEqual(r['speaker_role'], 'officer')
            self.assertEqual(r['speech_context_name'], 'dispatch_request_pit_suspect_vehicle')
            self.assertNotIn('identity', r['updates'])

    def test_pit_request_attempt_result_stay_distinct(self):
        expected = [('request', 'requested'), ('attempt_report', 'attempt_in_progress'),
                    ('result_report', 'reported_result')]
        for i, (aid, pair) in enumerate(zip(PIT, expected)):
            r = self.report(aid, at=100.+i, occurrence=i+1)
            self.state.apply(r)
            s = self.state.snapshot()
            self.assertEqual((s['lastReport']['message_intent'], s['lastReport']['action_phase']), pair)
            self.assertNotIn('mobility', s)  # A PIT result does not prove present mobility.
            self.assertNotIn('visual', s)
            self.assertNotIn('majorEvent', s)
            self.assertNotIn('deployments', s)

    def test_ordinary_updates_do_not_create_or_refresh_an_important_alert(self):
        self.state.apply(self.report(PARKING))
        self.assertNotIn('majorEvent',self.state.snapshot())
        self.state.apply(self.report('audio_100417000_02764ec9',at=104.,occurrence=2))
        alert=self.state.snapshot()['majorEvent']
        self.state.apply(self.report(CLASS,at=106.,occurrence=3))
        self.assertEqual(self.state.snapshot()['majorEvent'],alert)
        self.assertEqual(self.state.snapshot()['mobility']['description'],'卡车')

    def test_vehicle_disabled_and_found_abandoned_remain_subtitle_only(self):
        self.state.apply(self.report(GREY_MODEL))
        old=self.state.snapshot()['mobility']
        for index,aid in enumerate(('audio_100417000_1e84924b','audio_101f9000_0936963a'),2):
            report=self.report(aid,at=100.+index,occurrence=index)
            self.assertEqual(report['updates'],{})
            self.state.apply(report)
            self.assertEqual(self.state.snapshot()['mobility'],old)
            self.assertNotIn('majorEvent',self.state.snapshot())

    def test_officer_down_gets_a_short_alert_and_shared_context_does_not_pick_it(self):
        aid='audio_100417000_02764ec9'
        self.state.apply(self.report(aid))
        self.assertEqual(self.state.snapshot()['majorEvent']['label'],'警员倒地')
        self.assertNotIn('majorEvent',self.catalog.resolve((aid,PARKING))['updates'])

    def test_unverified_and_provisional_do_not_update_status(self):
        self.state.apply(self.report(PARKING))
        before = self.state.snapshot()
        d = deepcopy(RECORDS[PIT[0]])
        d['metadata_status'] = 'source_candidate'
        self.assertEqual(project(d), {})
        tentative = self.report(PIT[0], at=101., occurrence=2)
        tentative['confirmed'] = False
        self.state.apply(tentative)
        self.assertEqual(self.state.snapshot(), before)

    def test_dedup_and_late_result_keep_independent_fact_ages(self):
        r = self.report(PARKING)
        self.state.apply(r)
        self.state.apply(dict(r, updatedAt=101.))
        self.assertEqual(self.state.snapshot()['visual']['updatedAt'], 100.)
        self.state.apply(self.report(ROADBLOCK, at=104., occurrence=2))
        s = self.state.snapshot()
        self.assertEqual(s['visual']['updatedAt'], 100.)
        self.assertEqual(s['location']['place'], '立体停车场 · 西北6号大街')
        self.assertEqual(s['deployments'][0]['updatedAt'], 104.)
        self.assertEqual(s['deployments'][0]['stage'], 'deploying')
        self.state.apply(self.report(PIT[0], at=102., occurrence=3, channel='slow'))
        self.assertEqual(self.state.snapshot(), s)

    def test_explicit_standdown_clears_old_facts(self):
        self.state.apply(self.report(PARKING))
        aid = next(a for a, d in RECORDS.items() if any(e.get('native_rule_name') == 'dispatch: all units stand down'
                                                     for e in d['confirmed'].get('events', [])))
        self.state.apply(self.report(aid, at=102., occurrence=2))
        s = self.state.snapshot()
        self.assertEqual(s['search']['state'], 'standdown')
        self.assertNotIn('visual', s)
        self.assertNotIn('location', s)

    def test_source_only_parameter_and_unresolved_id_never_create_fact(self):
        d = deepcopy(RECORDS[PARKING])
        for p in d['confirmed']['parameters']:
            p['value_basis'] = 'existing_information_table'
        self.assertNotIn('location', project(d))
        self.assertIsNone(self.catalog.resolve(('audio_missing',)))

    def test_repeated_slot_values_are_retained_without_arbitrary_ui_selection(self):
        d = deepcopy(RECORDS[PARKING])
        other = deepcopy(d['confirmed']['parameters'][-1])
        other.update(value_en='NW 1st St', value_zh='西北1号街')
        d['confirmed']['parameters'].append(other)
        self.assertNotIn('location', project(d))

    def test_identical_pcm_aliases_keep_event_union_but_only_common_facts(self):
        r = self.catalog.resolve((PARKING, ROADBLOCK))
        self.assertFalse(r['alias_metadata_agrees'])
        self.assertEqual(r['updates'], {})
        self.assertEqual(r['meaning_zh'], '')
        self.assertIn(249, r['event_ids'])
        self.assertEqual(r['parameters'], [])

    def test_shared_sentence_does_not_select_one_of_conflicting_rule_meanings(self):
        d = deepcopy(RECORDS[PARKING])
        d['confirmed']['events'].append(dict(event_id=999, native_rule_name='commentary: regained visual single suspect'))
        projected = project(d)
        self.assertNotIn('visual', projected)

    def test_snapshot_is_detached_from_mutable_reducer_state(self):
        self.state.apply(self.report(PARKING))
        s = self.state.snapshot()
        s['location']['place'] = 'modified'
        self.assertNotEqual(self.state.snapshot()['location']['place'], 'modified')

    def test_confirmed_id_hook_does_not_act_on_first_acoustic_candidate(self):
        cfg = Config(confirm=2)
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE tracks(n INTEGER PRIMARY KEY,info TEXT)')
        db.execute("INSERT INTO tracks VALUES(1,'{}')")
        lib = SimpleNamespace(cfg=cfg, by_id={PARKING: 1}, tracks={1: (PARKING, PARKING, 6.)},
                              db=db, police_metadata=self.catalog, cues=lambda _: [])
        lib.evidence = lambda y, end, *args: Evidence(discovery=Match(PARKING, end-97., end, .9, 30, 0, 0))
        d = Display()
        e = Engine(lib, d)
        e.step(np.ones(30000, 'float32'), 100.)
        self.assertIsNone(d.police_status)
        e.step(np.ones(30000, 'float32'), 100.5)
        self.assertEqual(d.police_status['lastReport']['event_ids'], [249, 395])
        e.step(np.ones(30000, 'float32'), 101.)
        self.assertEqual(d.police_status['visual']['updatedAt'], 100.5)
        e.reset()
        self.assertIsNone(d.police_status)
        db.close()

    def test_status_transport_is_independent_of_subtitle_and_reset_clears(self):
        self.state.apply(self.report(PARKING))
        d = Display()
        d.police_status = self.state.snapshot()
        stream = worker._Stream(Config())
        stream.epoch = 4
        with patch.object(worker, '_write') as emit:
            stream.publish(d, 100_500_000)
            messages = [(c.args[0], c.kwargs) for c in emit.call_args_list]
            status = next(fields for kind, fields in messages if kind == 'police')
            self.assertEqual(status['epoch'], 4)
            self.assertEqual(status['status']['lastReport']['event_ids'], [249, 395])
            emit.reset_mock()
            stream._clear('gap')
            status = next(c.kwargs for c in emit.call_args_list if c.args[0] == 'police')
            self.assertIsNone(status['status'])
            self.assertEqual(status['reason'], 'gap')

    def test_resource_manifest_binds_readonly_catalog_and_closes_it(self):
        from gamesub.fingerprint import Library
        from gamesub.resources import load_resources
        root = Path(self.tmp.name)
        lib = Library(root/'fingerprints.sqlite', Config())
        lib.db.execute("INSERT INTO tracks VALUES(1,?, ?,6,'{}')", (PARKING, PARKING))
        lib.db.commit()
        lib.close()
        manifest = root/'resources.json'
        manifest.write_text(json.dumps(dict(version=1, resources=[dict(
            id='police', database='fingerprints.sqlite', police_metadata='metadata.sqlite')])))
        resource, = load_resources(manifest)
        lib = resource.open()
        catalog = lib.police_metadata
        self.assertEqual(catalog.for_track(lib, PARKING)['event_ids'], [249, 395])
        with self.assertRaises(sqlite3.OperationalError):
            catalog.db.execute('DELETE FROM audio_metadata')
        lib.close()
        with self.assertRaises(sqlite3.ProgrammingError):
            catalog.db.execute('SELECT 1')

    def test_other_resource_reload_preserves_police_facts(self):
        from gamesub.fingerprint import Library
        from gamesub.resources import Resource
        from gamesub.multi import MultiEngine
        root = Path(self.tmp.name)
        path = root/'fingerprints.sqlite'
        lib = Library(path, Config())
        lib.db.execute("INSERT INTO tracks VALUES(1,?, ?,6,'{}')", (PARKING, PARKING))
        lib.db.commit()
        lib.close()
        police = Resource('police', path, Config(), police_metadata=self.path)
        engine = MultiEngine([police])
        try:
            engine.police.apply(self.report(PARKING))
            before = engine.police.snapshot()
            engine.reconfigure([police, Resource('npc', path, Config())])
            self.assertEqual(engine.police.snapshot(), before)
        finally:
            engine.close()


if __name__ == '__main__':
    unittest.main()
