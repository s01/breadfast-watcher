"""Private-chat buttons and commands, read at the start of every check."""
import json, os, time
from pathlib import Path
import watchlist
from telegram_client import TITLES, api, clock, edit, live_list, send
OFFERS='🏷 Offers scan'
FULL='🔎 Full scan'
LIST='👀 My list'
KEYBOARD={'keyboard':[[{'text':OFFERS},{'text':FULL}],[{'text':LIST}]],'resize_keyboard':True,'is_persistent':True,'input_field_placeholder':'Product name to follow'}
COMMANDS={OFFERS:'offers',FULL:'full',LIST:'list','/list':'list','/offers':'offers','/full':'full','/start':'menu','/menu':'menu','/status':'status'}

MENU='''<b>Breadfast offers</b>
You get a message when something new drops to 50% off or more.

<b>Follow a product:</b> send its name, in English or Arabic, for example <i>nescafe gold</i>. You will hear about any price drop, even a small one.
<b>My list</b>: what you follow, and how to stop
<b>Offers scan</b>: check the offers pages now
<b>Full scan</b>: check every shelf now
/status: is everything working?

Taps are picked up within about five minutes.'''

def command_for(update,chat):
    message=update.get('message',{})
    if message.get('chat',{}).get('type')!='private' or str(message.get('chat',{}).get('id'))!=str(chat):return None
    text=message.get('text','').strip()
    if not text.startswith('/'):return COMMANDS.get(text) or (('follow',text) if text else None)
    command,_,argument=text.partition(' ');command=command.split('@')[0].lower()
    if command in ('/remove','/follow'):return command[1:],argument.strip()
    return COMMANDS.get(command)

def name_of(source):
    return TITLES.get(source,source.title())

def status_text(root):
    """What the watcher knows about itself, from the state the last check saved."""
    try:health=json.loads((root/'health-state.json').read_text())
    except (OSError,ValueError):health={}
    failing=health.get('failing') or {}
    if not health.get('last_success_at') and not failing:return '<b>Status</b>\nNo check has finished yet.'
    lines=['⚠️ <b>Partly working</b>' if failing else '✅ <b>Everything is working</b>']
    if health.get('last_success_at'):lines.append('Last complete check: '+clock(health['last_success_at']))
    if health.get('offers_date'):lines.append('Offers sent today: '+str(health.get('offers_count') or 0))
    for source,count in (health.get('last_counts') or {}).items():lines.append(f'{name_of(source)}: {count:,} products')
    for source,entry in failing.items():
        lines.append(f"\n<b>{name_of(source)}</b>: no answer since {clock(entry['since'])}. Retrying on every check.")
    return '\n'.join(lines)

def read_updates(offset):
    for attempt in range(3):
        try:return api('getUpdates',{'offset':offset,'timeout':0,'limit':100,'allowed_updates':['message']})
        except Exception:
            # A Telegram blip must not lose the price check that follows.
            if attempt==2:raise
            time.sleep(1.5*(attempt+1))

def poll(root):
    """Answer new commands. Returns the scan to run now, or None."""
    path=root/'bot-state.json'
    state=json.loads(path.read_text()) if path.exists() else {}
    def save():path.write_text(json.dumps(state))
    updates=read_updates(state.get('next_offset',0))
    # First installation: skip whatever was typed before the buttons existed.
    if 'next_offset' not in state:
        state['next_offset']=max((u['update_id']+1 for u in updates),default=0);save()
        return None
    actions=set();edits=[]
    for update in updates:
        action=command_for(update,os.environ['TELEGRAM_CHAT_ID'])
        if isinstance(action,tuple):edits.append(action)
        else:actions.add(action)
        state['next_offset']=max(state['next_offset'],update['update_id']+1)
    # Repeated taps become one scan, and a full scan also covers an offers request.
    scans=actions&{'full','offers'}|({state['pending_scan']} if state.get('pending_scan') else set())
    chosen='full' if 'full' in scans else 'offers' if scans else None
    if chosen:state['pending_scan']=chosen
    # Remember the taps before replying, so a failed reply is not repeated forever.
    save()
    for kind,argument in edits:(watchlist.add if kind=='follow' else watchlist.remove)(root,argument)
    if 'list' in actions:send(watchlist.list_text(root),html_format=True,reply_markup=KEYBOARD)
    if 'menu' in actions:send(MENU,html_format=True,reply_markup=KEYBOARD)
    if 'status' in actions:send(status_text(root),html_format=True,reply_markup=KEYBOARD)
    if actions&{'full','offers'}:
        result=send('⏳ '+('Full scan' if chosen=='full' else 'Offers scan')+' running. The result will appear here.',reply_markup=KEYBOARD)
        state['pending_message']=result.get('message_id');save()
    return chosen

def result_text(scope,report,offers):
    sent=report.get('delivered_offers') or 0
    lines=[f"✅ <b>{scope} finished</b> · {clock(report.get('checked_at') or None)}"]
    for r in report.get('catalogues',[]):lines.append(f"{name_of(r['catalogue'])}: {r.get('unique_products') or 0:,} products checked")
    lines.append(f"{sent} new offer{'' if sent==1 else 's'} sent." if sent else 'Nothing new since the last message.')
    return '\n'.join(lines)+'\n\n'+live_list(offers)

def complete(root,report,offers=()):
    """Turn the 'running' message into the result instead of sending another one."""
    path=root/'bot-state.json'
    state=json.loads(path.read_text())
    text=result_text('Full scan' if state.get('pending_scan')=='full' else 'Offers scan',report,offers)
    try:
        if not state.get('pending_message'):raise LookupError('no message to update')
        edit(state['pending_message'],text)
    except Exception:send(text,html_format=True,reply_markup=KEYBOARD)
    state.pop('pending_scan',None);state.pop('pending_message',None)
    path.write_text(json.dumps(state))
