import gzip, http.server, io, json, os, sys, tempfile, threading, types, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import catalogue_http, scan, run_once, bot_controls

def serve(handler_cls):
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler_cls)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server,f'http://127.0.0.1:{server.server_port}/x'

class HTTPRetryTests(unittest.TestCase):
    def test_transient_503_is_retried_then_succeeds(self):
        seen=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(1)
                if len(seen)<3:self.send_response(503);self.end_headers();return
                body=json.dumps({'ok':True}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*a):pass
        server,url=serve(Handler)
        try:
            with patch.dict(os.environ,{'BREADFAST_HTTP_ATTEMPTS':'4'}),patch('catalogue_http.time.sleep'):
                self.assertEqual(catalogue_http.read_json(url),{'ok':True})
            self.assertEqual(len(seen),3)
        finally:server.shutdown();server.server_close()

    def test_persistent_500_ends_in_httpfailure(self):
        seen=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(1);self.send_response(500);self.end_headers()
            def log_message(self,*a):pass
        server,url=serve(Handler)
        try:
            with patch.dict(os.environ,{'BREADFAST_HTTP_ATTEMPTS':'3'}),patch('catalogue_http.time.sleep'):
                with self.assertRaises(catalogue_http.HTTPFailure):catalogue_http.read_json(url)
            self.assertEqual(len(seen),3)
        finally:server.shutdown();server.server_close()

    def test_client_error_is_not_retried(self):
        seen=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(1);self.send_response(404);self.end_headers()
            def log_message(self,*a):pass
        server,url=serve(Handler)
        try:
            with patch.dict(os.environ,{'BREADFAST_HTTP_ATTEMPTS':'3'}),patch('catalogue_http.time.sleep'):
                with self.assertRaises(RuntimeError):catalogue_http.read_json(url)
            self.assertEqual(len(seen),1)
        finally:server.shutdown();server.server_close()

def fake_get(broken=(), broken_discovery=False):
    def get(path,**params):
        if broken_discovery and path=='subcategories':raise RuntimeError('Catalogue HTTP request failed (503)')
        if path in broken:raise RuntimeError('Catalogue HTTP request failed (503)')
        if path=='subcategories':return {'data':{'categories':[{'id':1},{'id':2}],'virtualCategories':[]}}
        if path=='categories/1':return [{'id':1,'price':100,'salePrice':40,'stock':2,'name':{'en':'A'}}]
        if path=='categories/2':return [{'id':2,'price':100,'salePrice':30,'stock':2,'name':{'en':'B'}}]
        raise RuntimeError('unexpected path '+path)
    return get

class ScanToleranceTests(unittest.TestCase):
    def run_scan(self,get):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        out=io.StringIO();code=0
        with patch.object(scan,'ROOT',Path(tmp.name)),patch.object(scan,'STATE',Path(tmp.name)),\
             patch.object(scan,'get',get),patch.object(scan.time,'sleep'),\
             patch.object(sys,'argv',['scan.py','--catalogue','grocery']),redirect_stdout(out):
            try:scan.main()
            except SystemExit as exc:code=exc.code or 0
        return code,json.loads(out.getvalue())

    def test_one_failed_endpoint_does_not_fail_the_check(self):
        code,report=self.run_scan(fake_get(broken={'categories/2'}))
        self.assertEqual(code,0)
        self.assertFalse(report['fatal'])
        self.assertEqual(report['errors'],[])
        self.assertEqual(report['successful_endpoints'],1)
        self.assertTrue(any(w.get('path')=='categories/2' for w in report['warnings']))

    def test_discovery_failure_is_fatal_and_reports_json(self):
        code,report=self.run_scan(fake_get(broken_discovery=True))
        self.assertEqual(code,2)
        self.assertTrue(report['fatal'])
        self.assertEqual(report['errors'][0]['stage'],'discovery')

    def test_partial_endpoint_is_retried_within_the_same_check(self):
        calls={'n':0}
        good=fake_get()
        def flaky(path,**params):
            if path=='categories/2':
                calls['n']+=1
                if calls['n']==1:raise RuntimeError('Catalogue HTTP request failed (503)')
            return good(path,**params)
        code,report=self.run_scan(flaky)
        self.assertEqual(code,0)
        self.assertEqual(report['successful_endpoints'],2)
        self.assertEqual(report['warnings'],[])

class FailurePolicyTests(unittest.TestCase):
    def run_once(self,fatal,previous):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        Path(tmp.name,'health-state.json').write_text(json.dumps(previous))
        report={'catalogue':'grocery','fatal':bool(fatal),'errors':[{'stage':'scan','error':'no data'}] if fatal else [],'warnings':[],'unique_products':0}
        result=types.SimpleNamespace(returncode=2 if fatal else 0,stdout=json.dumps(report),stderr='')
        sent=[]
        with patch.dict(os.environ,{'BREADFAST_STATE_DIR':tmp.name}),\
             patch.object(run_once,'send',lambda *a,**k:sent.append(a[0]) if a else None),\
             patch.object(run_once.subprocess,'run',lambda *a,**k:result),\
             patch.object(bot_controls,'poll',lambda root:None),\
             patch.object(bot_controls,'complete',lambda root,report:None),redirect_stdout(io.StringIO()):
            code=run_once.main()
        return code,sent,json.loads(Path(tmp.name,'health-state.json').read_text())

    def test_single_failure_stays_quiet(self):
        code,sent,state=self.run_once(True,{'failed':False})
        self.assertEqual(code,0)
        self.assertEqual(len(sent),1)
        self.assertEqual(state['consecutive_failures'],1)
        self.assertEqual(state['last_errors'][0]['error'],'no data')

    def test_persistent_failure_escalates_once(self):
        code,_,state=self.run_once(True,{'failed':True,'consecutive_failures':2})
        self.assertEqual(code,2)
        self.assertEqual(state['consecutive_failures'],3)

    def test_undeliverable_notice_escalates(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        Path(tmp.name,'health-state.json').write_text(json.dumps({'failed':False}))
        report={'catalogue':'grocery','fatal':True,'errors':[{'stage':'scan','error':'no data'}],'warnings':[]}
        result=types.SimpleNamespace(returncode=2,stdout=json.dumps(report),stderr='')
        def boom(*a,**k):raise RuntimeError('telegram down')
        with patch.dict(os.environ,{'BREADFAST_STATE_DIR':tmp.name}),patch.object(run_once,'send',boom),\
             patch.object(run_once.subprocess,'run',lambda *a,**k:result),\
             patch.object(bot_controls,'poll',lambda root:None),redirect_stdout(io.StringIO()):
            self.assertEqual(run_once.main(),2)

    def test_recovery_clears_the_streak(self):
        code,sent,state=self.run_once(False,{'failed':True,'consecutive_failures':3,'last_errors':[{'error':'old'}]})
        self.assertEqual(code,0)
        self.assertTrue(any('recovered' in s for s in sent))
        self.assertEqual(state['failed'],False)
        self.assertEqual(state['consecutive_failures'],0)
        self.assertEqual(state['last_errors'],[{'error':'old'}])

if __name__=='__main__':unittest.main()
