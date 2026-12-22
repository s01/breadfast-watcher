"""Telegram HTTP client. Credentials never appear in command arguments or logs."""
import datetime, html, json, os, subprocess, time
from decimal import Decimal
from dataclasses import dataclass, field
from urllib.parse import urlparse
from html.parser import HTMLParser

class TelegramError(RuntimeError):
    def __init__(self,message,code=None,retry_after=None):
        super().__init__(message);self.code=code;self.retry_after=retry_after

# Telegram strips directional formatting controls from message text. Preserve
# letters, punctuation and emoji joiners so real truncation still fails checks.
BIDI_CONTROLS=dict.fromkeys(map(ord, '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'))
def canonical_text(text):
    return text.translate(BIDI_CONTROLS).strip()

# curl exit codes for "never reached the server": safe to repeat without duplicates.
NOT_REACHED={5,6,7,35}

def api(method, payload, token=None, attempts=3):
    token=token or os.environ.get('TELEGRAM_BOT_TOKEN','').strip()
    if not token: raise TelegramError('Telegram bot token is missing')
    if not all(c.isalnum() or c in ':_-' for c in token): raise TelegramError('Invalid Telegram token format')
    config=request_config('https://api.telegram.org/bot'+token+'/'+method,payload)
    for attempt in range(attempts):
        final=attempt+1==attempts
        result=subprocess.run(['curl','--silent','--show-error','--max-time','30','--config','-'],input=config,text=True,capture_output=True)
        if result.returncode:
            if result.returncode in NOT_REACHED and not final:
                time.sleep(2*(attempt+1));continue
            raise TelegramError('Telegram connection failed; delivery is unconfirmed')
        try: response=json.loads(result.stdout)
        except ValueError: raise TelegramError('Telegram returned an unreadable response') from None
        if response.get('ok'): return response['result']
        code=response.get('error_code')
        code=code if isinstance(code,int) else 'unknown'
        retry=response.get('parameters',{}).get('retry_after')
        retry=retry if isinstance(retry,int) else None
        # Telegram asks for a pause when many messages go out at once.
        if code==429 and not final and (retry or 1)<=60:
            time.sleep((retry or 1)+1);continue
        suffix=f'; retry after {retry}s' if retry else ''
        raise TelegramError(f'Telegram rejected {method} (error {code}{suffix})',code,retry)

def request_config(url,payload):
    # Encode JSON Unicode escapes *inside* the body; curl must preserve their backslashes.
    body=json.dumps(payload,ensure_ascii=True)
    return '\n'.join(['url = '+json.dumps(url),'request = "POST"','header = "Content-Type: application/json"','data = '+json.dumps(body)])

def chat_id():
    chat=os.environ.get('TELEGRAM_CHAT_ID','').strip()
    if not chat: raise TelegramError('Telegram chat ID is missing')
    return chat

def send(text, html_format=False, reply_markup=None, silent=False, photo=None):
    """Send one message. `photo` is shown above the text; `silent` skips the sound."""
    payload={'chat_id':chat_id(),'text':text,'link_preview_options':{'url':photo,'prefer_large_media':True,'show_above_text':True} if photo else {'is_disabled':True}}
    if silent: payload['disable_notification']=True
    if reply_markup is not None: payload['reply_markup']=reply_markup
    expected=visible_text(text) if html_format else text
    try: result=api('sendMessage',{**payload,'parse_mode':'HTML'} if html_format else payload)
    except TelegramError as exc:
        # One product name Telegram cannot format must not block every other offer.
        if not html_format or exc.code!=400: raise
        result=api('sendMessage',{**payload,'text':expected})
    # Accepted means delivered: Telegram rejects long text, it never shortens it.
    # Treating a cosmetic difference as a failure would resend the message forever.
    return {**result,'text_as_sent':canonical_text(result.get('text',''))==canonical_text(expected)}

def edit(message_id, text):
    """Replace an earlier message in place. Telegram does not notify for edits."""
    return api('editMessageText',{'chat_id':chat_id(),'message_id':message_id,'text':text,'parse_mode':'HTML','link_preview_options':{'is_disabled':True}})

def visible_text(markup):
    class Parser(HTMLParser):
        def __init__(self):super().__init__(convert_charrefs=True);self.parts=[]
        def handle_data(self,data):self.parts.append(data)
    parser=Parser();parser.feed(markup);parser.close()
    return ''.join(parser.parts)

# --- Message layout -------------------------------------------------------------

TITLES={'grocery':'🛒 Grocery','restaurants':'🍽 Restaurants','mall':'🛍 Mall'}
IMAGE_HOSTS=('cdn.breadfast.com','food-cdn.breadfast.com','cdn.supercommerce.io','i.postimg.cc')
OPEN_APP={'inline_keyboard':[[{'text':'Open Breadfast','url':'https://app.breadfast.com/Breadfast'}]]}
MAX_CARDS=6      # Shown in full; the rest fold into a tap-to-open list.
MAX_ROWS=40      # Telegram formats at most 100 styled pieces per message.
MAX_LENGTH=3500  # Telegram's limit is 4096 visible UTF-16 units.

@dataclass
class MessageBatch:
    text: str
    product_ids: list
    silent: bool = False
    photo: str = None
    reply_markup: dict = field(default_factory=lambda:OPEN_APP)

def cairo(moment=None):
    from zoneinfo import ZoneInfo
    if isinstance(moment,str): moment=datetime.datetime.fromisoformat(moment)
    return (moment or datetime.datetime.now(datetime.timezone.utc)).astimezone(ZoneInfo('Africa/Cairo'))

def clock(moment=None):
    return cairo(moment).strftime('%I:%M %p').lstrip('0')

def money(value):
    amount=Decimal(str(value))
    return format(amount,',.0f') if amount==amount.to_integral_value() else format(amount,',.2f')

def percent(value):
    # Round down so 79.96% is never announced as 80%.
    return str(int(Decimal(str(value))))+'%'

def clean_name(value):
    return ' '.join(html.unescape(str(value or '')).translate(BIDI_CONTROLS).split())[:350]

def offer_name(p, limit=120):
    names=p.get('name')
    text=(clean_name(names.get('en')) or clean_name(names.get('ar'))) if isinstance(names,dict) else clean_name(names)
    text=text or 'Product '+str(p['id'])
    return text if len(text)<=limit else text[:limit-1].rstrip()+'…'

def photo_url(p):
    image=p.get('image') or ''
    if not isinstance(image,str): return None
    url=urlparse(image)
    return image if url.scheme=='https' and url.hostname in IMAGE_HOSTS else None

def price_text(p):
    return f"EGP {money(p['sale_price'])} <s>{money(p['price'])}</s>"

def units(markup):
    return len(visible_text(markup).encode('utf-16-le'))//2

def fee(p):
    try: return Decimal(str(p.get('delivery_fee') or 0))
    except ArithmeticError: return Decimal(0)

def saving(p):
    return Decimal(str(p['price']))-Decimal(str(p['sale_price']))

def deal(p,word=''):
    """What the offer is and what it costs, as one line."""
    if p.get('gift'):
        count=p.get('gift_count') or 1;what=f'{count}+{count} free'
        # Without a single one to compare with, the pack price is all that is known.
        cost=price_text(p) if p['gift']=='checked' else f"EGP {money(p['sale_price'])}"
    else:what=percent(p['discount_percent'])+word;cost=price_text(p)
    return f'{what} · {cost}'

def notes(p):
    """The few things worth an extra line."""
    lines=[];paid=Decimal(str(p['sale_price']))
    if p.get('gift')=='checked':lines.append(f"One alone costs EGP {money(Decimal(str(p['price']))/(2*(p.get('gift_count') or 1)))}")
    if p.get('quiet'):lines.append('Price cut that the app does not mark as an offer')
    if p.get('usual'):
        usual=Decimal(str(p['usual']))
        lines.append(f"Usual price is EGP {money(usual)}, so you really save {percent((usual-paid)/usual*100)}" if paid<usual else f'Not a real saving: the usual price is EGP {money(usual)}')
    if p.get('reason')=='improved_discount' and p.get('previous_price'):lines.append(f"Cheaper than before (EGP {money(p['previous_price'])})")
    elif p.get('reason')=='back_on_sale':lines.append('Back on sale')
    saved=saving(p)
    if fee(p)>=saved:lines.append(f"You save EGP {money(saved)}, {'less than' if fee(p)>saved else 'the same as'} the delivery")
    return lines

def offer_card(p):
    """Two lines per offer, plus one only when there is something extra to know."""
    left=p.get('left');stock='' if not left else ' · last one' if left==1 else f' · only {left} left'
    return '\n'.join(['<b>'+html.escape(offer_name(p))+'</b>',deal(p,' off')+stock]+[f'<i>{line}</i>' for line in notes(p)])

def offer_row(p):
    """One line per offer, for long lists."""
    shop=html.escape(clean_name(p['merchant_name'])[:40])+': ' if p.get('merchant_name') else ''
    # In a list the delivery is mentioned only where it eats the whole saving.
    cost=f' · delivery EGP {money(fee(p))}' if fee(p)>=saving(p) else ''
    what,price=deal(p).split(' · ',1)
    return f"{what} · {shop}{html.escape(offer_name(p,70))} · {price}{cost}"

def ranked(products):
    """Best discount first, keeping each restaurant's items together."""
    best={}
    for p in products:
        shop=p.get('merchant_name')
        best[shop]=max(best.get(shop,0),p['discount_percent'])
    return sorted(products,key=lambda p:(-best[p.get('merchant_name')],str(p.get('merchant_name') or ''),-p['discount_percent'],p['sale_price'],str(p['id'])))

def cards_text(products):
    parts=[];shop=None
    for p in products:
        if p.get('merchant_name') and p['merchant_name']!=shop:
            shop=p['merchant_name'];cost=f' · delivery EGP {money(fee(p))}' if fee(p) else ''
            parts.append('📍 <b>'+html.escape(clean_name(shop))+'</b>'+cost+'\n'+offer_card(p))
        else: parts.append(offer_card(p))
    return '\n\n'.join(parts)

def folded(rows):
    return '<blockquote expandable>'+'\n'.join(rows)+'</blockquote>'

def take_rows(products, room):
    """As many one-line offers as fit in the space left."""
    rows=[]
    for p in products[:MAX_ROWS]:
        row=offer_row(p);room-=units(row)+1
        if room<0: break
        rows.append(row)
    return rows

def prepare_batches(products, source='grocery'):
    """One tidy message per check; more only when a big sale does not fit in one."""
    left=ranked(products)
    if not left: return []
    title=TITLES.get(source,source.title());count=len(left)
    note='\n\n<i>Extras you pick can add to restaurant prices.</i>' if any(p.get('base_price_only') for p in left) else ''
    shown=left[:MAX_CARDS];left=left[MAX_CARDS:]
    text=f"<b>{title} · {'new offer' if count==1 else str(count)+' new offers'}</b>\n\n"+cards_text(shown)
    rows=take_rows(left,MAX_LENGTH-units(text)-units(note)-40)
    if rows: text+=f'\n\n<b>{len(rows)} more</b>\n'+folded(rows)
    batches=[MessageBatch(text+note,[p['id'] for p in shown+left[:len(rows)]],photo=photo_url(shown[0]) if count==1 else None)]
    left=left[len(rows):]
    while left:
        # Only the first message makes a sound.
        rows=take_rows(left,MAX_LENGTH-60)
        batches.append(MessageBatch(f'<b>{title} · {len(rows)} more offers</b>\n'+folded(rows),[p['id'] for p in left[:len(rows)]],silent=True))
        left=left[len(rows):]
    return batches

def live_list(offers, room=2600):
    """Everything on sale right now, folded, for check-ins and requested scans."""
    ordered=ranked(offers);rows=take_rows(ordered,room)
    if not rows: return 'Nothing is at 50% off or more right now.'
    hidden=len(ordered)-len(rows)
    return f"<b>{len(ordered)} offer{'s' if len(ordered)!=1 else ''} live now</b>\n"+folded(rows+([f'…and {hidden} more'] if hidden else []))
