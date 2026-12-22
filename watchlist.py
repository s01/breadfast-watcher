"""Products the owner asked to follow by name, at any discount.

The state branch is public, so the list is stored encrypted with a key derived from
the bot token. Changing the token makes the old list unreadable.
"""
import datetime, hashlib, html, json, os, re, subprocess
from pathlib import Path
from telegram_client import MAX_LENGTH, TITLES, edit, folded, money, offer_name, send, units

LIMIT=80            # A name matching more products than this is too vague to follow.
MAX_WATCHES=20
MIN_DROP=0.02       # Ignore price changes smaller than 2%.
SETTLED=datetime.timedelta(hours=24)
FILE='watchlist.json'

# --- Storage ----------------------------------------------------------------------

def _openssl(text,*flags):
    key=hashlib.sha256(('watchlist:'+os.environ.get('TELEGRAM_BOT_TOKEN','')).encode()).hexdigest()
    result=subprocess.run(['openssl','enc','-aes-256-cbc','-pbkdf2','-md','sha256','-a','-A','-pass','env:BREADFAST_STATE_KEY',*flags],
                          input=text,text=True,capture_output=True,env={**os.environ,'BREADFAST_STATE_KEY':key})
    if result.returncode:raise RuntimeError('The watchlist could not be '+('read' if '-d' in flags else 'saved'))
    return result.stdout

def load(root):
    path=Path(root)/FILE
    if not path.exists():return []
    try:return json.loads(_openssl(json.loads(path.read_text())['encrypted'],'-d'))
    except (RuntimeError,ValueError,KeyError,TypeError):return []

def save(root,watches):
    # Encryption is salted, so rewriting an unchanged list would look like a change.
    path=Path(root)/FILE
    if watches==load(root) and (path.exists() or not watches):return
    path.write_text(json.dumps({'encrypted':_openssl(json.dumps(watches,ensure_ascii=False))}))

# --- Matching ---------------------------------------------------------------------

ARABIC=str.maketrans({'أ':'ا','إ':'ا','آ':'ا','ة':'ه','ى':'ي','ؤ':'و','ئ':'ي','ـ':None})

def words(text):
    text=re.sub('[\u064b-\u0652]','',str(text or '').lower()).translate(ARABIC)
    return re.findall(r'\w+',text)

def searchable(product):
    names=product.get('name')
    parts=list(names.values()) if isinstance(names,dict) else [names]
    return ' '.join(words(' '.join(str(p) for p in [*parts,product.get('merchant_name')] if p)))

def price_now(product):
    try:price=float(product.get('price') or 0);sale=float(product.get('salePrice') or 0)
    except (TypeError,ValueError):return None
    return (sale if 0<sale<price else price) or None

def in_stock(product):
    try:return float(product.get('stock') or 0)>0
    except (TypeError,ValueError):return False

# --- Commands ---------------------------------------------------------------------

def quoted(watch):
    return '“'+html.escape(watch['text'])+'”'

def add(root,text):
    text=' '.join(text.split())[:60];watches=load(root)
    if not any(len(w)>1 for w in words(text)):return
    if any(words(w['text'])==words(text) for w in watches):
        return send(f"You already follow “{html.escape(text)}”. Send /list to see everything.",html_format=True)
    if len(watches)>=MAX_WATCHES:
        return send(f'Your list is full ({MAX_WATCHES} names). Send /list, then remove one.')
    message=send(f"⏳ Looking for “{html.escape(text)}”. The answer will appear here.",html_format=True)
    save(root,watches+[{'text':text,'new':True,'message':message.get('message_id'),'items':{}}])

def remove(root,number):
    watches=load(root)
    if not number.isdigit() or not 1<=int(number)<=len(watches):
        return send('Send the number from /list, for example: /remove 1')
    gone=watches.pop(int(number)-1);save(root,watches)
    send(f'Stopped following {quoted(gone)}.',html_format=True)

def list_text(root):
    watches=load(root)
    if not watches:return '👀 <b>Your list is empty</b>\nSend me a product name, for example <i>nescafe gold</i>, and I will tell you whenever it gets cheaper.'
    lines=[f'👀 <b>Following {len(watches)}</b>']
    for number,w in enumerate(watches,1):
        lowest=min((i['now'] for i in w['items'].values() if i.get('now')),default=None)
        count=len(w['items'])
        lines.append(f'{number}. {html.escape(w["text"])} · '+('looking…' if w.get('new') else f"{count} product{'' if count==1 else 's'}"+(f', from EGP {money(lowest)}' if lowest else '')))
    return '\n'.join(lines)+'\n\nSend another name to follow it, or <i>/remove 1</i> to stop one.'

# --- Every check ------------------------------------------------------------------

def waiting(root):
    return any(w.get('new') for w in load(root))

def known_ids(root,source):
    return {key.split(':',1)[1] for w in load(root) for key in w['items'] if key.startswith(source+':')}

def drop_card(product,before,now):
    shop=html.escape(offer_name({'name':product['merchant_name'],'id':0}))+': ' if product.get('merchant_name') else ''
    return f"<b>{shop}{html.escape(offer_name(product))}</b>\nEGP {money(now)} · was EGP {money(before)} (−{round((1-now/before)*100)}%)"

def check(root,source,products,now,already=()):
    """Update prices for one catalogue and announce drops. Returns how many were sent.

    `already` holds product IDs announced as regular offers in this same check.
    """
    watches=load(root)
    if not watches:return 0
    text={i:searchable(p) for i,p in products.items()};drops={}
    for w in watches:
        wanted=words(w['text']);found=[i for i,t in text.items() if all(x in t for x in wanted)]
        if w.get('new'):
            w.setdefault('found',{})[source]=len(found)
            if len(found)>LIMIT:continue
        for i in found:
            current=price_now(products[i]);key=source+':'+i;item=w['items'].get(key)
            if current is None:continue
            if item is None:
                if len(w['items'])<LIMIT:w['items'][key]={'name':offer_name(products[i],70),'told':current,'now':current}
                continue
            item['now']=current
            if current>item['told']:
                # A higher price becomes the new reference only after it settles.
                since=item.setdefault('raised_since',now.isoformat())
                if now-datetime.datetime.fromisoformat(since)>=SETTLED:item['told']=current;del item['raised_since']
                continue
            item.pop('raised_since',None)
            if i in already:item['told']=current
            elif in_stock(products[i]) and current<=item['told']*(1-MIN_DROP):drops.setdefault(i,[]).append(item)
    title=f"<b>👀 Price drop on your list · {TITLES.get(source,source.title())}</b>\n\n";cards=[];sent=[]
    for i,items in sorted(drops.items(),key=lambda d:products[d[0]].get('merchant_name') or ''):
        card=drop_card(products[i],max(x['told'] for x in items),price_now(products[i]))
        # Whatever does not fit stays unannounced and goes out with the next check.
        if units(title+'\n\n'.join(cards+[card]))>MAX_LENGTH:break
        cards.append(card);sent.append(i)
    save(root,watches)
    if not sent:return 0
    from telegram_client import OPEN_APP
    send(title+'\n\n'.join(cards),html_format=True,reply_markup=OPEN_APP)
    for i in sent:
        for item in drops[i]:item['told']=price_now(products[i])
    save(root,watches)
    return len(sent)

def answer(root):
    """Reply to newly added names once every catalogue has been searched."""
    watches=load(root)
    for w in [w for w in watches if w.get('new')]:
        total=sum((w.get('found') or {}).values());message=w.get('message')
        if not total:
            watches.remove(w);text=f'🤷 <b>Nothing found for {quoted(w)}</b>\nCheck the spelling, or send fewer words.'
        elif total>LIMIT:
            watches.remove(w);text=f'<b>{quoted(w)} matches {total:,} products</b>\nThat would be too many messages. Add the brand or the size and send it again.'
        else:
            for k in ('new','found','message'):w.pop(k,None)
            items=sorted(w['items'].values(),key=lambda i:i['now']);rows=[];room=MAX_LENGTH-300
            for item in items:
                row=f"{html.escape(item['name'])} · EGP {money(item['now'])}";room-=units(row)+1
                if room<0 or len(rows)==60:rows.append(f'…and {len(items)-len(rows)} more');break
                rows.append(row)
            text=f"👀 <b>Following {quoted(w)}</b>\nYou will hear from me when any of these gets cheaper.\n\n<b>{len(items)} product{'' if len(items)==1 else 's'}</b>\n"+folded(rows)
        try:
            if not message:raise LookupError('no message to update')
            edit(message,text)
        except Exception:send(text,html_format=True)
        save(root,watches)
