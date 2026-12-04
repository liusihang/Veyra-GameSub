"""Guard against homographs and unrelated partial matches in name repair."""
import json
import sqlite3
import unittest

from scripts.repair_police_official_names import official_names, repair_label, build


class OfficialNameTests(unittest.TestCase):
    def setUp(self):
        self.official = sqlite3.connect(':memory:')
        self.official.executescript('CREATE TABLE term(english,kind,accepted,origin); CREATE TABLE tm(table_id,label_hash,american,chinesesimp);')
        self.official.executemany('INSERT INTO tm VALUES(?,?,?,?)', [
            ('data.rpf@19be010','one','Blanc & Giroux','保龙吉鲁'),
            ('data.rpf@19be010','two',"Powell's Construction",'鲍威尔建材'),
            ('data.rpf@19be010','three','Cell Phone','手机'),
            ('data.rpf@19be010','four','Hair & Beauty','美容美发'),
            ('data.rpf@19be010','five','Blue Point','蓝点'),
            ('data.rpf@19be010','six','Blue Point','蓝色据点')])
        self.names = official_names(self.official)

    def tearDown(self):
        self.official.close()

    def test_ampersand_and_apostrophe_aliases(self):
        self.assertEqual(repair_label('Blanc and Giroux on 9','9号路上的Blanc and Giroux',self.names)[0], '9号路上的保龙吉鲁')
        self.assertEqual(repair_label('Powells Construction Supply','Powells Construction用品供应',self.names)[0], '鲍威尔建材')

    def test_generic_ui_terms_and_ambiguous_homographs_are_not_names(self):
        for en in ('Cell Phone Planet','Continental Hair and Beauty Center','Blue Point Hospital'):
            self.assertEqual(repair_label(en,en,self.names)[0],en)

    def test_old_english_fragment_must_also_exist_in_native_parameter(self):
        self.assertEqual(repair_label('Different Company','Blanc and Giroux',self.names)[0], 'Blanc and Giroux')

    def test_names_do_not_match_across_chinese_text(self):
        self.assertEqual(repair_label('Blanc and Giroux','Blanc街上的and Giroux',self.names)[0], 'Blanc街上的and Giroux')

    def test_conflicting_chinese_variants_are_not_silently_overwritten(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE parameter_values(parameter_id,slot_name,value_en,value_zh_variants_json)')
        db.execute('INSERT INTO parameter_values VALUES(1,?,?,?)',
                   ('specific building','Blanc and Giroux',json.dumps(['Blanc and Giroux','其他名字'])))
        changes, remaining, _ = build(db,self.official)
        self.assertEqual(changes,[])
        self.assertTrue(remaining)
        db.close()


if __name__ == '__main__':
    unittest.main()
