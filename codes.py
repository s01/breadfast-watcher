"""Promo codes that Breadfast publishes in the app's own banners.

Only codes shown to everyone are read. Nothing is guessed or tried.
"""
import datetime, html, json, os, re
from pathlib import Path
from urllib.parse import urlencode
from telegram_client import OPEN_APP, cairo, send

URL='https://ad-management-service.breadfast.com/banners'
PAGES=('Home','Supermarket','Restaurants')
FILE='codes.json'
CODE=re.compile(r'(?:\b(?i:code)|كود(?: الخصم)?)\s*(?:is\b)?\s*[:\-–]?\s*["“«]?([A-Z0-9]{3,20})\b')
NOT_CODES={'FOR','THE','AND','WITH','FROM','NOW','HERE','BELOW','WHEN','THIS','YOUR'}

def banners(data):
    if isinstance(data,dict):
        if data.get('bannerId'):yield data
        for value in data.values():yield from banners(value)
    elif isinstance(data,list):
        for value in data:yield from banners(value)

def plain_lines(markup):
    text=html.unescape(re.sub(r'<[^>]+>',' ',re.sub(r'(?i)</p>|<br ?/?>|</li>','\n',str(markup or ''))))
    return [line for raw in text.split('\n') if (line:=' '.join(raw.split()))]

def extract(data,now):
    """Codes that are valid now, keyed by the code and the amounts it promises."""
    found={}
    for b in banners(data):
        publish=b.get('publish') or {}
        try:start,end=(datetime.datetime.fromtimestamp(int(publish[k])/1000,datetime.timezone.utc) for k in ('startDate','endDate'))
        except (KeyError,TypeError,ValueError,OSError):continue
        if publish.get('active') is False or not start<=now<=end:continue
        content=b.get('bannerContent') or {};lines=[]
        for part in ('title','description'):
            value=content.get(part) or {}
            lines+=plain_lines(value.get('en') or value.get('ar') if isinstance(value,dict) else value)
        code=str((b.get('bannerData') or {}).get('coupon') or '').strip()
        if not code:
            code=next((c for line in lines for c in CODE.findall(line) if c not in NOT_CODES and re.search('[A-Z]',c)),'')
        if not code:continue
        # The code has its own line in the message.
        text=[line for line in lines if not re.fullmatch(r'(?i)(?:use )?(?:promo )?code\s*[:\-–]?\s*'+re.escape(code),line)]
        amounts=sorted({n.replace(',','') for line in text for n in re.findall(r'\d[\d,]*',line)})
        key='|'.join([code,*amounts]);until=end.isoformat()
        if key not in found or until>found[key]['until']:found[key]={'code':code,'text':'\n'.join(text)[:600],'until':until}
    return found

def day(moment):
    local=cairo(moment);return f'{local.day} {local:%B}'

def message(entry):
    return f"🎟 <b>New promo code</b>\n<code>{html.escape(entry['code'])}</code>\n\n{html.escape(entry['text'])}\n\n<i>Until {day(entry['until'])}. Tap the code to copy it.</i>".replace('\n\n\n\n','\n\n')

def read_state(root):
    try:return json.loads((Path(root)/FILE).read_text())
    except (OSError,ValueError):return {}

def check(root,now,read=None):
    """Announce codes not announced before."""
    from scan import WAREHOUSE
    from catalogue_http import read_json
    area={'lat':os.environ['BREADFAST_FOOD_LATITUDE'],'long':os.environ['BREADFAST_FOOD_LONGITUDE']}
    current={}
    for page in PAGES:current.update(extract((read or read_json)(URL+'?'+urlencode({'fpId':WAREHOUSE,'serve':'now','targetPage':page,**area})),now))
    state=read_state(root);sent=state.get('sent') or {}
    def save():(Path(root)/FILE).write_text(json.dumps({'sent':sent,'live':current},ensure_ascii=False))
    for key,entry in current.items():
        if key in sent:continue
        send(message(entry),html_format=True,reply_markup=OPEN_APP)
        sent[key]=now.date().isoformat();save()
    if state.get('live')!=current:save()

def live_line(root,now):
    live=[e for e in (read_state(root).get('live') or {}).values() if datetime.datetime.fromisoformat(e['until'])>now]
    return '🎟 <b>Promo codes:</b> '+', '.join(f"<code>{html.escape(e['code'])}</code> until {day(e['until'])}" for e in live[:5]) if live else ''
