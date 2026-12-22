"""Compressed public catalogue GETs with validated ETag caching and bounded retries."""
import hashlib, json, os, random, subprocess, tempfile, threading, time
from pathlib import Path

_lock=threading.Lock()
_stats={'requests':0,'not_modified':0,'download_bytes':0,'retries':0}

# 0 means the request never reached the server: DNS, connect, timeout or reset.
RETRYABLE_STATUS={0,408,425,429,500,502,503,504}
DEFAULT_ATTEMPTS=3

class HTTPFailure(RuntimeError):
    def __init__(self,status,retry_after=60):
        self.status=status;self.retry_after=retry_after
        super().__init__('Catalogue HTTP request failed ('+str(status)+')')

class CatalogueBlocked(RuntimeError):
    """Breadfast refuses this machine outright; it does so for some GitHub runners."""
    def __init__(self,status):
        self.status=status
        super().__init__('Breadfast refused this check ('+str(status)+')')

def statistics():
    with _lock:return dict(_stats)

def _pause(attempt,retry_after=None):
    delay=retry_after if isinstance(retry_after,int) and retry_after>0 else min(8.0,0.8*(2**attempt))
    time.sleep(min(delay,20)+random.uniform(0,0.3))

def _get(url,cached):
    """One request. Returns (curl_exit,status,body_text,response_headers)."""
    with tempfile.TemporaryDirectory(prefix='breadfast-http-') as temporary:
        body=Path(temporary)/'body';headers=Path(temporary)/'headers'
        command=['curl','--silent','--show-error','--fail','--compressed','--max-time','30','--connect-timeout','10',
                 '--dump-header',str(headers),'--output',str(body),'--write-out','%{http_code} %{size_download}']
        if cached:command+=['--header','If-None-Match: '+cached['etag']]
        result=subprocess.run(command+[url],capture_output=True,text=True)
        status,_,download=result.stdout.partition(' ')
        with _lock:
            _stats['requests']+=1
            try:_stats['download_bytes']+=int(download)
            except ValueError:pass
        response_headers={}
        if headers.exists():
            for line in headers.read_text().splitlines():
                if line.startswith('HTTP/'):response_headers={}
                elif ':' in line:
                    key,value=line.split(':',1);response_headers[key.lower()]=value.strip()
        text=body.read_text(errors='replace') if body.exists() else ''
        return result.returncode,int(status) if status.isdigit() else 0,text,response_headers

def read_json(url):
    directory=os.environ.get('BREADFAST_HTTP_CACHE_DIR')
    cache=None;cached=None
    if directory:
        root=Path(directory);root.mkdir(parents=True,exist_ok=True)
        cache=root/(hashlib.sha256(url.encode()).hexdigest()+'.json')
        try:
            value=json.loads(cache.read_text())
            if isinstance(value.get('etag'),str) and not any(c in value['etag'] for c in '\r\n') and 'data' in value:cached=value
        except (OSError,ValueError,AttributeError):pass
    attempts=max(1,int(os.environ.get('BREADFAST_HTTP_ATTEMPTS',str(DEFAULT_ATTEMPTS))))
    last_status=0;retry_hint=None
    for attempt in range(attempts):
        if attempt:
            with _lock:_stats['retries']+=1
            _pause(attempt-1,retry_hint)
        exit_code,status,text,response_headers=_get(url,cached)
        retry=response_headers.get('retry-after','')
        retry_hint=int(retry) if retry.isdigit() else None
        if status==304 and not exit_code:
            if cached:
                with _lock:_stats['not_modified']+=1
                return cached['data']
            # A 304 without a usable cache entry: ask again without the validator.
            cached=None;last_status=304;continue
        if status==200 and not exit_code:
            try:data=json.loads(text)
            except ValueError:
                # Truncated or non-JSON body (challenge page, proxy error): retry.
                last_status=0;continue
            etag=response_headers.get('etag')
            if cache and etag:
                # No authorization headers, cookies or URL values are persisted.
                raw=json.dumps({'etag':etag,'data':data},ensure_ascii=False)
                stage=cache.with_suffix('.tmp');stage.write_text(raw);stage.replace(cache)
            return data
        last_status=status
        if status in (401,403):raise CatalogueBlocked(status)
        if status not in RETRYABLE_STATUS:
            raise RuntimeError('Unexpected catalogue HTTP status '+str(status))
    raise HTTPFailure(last_status,retry_hint or 60)
