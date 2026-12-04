"""Actual radio records: support phases and subtitle-only vehicle tactics."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from gamesub.police_metadata import project, PoliceState
from gamesub.police_support import support_update


RECORDS = json.loads((Path(__file__).parent/'fixtures/police_support_metadata.json').read_text())['records']


def event_record(event):
    return next(d for d in RECORDS if any(e['event_id'] == event for e in d['confirmed'].get('events', [])))


class PoliceSupportTests(unittest.TestCase):
    def test_native_requests_and_actual_dispatch_have_different_phases(self):
        for event, unit, stage in [(173,'警力','requested'), (176,'特警','requested'),
                (177,'空中单位','en_route'),(178,'战术单位','ordered'),(179,'警力','dispatched'),
                (180,'急救','dispatched'),(181,'消防','dispatched'),(183,'警犬单位','dispatched'),
                (108,'急救','en_route'),(148,'警犬单位','en_route')]:
            with self.subTest(event=event):
                fact=project(event_record(event))['deployment']
                self.assertEqual((fact['unit'],fact['stage']),(unit,stage))

    def test_native_arrival_text_can_confirm_arrived(self):
        for event,unit in [(420,'特警'),(421,'国安局'),(422,'战术单位')]:
            fact=project(event_record(event))['deployment']
            self.assertEqual((fact['unit'],fact['stage']),(unit,'on_scene'))
        self.assertEqual(project(event_record(423))['deployment']['stage'],'arriving')

    def test_same_rule_does_not_promote_arriving_required_or_expected_to_arrived(self):
        for event,text,stage in [(420,'SWAT units arriving on scene.','arriving'),
                (183,'K9 unit required on scene.','requested'),
                (336,'Coastguard coming in to assist, should be on scene shortly.','expected')]:
            d=deepcopy(event_record(event));d['confirmed']['utterance_en']=text
            self.assertEqual(project(d)['deployment']['stage'],stage)

    def test_air_support_unavailable_refueling_and_returning_are_distinct(self):
        for event,stage,label in [(74,'refueling','空中单位加油中'),(79,'unavailable','空中单位暂不可用'),
                                 (81,'returning','空中单位返航'),(506,'refueling','空中单位前往加油')]:
            fact=project(event_record(event))['deployment']
            self.assertEqual((fact['stage'],fact['label']),(stage,label))

    def test_speech_requests_and_roadblock_results_are_supported_without_variant_notes(self):
        for d in RECORDS:
            c=d['confirmed'];ctx=c.get('speech_context_name','')
            if not ctx:continue
            fact=project(d)['deployment']
            self.assertEqual(fact['stage'],'on_scene' if ctx.startswith('dispatch_roadblock_set') else 'requested')
            self.assertNotIn('原始变体',fact.get('label',''))

    def test_same_unit_replaces_previous_phase_and_other_units_keep_their_clock(self):
        state=PoliceState()
        for i,event in enumerate([176,180,420]):
            state.apply(dict(confirmed=True,occurrence=i,updatedAt=100.+i,updates=project(event_record(event))))
        values={d['unit']:d for d in state.snapshot()['deployments']}
        self.assertEqual(len(values),2)
        self.assertEqual((values['特警']['stage'],values['特警']['updatedAt']),('on_scene',102.))
        self.assertEqual(values['急救']['updatedAt'],101.)

    def test_support_address_does_not_change_last_location(self):
        for event in [109,110,173,176,177,179,180,181,183,331,332,334,335,336,337,338,339,426]:
            with self.subTest(event=event):
                self.assertNotIn('location',project(event_record(event)))

    def test_tactics_do_not_create_support_or_alerts(self):
        for name in ['police_metadata.json','police_tactics_metadata.json']:
            p=Path(__file__).parent/'fixtures'/name
            for d in json.loads(p.read_text())['records']:
                ctx=d['confirmed'].get('speech_context_name','')
                if name=='police_metadata.json' and 'pit' not in ctx:continue
                self.assertNotIn('deployment',project(d))
                self.assertNotIn('majorEvent',project(d))

    def test_explicit_spoken_swat_is_not_mislabeled_from_noose_rule_title(self):
        self.assertEqual(project(event_record(334))['deployment']['unit'],'特警')


if __name__ == '__main__':
    unittest.main()
