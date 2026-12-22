import datetime, json, tempfile, unittest
from pathlib import Path
from hidden import gift_count, reveal
from scan import match, new_offers
from telegram_client import offer_card, offer_row, visible_text

NOW=datetime.datetime(2026,12,22,12,0,tzinfo=datetime.timezone.utc)
def item(i,name,price,sale=0,stock=5,**extra):return {'id':i,'name':{'en':name},'price':price,'salePrice':sale,'stock':stock,**extra}

class Base(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
    def see(self,*items,days=0,hours=0,old=None,complete=True,source='grocery'):
        products={str(p['id']):dict(p) for p in items}
        reveal(products,source,old or {},self.root,NOW+datetime.timedelta(days=days,hours=hours),complete)
        return products,{k:o for k,p in products.items() if (o:=match(p))}

class Gifts(Base):
    def test_names(self):
        for name,count in (('Toothbrush Soft (1+1 Free)',1),('Buy One Medium Ranch Pizza Get One Free',1),('Pads 52+20 Free (72 Pads) 1+1 Free',1),('Yogurt 2+2 free',2),('Hydro Gel SPF50+ 1+1 Free (60ml)',1),('Pads 52+20 Free (72 Pads)',0),
                           ('Coconut Milk 5+1 Free',0),('Shawerma Box 2+2',0),('Sugar Free Gum 2+2',0),('Dahua 5+5MP Camera',0),('Fat-Free Milk',0),('Buy Ranch Pasta and Get White Pasta Free',0),('Buy one get one 50% off',0)):
            self.assertEqual(gift_count(item(1,name,10)),count,name)
        self.assertEqual(gift_count({'name':{'en':'','ar':'فرشاة ١+١ مجانا'}}),1)
    def test_real_gift_is_found_even_when_labelled_below_the_threshold(self):
        shop={'merchant_name':'Pizza 88'}
        _,offers=self.see(item('1:1','Buy One Medium Ranch Pizza Get One Free',500,285,**shop),item('1:2','Medium Ranch Pizza',285,None,**shop),item('2:2','Medium Ranch Pizza',100,None,merchant_name='Other'),source='restaurants')
        text=visible_text(offer_card(offers['1:1']))
        self.assertEqual(list(offers),['1:1']);self.assertIn('1+1 free · EGP 285 570',text);self.assertIn('One alone costs EGP 285',text)
        self.assertIn('1+1 free · Pizza 88: Buy One',visible_text(offer_row(offers['1:1'])))
    def test_fake_gift_is_ignored(self):
        _,offers=self.see(item(1,'Private Pads Night (48Pads) 1+1 Free',380,310),item(2,'Private Pads Night (48Pads)',155))
        self.assertEqual(offers,{})
        _,offers=self.see(item(1,'Private Pads Night (48Pads) 1+1 Free',620,310),item(2,'Private Pads Night (48Pads)',155))
        self.assertIn('Not a real saving: the usual price is EGP 310',visible_text(offer_card(offers['1'])))
    def test_gift_without_a_single_claims_only_what_is_known(self):
        _,offers=self.see(item(1,'Sensodyne Toothbrush Soft (1+1 Free)',175.5),item(2,'Sensodyne Toothpaste',85))
        text=offer_card(offers['1']);self.assertIn('1+1 free · EGP 175.50',text);self.assertNotIn('<s>',text)
    def test_quick_check_keeps_the_last_verdict(self):
        pack=item(1,'Brand Pads Night 1+1 Free',400,155);single=item(2,'Brand Pads Night',155)
        first,_=self.see(pack,single);_,memory=new_offers(first,{},now=NOW)
        products,offers=self.see(pack,old=memory,complete=False)
        self.assertEqual(offers['1']['price'],310);self.assertEqual(new_offers(products,memory,now=NOW)[0][0]['reason'],'new_discount')
        self.assertEqual(self.see(item(9,'Brand Soap Bar 1+1 Free',50),complete=False)[1],{})

class UsualPrices(Base):
    def test_first_look_is_silent_then_an_unmarked_cut_is_found(self):
        self.assertEqual(self.see(item(1,'Roll-On (50ml)',480))[1],{})
        _,offers=self.see(item(1,'Roll-On (50ml)',240),days=1)
        self.assertIn('50% off · EGP 240 480',visible_text(offer_card(offers['1'])));self.assertIn('does not mark as an offer',offer_card(offers['1']))
        self.assertEqual(self.see(item(1,'Roll-On (50ml)',300),days=1)[1],{})
    def test_new_price_becomes_usual_after_two_weeks(self):
        self.see(item(1,'Roll-On',480));self.see(item(1,'Roll-On',240),days=1)
        self.assertEqual(len(self.see(item(1,'Roll-On',240),days=14)[1]),1);self.assertEqual(self.see(item(1,'Roll-On',240),days=15)[1],{})
    def test_raised_price_exposes_a_fake_discount(self):
        self.see(item(1,'Serum',100))
        _,offers=self.see(item(1,'Serum',200,90),days=2)
        self.assertIn('Usual price is EGP 100, so you really save 10%',visible_text(offer_card(offers['1'])))
        _,offers=self.see(item(1,'Serum',200,100),days=3);self.assertIn('Not a real saving',offer_card(offers['1']))
    def test_smaller_pack_is_not_a_price_cut(self):
        self.see(item(1,'Cheese (1Kg)',200));self.assertEqual(self.see(item(1,'Cheese (250g)',60),days=1)[1],{})
    def test_option_priced_restaurant_items_are_skipped(self):
        self.see(item('1:1','Box',200,base_price_only=True),source='restaurants');self.assertEqual(self.see(item('1:1','Box',50,base_price_only=True),days=1,source='restaurants')[1],{})
    def test_marked_discount_is_untouched_and_the_book_is_saved_sparingly(self):
        path=self.root/'usual-grocery.json'
        products,_=self.see(item(1,'Tea',100,45));self.assertEqual((products['1']['price'],products['1'].get('quiet')),(100,None))
        saved=path.read_text();self.see(item(1,'Tea',100),item(2,'Jam',50),hours=1);self.assertEqual(path.read_text(),saved)
        self.see(item(1,'Tea',100),item(2,'Jam',50),hours=7);self.assertIn('"2"',path.read_text())

    def test_quick_checks_never_postpone_the_full_shelves(self):
        path=self.root/'usual-grocery.json';self.see(item(1,'Tea',100),complete=False);self.assertFalse(path.exists())
        self.see(item(1,'Tea',100));self.see(item(1,'Tea',90),hours=7,complete=False);self.assertNotIn('90',path.read_text())
        self.see(*[item(i,'Tea',100) for i in range(200)],hours=1);self.assertIn('"199"',path.read_text())
        self.assertEqual(len(self.see(item(199,'Tea',50),hours=2,complete=False)[1]),1)

class Stock(unittest.TestCase):
    def test_low_stock_uses_the_warehouse_count(self):
        def text(left):return visible_text(offer_card(match(item(1,'Tea',100,50,stock=2,nowStock=left))))
        self.assertIn('· only 2 left',text(2));self.assertIn('· last one',text(1))
        for other in (8,None,'x'):self.assertNotIn('left',text(other))

if __name__=='__main__':unittest.main()
