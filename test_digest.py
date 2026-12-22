import datetime, io, json, os, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import bot_controls, run_once
from telegram_client import TelegramError, visible_text

UTC=datetime.timezone.utc
def at(day,hour,minute=0):return datetime.datetime(2026,12,day,hour,minute,tzinfo=UTC)  # Cairo is UTC+2
OFFER={'id':1,'name':{'en':'Sun Screen 120ml'},'price':450,'sale_price':180,'discount_percent':60.0}
OK={'catalogue':'grocery','full':True,'unique_products':1369,'matches':[OFFER],'errors':[],'warnings':[],'delivered_offers':0}
BLOCKED={'catalogue':'grocery','fatal':True,'unique_products':0,'errors':[{'stage':'discovery','error':'Breadfast refused this check (403)'}]}
FOOD={**OK,'catalogue':'restaurants','unique_products':8500,'matches':[],'sections':{'1':'Kansas'}}
MALL={**OK,'catalogue':'mall','unique_products':3400,'matches':[]}

class Chat:
    """Stands in for Telegram and for the catalogues across many checks."""
    def __init__(self,test,health=None):
        tmp=tempfile.TemporaryDirectory();test.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.sent=[];self.edits=[];self.down=False
        if health:(self.root/'health-state.json').write_text(json.dumps(health))
    def send(self,text,**options):
        if self.down:raise TelegramError('Telegram connection failed')
        self.sent.append(visible_text(text));self.options=options
        return {'message_id':len(self.sent)}
    def edit(self,message_id,text):self.edits.append((message_id,visible_text(text)))
    def poll(self,root):
        if self.down:raise TelegramError('Telegram connection failed')
    def check(self,when,grocery=OK,food=FOOD):
        reports={'grocery':grocery,'restaurants':food,'mall':MALL}
        def scan(source,mode):
            if isinstance(reports[source],Exception):raise reports[source]
            return json.loads(json.dumps(reports[source]))
        with patch.dict(os.environ,{'BREADFAST_STATE_DIR':str(self.root)}),patch.object(run_once,'send',self.send),patch.object(run_once,'edit',self.edit),\
             patch.object(run_once,'utc_now',lambda:when),patch.object(run_once,'scan_catalogue',scan),patch.object(bot_controls,'poll',self.poll),redirect_stdout(io.StringIO()):
            code=run_once.main()
        self.health=json.loads((self.root/'health-state.json').read_text())
        return code

class DailyCheckIn(unittest.TestCase):
    def test_sent_once_after_nine_without_sound(self):
        c=Chat(self);c.check(at(14,6,55));self.assertEqual(c.sent,[])
        c.check(at(14,7,0));self.assertEqual(len(c.sent),1);self.assertTrue(c.options['silent'])
        self.assertIn('Sun Screen 120ml',c.sent[0]);self.assertIn('Everything is working.',c.sent[0])
        for minute in range(5,60,5):c.check(at(14,7,minute))
        self.assertEqual(len(c.sent),1)
        c.check(at(15,7,0));self.assertEqual(len(c.sent),2)
    def test_failed_checks_do_not_cause_repeats(self):
        # The bug that sent 30 check-ins on 21 December.
        c=Chat(self);c.check(at(14,7,0))
        for hour in range(8,20):
            c.check(at(14,hour,0),grocery=BLOCKED);c.check(at(14,hour,5))
        self.assertEqual(len(c.sent),1);self.assertEqual(c.edits,[])
    def test_counts_offers_since_the_previous_one(self):
        c=Chat(self);c.check(at(14,7,0));c.check(at(14,15,0),grocery={**OK,'delivered_offers':3});c.check(at(14,16,0),grocery=BLOCKED)
        self.assertEqual(c.health['offers_count'],3)
        c.check(at(15,7,0));self.assertIn('3 new offers sent since the last one.',c.sent[-1])
        self.assertEqual(c.health['offers_count'],0)
    def test_quick_checks_do_not_shrink_the_catalogue_size(self):
        c=Chat(self);c.check(at(14,1),grocery={**OK,'unique_products':7272});c.check(at(14,2),grocery={**OK,'full':False,'unique_products':1287})
        self.assertEqual(c.health['last_counts']['grocery'],7272)

class News(unittest.TestCase):
    def test_new_restaurants_are_listed_once_and_the_first_run_is_quiet(self):
        c=Chat(self);c.check(at(14,7));self.assertNotIn('New',c.sent[0].split('live now')[0].replace('new offers',''))
        more={**FOOD,'sections':{'1':'Kansas','2':'Mori & Co'}};c.check(at(14,12),food=more)
        c.check(at(14,13));c.check(at(14,14),food=more)  # Leaving the list and returning is not news.
        c.check(at(15,7),food=more,grocery={**OK,'sections':{'glade_1':'Glade'}})
        self.assertIn('🆕 New restaurants: Mori & Co\n',c.sent[1]);self.assertNotIn('Glade',c.sent[1])
        c.check(at(15,12),food=more,grocery={**OK,'sections':{'glade_1':'Glade','oreo_2':'Oreo'}});c.check(at(16,7),food=more)
        self.assertIn('🆕 New in Grocery: Oreo\n',c.sent[2]);self.assertNotIn('Mori',c.sent[2])

class Failures(unittest.TestCase):
    def test_single_failures_are_silent_and_green(self):
        c=Chat(self)
        self.assertEqual(c.check(at(14,1,0),grocery=BLOCKED),0);self.assertEqual(c.check(at(14,1,5)),0)
        self.assertEqual((c.sent,c.edits,c.health['failing']),([],[],{}))
        self.assertEqual(c.health['last_errors'][0]['error'],'Breadfast refused this check (403)')
    def test_long_outage_is_one_message_that_is_edited(self):
        c=Chat(self);start=at(14,12)
        for minutes in range(0,300,5):self.assertEqual(c.check(start+datetime.timedelta(minutes=minutes),grocery=BLOCKED),0)
        notes=[t for t in c.sent if "can't be checked" in t]
        self.assertEqual(len(notes),1);self.assertIn('since 2:00 PM',notes[0]);self.assertIn('Grocery',notes[0])
        before=len(c.sent);c.check(start+datetime.timedelta(minutes=300));c.check(start+datetime.timedelta(minutes=305))
        self.assertEqual(len(c.sent),before);self.assertEqual(len(c.edits),1);self.assertIn('Grocery back to normal',c.edits[0][1])
    def test_crash_in_a_scan_does_not_email(self):
        c=Chat(self);self.assertEqual(c.check(at(14,1),grocery=ValueError('boom')),0)
        self.assertIn('ValueError: boom',c.health['failing']['grocery']['error'])
    def test_damaged_health_file_is_survivable(self):
        c=Chat(self);(c.root/'health-state.json').write_text('{broken')
        self.assertEqual(c.check(at(14,1)),0)
    def test_email_only_when_telegram_is_down_and_once_a_day(self):
        c=Chat(self);c.down=True
        codes=[c.check(at(14,0)+datetime.timedelta(minutes=5*i)) for i in range(12*30)]
        self.assertEqual(codes.count(2),2);self.assertEqual(codes.index(2),24)
    def test_records_from_the_previous_version_are_kept(self):
        c=Chat(self,{'failed':False,'consecutive_failures':0,'last_digest_date':'2026-12-14','offers_date':'2026-12-14','offers_count':2,'last_counts':{'grocery':1287}})
        c.check(at(14,12));self.assertEqual(c.sent,[]);self.assertEqual(c.health['offers_count'],2)

class StatusText(unittest.TestCase):
    def test_working_and_failing(self):
        c=Chat(self);c.check(at(14,1));text=visible_text(bot_controls.status_text(c.root))
        self.assertIn('Everything is working',text);self.assertIn('🛒 Grocery: 1,369 products',text)
        c.check(at(14,2),grocery=BLOCKED);text=visible_text(bot_controls.status_text(c.root))
        self.assertIn('Partly working',text);self.assertIn('🛒 Grocery: no answer since 4:00 AM',text)
    def test_first_run(self):
        self.assertIn('No check has finished yet',bot_controls.status_text(Path('/nonexistent')))

if __name__=='__main__':unittest.main()
