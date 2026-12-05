import csv
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import pharmaclair
import schema
import seed_enterprise


class TestComplement5(unittest.TestCase):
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
        try:
            os.unlink(cls.tmp.name)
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
        raw = resp.read().decode("utf-8", errors="replace")
        set_cookie = resp.getheader("Set-Cookie") or ""
        conn.close()
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return resp.status, parsed, set_cookie

    def _login(self, username, password):
        st, body, ck = self._req("POST", "/login", {"username": username, "password": password})
        self.assertEqual(st, 200, f"Login failed for {username}: {body}")
        return {"Cookie": ck.split(";")[0], "X-CSRF-Token": body["csrf_token"]}

    def test_01_sales_export_non_empty_and_totals_match(self):
        o_hdrs = self._login("titulaire", "admin123")
        a_hdrs = self._login("comptable_a", "compta123")
        _, drugs, _ = self._req("GET", "/drugs", headers=o_hdrs)
        d = next(x for x in drugs if x["sellable"] >= 2 and x["prescription_regime"] == "free")
        self._req("POST", "/sale", {"idem": "C5-S1", "items": [[d["id"], 1]], "method": "orange_money", "paid": d["price"]}, headers=o_hdrs)
        self._req("POST", "/sale", {"idem": "C5-S2", "items": [[d["id"], 1]], "method": "mtn_momo", "paid": d["price"]}, headers=o_hdrs)

        st, body, _ = self._req("GET", "/api/finance/export?kind=sales", headers=a_hdrs)
        self.assertEqual(st, 200)
        rows = list(csv.reader(io.StringIO(body["raw"]), delimiter=";"))
        self.assertEqual(rows[0], ["Ticket", "Date", "Caissier", "Mode", "Client", "Total", "Part assureur", "Part patient", "TVA (FCFA)"])
        self.assertGreaterEqual(len(rows), 3)
        csv_sum = sum(int(r[5]) for r in rows[1:])
        _, pnl, _ = self._req("GET", "/api/finance/pnl?period=all", headers=a_hdrs)
        self.assertEqual(csv_sum, pnl["total_revenue"])

    def test_02_syscohada_accounts_balanced_and_configurable(self):
        o_hdrs = self._login("titulaire", "admin123")
        a_hdrs = self._login("comptable_a", "compta123")

        # Create Loyer expense + paid insurance receivable
        self._req("POST", "/api/expenses/create", {"amount": 100000, "category": "Loyer", "description": "Loyer test", "frequency": "mensuelle"}, headers=a_hdrs)
        _, ins_r, _ = self._req("POST", "/api/insurers/create", {"name": "Test Assur C5", "default_coverage_pct": 80}, headers=o_hdrs)
        _, drugs, _ = self._req("GET", "/drugs", headers=o_hdrs)
        d = next(x for x in drugs if x["sellable"] > 0 and x["prescription_regime"] == "free")
        _, s_res, _ = self._req("POST", "/sale", {
            "idem": "C5-TP-1", "items": [[d["id"], 1]], "method": "tiers_payant",
            "insurer_id": ins_r["insurer_id"], "paid": d["price"]
        }, headers=o_hdrs)
        self._req("POST", "/api/insurers/mark_paid", {"sale_id": s_res["sale_id"], "paid_ref": "VIR-C5"}, headers=a_hdrs)

        st, body, _ = self._req("GET", "/api/finance/export/syscohada", headers=a_hdrs)
        self.assertEqual(st, 200)
        rows = list(csv.reader(io.StringIO(body["raw"]), delimiter=";"))[1:]
        tot_deb = sum(int(r[4]) for r in rows)
        tot_cred = sum(int(r[5]) for r in rows)
        self.assertGreater(tot_deb, 0)
        self.assertEqual(tot_deb, tot_cred)
        accts = {r[2] for r in rows}
        journals = {r[1] for r in rows}
        self.assertIn("622200", accts)  # Loyer
        self.assertIn("585100", accts)  # Orange Money
        self.assertIn("585200", accts)  # MTN MoMo
        self.assertIn("BQ", journals)   # Paid insurance treasury

        # Custom SYSCOHADA mapping in settings
        self._req("POST", "/api/settings", {"syscohada_accounts": {"Loyer": "622999"}}, headers=o_hdrs)
        _, body2, _ = self._req("GET", "/api/finance/export/syscohada", headers=a_hdrs)
        self.assertIn("622999", body2["raw"])

    def test_03_demo_mode_realistic_douala_volume_and_closings_sync(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        tmp.close()
        old = os.environ.get("DEMO_MODE")
        os.environ["DEMO_MODE"] = "true"
        try:
            c2 = schema.connect(tmp.name)
            seed_enterprise.seed_enterprise_data(c2)
            srv2 = ThreadingHTTPServer(("127.0.0.1", 0), pharmaclair.make_handler(c2))
            port2 = srv2.server_address[1]
            th2 = threading.Thread(target=srv2.serve_forever, daemon=True)
            th2.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=15)
                conn.request("POST", "/login", json.dumps({"username": "comptable_a", "password": "compta123"}), {"Content-Type": "application/json"})
                resp = conn.getresponse()
                ck = resp.getheader("Set-Cookie").split(";")[0]
                resp.read()

                def g(p):
                    conn.request("GET", p, headers={"Cookie": ck})
                    r = conn.getresponse()
                    raw = r.read().decode("utf-8")
                    return r.status, raw

                _, d_raw = g("/api/finance/dashboard")
                dash = json.loads(d_raw)
                # Realistic Douala pharmacy: CA du mois >= 4M FCFA & net profit positive!
                self.assertGreater(dash["month_revenue"], 4000000, dash)
                self.assertGreater(dash.get("projected_month_net_profit", dash["month_net_profit"]), 0, dash)

                # Closings consistency between dashboard and /api/cash_closings
                _, cl_raw = g("/api/cash_closings")
                closings = json.loads(cl_raw)
                closed_diffs = [x for x in closings if x["status"] == "closed" and x["diff_cash"] != 0]
                self.assertEqual(dash["cash_discrepancies_count"], len(closed_diffs))

                # Purchases export uses Validée
                _, p_raw = g("/api/finance/export?kind=purchases")
                self.assertIn("Validée", p_raw)
                self.assertNotIn(";accepted;", p_raw)
                conn.close()
            finally:
                srv2.shutdown()
                srv2.server_close()
                c2.close()
        finally:
            if old is None:
                os.environ.pop("DEMO_MODE", None)
            else:
                os.environ["DEMO_MODE"] = old
            try:
                os.unlink(tmp.name)
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
