import datetime, io, json, os, tempfile, types, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import run_once, bot_controls

REPORTS=[{'catalogue':'grocery','unique_products':1369,'matches':[
            {'id':1,'name':{'en':'Sun Screen 120ml','ar':'واقي'},'price':450,'sale_price':180,'discount_percent':60.0},
            {'id':2,'name':{'en':'Roll On','ar':''},'price':275,'sale_price':110,'discount_percent':60.0}],
          'errors':[],'warnings':[],'delivered_offers':2},
         {'catalogue':'mall','unique_products':3438,'matches':[],'errors':[],'warnings':[]},
         {'catalogue':'restaurants','unique_products':140,'matches':[
            {'id':'9:5','name':{'en':'Combo Box','ar':''},'price':200,'sale_price':80,'discount_percent':60.0}],
          'errors':[],'warnings':[]}]

class DigestText(unittest.TestCase):
    def test_digest_lists_counts_and_top_offers(self):
        text=run_once.digest_text(REPORTS,{'grocery':1369,'mall':3438,'restaurants':140},2)
        self.assertIn('Watching: grocery 1,369, mall 3,438, restaurants 140 products',text)
        self.assertIn('Offers sent today: 2',text)
        self.assertIn('60% off Sun Screen 120ml - EGP 180 (was 450) [Grocery]',text)
        self.assertNotIn('{',text)
        self.assertIn('EGP 180 (was 450)',text)
        self.assertEqual(text.count('% off'),3)
        self.assertIn('/status',text)

    def test_digest_without_offers_says_so(self):
        text=run_once.digest_text([{'catalogue':'grocery','unique_products':10,'matches':[]}],{'grocery':10},0)
        self.assertIn('No discounts at 50% or more are live right now.',text)

    def test_best_offers_ranks_and_dedupes(self):
        top=run_once.best_offers([{'catalogue':'grocery','matches':[{'id':1,'discount_percent':55,'price':100,'sale_price':45,'name':'A'}]},
                                  {'catalogue':'mall','matches':[{'id':1,'discount_percent':70,'price':100,'sale_price':30,'name':'A'}]}],limit=5)
        self.assertEqual(len(top),1)
        self.assertEqual(top[0][1],'mall')

class StatusText(unittest.TestCase):
    def test_status_reports_state_and_counts(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d,'health-state.json').write_text(json.dumps({'failed':False,'last_success_at':'2026-12-13T17:20:00+00:00','last_counts':{'grocery':1369},'offers_date':'2026-12-13','offers_count':3}))
            text=bot_controls.status_text(Path(d))
        self.assertIn('State: OK',text)
        self.assertIn('grocery 1,369',text)
        self.assertIn('Offers sent on 2026-12-13: 3',text)

    def test_status_reports_failures(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d,'health-state.json').write_text(json.dumps({'failed':True,'consecutive_failures':2,'last_errors':[{'catalogue':'grocery','error':'Catalogue HTTP request failed (503)'}]}))
            text=bot_controls.status_text(Path(d))
        self.assertIn('failing, 2 check(s) in a row',text)
        self.assertIn('grocery: Catalogue HTTP request failed (503)',text)

class DigestSchedule(unittest.TestCase):
    def run_once(self,d,previous,when):
        Path(d,'health-state.json').write_text(json.dumps(previous))
        result=types.SimpleNamespace(returncode=0,stdout=json.dumps({'catalogue':'grocery','unique_products':1369,'matches':[],'errors':[],'warnings':[],'delivered_offers':0}),stderr='')
        sent=[]
        with patch.dict(os.environ,{'BREADFAST_STATE_DIR':d}),\
             patch.object(run_once,'send',lambda text,**k:sent.append(text)),\
             patch.object(run_once,'cairo_now',lambda:when),\
             patch.object(run_once.subprocess,'run',lambda *a,**k:result),\
             patch.object(bot_controls,'poll',lambda root:None),redirect_stdout(io.StringIO()):
            run_once.main()
        return sent,json.loads(Path(d,'health-state.json').read_text())

    def test_digest_is_sent_once_a_day(self):
        with tempfile.TemporaryDirectory() as d:
            morning=datetime.datetime(2026,12,14,9,30)
            sent,state=self.run_once(d,{'failed':False},morning)
            self.assertTrue(any('daily check-in' in text for text in sent))
            self.assertEqual(state['last_digest_date'],'2026-12-14')
            sent2,state2=self.run_once(d,state,datetime.datetime(2026,12,14,14,0))
            self.assertFalse(any('daily check-in' in text for text in sent2))

    def test_no_digest_before_nine(self):
        with tempfile.TemporaryDirectory() as d:
            sent,state=self.run_once(d,{'failed':False},datetime.datetime(2026,12,14,7,55))
            self.assertFalse(any('daily check-in' in text for text in sent))
            self.assertIsNone(state['last_digest_date'])

    def test_offers_counter_resets_each_day(self):
        with tempfile.TemporaryDirectory() as d:
            _,state=self.run_once(d,{'failed':False,'offers_date':'2026-12-13','offers_count':9},datetime.datetime(2026,12,14,7,55))
            self.assertEqual(state['offers_count'],0)
            self.assertEqual(state['offers_date'],'2026-12-14')

if __name__=='__main__':unittest.main()
