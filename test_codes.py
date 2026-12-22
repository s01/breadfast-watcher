import datetime, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import codes
from telegram_client import TelegramError, visible_text

NOW=datetime.datetime(2026,12,22,12,0,tzinfo=datetime.timezone.utc)
def banner(text,start=-1,end=9,ident='A',coupon='',**publish):
    ms=lambda d:str(int((NOW+datetime.timedelta(days=d)).timestamp()*1000))
    return {'bannerId':ident,'publish':{'startDate':ms(start),'endDate':ms(end),'active':True,**publish},'bannerContent':{'title':None,'description':{'en':text}},'bannerData':{'coupon':coupon}}
BANK='<p>Use your Bank Card and Get EGP 200 OFF</p><p>With a Minimum Spend of EGP 1,000</p><p>USE CODE: BQMS</p>'

class Codes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.sent=[];self.data=[];self.down=False
        for p in (patch.dict(os.environ,{'BREADFAST_FOOD_LATITUDE':'0','BREADFAST_FOOD_LONGITUDE':'0'}),patch('codes.send',self.send)):p.start();self.addCleanup(p.stop)
    def send(self,text,**k):
        if self.down:raise TelegramError('down')
        self.sent.append(visible_text(text))
    def check(self,*banners,days=0):codes.check(self.root,NOW+datetime.timedelta(days=days),read=lambda url:{'data':{'banners':list(banners)}})
    def test_code_is_announced_once_for_all_pages(self):
        self.check(banner(BANK),banner(BANK,ident='B'));self.check(banner(BANK))
        self.assertEqual(len(self.sent),1);self.assertEqual(self.sent[0],'🎟 New promo code\nBQMS\n\nUse your Bank Card and Get EGP 200 OFF\nWith a Minimum Spend of EGP 1,000\n\nUntil 31 December. Tap the code to copy it.')
        self.assertIn('BQMS until 31 December',visible_text(codes.live_line(self.root,NOW)))
    def test_better_terms_are_news(self):
        self.check(banner(BANK));self.check(banner(BANK.replace('200','300')));self.assertEqual(len(self.sent),2)
    def test_undelivered_code_is_kept(self):
        self.down=True
        with self.assertRaises(TelegramError):self.check(banner(BANK))
        self.down=False;self.check(banner(BANK));self.assertEqual(len(self.sent),1)
    def test_other_shapes(self):
        found=lambda *b:sorted(e['code'] for e in codes.extract(list(b),NOW).values())
        self.assertEqual(found(banner('استخدم كود: SAVE50')),['SAVE50']);self.assertEqual(found(banner('Free delivery',coupon='FREE1')),['FREE1'])
        for quiet in (banner('Scan the code at checkout'),banner('USE CODE FOR 50% OFF'),banner('CODE 12345'),banner(BANK,start=1),banner(BANK,end=-0.5),banner(BANK,active=False),{'bannerId':'x'}):self.assertEqual(found(quiet),[])
    def test_ended_code_leaves_the_check_in(self):
        self.check(banner(BANK));self.check();self.assertEqual(codes.live_line(self.root,NOW),'')

if __name__=='__main__':unittest.main()
