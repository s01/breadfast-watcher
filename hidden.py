"""Real savings that the app's own discount label does not show.

gift   "buy one, get one free" packs, checked against the price of a single one
quiet  a price cut that is not marked as an offer, measured against the usual price
usual  a marked discount that is measured from a price raised shortly before it

Each of these only adjusts `price`/`salePrice` on the scanned product, so the normal
offer rules (threshold, repeats, delivery) apply to them like to any other offer.
"""
import datetime, json, re, zlib
from pathlib import Path
from watchlist import price_now, words

SETTLED_DAYS=14     # A changed price becomes the usual price after this long.
SAVE_EVERY=datetime.timedelta(hours=6)
MANY_NEW=100        # This many unknown products are worth saving right away.
MAX_BOOK=40000

# --- Buy one, get one free --------------------------------------------------------

# "SPF50+ 1+1 Free": only equal numbers count, so the first plus is not mistaken for one.
PAIR=re.compile(r'(?<![\d.])(\d{1,2}) ?\+ ?\1(?![\d.])')
# "Sugar free" and "خالي من" describe the product, not a gift.
WITHOUT=re.compile(r'\b[a-z]+[- ]free\b|\bfree[- ](?:from|range|of)\b',re.I)
FREE=re.compile(r'\bfree\b|مجان|هدي[ةه]',re.I)
BUY_ONE=re.compile(r'\bbuy (?:one|1)\b.*\bget (?:one|1)\b(?: \w+){0,3} free\b|\bbogo\b|اشتر[ىي] (?:واحد[ةه]?|1)\b.*(?:مجان|هدي[ةه])',re.I)
OFFER_WORDS=re.compile(r'\b(?:buy|get) (?:one|1)\b|\b(?:free|offer|bogo|and)\b|'+PAIR.pattern,re.I)

def names(product):
    value=product.get('name')
    return [str(value.get(k) or '') for k in ('en','ar')] if isinstance(value,dict) else [str(value or '')]

def gift_count(product):
    """How many are paid for when the name promises as many again for free, or 0."""
    for name in names(product):
        if BUY_ONE.search(name):return 1
        if FREE.search(WITHOUT.sub(' ',name)):
            for count in PAIR.findall(name):
                if int(count):return int(count)
    return 0

def core(product):
    return set(words(OFFER_WORDS.sub(' ',next((n for n in names(product) if n),''))))

def find_single(pack,singles):
    """The same item sold on its own: every word of the pack's name, at most two more."""
    wanted=core(pack);best=None
    if len(wanted)<2:return None
    for have,price,shop in singles:
        if shop==pack.get('merchant_name') and wanted<=have and len(have-wanted)<=2:
            rank=(len(have-wanted),price)
            if best is None or rank<best:best=rank
    return best and best[1]

def reveal_gifts(products,old,complete):
    packs={k:(p,n) for k,p in products.items() if (n:=gift_count(p)) and price_now(p)}
    if not packs:return
    singles=[(core(p),price_now(p),p.get('merchant_name')) for k,p in products.items() if k not in packs and price_now(p)] if complete else []
    for key,(p,count) in packs.items():
        now=price_now(p);prior=(old.get(key) or {}).get('observed') or {}
        if not complete:
            # The single may be on a shelf this check did not read: keep the last verdict.
            if prior.get('gift'):p.update(price=prior['price'] if prior['gift']=='checked' else now*2,salePrice=now,gift=prior['gift'],gift_count=count)
            continue
        single=find_single(p,singles)
        if single is None:p.update(price=now*2,salePrice=now,gift='claimed',gift_count=count)
        elif now<=single*count*1.01:p.update(price=single*count*2,salePrice=now,gift='checked',gift_count=count)
        elif single*count*2<float(p['price'])*0.98:p['usual']=single*count*2

# --- Usual prices -----------------------------------------------------------------

def size_tag(product):
    # A product that changes size keeps its ID, but its price is no longer comparable.
    return format(zlib.crc32(' '.join(re.findall(r'\d+',names(product)[0])).encode())&0xffff,'04x')

def usual_price(entry,price,tag,today):
    """Returns (usual price, updated entry). An entry is 'price|size' or 'price|size|changed on'."""
    plain=f'{price:.10g}|{tag}'
    if not entry:return price,plain
    usual,known,*since=entry.split('|');usual=float(usual)
    if known!=tag or abs(usual-price)<0.005:return price,plain
    since=since[0] if since else today.isoformat()
    if (today-datetime.date.fromisoformat(since)).days>=SETTLED_DAYS:return price,plain
    return usual,f'{usual:.10g}|{tag}|{since}'

def reveal_price_changes(products,path,now,threshold,complete):
    path=Path(path)
    try:book=json.loads(path.read_text())
    except (OSError,ValueError):book={}
    saved=book.pop('_saved',None);before=dict(book)
    for key,p in products.items():
        try:price=float(p.get('price') or 0)
        except (TypeError,ValueError):continue
        if p.get('gift') or price<=0:continue
        usual,book[key]=usual_price(book.get(key),price,size_tag(p),now.date())
        paid=price_now(p)
        # Restaurant items priced by their options have no meaningful base price.
        if p.get('base_price_only') or not paid:continue
        if usual>price*1.02 and (1-paid/price)*100<threshold:p.update(price=usual,salePrice=paid,quiet=True)
        elif usual<price*0.98 and paid<price:p['usual']=min(usual,p.get('usual',usual))
    if len(book)>MAX_BOOK:book={k:v for k,v in book.items() if k in products}
    # Nothing is lost between saves: an unsaved change is simply noticed again. Quick
    # checks never save, or they would keep postponing the shelves they do not read.
    due=not saved or now-datetime.datetime.fromisoformat(saved)>=SAVE_EVERY or len(book)-len(before)>=MANY_NEW
    if complete and due and book!=before:
        path.write_text(json.dumps({**book,'_saved':now.isoformat()}))

def reveal(products,source,old,root,now,complete,threshold=50):
    reveal_gifts(products,old,complete)
    reveal_price_changes(products,Path(root)/f'usual-{source}.json',now,threshold,complete)
