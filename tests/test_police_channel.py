import unittest
from pathlib import Path
from gamesub.police import Channel, Grammar
from gamesub.police_live import Listener

GRAMMAR = Path(__file__).resolve().parents[1] / 'data/police/dispatch.csv'


class PoliceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = Grammar(GRAMMAR)

    def test_spoken_slots_and_official_location(self):
        h = self.g.match('Suspect is driving a blue sedan traveling south bound')
        self.assertEqual(h.zh, '嫌犯驾驶蓝色轿车，向南行驶。')
        h = self.g.match('Units report suspect sighting in Bayside.')
        self.assertIn('在傍湾区', h.zh)
        for other in ['copy that', 'all units do not return to station',
                      'the song is called all units return to station', 'suspect is driving a turquoise spaceship traveling northbound']:
            self.assertIsNone(self.g.match(other))

    def test_confirmed_facts_age_and_close(self):
        now = [0.]
        c = Channel(lambda: now[0])
        def update(text, final=True):
            c.put(self.g.match(text), text, final=final)
        update('Suspect is driving a red sedan traveling northbound.')
        now[0] = 8.
        update('Lost visual on suspect, gonna circle the area.')
        self.assertEqual(c.snapshot()['headline'], '失去目视')
        self.assertEqual([(f['value'], f['age']) for f in c.snapshot()['facts']], [('红色轿车',8),('向北',8)])
        now[0] = 20.
        self.assertFalse(c.snapshot()['translated_text'])
        update('All responding units return to station.', False)
        self.assertTrue(c.snapshot()['provisional'])
        self.assertEqual(c.snapshot()['headline'], '失去目视')
        c.put(None, '', final=True)
        self.assertFalse(c.snapshot()['provisional'])
        self.assertTrue(c.snapshot()['facts'])
        update('All responding units return to station.')
        self.assertFalse(c.snapshot()['facts'])
        now[0] = 66.
        self.assertFalse(c.snapshot()['headline'])

    def test_retracted_and_low_confidence_partial(self):
        class Recognizer:
            def SetWords(self, _): pass
        now = [0.]
        c = Channel(lambda: now[0])
        e = Listener(Recognizer(), self.g, c, lambda *args: None)
        t = 'all units return to station'
        for now[0] in [1., 1.25]:
            e.update({'partial': t}, False, now[0])
        self.assertTrue(c.snapshot()['provisional'])
        e.update({'partial': t + ' tomorrow'}, False, 1.35)
        self.assertFalse(c.snapshot()['translated_text'])
        e.update({'text': t, 'result': [{'conf':.4}]}, True, 1.9)
        self.assertFalse(c.snapshot()['headline'])
