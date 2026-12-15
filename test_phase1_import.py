import base64
import datetime as dt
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
import xlsx_utils


class TestPhase1StockImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        cls.tmp.close()
        cls.conn = schema.connect(cls.tmp.name)
        seed_enterprise.seed_enterprise_data(cls.conn)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), pharmaclair.make_handler(cls.conn))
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

    def _req(self, method, path, body=None, headers=None, raw_bytes=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        data = json.dumps(body) if body is not None else None
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        if raw_bytes:
            return resp.status, resp.getheaders(), raw
        return resp.status, resp.getheaders(), raw.decode("utf-8")

    def _login(self, username, password):
        st, hdrs, raw = self._req("POST", "/login", {"username": username, "password": password})
        self.assertEqual(st, 200, raw)
        cookies = [v.split(";")[0] for k, v in hdrs if k.lower() == "set-cookie"]
        data = json.loads(raw)
        return {"Cookie": "; ".join(cookies), "X-CSRF-Token": data.get("csrf_token", "")}

    def _build_30_products_xlsx(self):
        headers = pharmacy_ops.IMPORT_TEMPLATE_HEADERS
        rows = []
        # 1: Exact date 31/12/2026 via dt.date
        rows.append(["IMP-001", "Produit Test 01", "Comprimé", "Boîte 10", "Médicament", "Non", 800, 1200, "Exonéré", "Laborex Cameroun", "LT-P1-01", dt.date(2026, 12, 31), 25, 5])
        # 2: Already expired 30/09/2026
        rows.append(["IMP-002", "Produit Test 02 Périmé", "Sirop", "Flacon 100ml", "Médicament", "Non", 1000, 1500, "Exonéré", "UbiPharm", "LT-P1-02", "30/09/2026", 12, 5])
        # 3: Under threshold (3 < 5)
        rows.append(["IMP-003", "Produit Test 03 Seuil", "Gélule", "Boîte 12", "Médicament", "Non", 1500, 2200, "Exonéré", "Laborex Cameroun", "LT-P1-03", "31/12/2027", 3, 5])
        # 4: Prescription required = Oui
        rows.append(["IMP-004", "Antibiotique Importé", "Comprimé", "Boîte 14", "Médicament", "Oui", 2500, "3 800", "Exonéré", "CENAME", "LT-P1-04", "12/2027", 20, 5])
        # 5..30: Remaining 26 products (including Parapharmacie with 19,25% TVA)
        for i in range(5, 31):
            is_para = (i % 5 == 0)
            cat = "Parapharmacie" if is_para else "Médicament"
            tva = "19,25 %" if is_para else "Exonéré"
            pv = f"{1000 + i * 100}"
            rows.append([f"IMP-{i:03d}", f"Produit Test {i:02d}", "Comprimé", "Boîte", cat, "Non", 700 + i * 50, pv, tva, "Laborex Cameroun", f"LT-P1-{i:02d}", "2027-10-15", 15, 5])
        return xlsx_utils.write_xlsx_bytes(headers, rows)

    def test_01_to_06_import_30_products_dates_expiry_threshold_rx_and_idempotence(self):
        mag_hdrs = self._login("magasinier", "stock123")
        caisse_hdrs = self._login("caissier1", "caisse123")

        # Template download works
        st_t, _, tpl_bytes = self._req("GET", "/api/stock/import/template", headers=mag_hdrs, raw_bytes=True)
        self.assertEqual(st_t, 200)
        th, tr = xlsx_utils.read_xlsx_bytes(tpl_bytes)
        self.assertEqual(th, pharmacy_ops.IMPORT_TEMPLATE_HEADERS)
        self.assertEqual(len(tr), 1)

        xlsx_bytes = self._build_30_products_xlsx()
        b64 = base64.b64encode(xlsx_bytes).decode("ascii")

        # Preview (nothing written yet)
        st, _, raw = self._req("POST", "/api/stock/import/preview", {"filename": "catalogue_30.xlsx", "content_b64": b64}, headers=mag_hdrs)
        self.assertEqual(st, 200, raw)
        prev = json.loads(raw)
        self.assertEqual(prev["error_count"], 0)
        self.assertEqual(prev["valid_count"], 30)

        # Confirm
        st, _, raw = self._req("POST", "/api/stock/import/confirm", {"filename": "catalogue_30.xlsx", "rows": prev["rows"]}, headers=mag_hdrs)
        self.assertEqual(st, 200, raw)
        res = json.loads(raw)
        self.assertEqual(res["drugs_created"], 30)
        self.assertEqual(res["lots_added"], 30)

        # 1. All 30 products appear with right price
        _, _, dr_raw = self._req("GET", "/drugs", headers=mag_hdrs)
        drugs = {d["ref"]: d for d in json.loads(dr_raw)}
        for i in range(1, 31):
            self.assertIn(f"IMP-{i:03d}", drugs)
        self.assertEqual(drugs["IMP-001"]["price"], 1200)
        self.assertEqual(drugs["IMP-004"]["price"], 3800)

        # 2. Exact expiry date 31/12/2026
        _, _, st_raw = self._req("GET", f"/stock/{drugs['IMP-001']['id']}", headers=mag_hdrs)
        lot1 = next(l for l in json.loads(st_raw)["lots"] if l["lot_no"] == "LT-P1-01")
        self.assertEqual(lot1["expiry_date"], "2026-12-31")

        # 3. Expired lot 30/09/2026 visible in /api/lots/expiring
        _, _, exp_raw = self._req("GET", "/api/lots/expiring?days=90", headers=mag_hdrs)
        exp_lots = json.loads(exp_raw)
        self.assertTrue(any(l["lot_no"] == "LT-P1-02" and l["status"] == "expired" for l in exp_lots))

        # 4. Product under threshold (qty 3 <= min_stock 5)
        self.assertEqual(drugs["IMP-003"]["sellable"], 3)
        self.assertEqual(drugs["IMP-003"]["min_stock"], 5)

        # 5. Prescription-required drug blocks sale without prescription
        d_rx = drugs["IMP-004"]
        st_s, _, raw_s = self._req("POST", "/sale", {"idem": "P1-RX-TEST", "items": [[d_rx["id"], 1]], "method": "cash", "paid": d_rx["price"]}, headers=caisse_hdrs)
        self.assertEqual(st_s, 409, raw_s)

        # 6. Re-importing same file does not double stock
        st, _, raw2 = self._req("POST", "/api/stock/import/preview", {"filename": "catalogue_30.xlsx", "content_b64": b64}, headers=mag_hdrs)
        prev2 = json.loads(raw2)
        self.assertEqual(prev2["valid_count"], 0)
        st, _, raw_c2 = self._req("POST", "/api/stock/import/confirm", {"filename": "catalogue_30.xlsx", "rows": prev2["rows"]}, headers=mag_hdrs)
        res2 = json.loads(raw_c2)
        self.assertEqual(res2["lots_added"], 0)
        self.assertEqual(res2["ignored_count"], 30)

    def test_07_errors_preview_and_errors_xlsx_download(self):
        mag_hdrs = self._login("magasinier", "stock123")
        headers = pharmacy_ops.IMPORT_TEMPLATE_HEADERS
        rows = [
            ["ERR-01", "Produit Valide A", "Comprimé", "Boîte", "Médicament", "Non", 500, 900, "Exonéré", "Laborex", "LT-E1", "31/12/2027", 10, 5],
            ["ERR-02", "Produit Sans Prix", "Comprimé", "Boîte", "Médicament", "Non", 500, "", "Exonéré", "Laborex", "LT-E2", "31/12/2027", 10, 5],
            ["ERR-03", "Produit Date Fausse", "Comprimé", "Boîte", "Médicament", "Non", 500, 900, "Exonéré", "Laborex", "LT-E3", "31/13/2027", 10, 5],
        ]
        b64 = base64.b64encode(xlsx_utils.write_xlsx_bytes(headers, rows)).decode("ascii")
        st, _, raw = self._req("POST", "/api/stock/import/preview", {"filename": "bad.xlsx", "content_b64": b64}, headers=mag_hdrs)
        self.assertEqual(st, 200)
        prev = json.loads(raw)
        self.assertEqual(prev["error_count"], 2)
        self.assertEqual(prev["valid_count"], 1)

        # Download errors xlsx
        err_rows = [r for r in prev["rows"] if r["status"] == "error"]
        st_e, _, err_xlsx = self._req("POST", "/api/stock/import/errors_xlsx", {"headers": prev["headers"], "error_rows": err_rows}, headers=mag_hdrs, raw_bytes=True)
        self.assertEqual(st_e, 200)
        eh, er = xlsx_utils.read_xlsx_bytes(err_xlsx)
        self.assertEqual(eh[-1], "Erreur")
        self.assertEqual(len(er), 2)

        # Confirm imports only the 1 valid row
        st_c, _, raw_c = self._req("POST", "/api/stock/import/confirm", {"filename": "bad.xlsx", "rows": prev["rows"]}, headers=mag_hdrs)
        self.assertEqual(st_c, 200)
        self.assertEqual(json.loads(raw_c)["lots_added"], 1)

    def test_08_cashier_blocked_403_from_import_endpoints(self):
        caisse_hdrs = self._login("caissier1", "caisse123")
        st1, _, _ = self._req("GET", "/api/stock/import/template", headers=caisse_hdrs)
        st2, _, _ = self._req("POST", "/api/stock/import/preview", {"filename": "a.csv", "content_b64": ""}, headers=caisse_hdrs)
        st3, _, _ = self._req("POST", "/api/stock/import/confirm", {"filename": "a.csv", "rows": []}, headers=caisse_hdrs)
        self.assertEqual(st1, 403)
        self.assertEqual(st2, 403)
        self.assertEqual(st3, 403)

    def test_09_superadmin_logout_and_2000_rows_performance(self):
        sa_hdrs = self._login("superadmin", "admin123")
        st_l, _, _ = self._req("POST", "/logout", {}, headers=sa_hdrs)
        self.assertEqual(st_l, 200)
        st_me, _, _ = self._req("GET", "/me", headers=sa_hdrs)
        self.assertEqual(st_me, 403)

        # Check 2,000 rows import < 10s
        mag_hdrs = self._login("magasinier", "stock123")
        headers = pharmacy_ops.IMPORT_TEMPLATE_HEADERS
        rows = [
            [f"PERF-{i:04d}", f"Perf Drug {i}", "Comprimé", "Boîte", "Médicament", "Non", 500, 1000, "Exonéré", "Laborex", f"LT-PF-{i:04d}", "31/12/2027", 10, 5]
            for i in range(1, 2001)
        ]
        b64 = base64.b64encode(xlsx_utils.write_xlsx_bytes(headers, rows)).decode("ascii")
        t0 = time.perf_counter()
        st_p, _, raw_p = self._req("POST", "/api/stock/import/preview", {"filename": "perf2000.xlsx", "content_b64": b64}, headers=mag_hdrs)
        self.assertEqual(st_p, 200)
        prev = json.loads(raw_p)
        st_c, _, raw_c = self._req("POST", "/api/stock/import/confirm", {"filename": "perf2000.xlsx", "rows": prev["rows"]}, headers=mag_hdrs)
        elapsed = time.perf_counter() - t0
        self.assertEqual(st_c, 200)
        self.assertEqual(json.loads(raw_c)["lots_added"], 2000)
        self.assertLess(elapsed, 10.0, f"2000-row import took {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
