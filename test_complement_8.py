from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

import pharmaclair
import pharmacy_ops
import schema
import seed_enterprise


class TestComplement8(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        cls.tmp.close()
        cls.conn = schema.connect(cls.tmp.name)
        seed_enterprise.seed_enterprise_data(cls.conn)
        seed_enterprise.seed_demo_catalog(cls.conn)

        class FastHTTPServer(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True
            request_queue_size = 64

        cls.srv = FastHTTPServer(("127.0.0.1", 0), pharmaclair.make_handler(cls.conn))
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.conn.close()
        for ext in ("", "-wal", "-shm"):
            try:
                os.unlink(cls.tmp.name + ext)
            except Exception:
                pass

    def _req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        data = json.dumps(body) if body is not None else None
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, resp.getheaders(), raw

    def _login(self, username, password):
        st, hdrs, raw = self._req("POST", "/login", {"username": username, "password": password})
        self.assertEqual(st, 200, raw)
        cookies = [v.split(";")[0] for k, v in hdrs if k.lower() == "set-cookie"]
        data = json.loads(raw)
        return {"Cookie": "; ".join(cookies), "X-CSRF-Token": data.get("csrf_token", "")}

    def test_01_purchase_orders_suggestions_fast_and_concurrent_load(self):
        mag_hdrs = self._login("magasinier", "stock123")
        caisse_hdrs = self._login("caissier1", "caisse123")

        # 1. Cold cache timing for /api/purchase_orders/suggestions (< 300 ms on 5,300+ sales)
        pharmacy_ops._PO_SUGG_CACHE.clear()
        t0 = time.perf_counter()
        st, _, raw = self._req("GET", "/api/purchase_orders/suggestions", headers=mag_hdrs)
        cold_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st, 200, raw)
        sugs = json.loads(raw)
        self.assertIsInstance(sugs, list)
        self.assertLess(cold_ms, 300.0, f"Cold suggestions too slow: {cold_ms:.1f} ms")

        # Find a free drug for concurrent test sale
        _, _, dr_raw = self._req("GET", "/drugs", headers=caisse_hdrs)
        free_drug = next(d for d in json.loads(dr_raw) if d["prescription_regime"] == "free" and d.get("sellable", 0) >= 2)

        # 2. Load test: open purchase orders + 20 concurrent /me & /drugs + 1 test sale (< 2.0 s total)
        pharmacy_ops._PO_SUGG_CACHE.clear()
        tasks = [
            ("GET", "/api/purchase_orders/suggestions", None, mag_hdrs),
            ("GET", "/api/purchase_orders", None, mag_hdrs),
        ]
        for _ in range(10):
            tasks.append(("GET", "/me", None, mag_hdrs))
            tasks.append(("GET", "/drugs", None, caisse_hdrs))
        tasks.append((
            "POST", "/sale",
            {"items": [[free_drug["id"], 1]], "method": "cash", "paid": free_drug["price"], "idem": f"LOAD-{int(time.time()*1000)}"},
            caisse_hdrs
        ))

        t1 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=23) as ex:
            results = list(ex.map(lambda t: self._req(*t), tasks))
        elapsed = time.perf_counter() - t1
        for st_code, _, body in results:
            self.assertEqual(st_code, 200, f"Concurrent request failed: {st_code} {body}")
        self.assertLess(elapsed, 2.0, f"Concurrent load took too long: {elapsed:.2f}s")

    def test_02_magasinier_expiring_counts_and_no_duplicate_manual_tasks(self):
        mag_hdrs = self._login("magasinier", "stock123")
        st, _, raw = self._req("GET", "/api/employee/workspace", headers=mag_hdrs)
        self.assertEqual(st, 200, raw)
        ws = json.loads(raw)
        self.assertEqual(
            ws["expired_count"] + ws["expiring_30_count"] + ws["expiring_90_count"],
            ws["expiring_count"],
            ws
        )
        titles = [t["title"] for t in ws.get("tasks", [])]
        self.assertNotIn("Vérifier les produits proches de la péremption", titles)
        self.assertNotIn("Signaler les ruptures de stock", titles)


if __name__ == "__main__":
    unittest.main()
