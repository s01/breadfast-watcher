"""One scheduled multi-catalogue check with durable private-chat controls."""
import datetime,html,json,os,subprocess,sys
from pathlib import Path
from telegram_client import send,clean_name,money
from catalogue_sources import SOURCES

# A single failed request is retried and reported, not escalated. A check only
# turns the workflow red (and emails) when the watcher stays broken, or when the
# private-chat notice could not be delivered at all.
EMAIL_AT_STREAK=(3,)
EMAIL_EVERY=12

def summarize(reports,requested):
    result={'catalogues':reports,'requested_scan':requested,'errors':[],'warnings':[]}
    for key in ('unique_products','successful_endpoints','requested_endpoints','delivered_messages','delivered_offers'):
        result[key]=sum(r.get(key,0) for r in reports)
    for r in reports:
        result['errors'].extend({'catalogue':r['catalogue'],**e} for e in r.get('errors',[]))
        result['warnings'].extend({'catalogue':r['catalogue'],**w} for w in r.get('warnings',[]))
    result['checked_at']=max((r.get('checked_at','') for r in reports),default='')
    result['scope']='combined Grocery, Mall and restaurant checks'
    return result

def cairo_now():
    from zoneinfo import ZoneInfo
    return datetime.datetime.now(ZoneInfo('Africa/Cairo'))

def best_offers(reports,limit=3):
    """Highest discounts seen in this check, for the daily check-in."""
    seen={}
    for r in reports:
        for offer in r.get('matches') or []:
            key=str(offer.get('id'))
            if key not in seen or offer['discount_percent']>seen[key][0]['discount_percent']:
                seen[key]=(offer,r.get('catalogue',''))
    ranked=sorted(seen.values(),key=lambda item:-item[0]['discount_percent'])[:limit]
    return [(offer,catalogue) for offer,catalogue in ranked]

def offer_name(offer):
    name=offer.get('name')
    if isinstance(name,dict):return clean_name(name.get('en')) or clean_name(name.get('ar'))
    return clean_name(name)

def digest_text(reports,counts,offers_today):
    lines=['<b>Breadfast daily check-in</b>','Watching: '+', '.join(f'{name} {value:,}' for name,value in counts.items())+' products','Offers sent today: '+str(offers_today)]
    top=best_offers(reports)
    if top:
        lines.append('')
        lines.append('<b>Best offers right now</b>')
        for offer,catalogue in top:
            discount=f"{offer['discount_percent']:.1f}".rstrip('0').rstrip('.')
            name=offer_name(offer)[:80] or 'Product '+str(offer.get('id'))
            lines.append(discount+'% off '+html.escape(name)+' - EGP '+money(offer['sale_price'])+' (was '+money(offer['price'])+') ['+html.escape(str(catalogue).title())+']')
    else:
        lines.append('No discounts at 50% or more are live right now.')
    lines.append('')
    lines.append('Checks run every five minutes; send /status any time.')
    return chr(10).join(lines)

def main():
    root=Path(os.environ.get('BREADFAST_STATE_DIR',str(Path(__file__).resolve().parent)))
    root.mkdir(parents=True,exist_ok=True)
    health=root/'health-state.json'
    previous=json.loads(health.read_text()) if health.exists() else {}
    from bot_controls import poll,complete
    control_error=None
    try: requested=poll(root)
    except Exception as exc:
        # The scan still runs when the private-chat controls are unreachable.
        requested=None;control_error=str(exc)[:200]
    mode='--full' if os.environ.get('BREADFAST_FORCE_FULL','').lower()=='true' or requested=='full' else None if requested=='offers' else '--auto'
    reports=[]
    for source in SOURCES:
        command=[sys.executable,str(Path(__file__).with_name('scan.py')),'--telegram','--catalogue',source]
        if mode:command.append(mode)
        r=subprocess.run(command,capture_output=True,text=True)
        try:report=json.loads(r.stdout)
        except ValueError:
            # Keep the real exception line: a silent crash here is what made past
            # failures unreadable without opening the raw job log.
            tail=(r.stderr or '').strip().splitlines()
            report={'catalogue':source,'fatal':True,'errors':[{'stage':'discovery','error':(tail[-1] if tail else 'Catalogue scan failed before producing a report')[:200]}]}
        if r.returncode and not report.get('errors'):report['errors']=[{'stage':'scan','error':'Catalogue scan did not complete'}]
        reports.append(report)
    report=summarize(reports,requested)
    if control_error:report['warnings'].append({'catalogue':'controls','error':control_error})
    # Keep the summary free of product bodies, credentials, and private coordinates.
    slim=[]
    for r in reports:
        slim.append({k:r.get(k) for k in ('catalogue','coverage','scope','category_count','requested_endpoints','successful_endpoints','unique_products','delivered_messages','delivered_offers','delivery_batches','errors','warnings')})
    report['catalogues']=slim
    Path(__file__).with_name('combined-scan.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    streak=int(previous.get('consecutive_failures',0) or 0)
    if report['errors']:
        streak+=1
        first=report['errors'][0]
        notified=True
        if streak==1:
            try:send('Breadfast watcher: a check failed ('+str(first.get('catalogue','scan'))+': '+str(first.get('error','unknown'))+'). The next check retries; a complete scan is not confirmed.')
            except Exception:notified=False
        elif streak%EMAIL_EVERY==0:
            try:send('Breadfast watcher: checks are still failing ('+str(streak)+' in a row). The last error was '+str(first.get('error','unknown'))+'.')
            except Exception:notified=False
        health.write_text(json.dumps({'failed':True,'consecutive_failures':streak,'last_errors':report['errors'][:5],'last_failure_at':report['checked_at'],'notice_delivered':notified}))
        print(json.dumps(report,ensure_ascii=False))
        # Quiet for a blip; red only when it persists or the notice never arrived.
        if not notified or streak in EMAIL_AT_STREAK or streak%EMAIL_EVERY==0:return 2
        return 0
    if previous.get('failed'):
        try:send('Breadfast watcher recovered. All catalogue checks and Telegram delivery are working again.')
        except Exception:return 2
    now=cairo_now();today=now.date().isoformat()
    counts={str(r.get('catalogue')):int(r.get('unique_products') or 0) for r in reports}
    offers_today=int(previous.get('offers_count',0) or 0) if previous.get('offers_date')==today else 0
    offers_today+=int(report.get('delivered_offers') or 0)
    state={'failed':False,'consecutive_failures':0,'last_success_at':report['checked_at'],'last_errors':previous.get('last_errors',[]),'warnings':report['warnings'][:5],'last_counts':counts,'offers_date':today,'offers_count':offers_today,'last_digest_date':previous.get('last_digest_date')}
    # One morning message so silence means "no offers", not "watcher died".
    if now.hour>=9 and state['last_digest_date']!=today:
        try:
            send(digest_text(reports,counts,offers_today))
            state['last_digest_date']=today
        except Exception as exc:report['warnings'].append({'catalogue':'digest','error':str(exc)[:120]})
    health.write_text(json.dumps(state))
    if requested:
        try:complete(root,report)
        except Exception as exc:report['warnings'].append({'catalogue':'controls','error':str(exc)[:200]})
    print(json.dumps(report,ensure_ascii=False))
    return 0

if __name__=='__main__':raise SystemExit(main())
