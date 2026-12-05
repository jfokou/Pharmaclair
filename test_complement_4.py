import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import pharmaclair
import schema
import seed_enterprise


class TestComplement4(unittest.TestCase):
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
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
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

    def test_01_accountant_role_permissions_and_no_cash_count(self):
        a_hdrs = self._login("comptable_a", "compta123")
        st_me, me, _ = self._req("GET", "/me", headers=a_hdrs)
        self.assertEqual(st_me, 200)
        self.assertNotIn("cash_count", me["permissions"])

        # Cannot open or access own cash register
        self.assertEqual(self._req("GET", "/api/cash_register/me", headers=a_hdrs)[0], 403)
        self.assertEqual(self._req("POST", "/api/cash_register/open", {"opening_balance": 10000}, headers=a_hdrs)[0], 403)

        # All accountant screens & endpoints return 200 (never blocked by stock_view/receive/own_sales)
        for ep in [
            "/api/finance/dashboard", "/sales", "/api/cash_closings",
            "/api/insurers", "/api/insurers/receivables", "/api/receive/history",
            "/api/expenses", "/api/finance/pnl?period=all", "/owner/stats", "/api/settings"
        ]:
            st, body, _ = self._req("GET", ep, headers=a_hdrs)
            self.assertEqual(st, 200, f"accountant failed on {ep}: {body}")

        # Clinical & HR endpoints remain 403
        for fb in ["/api/customers", "/prescriptions", "/api/audit", "/users"]:
            self.assertEqual(self._req("GET", fb, headers=a_hdrs)[0], 403, f"accountant should get 403 on {fb}")

    def test_02_expenses_crud_receivables_lifecycle_and_exports(self):
        a_hdrs = self._login("comptable_a", "compta123")
        o_hdrs = self._login("titulaire", "admin123")

        # Create, update, delete expense
        st_c, res_c, _ = self._req("POST", "/api/expenses/create", {
            "amount": 50000, "category": "ENEO", "description": "Facture nov", "frequency": "mensuelle"
        }, headers=a_hdrs)
        self.assertEqual(st_c, 200)
        eid = res_c["expense_id"]
        self.assertEqual(self._req("POST", "/api/expenses/update", {
            "expense_id": eid, "amount": 55000, "category": "ENEO", "description": "Facture nov ajustée", "frequency": "mensuelle"
        }, headers=a_hdrs)[0], 200)
        _, exps, _ = self._req("GET", "/api/expenses", headers=a_hdrs)
        self.assertTrue(any(e["id"] == eid and e["amount"] == 55000 for e in exps))
        self.assertEqual(self._req("POST", "/api/expenses/delete", {"expense_id": eid}, headers=a_hdrs)[0], 200)

        # Create insurer + tiers payant sale + bill + pay with ref & date
        _, ins_res, _ = self._req("POST", "/api/insurers/create", {"name": "Assur Compta", "default_coverage_pct": 80}, headers=o_hdrs)
        _, drugs, _ = self._req("GET", "/drugs", headers=o_hdrs)
        free_d = next(d for d in drugs if d["sellable"] > 0 and d["prescription_regime"] == "free")
        _, s_res, _ = self._req("POST", "/sale", {
            "idem": "ACC-TP-1", "items": [[free_d["id"], 1]], "method": "tiers_payant",
            "insurer_id": ins_res["insurer_id"], "paid": free_d["price"]
        }, headers=o_hdrs)
        sid = s_res["sale_id"]

        self.assertEqual(self._req("POST", "/api/insurers/mark_billed", {"sale_id": sid}, headers=a_hdrs)[0], 200)
        self.assertEqual(self._req("POST", "/api/insurers/mark_paid", {"sale_id": sid, "paid_ref": "VIR-123", "paid_date": "2026-12-05"}, headers=a_hdrs)[0], 200)
        _, recv, _ = self._req("GET", "/api/insurers/receivables", headers=a_hdrs)
        rec_item = next(r for r in recv if r["id"] == sid)
        self.assertEqual(rec_item["status_label"], "Payée")
        self.assertEqual(rec_item["insurer_paid_ref"], "VIR-123")

        # Exports (SYSCOHADA, PnL, Expenses, Purchases, Receivables, Sales)
        for ep in [
            "/api/finance/export/syscohada", "/api/finance/export?kind=pnl&period=all",
            "/api/finance/export?kind=expenses", "/api/finance/export?kind=purchases",
            "/api/finance/export?kind=receivables", "/export"
        ]:
            st, body, _ = self._req("GET", ep, headers=a_hdrs)
            self.assertEqual(st, 200, f"Export {ep} failed: {body}")
            self.assertIn("raw", body)

        # Sales list French method_label & PnL all period real start date
        _, sales, _ = self._req("GET", "/sales", headers=a_hdrs)
        self.assertEqual(sales[0]["method_label"], "Tiers payant")
        _, pnl_all, _ = self._req("GET", "/api/finance/pnl?period=all", headers=a_hdrs)
        self.assertNotEqual(pnl_all["start_date"], "1970-01-01")
        self.assertNotEqual(pnl_all["end_date"], "2999-12-31")

    def test_03_demo_mode_has_today_sales_vat_and_expenses(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        tmp.close()
        old = os.environ.get("DEMO_MODE")
        os.environ["DEMO_MODE"] = "true"
        try:
            c2 = schema.connect(tmp.name)
            seed_enterprise.seed_enterprise_data(c2)
            ph_a = c2.execute("SELECT id FROM pharmacies WHERE id=1").fetchone()["id"]
            vat_sum = c2.execute("SELECT COALESCE(SUM(vat_amount),0) FROM sales WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            exp_cnt = c2.execute("SELECT COUNT(*) FROM expenses WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            tp_bad = c2.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=? AND insurer_part>0 AND method!='tiers_payant'", (ph_a,)).fetchone()[0]
            self.assertGreater(vat_sum, 0)
            self.assertGreaterEqual(exp_cnt, 4)
            self.assertEqual(tp_bad, 0)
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
