import datetime, json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import bot_controls, watchlist
from telegram_client import TelegramError, units, visible_text

START=datetime.datetime(2026,12,22,12,0,tzinfo=datetime.timezone.utc)
def item(i,name,price,sale=0,stock=3,**extra):
    return {'id':i,'name':name if isinstance(name,dict) else {'en':name},'price':price,'salePrice':sale,'stock':stock,**extra}
COFFEE={'en':'Nescafe Gold (100g)','ar':'نسكافيه جولد (١٠٠ جرام)'}

class Following(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.sent=[];self.edits=[];self.down=False
        for p in (patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'1:secret','TELEGRAM_CHAT_ID':'123'}),patch('watchlist.send',self.send),patch('watchlist.edit',lambda m,t:self.edits.append((m,visible_text(t))))):
            p.start();self.addCleanup(p.stop)
    def send(self,text,**k):
        if self.down:raise TelegramError('down')
        self.sent.append(visible_text(text) if k.get('html_format') else text);return {'message_id':len(self.sent)}
    def check(self,*products,hours=0,source='grocery',already=()):
        return watchlist.check(self.root,source,{str(p['id']):p for p in products},START+datetime.timedelta(hours=hours),already)
    def follow(self,text,*products):
        watchlist.add(self.root,text);self.check(*products);watchlist.answer(self.root);self.sent.clear()

    def test_arabic_name_finds_the_product_and_edits_the_reply(self):
        self.follow('نسكافية جولد',item(1,COFFEE,200),item(2,'Tea',50))
        self.assertEqual(len(self.edits),1);self.assertIn('Following “نسكافية جولد”',self.edits[0][1]);self.assertIn('Nescafe Gold (100g) · EGP 200',self.edits[0][1])
        self.assertNotIn('Tea',self.edits[0][1]);self.assertFalse(watchlist.waiting(self.root))
    def test_small_discount_is_announced_once(self):
        self.follow('nescafe',item(1,COFFEE,200))
        self.assertEqual(self.check(item(1,COFFEE,200,170),hours=1),1)
        self.assertIn('Nescafe Gold (100g)\nEGP 170 · was EGP 200 (−15%)',self.sent[0])
        self.assertEqual(self.check(item(1,COFFEE,200,170),hours=2),0)
        self.assertEqual(self.check(item(1,COFFEE,200,160),hours=3),1)
    def test_wobble_and_tiny_changes_are_quiet(self):
        self.follow('nescafe',item(1,COFFEE,200,170))
        for hours,sale in ((1,0),(2,170),(3,168)):self.assertEqual(self.check(item(1,COFFEE,200,sale),hours=hours),0)
    def test_settled_higher_price_becomes_the_reference(self):
        self.follow('nescafe',item(1,COFFEE,200,170))
        self.check(item(1,COFFEE,200),hours=1);self.check(item(1,COFFEE,200),hours=26)
        self.assertEqual(self.check(item(1,COFFEE,200,170),hours=27),1)
    def test_sold_out_waits_for_stock(self):
        self.follow('nescafe',item(1,COFFEE,200))
        self.assertEqual(self.check(item(1,COFFEE,200,150,stock=0),hours=1),0)
        self.assertEqual(self.check(item(1,COFFEE,200,150),hours=2),1)
    def test_no_duplicate_of_a_regular_offer(self):
        self.follow('nescafe',item(1,COFFEE,200))
        self.assertEqual(self.check(item(1,COFFEE,200,90),hours=1,already={'1'}),0)
        self.assertEqual(self.check(item(1,COFFEE,200,90),hours=2),0)
    def test_undelivered_drop_is_sent_next_time(self):
        self.follow('nescafe',item(1,COFFEE,200));self.down=True
        with self.assertRaises(TelegramError):self.check(item(1,COFFEE,200,150),hours=1)
        self.down=False;self.assertEqual(self.check(item(1,COFFEE,200,150),hours=2),1)
    def test_vague_and_unknown_names_are_explained_and_not_kept(self):
        many=[item(i,f'Milk {i}',30) for i in range(200)]
        self.follow('milk',*many);self.follow('zzzz',*many)
        self.assertIn('matches 200 products',self.edits[0][1]);self.assertIn('Nothing found',self.edits[1][1])
        self.assertEqual(watchlist.load(self.root),[])
    def test_many_drops_fit_and_the_rest_follow(self):
        name='Milk '+'long name '*9
        self.follow('milk',*[item(i,f'{i} {name}',100) for i in range(80)]);cheap=[item(i,f'{i} {name}',100,60) for i in range(80)]
        counts=[]
        while n:=self.check(*cheap,hours=1):counts.append(n)
        self.assertEqual(sum(counts),80);self.assertGreater(len(counts),1);self.assertTrue(all(len(t.encode('utf-16-le'))//2<=4096 for t in self.sent))
    def test_same_id_in_two_catalogues_is_separate(self):
        self.follow('nescafe',item(1,COFFEE,200));self.check(item(1,COFFEE,300),source='mall')
        self.assertEqual((watchlist.known_ids(self.root,'grocery'),watchlist.known_ids(self.root,'mall')),({'1'},{'1'}))
        self.assertEqual(self.check(item(1,COFFEE,300,250),source='mall',hours=1),1)
    def test_list_and_remove(self):
        self.follow('nescafe',item(1,COFFEE,200));self.follow('tea',item(2,'Tea',50))
        text=visible_text(watchlist.list_text(self.root));self.assertIn('1. nescafe · 1 product, from EGP 200',text);self.assertIn('2. tea',text)
        watchlist.remove(self.root,'9');self.assertIn('/remove 1',self.sent[-1]);watchlist.remove(self.root,'1')
        self.assertEqual([w['text'] for w in watchlist.load(self.root)],['tea'])
    def test_duplicates_are_refused(self):
        self.follow('nescafe gold',item(1,COFFEE,200));watchlist.add(self.root,'Nescafe  GOLD')
        self.assertIn('already follow',self.sent[-1]);self.assertEqual(len(watchlist.load(self.root)),1)
    def test_public_file_reveals_nothing_and_is_stable(self):
        self.follow('nescafe',item(1,COFFEE,200));path=self.root/watchlist.FILE;raw=path.read_text()
        self.assertEqual(list(json.loads(raw)),['encrypted']);self.assertNotIn('nescafe',raw.lower())
        self.check(item(1,COFFEE,200),hours=1);self.assertEqual(path.read_text(),raw)
        with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'2:other'}):self.assertEqual(watchlist.load(self.root),[])

class Commands(unittest.TestCase):
    def test_text_becomes_a_name_and_other_chats_are_ignored(self):
        def parse(text,chat=123):return bot_controls.command_for({'message':{'chat':{'id':chat,'type':'private'},'text':text}},123)
        self.assertEqual(parse('نسكافيه'),('follow','نسكافيه'));self.assertEqual(parse('/remove 2'),('remove','2'))
        self.assertEqual(parse(bot_controls.LIST),'list');self.assertIsNone(parse('/unknown'));self.assertIsNone(parse('نسكافيه',chat=9));self.assertIsNone(parse(''))

if __name__=='__main__':unittest.main()
