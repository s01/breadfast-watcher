"""One scheduled check of every catalogue: prices, private-chat controls, health.

What reaches the owner, and when:
  offers          as soon as they are found (sent by scan.py)
  followed items  when a product on the owner's list gets cheaper (watchlist.py)
  promo codes     when a banner publishes a new one (codes.py)
  daily check-in  once a day after 09:00 Cairo, without sound
  outage note     once, only after a catalogue has been unreachable for OUTAGE_AFTER;
                  the same message is edited when it is back
  failed workflow (GitHub email) only when Telegram itself is unreachable, at most daily
Single failed checks are recorded for /status and otherwise stay silent.
"""
import datetime, html, json, os, subprocess, sys
from pathlib import Path
from telegram_client import cairo, clock, edit, live_list, send, TITLES
from catalogue_sources import SOURCES
import codes

OUTAGE_AFTER=datetime.timedelta(hours=2)
EMAIL_EVERY=datetime.timedelta(hours=24)
DIGEST_HOUR=9

def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)

def read_state(path):
    try:value=json.loads(path.read_text())
    except (OSError,ValueError):return {}
    return value if isinstance(value,dict) else {}

def label(name):
    return TITLES.get(name,name.title()).split(' ',1)[-1]

# --- Running the catalogues -------------------------------------------------------

def scan_catalogue(source,mode):
    command=[sys.executable,str(Path(__file__).with_name('scan.py')),'--telegram','--catalogue',source]
    if mode:command.append(mode)
    result=subprocess.run(command,capture_output=True,text=True)
    try:report=json.loads(result.stdout)
    except ValueError:
        # Keep the real exception line so a crash can be diagnosed from the state file.
        tail=(result.stderr or '').strip().splitlines()
        report={'catalogue':source,'fatal':True,'errors':[{'stage':'discovery','error':(tail[-1] if tail else 'Catalogue scan failed before producing a report')[:200]}]}
    if result.returncode and not report.get('errors'):report['errors']=[{'stage':'scan','error':'Catalogue scan did not complete'}]
    return report

def summarize(reports,requested):
    result={'catalogues':reports,'requested_scan':requested,'errors':[],'warnings':[]}
    for key in ('unique_products','successful_endpoints','requested_endpoints','delivered_messages','delivered_offers'):
        result[key]=sum(r.get(key) or 0 for r in reports)
    for r in reports:
        result['errors'].extend({'catalogue':r['catalogue'],**e} for e in r.get('errors') or [])
        result['warnings'].extend({'catalogue':r['catalogue'],**w} for w in r.get('warnings') or [])
    result['checked_at']=max((r.get('checked_at','') for r in reports),default='')
    return result

def live_offers(reports):
    """Every offer seen in this check, once."""
    seen={}
    for r in reports:
        for offer in r.get('matches') or []:seen.setdefault(str(offer.get('id')),offer)
    return list(seen.values())

# --- Health -----------------------------------------------------------------------

def update_health(previous,reports,control_error,now):
    """Carry everything forward; a failed check must never erase the daily records."""
    health={k:previous[k] for k in ('last_success_at','last_counts','offers_date','offers_count','offers_since_digest','last_digest_date','last_email_at','outage','last_errors') if k in previous}
    problems={}
    for r in reports:
        for e in r.get('errors') or []:
            name='telegram' if e.get('stage')=='telegram' else r['catalogue']
            problems.setdefault(name,str(e.get('error','unknown'))[:200])
    if control_error:problems.setdefault('telegram',control_error)
    before=previous.get('failing') or {}
    health['failing']={name:{'since':before.get(name,{}).get('since') or now.isoformat(),'checks':before.get(name,{}).get('checks',0)+1,'error':error} for name,error in problems.items()}
    if problems:health['last_errors']=[{'catalogue':n,'error':e,'at':now.isoformat()} for n,e in problems.items()]
    else:health['last_success_at']=now.isoformat()
    counts=dict(health.get('last_counts') or {})
    # Quick checks see a fraction of the shelves; report the size of the last full one.
    counts.update({r['catalogue']:r['unique_products'] for r in reports if r.get('unique_products') and (r.get('full') or r['catalogue'] not in counts)})
    health['last_counts']=counts
    sent=sum(r.get('delivered_offers') or 0 for r in reports);today=cairo(now).date().isoformat()
    health['offers_count']=(health.get('offers_count') or 0)*(health.get('offers_date')==today)+sent
    health['offers_date']=today
    health['offers_since_digest']=(health.get('offers_since_digest') or 0)+sent
    return health

def failing_for(entry,now):
    return now-datetime.datetime.fromisoformat(entry['since'])

def report_outage(health,now):
    """At most one message per outage, edited in place when it ends."""
    failing=health['failing'];outage=health.get('outage')
    if outage and not any(name in failing for name in outage['names']):
        names=' and '.join(map(label,outage['names']))
        del health['outage']
        edit(outage['message_id'],f"✅ <b>{names} back to normal</b>\nCould not be checked from {clock(outage['since'])} to {clock(now)}.")
    elif not outage:
        names=[n for n,entry in failing.items() if n!='telegram' and failing_for(entry,now)>=OUTAGE_AFTER]
        if not names:return
        since=min(failing[n]['since'] for n in names)
        result=send(f"⚠️ <b>{' and '.join(map(label,names))} can't be checked right now</b>\nNo answer since {clock(since)}. Still trying every few minutes, and this message will update when it works again.",html_format=True,silent=True)
        health['outage']={'names':names,'since':since,'message_id':result['message_id']}

def note_new_sections(path,reports):
    """Remember every restaurant and campaign; list first sightings for the check-in."""
    state=read_state(path);known=state.setdefault('known',{});fresh=state.setdefault('fresh',[])
    for r in reports:
        names=r.get('sections')
        if not names:continue
        seen=known.get(r['catalogue'])
        # The first look at a catalogue is the starting point, not news.
        if seen is not None:fresh.extend([r['catalogue'],n] for k,n in names.items() if k not in seen)
        known[r['catalogue']]={**(seen or {}),**names}
    path.write_text(json.dumps(state,ensure_ascii=False))
    return state

def news_text(fresh):
    lines=[]
    for source,title in (('restaurants','New restaurants'),('grocery','New in Grocery'),('mall','New in Mall')):
        names=list(dict.fromkeys(n for s,n in fresh if s==source))
        if names:lines.append(f'🆕 <b>{title}:</b> '+html.escape(', '.join(' '.join(str(n).split()) for n in names[:8]))+(f' and {len(names)-8} more' if len(names)>8 else ''))
    return '\n'.join(lines)

def digest_text(offers,health,fresh=(),promo=''):
    sent=health.get('offers_since_digest') or 0
    counts=health.get('last_counts') or {}
    lines=['☀️ <b>Daily check-in</b>',f"{sent} new offer{'' if sent==1 else 's'} sent since the last one."]
    failing=[n for n in health.get('failing') or {} if n!='telegram']
    if failing:lines.append('⚠️ Not reachable right now: '+', '.join(map(label,failing))+'.')
    elif counts:lines.append('Everything is working.')
    news='\n'.join(filter(None,(news_text(fresh),promo)))
    return '\n'.join(lines)+'\n\n'+(news+'\n\n' if news else '')+live_list(offers)

def daily_digest(health,offers,now,sections):
    local=cairo(now);today=local.date().isoformat()
    if local.hour<DIGEST_HOUR or health.get('last_digest_date')==today:return
    # Prefer a clean check for the summary, but do not wait all day for one.
    if health['failing'] and local.hour==DIGEST_HOUR:return
    state=read_state(sections)
    send(digest_text(offers,health,state.get('fresh') or (),codes.live_line(sections.parent,now)),html_format=True,silent=True)
    if state.get('fresh'):sections.write_text(json.dumps({**state,'fresh':[]},ensure_ascii=False))
    health['last_digest_date']=today;health['offers_since_digest']=0

def needs_email(health,now):
    """A red workflow is the only channel left when Telegram is down for good."""
    entry=health['failing'].get('telegram')
    if not entry or failing_for(entry,now)<OUTAGE_AFTER:return False
    last=health.get('last_email_at')
    if last and now-datetime.datetime.fromisoformat(last)<EMAIL_EVERY:return False
    health['last_email_at']=now.isoformat()
    return True

# --- Main -------------------------------------------------------------------------

def main():
    from bot_controls import poll,complete
    import watchlist
    root=Path(os.environ.get('BREADFAST_STATE_DIR',str(Path(__file__).resolve().parent)))
    root.mkdir(parents=True,exist_ok=True)
    path=root/'health-state.json';previous=read_state(path)
    requested=control_error=None
    try:requested=poll(root)
    except Exception as exc:control_error=str(exc)[:200]  # Prices are still checked.
    forced=os.environ.get('BREADFAST_FORCE_FULL','').lower()=='true'
    # A newly followed name has to be searched for on every shelf.
    mode='--full' if forced or requested=='full' or watchlist.waiting(root) else '--auto'
    reports=[]
    for source in SOURCES:
        try:reports.append(scan_catalogue(source,mode))
        except Exception as exc:reports.append({'catalogue':source,'errors':[{'stage':'internal','error':(type(exc).__name__+': '+str(exc))[:200]}]})
    now=utc_now();report=summarize(reports,requested);offers=live_offers(reports)
    health=update_health(previous,reports,control_error,now)
    sections=root/'sections.json'
    steps=[lambda:note_new_sections(sections,reports),lambda:report_outage(health,now),lambda:daily_digest(health,offers,now,sections)]
    if any(r.get('full') and r['catalogue']=='grocery' for r in reports):steps.insert(0,lambda:codes.check(root,now))
    if not report['errors']:steps.insert(0,lambda:watchlist.answer(root))
    if requested and not report['errors']:steps.insert(0,lambda:complete(root,report,offers))
    for step in steps:
        # These are extras: a failure here is noted and must not disturb the offers.
        try:step()
        except Exception as exc:report['warnings'].append({'catalogue':'messages','error':(type(exc).__name__+': '+str(exc))[:200]})
    email=needs_email(health,now)
    path.write_text(json.dumps(health,ensure_ascii=False))
    # The workflow log is public: keep product bodies and private coordinates out of it.
    keep=('catalogue','coverage','scope','category_count','requested_endpoints','successful_endpoints','unique_products','delivered_messages','delivered_offers','delivery_batches','followed_drops','errors','warnings')
    report['catalogues']=[{k:r.get(k) for k in keep} for r in reports]
    Path(__file__).with_name('combined-scan.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False))
    return 2 if email else 0

if __name__=='__main__':raise SystemExit(main())
