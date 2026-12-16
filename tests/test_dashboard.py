import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import dashboard as d

ROOT=Path(__file__).resolve().parents[1]


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location("dashboard_fixture_bridge",ROOT/"bridge.py")
        cls.bridge=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{"SH_MANIFEST_URL":"http://127.0.0.1:9/SECRET_SH/manifest.json",
                                    "SH2_MANIFEST_URL":"http://127.0.0.1:9/SECRET_SH2/manifest.json",
                                    "EPISODE_RATINGS_ENABLED":"0"}):
            spec.loader.exec_module(cls.bridge)
        cls.server=d.ConsoleServer(("127.0.0.1",0),d.handler(vars(cls.bridge)))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.url="http://127.0.0.1:"+str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def get(self,path,host="127.0.0.1:18124",method="GET"):
        req=urllib.request.Request(self.url+path,headers={"Host":host},method=method)
        return urllib.request.urlopen(req,timeout=3)

    def test_static_ui_and_security_headers(self):
        for path,mime in (("/ui/","text/html"),("/ui/app.js","text/javascript"),
                          ("/ui/style.css","text/css"),("/ui/icon.svg","image/svg+xml")):
            with self.get(path) as r:
                self.assertEqual(r.status,200)
                self.assertIn(mime,r.headers["Content-Type"])
                self.assertEqual(r.headers["Cache-Control"],"no-store")
                self.assertIn("default-src 'none'",r.headers["Content-Security-Policy"])
                self.assertEqual(r.headers["X-Frame-Options"],"DENY")
                self.assertTrue(r.read())

    def test_private_listener_rejects_foreign_host_and_mutation(self):
        for path,host,method,code in (
            ("/ui/api/status","attacker.example","GET",403),
            ("/ui/api/status","127.0.0.1:18124","POST",501),
            ("/ui/../../bridge.py","127.0.0.1:18124","GET",404),
            ("/manifest.json","127.0.0.1:18124","GET",404)):
            with self.assertRaises(urllib.error.HTTPError) as ex:
                self.get(path,host,method)
            self.assertEqual(ex.exception.code,code)

    def test_snapshot_does_not_request_upstreams_or_leak_secrets(self):
        with patch.object(self.bridge,"request_json",side_effect=AssertionError("network access")):
            with self.get("/ui/api/status") as response:
                raw=response.read()
        data=json.loads(raw)
        self.assertEqual(data["version"],"1.1.0-beta.6")
        self.assertEqual(data["configuration"]["watch_state_owner"],"SH")
        self.assertEqual(set(data["cache"]).intersection(("raw","search","final")),{"raw","search","final"})
        self.assertNotIn(b"SECRET_SH",raw)
        self.assertNotIn(b"127.0.0.1:9",raw)
        self.assertEqual(data["ratings"]["status"],"disabled")

    def test_snapshot_preserves_expired_entries_and_lru_order(self):
        cache=self.bridge.Cache()
        cache.put(("sh","test",""),{"foo":1},30)
        with cache.lock:
            k=next(iter(cache.data))
            _,body,index=cache.data[k]
            cache.data[k]=(time.monotonic()-1,body,index)
            old=list(cache.data.items())
        stats=d.cache_snapshot(cache)
        self.assertEqual(stats["expired_resident"],1)
        self.assertEqual(list(cache.data.items()),old)
        self.assertEqual(stats["expired"],0)

    def test_provider_metrics_do_not_store_paths_or_private_values(self):
        d.provider_result("sh","meta/series/SECRET_ID",time.monotonic(),None)
        d.provider_result("tvdb","manifest.json",time.monotonic(),{"catalogs":[{"id":"SECRET_CATALOG","extra":[{"name":"search"}]}],"token":"SECRET_TOKEN"})
        with self.get("/ui/api/status") as response:
            raw=response.read()
        obj=json.loads(raw)
        self.assertEqual(obj["providers"]["tvdb"]["searches"],1)
        self.assertFalse(obj["providers"]["sh"]["last_ok"])
        for secret in (b"SECRET_ID",b"SECRET_CATALOG",b"SECRET_TOKEN"):
            self.assertNotIn(secret,raw)

    def test_refresh_success_timestamp_is_not_next_schedule(self):
        b=vars(self.bridge).copy()
        b.update(EPISODE_RATINGS_ENABLED=True,REFRESH_ENABLED=True)
        now=1797405500
        with patch.object(b["refresh_scheduler"],"diagnostics",return_value={"enabled":True,"phase":"success","attempts":1,"next_at":1797405488}):
            r=d.refresh_view(b,now)
        self.assertEqual(r["completed_at"],1797405488)
        self.assertGreater(r["next_weekly_at"],now)
        self.assertNotIn("retry_at",r)
        self.assertNotIn("elapsed_seconds",r)

    def test_cache_and_enrichment_telemetry(self):
        with d.LOCK:
            before=d.SEARCH["misses"]
            old=d.ENRICH["ratings_added"]
        c=self.bridge.SearchCache()
        self.assertIsNone(c.get(("sh","missing","")))
        d.observe_enrichment(ratings_added=2,unknown=9)
        with d.LOCK:
            self.assertEqual(d.SEARCH["misses"],before+1)
            self.assertEqual(d.ENRICH["ratings_added"],old+2)
            self.assertNotIn("unknown",d.ENRICH)

    def test_addon_handler_does_not_serve_ui(self):
        from http.server import ThreadingHTTPServer
        with ThreadingHTTPServer(("127.0.0.1",0),self.bridge.Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as ex:
                    urllib.request.urlopen("http://127.0.0.1:"+str(server.server_port)+"/ui/api/status",timeout=3)
                self.assertEqual(ex.exception.code,404)
            finally:
                server.shutdown()
                thread.join(timeout=2)

    def test_runtime_config_route_masked_and_authenticated(self):
        import runtime_config
        import source_config
        with tempfile.TemporaryDirectory() as tmp:
            store=runtime_config.Store(tmp,{"EPISODE_RATINGS_ENABLED":"1","PROVIDER_RATINGS_ENABLED":"1","TRAKT_CLIENT_ID":"secret-key-for-test"})
            auth=source_config.Store(tmp,"http://127.0.0.1:9/a/manifest.json","http://127.0.0.1:9/b/manifest.json")
            auth.initialize_admin()
            with patch.object(self.bridge,"RUNTIME_STORE",store), patch.object(self.bridge,"SOURCE_STORE",auth):
                with self.get("/ui/api/config") as res:
                    raw=res.read()
                self.assertNotIn(b"secret-key-for-test",raw)
                v=json.loads(raw)
                payload=json.dumps({"action":"save","revision":v["revision"],"values":{"CACHE_ITEMS":64}}).encode()
                headers={"Host":"127.0.0.1:18124","Origin":"http://127.0.0.1:18124","Content-Type":"application/json"}
                def request(h):
                    return urllib.request.urlopen(urllib.request.Request(self.url+"/ui/api/config",data=payload,headers=h),timeout=3)
                with self.assertRaises(urllib.error.HTTPError) as ex: request(headers)
                self.assertEqual(ex.exception.code,401)
                headers["Authorization"]="Bearer "+auth.token_path.read_text().strip()
                with self.assertRaises(urllib.error.HTTPError) as ex: request({**headers,"Origin":"http://foreign.example"})
                self.assertEqual(ex.exception.code,403)
                with request(headers) as res: saved=json.load(res)
                self.assertTrue(saved["pending_restart"])
                self.assertEqual(saved["draft"]["CACHE_ITEMS"],64)
                self.assertEqual(saved["active"]["CACHE_ITEMS"],128)

    def test_request_metrics_use_fixed_route_classes(self):
        self.assertEqual(d.request_kind("/meta/series/SECRET.json"),"series")
        self.assertEqual(d.request_kind("/catalog/series/SECRET/search=PRIVATE.json"),"search")
        self.assertIsNone(d.request_kind("/health"))
        self.assertIsNone(d.request_kind("/ui/api/status"))


if __name__=="__main__":
    unittest.main()
