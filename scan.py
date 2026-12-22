#!/usr/bin/env python3
"""Read Breadfast's observed catalogue endpoints without account credentials."""
import argparse, concurrent.futures, datetime, decimal, json, os, random, subprocess, time
from pathlib import Path
from urllib.parse import urlencode
BASE='https://www.breadfast.com/warehouses-service/warehouses/'
WAREHOUSE='68e4f9bfb2b660d5c7d97147'
SHIFT='5fc84b891758b02853efc357'
ROOT=Path(__file__).resolve().parent
STATE=Path(os.environ.get('BREADFAST_STATE_DIR',str(ROOT)))

def get(path, **params):
    from catalogue_http import read_json
    query={'serve':'now','warehouseId':WAREHOUSE,'shiftId':SHIFT,**params}
    data=read_json(BASE+path+'?'+urlencode(query))
    if isinstance(data,dict) and (data.get('error') or data.get('success') is False): raise RuntimeError(str(data)[:200])
    return data

def extract(data):
    if isinstance(data,list):
        for item in data: yield from extract(item)
    elif isinstance(data,dict):
        if 'price' in data and 'id' in data: yield data
        else:
            for item in data.values(): yield from extract(item)

LOW_STOCK=3

def match(product, threshold=50, require_stock=True):
    try:
        price=decimal.Decimal(str(product['price'])); sale=decimal.Decimal(str(product['salePrice']))
        # A zero salePrice can indicate no active sale, so exclude it.
        if price<=0 or sale<=0 or sale>=price: return None
        discount=(price-sale)/price*100
        if discount<threshold or (require_stock and float(product.get('stock',0))<=0): return None
        offer={'id':product['id'],'name':product.get('name'),'price':float(price),'sale_price':float(sale),'discount_percent':round(float(discount),3),'stock':product.get('stock'),'image':product.get('image')}
        for key in ('merchant_name','base_price_only','delivery_fee','_catalogue','gift','gift_count','quiet','usual'):
            if key in product:offer[key]=product[key]
        # `stock` is capped by the order limit; `nowStock` is what the warehouse holds.
        left=product.get('nowStock')
        if isinstance(left,(int,float)) and 0<left<=LOW_STOCK:offer['left']=int(left)
        return offer
    except (KeyError,TypeError,ValueError,decimal.InvalidOperation): return None

# An offer that disappears and returns within this window is the same offer: stock
# flickers, restaurants close overnight and sales blink off between checks.
REPEAT_AFTER=datetime.timedelta(hours=24)
# How long an ended offer is remembered (and still looked up by ID on every check).
FORGET_AFTER=datetime.timedelta(days=30)
# Many discounts appear only in the full catalogue, never in a campaign feed.
FULL_SCAN_EVERY=datetime.timedelta(minutes=15)

def new_offers(products, old, threshold=50, now=None, covered=()):
    """Decide what is worth a message. Returns (offers, updated memory).

    An offer is sent when it is new, when it gets cheaper than the price already
    sent, or when it returns after being gone for REPEAT_AFTER. `covered` lists IDs
    this check definitely looked for, so their absence means they are unavailable.
    """
    now=now or datetime.datetime.now(datetime.timezone.utc)
    stamp=now.isoformat()
    def age(value):return now-datetime.datetime.fromisoformat(value) if value else datetime.timedelta(0)
    offers=[]; current=dict(old)
    unavailable={str(i):None for i in covered if str(i) in old and str(i) not in products}
    for key,p in {**unavailable,**{str(p['id']):p for p in products.values()}}.items():
        prior=old.get(key); prior=prior if isinstance(prior,dict) else {}
        notified=prior.get('notified')
        qualifying=match(p,threshold,require_stock=False) if p else None
        if not (p and match(p,threshold)):
            # Not buyable at this discount right now.
            gone=prior.get('gone_since') or stamp
            if notified and age(gone)<FORGET_AFTER:
                current[key]={'observed':qualifying,'notified':notified,'pending':False,'gone_since':gone}
            elif qualifying:current[key]={'observed':qualifying,'notified':None,'pending':False}
            else:current.pop(key,None)
            continue
        row={'observed':qualifying,'notified':notified,'pending':False}
        reason=None
        if notified is None:reason='new_discount'
        elif qualifying['discount_percent']>notified['discount_percent'] and qualifying['sale_price']<notified['sale_price']:reason='improved_discount'
        elif age(prior.get('gone_since'))>=REPEAT_AFTER:reason='back_on_sale'
        elif qualifying['sale_price']>notified['sale_price']:
            # A price rise is never news, but once it has settled it becomes the
            # price that the next drop is measured against.
            row['raised_since']=prior.get('raised_since') or stamp
            if age(row['raised_since'])>=REPEAT_AFTER:
                row['notified']=qualifying;row.pop('raised_since')
        if reason:
            offer={**qualifying,'reason':reason}
            if notified:offer['previous_price']=notified['sale_price']
            offers.append(offer)
            row['pending']=True
            # Kept until delivery, so an undelivered return is announced next time.
            if prior.get('gone_since'):row['gone_since']=prior['gone_since']
        current[key]=row
    return sorted(offers,key=lambda x:x['discount_percent'],reverse=True),current

def save_json(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2))
    temporary.replace(path)

def plan_with_retry(source,full,get,attempts=3):
    """Catalogue discovery is one request; retry it instead of losing the whole check."""
    from catalogue_sources import discover
    from catalogue_http import CatalogueBlocked
    last=None
    for attempt in range(attempts):
        try:return discover(source,full,get)
        except CatalogueBlocked:raise  # Asking again from the same machine will not help.
        except Exception as exc:
            last=exc
            if attempt+1<attempts: time.sleep(1.5*(attempt+1))
    raise last

def fatal_report(source,prefix,stage,exc):
    from catalogue_sources import LABELS
    report={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'catalogue':source,'coverage':LABELS[source],'fatal':True,'requested_endpoints':0,'successful_endpoints':0,'unique_products':0,'errors':[{'stage':stage,'error':str(exc)[:200]}],'warnings':[]}
    save_json(ROOT/(prefix+'latest-scan.json'),report)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(2)

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--full',action='store_true'); parser.add_argument('--auto',action='store_true'); parser.add_argument('--telegram',action='store_true'); parser.add_argument('--threshold',type=float,default=50); parser.add_argument('--catalogue',choices=('grocery','mall','restaurants'),default='grocery'); args=parser.parse_args()
    from catalogue_sources import food_get,normalize,LABELS,PREFIX,MALL_WAREHOUSE,product_batches
    source=args.catalogue; prefix=PREFIX[source]
    state_path=STATE/('telegram-state.json' if source=='grocery' else prefix+'state.json')
    old=json.loads(state_path.read_text()) if state_path.exists() else {}
    if args.auto:
        previous=STATE/(prefix+'full-scan.json')
        try:
            last=datetime.datetime.fromisoformat(json.loads(previous.read_text())['checked_at'])
            args.full=(datetime.datetime.now(datetime.timezone.utc)-last)>=FULL_SCAN_EVERY
        except (OSError,KeyError,ValueError): args.full=True
    try:
        category_count,planned,sections=plan_with_retry(source,args.full,get)
    except Exception as exc:
        return fatal_report(source,prefix,'discovery',exc)
    followed=set()
    if args.telegram:
        import watchlist
        followed=watchlist.known_ids(STATE,source)
    planned.extend(product_batches(source,old.keys()|followed))
    jobs=list({(p,json.dumps(q,sort_keys=True)) for p,q in planned})
    products={}; errors=[]; warnings=[]; completed=0
    def fetch(job):
        path,query=job
        time.sleep(0.3+random.uniform(0,0.3))
        params=json.loads(query)
        data=food_get(path) if source=='restaurants' else get(path,**params)
        return path,data,params
    def run_pass(job_list):
        nonlocal completed
        failed=[]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures={pool.submit(fetch,j):j for j in job_list}
            for f in concurrent.futures.as_completed(futures):
                job=futures[f]
                try:
                    path,data,params=f.result()
                    if not isinstance(data,(list,dict)): raise RuntimeError('Unexpected catalogue response')
                    for p in extract(data):
                        p=normalize(p,source,params);products[str(p['id'])]=p
                    completed+=1
                except Exception as e: failed.append((job,str(e)[:200]))
        return failed
    # A single failed request must not fail the whole check: retry just those paths,
    # but never past the point where the job's own timeout would cut the check off.
    started=time.time()
    failed=run_pass(jobs)
    if failed and time.time()-started<300:
        time.sleep(1.5)
        for job,error in run_pass([job for job,_ in failed]):
            warnings.append({'path':job[0],'error':error})
    try:
        from hidden import reveal
        reveal(products,source,old,STATE,datetime.datetime.now(datetime.timezone.utc),complete=source=='restaurants' or (args.full and not warnings),threshold=args.threshold)
    except Exception as exc:warnings.append({'path':'hidden','error':type(exc).__name__})  # Marked discounts still count.
    hits=sorted([m for p in products.values() if (m:=match(p,args.threshold))],key=lambda p:p['discount_percent'],reverse=True)
    fatal=bool(jobs) and completed==0
    if not jobs:
        warnings.append({'path':source,'error':'No catalogue endpoints were discovered'})
        fatal=True
    elif warnings:
        warnings.append({'path':source,'error':'Partial scan: '+str(completed)+'/'+str(len(jobs))+' endpoints completed'})
    if fatal: errors.append({'stage':'scan','error':'No catalogue data could be read'})
    report={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'warehouse':{'id':WAREHOUSE,'name':'6th of October FP #6','area':'6th of October City'},'scope':'all advertised subcategories' if args.full else 'deals in all advertised categories','category_count':category_count,'requested_endpoints':len(jobs),'successful_endpoints':completed,'unique_products':len(products),'fatal':fatal,'errors':errors,'warnings':warnings,'matches':hits}
    report['catalogue']=source
    report['full']=args.full
    report['sections']=sections
    report['coverage']=LABELS[source]
    if source=='mall':report['warehouse']={'id':MALL_WAREHOUSE,'name':'October Mall catalogue'}
    if source=='restaurants':
        report.pop('warehouse',None);report['scope']='all discovered nearby restaurant menus'
    report['minimum_discount_percent']=args.threshold
    # Every remembered ID is looked up on every check, so after a complete scan a
    # missing one is sold out or withdrawn. A partial scan proves nothing.
    covered=old.keys() if not warnings and not fatal else ()
    report['new_matches'],current=new_offers(products,old,args.threshold,covered=covered)
    # Never acknowledge offers before delivery or after a partial scan.
    if args.telegram and not fatal:
        from telegram_client import send,prepare_batches,TelegramError
        batches=prepare_batches(report['new_matches'],source)
        report['delivery_batches']=[];report['delivered_messages']=0;report['delivered_offers']=0
        by_id={str(p['id']):p for p in report['new_matches']}
        try:
            for batch in batches:
                receipt=send(batch.text,html_format=True,silent=batch.silent,photo=batch.photo,reply_markup=batch.reply_markup)
                report['delivery_batches'].append({'product_ids':batch.product_ids,'offer_count':len(batch.product_ids),'text_as_sent':receipt.get('text_as_sent',True)})
                # Saved after every message so a later failure cannot resend this one.
                for product_id in map(str,batch.product_ids):
                    current[product_id]={'observed':current[product_id]['observed'],'notified':by_id[product_id],'pending':False}
                save_json(state_path,current)
                report['delivered_messages']+=1
                report['delivered_offers']+=len(batch.product_ids)
                time.sleep(1)
        except Exception as exc:
            detail=str(exc) if isinstance(exc,TelegramError) else 'Unexpected notification error: '+type(exc).__name__
            report['errors'].append({'stage':'telegram','error':detail+'; unsent offers are kept for the next check'})
        save_json(state_path,current)
        try:
            # Only a count is reported: the workflow log is public.
            announced={str(i) for b in report['delivery_batches'] for i in b['product_ids']}
            report['followed_drops']=watchlist.check(STATE,source,products,datetime.datetime.now(datetime.timezone.utc),already=announced)
        except TelegramError as exc:report['errors'].append({'stage':'telegram','error':str(exc)})
        except Exception as exc:report['warnings'].append({'path':'watchlist','error':type(exc).__name__})
    save_json(ROOT/(prefix+'latest-scan.json'),report)
    if not fatal:
        save_json(STATE/(prefix+('full-scan.json' if args.full else 'deals-scan.json')),{k:v for k,v in report.items() if k not in ('matches','new_matches')})
    save_json(ROOT/(prefix+'products.json'),list(products.values()))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if fatal or any(e.get('stage')=='telegram' for e in report['errors']): raise SystemExit(2)
if __name__=='__main__': main()
