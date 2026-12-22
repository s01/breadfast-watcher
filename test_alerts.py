import datetime, unittest
from unittest.mock import patch
import scan, telegram_client
from telegram_client import MAX_LENGTH,api,offer_card,prepare_batches,request_config,send,TelegramError,units,visible_text

START=datetime.datetime(2026,12,1,12,0,tzinfo=datetime.timezone.utc)
def hours(n):return START+datetime.timedelta(hours=n)

def product(sale=50,stock=1,price=100):
    return {'id':1,'name':{'en':'Example'},'price':price,'salePrice':sale,'stock':stock}

class Watch:
    """Runs successive checks and acknowledges what was sent, as scan.py does."""
    def __init__(self):self.state={}
    def check(self,item,at,delivered=True):
        products={'1':item} if item else {}
        offers,self.state=scan.new_offers(products,self.state,now=hours(at),covered=list(self.state))
        if delivered:
            for o in offers:self.state[str(o['id'])]={'observed':o,'notified':o,'pending':False}
        return [o['reason'] for o in offers]

class AlertRules(unittest.TestCase):
    def test_threshold_stock_and_zero_sentinel(self):
        self.assertIsNotNone(scan.match(product(50)))
        self.assertIsNone(scan.match(product(50.01)))
        self.assertIsNone(scan.match(product(0)))
        self.assertIsNone(scan.match(product(10,stock=0)))
    def test_new_then_unchanged_then_cheaper(self):
        w=Watch()
        self.assertEqual(w.check(product(50),0),['new_discount'])
        self.assertEqual(w.check(product(50),1),[])
        self.assertEqual(w.check(product(40),2),['improved_discount'])
        self.assertEqual(w.check(product(40),3),[])
    def test_higher_list_price_is_not_a_better_deal(self):
        w=Watch();w.check(product(50),0)
        self.assertEqual(w.check(product(60,price=200),1),[])
    def test_sale_that_blinks_off_is_not_repeated(self):
        w=Watch();w.check(product(50),0)
        self.assertEqual(w.check(product(0),1),[])
        self.assertEqual(w.check(product(50),2),[])
    def test_stock_flicker_and_overnight_closing_are_not_repeated(self):
        w=Watch();w.check(product(50),0)
        w.check(product(50,stock=0),1)
        self.assertEqual(w.check(product(50),13),[])
    def test_sale_that_returns_after_a_day_is_announced(self):
        w=Watch();w.check(product(50),0)
        for at in (1,10,20):self.assertEqual(w.check(product(90),at),[])
        self.assertEqual(w.check(product(50),26),['back_on_sale'])
        self.assertEqual(w.check(product(50),27),[])
    def test_product_missing_from_the_lookup_counts_as_gone(self):
        w=Watch();w.check(product(50),0);w.check(None,1)
        self.assertEqual(w.check(product(50),30),['back_on_sale'])
    def test_downtime_alone_does_not_make_offers_return(self):
        w=Watch();w.check(product(50),0)
        self.assertEqual(w.check(product(50),24*5),[])
    def test_partial_scan_does_not_mark_products_gone(self):
        w=Watch();w.check(product(50),0)
        _,w.state=scan.new_offers({},w.state,now=hours(1),covered=())
        self.assertNotIn('gone_since',w.state['1'])
    def test_price_wobble_is_quiet_until_the_higher_price_settles(self):
        w=Watch();w.check(product(30),0)
        self.assertEqual(w.check(product(45),1),[])
        self.assertEqual(w.check(product(30),2),[])
        self.assertEqual(w.check(product(45),3),[])
        self.assertEqual(w.check(product(45),28),[])
        self.assertEqual(w.check(product(30),29),['improved_discount'])
    def test_undelivered_offers_are_tried_again(self):
        w=Watch()
        self.assertEqual(w.check(product(50),0,delivered=False),['new_discount'])
        self.assertEqual(w.check(product(50),1),['new_discount'])
        self.assertEqual(w.check(product(40),2,delivered=False),['improved_discount'])
        self.assertEqual(w.check(product(40),3),['improved_discount'])
    def test_undelivered_return_is_tried_again(self):
        w=Watch();w.check(product(50),0);w.check(product(90),1)
        self.assertEqual(w.check(product(50),30,delivered=False),['back_on_sale'])
        self.assertEqual(w.check(product(50),31),['back_on_sale'])
        self.assertEqual(w.check(product(50),32),[])
    def test_out_of_stock_discount_alerts_when_available(self):
        w=Watch()
        self.assertEqual(w.check(product(40,stock=0),0),[])
        self.assertEqual(w.check(product(40),1),['new_discount'])
    def test_ended_offers_are_forgotten_after_a_month(self):
        w=Watch();w.check(product(50),0);w.check(product(90),1);w.check(product(90),24*32)
        self.assertEqual(w.state,{})
    def test_state_from_before_this_version_is_understood(self):
        offer={**scan.match(product(50)),'reason':'new_discount'}
        old={'1':{'observed':offer,'notified':offer,'pending':False}}
        self.assertEqual(scan.new_offers({'1':product(50)},old,now=START)[0],[])
        self.assertEqual(len(scan.new_offers({'1':product(40)},old,now=START)[0]),1)

def offers(count,**extra):
    return [{**scan.match({**product(10+i%40),'id':i,'name':{'en':f'Product {i} & co'}}),'reason':'new_discount',**extra} for i in range(count)]

class Layout(unittest.TestCase):
    def test_single_offer_is_short_and_has_a_photo(self):
        [m]=prepare_batches([{**offers(1)[0],'image':'https://cdn.breadfast.com/a.png'}],'grocery')
        self.assertEqual(visible_text(m.text),'🛒 Grocery · new offer\n\nProduct 0 & co\n90% off · EGP 10 100')
        self.assertEqual(m.photo,'https://cdn.breadfast.com/a.png')
        self.assertFalse(m.silent)
    def test_photo_only_from_known_hosts(self):
        [m]=prepare_batches([{**offers(1)[0],'image':'https://example.com/a.png'}])
        self.assertIsNone(m.photo)
    def test_big_sale_is_complete_ordered_and_makes_one_sound(self):
        for count in (6,7,47,400):
            batches=prepare_batches(offers(count))
            sent=[i for m in batches for i in m.product_ids]
            self.assertEqual(sorted(sent),list(range(count)))
            self.assertEqual([m.silent for m in batches],[False]+[True]*(len(batches)-1))
            for m in batches:
                self.assertLessEqual(units(m.text),4096)
                self.assertEqual(m.text.count(' & '),0)
                for i in m.product_ids:self.assertIn(f'Product {i} &amp; co',m.text)
        self.assertIn('90% off',batches[0].text);self.assertLessEqual(len(batches),12)
    def test_very_long_names_stay_within_the_limit(self):
        many=[{**o,'name':{'en':'😀 long name '*60},'merchant_name':'Shop '*30} for o in offers(60)]
        batches=prepare_batches(many,'restaurants')
        self.assertTrue(all(units(m.text)<=4096 for m in batches))
        self.assertEqual(sum(len(m.product_ids) for m in batches),60)
    def test_restaurant_items_are_grouped_under_one_heading(self):
        items=[{**o,'merchant_name':'Kansas' if i%2 else 'Pizza 88','base_price_only':True} for i,o in enumerate(offers(4))]
        [m]=prepare_batches(items,'restaurants')
        self.assertEqual(m.text.count('📍'),2);self.assertEqual(m.text.count('Extras you pick'),1)
    def test_delivery_fee_is_shown_and_compared_with_the_saving(self):
        base={**offers(1)[0],'merchant_name':'Kansas','price':80,'sale_price':40,'discount_percent':50}
        self.assertIn('Kansas · delivery EGP 35',visible_text(prepare_batches([{**base,'delivery_fee':35}],'restaurants')[0].text))
        self.assertNotIn('You save',offer_card({**base,'delivery_fee':35}))
        self.assertIn('You save EGP 40, less than the delivery',offer_card({**base,'delivery_fee':55}))
        self.assertIn('the same as the delivery',offer_card({**base,'delivery_fee':40}))
        self.assertIn('EGP 40 80 · delivery EGP 55',visible_text(telegram_client.offer_row({**base,'delivery_fee':55})))
        self.assertNotIn('delivery',telegram_client.offer_row({**base,'delivery_fee':35}))
        for unknown in (None,0,'?'):self.assertNotIn('delivery',prepare_batches([{**base,'delivery_fee':unknown}],'restaurants')[0].text)
    def test_reason_is_explained(self):
        self.assertIn('Cheaper than before (EGP 60)',offer_card({**offers(1)[0],'reason':'improved_discount','previous_price':60}))
        self.assertIn('Back on sale',offer_card({**offers(1)[0],'reason':'back_on_sale','previous_price':10}))
    def test_names_are_escaped_and_arabic_is_the_fallback(self):
        self.assertIn('Bread &amp; Butter &lt;Large&gt;',offer_card({**offers(1)[0],'name':{'en':'Bread & Butter <Large>','ar':'خبز'}}))
        self.assertIn('خبز وزبدة',offer_card({**offers(1)[0],'name':{'en':'','ar':'خبز وزبدة'}}))
    def test_discount_is_never_rounded_up(self):
        self.assertIn('79% off',offer_card({**offers(1)[0],'discount_percent':79.96}))

class FakeCurl:
    def __init__(self,*replies):self.replies=list(replies);self.calls=0
    def __call__(self,*a,**k):
        import json,types
        self.calls+=1;code,body=self.replies.pop(0)
        return types.SimpleNamespace(returncode=code,stdout=json.dumps(body),stderr='')

class MessageTransport(unittest.TestCase):
    def setUp(self):
        for item in (patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'test','TELEGRAM_BOT_TOKEN':'1:a'}),patch('telegram_client.time.sleep')):
            item.start();self.addCleanup(item.stop)
    def test_accepted_message_is_delivered_even_if_text_differs(self):
        # Treating this as a failure resent the same offers on every check.
        with patch('telegram_client.api',return_value={'message_id':5,'text':'First product'}):
            result=send('<b>First product</b>\nSecond product',html_format=True)
        self.assertEqual(result['message_id'],5);self.assertFalse(result['text_as_sent'])
    def test_arabic_and_direction_marks_compare_equal(self):
        markup='<b>Offer</b> &amp; more\n\u202b\u202bكيب جوينج \u202a-\u202c شيكولاتة'
        with patch('telegram_client.api',return_value={'text':'Offer & more\nكيب جوينج - شيكولاتة'}):
            self.assertTrue(send(markup,html_format=True)['text_as_sent'])
    def test_rate_limit_waits_and_retries(self):
        curl=FakeCurl((0,{'ok':False,'error_code':429,'parameters':{'retry_after':3}}),(0,{'ok':True,'result':{'message_id':1}}))
        with patch('telegram_client.subprocess.run',curl):self.assertEqual(api('sendMessage',{})['message_id'],1)
        self.assertEqual(curl.calls,2)
    def test_unreached_server_is_retried_but_a_timeout_is_not(self):
        curl=FakeCurl((6,{}),(0,{'ok':True,'result':{}}))
        with patch('telegram_client.subprocess.run',curl):api('sendMessage',{})
        self.assertEqual(curl.calls,2)
        curl=FakeCurl((28,{}))
        with patch('telegram_client.subprocess.run',curl),self.assertRaises(TelegramError):api('sendMessage',{})
        self.assertEqual(curl.calls,1)
    def test_unformattable_message_falls_back_to_plain_text(self):
        curl=FakeCurl((0,{'ok':False,'error_code':400}),(0,{'ok':True,'result':{'text':'A & B'}}))
        with patch('telegram_client.subprocess.run',curl):self.assertTrue(send('<b>A &amp; B</b>',html_format=True)['text_as_sent'])

    def test_one_pound_offer_is_eligible(self):
        self.assertEqual(scan.match(product(1,price=100))['discount_percent'],99)

    def test_curl_config_preserves_unicode_and_json(self):
        import http.server,threading,subprocess,json
        received=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200);self.end_headers();self.wfile.write(b'{}')
            def log_message(self,*args):pass
        server=http.server.HTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.handle_request);thread.start()
        payload={'text':'Breadfast · خصم 50% → EGP 90\nArabic: كوين ملمع شفاه & "quotes"'}
        try:
            r=subprocess.run(['curl','--silent','--max-time','5','--config','-'],input=request_config('http://127.0.0.1:'+str(server.server_port),payload),capture_output=True,text=True)
            self.assertEqual(r.returncode,0)
            thread.join(6);self.assertEqual(received,[payload])
        finally:server.server_close()

if __name__=='__main__':unittest.main()
