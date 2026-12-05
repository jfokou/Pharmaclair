import datetime
import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import pharmaclair
import pharmacy_ops
import schema
import security
import seed_enterprise


class TestComplementCashier(unittest.TestCase):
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

    def _login_cookie(self, username, password):
        st, body, ck = self._req("POST", "/login", {"username": username, "password": password})
        self.assertEqual(st, 200, f"Login failed for {username}: {body}")
        cookie_val = ck.split(";")[0]
        return cookie_val, body["csrf_token"], ck

    def test_01_expiry_date_conversion_and_leap_years(self):
        self.assertEqual(str(pharmacy_ops.parse_expiry("2026-12")), "2026-12-31")
        self.assertEqual(str(pharmacy_ops.parse_expiry("2027-02")), "2027-02-28")
        self.assertEqual(str(pharmacy_ops.parse_expiry("2028-02")), "2028-02-29")
        info = pharmacy_ops.compute_expiry_info("2026-12", ref_date=datetime.date(2026, 12, 5))
        self.assertEqual(info["expiry_date"], "2026-12-31")
        self.assertEqual(info["days_left"], 26)
        self.assertEqual(info["status_code"], "critical")

    def test_02_httponly_cookie_csrf_and_inactivity(self):
        cookie_val, csrf, full_ck = self._login_cookie("caissier1", "caisse123")
        self.assertIn("HttpOnly", full_ck)
        self.assertIn("SameSite=Strict", full_ck)
        self.assertTrue(cookie_val.startswith("pc_session="))

        # POST with cookie but without X-CSRF-Token must be rejected (403)
        st_nocsrf, body_nocsrf, _ = self._req(
            "POST", "/api/cash_register/open", {"opening_balance": 20000},
            headers={"Cookie": cookie_val}
        )
        self.assertEqual(st_nocsrf, 403, body_nocsrf)

        # POST with cookie AND X-CSRF-Token succeeds
        st_ok, body_ok, _ = self._req(
            "POST", "/api/cash_register/open", {"opening_balance": 20000},
            headers={"Cookie": cookie_val, "X-CSRF-Token": csrf}
        )
        self.assertEqual(st_ok, 200, body_ok)

        # Inactivity > 30 mins for cashier invalidates session
        tok = cookie_val.split("=", 1)[1]
        old_ts = (datetime.datetime.utcnow() - datetime.timedelta(minutes=35)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.conn.execute("UPDATE sessions SET last_activity=? WHERE token=?", (old_ts, tok))
        self.conn.commit()
        st_exp, body_exp, _ = self._req("GET", "/me", headers={"Cookie": cookie_val})
        self.assertEqual(st_exp, 403, body_exp)
        self.assertIn("inactivité", body_exp.get("error", "").lower())

    def test_03_blind_cash_register_and_overdue_block(self):
        cookie_val, csrf, _ = self._login_cookie("caissier1", "caisse123")
        hdrs = {"Cookie": cookie_val, "X-CSRF-Token": csrf}

        # Ensure register is open
        st_me, reg, _ = self._req("GET", "/api/cash_register/me", headers=hdrs)
        self.assertEqual(st_me, 200)
        if not reg.get("session") or reg["session"]["status"] != "open":
            st_op, _, _ = self._req("POST", "/api/cash_register/open", {"opening_balance": 50000}, headers=hdrs)
            self.assertEqual(st_op, 200)
            _, reg, _ = self._req("GET", "/api/cash_register/me", headers=hdrs)

        # Blind mode hides expected_cash and cash_sales from cashier
        self.assertTrue(reg["blind_mode"])
        self.assertNotIn("expected_cash", reg)
        self.assertNotIn("cash_sales", reg)

        # Closing with discrepancy > 1000 without comment must fail (409)
        st_err, body_err, _ = self._req("POST", "/api/cash_register/close", {
            "counted_cash": 1000,
            "billetage": {"1000": 1},
            "comments": ""
        }, headers=hdrs)
        self.assertEqual(st_err, 409, body_err)

        # Closing with comment succeeds and returns Z report
        st_ok, z_rep, _ = self._req("POST", "/api/cash_register/close", {
            "counted_cash": 50000,
            "billetage": {"10000": 5},
            "declared_om": 0,
            "declared_momo": 0,
            "comments": "Comptage vérifié"
        }, headers=hdrs)
        self.assertEqual(st_ok, 200, z_rep)
        self.assertIn("expected_cash", z_rep)
        self.assertIn("diff_cash", z_rep)

        # Re-open register and backdate opened_at to yesterday -> must block sales
        st_op2, op2, _ = self._req("POST", "/api/cash_register/open", {"opening_balance": 30000}, headers=hdrs)
        self.assertEqual(st_op2, 200)
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat() + "T08:00:00Z"
        self.conn.execute("UPDATE cash_sessions SET opened_at=? WHERE id=?", (yesterday, op2["session_id"]))
        self.conn.commit()

        _, drugs, _ = self._req("GET", "/drugs", headers=hdrs)
        sellable_drug = next(d for d in drugs if d["sellable"] > 0 and d.get("prescription_regime", "free") == "free")
        st_sale, sale_err, _ = self._req("POST", "/sale", {
            "idem": "TEST-OVERDUE-1",
            "items": [{"drug_id": sellable_drug["id"], "qty": 1}],
            "method": "cash",
            "paid": sellable_drug["price"]
        }, headers=hdrs)
        self.assertEqual(st_sale, 409, sale_err)
        self.assertIn("clôturée", sale_err.get("error", "").lower())

        # Clean up: close overdue register so other tests aren't affected
        self._req("POST", "/api/cash_register/close", {
            "counted_cash": 30000, "billetage": {"10000": 3}, "comments": "Clôture retard"
        }, headers=hdrs)

    def test_04_blind_physical_inventory(self):
        c_ck, c_csrf, _ = self._login_cookie("caissier1", "caisse123")
        o_ck, _, _ = self._login_cookie("titulaire", "admin123")

        st_c, items_c, _ = self._req("GET", "/api/inventory/count_items", headers={"Cookie": c_ck})
        self.assertEqual(st_c, 200)
        self.assertTrue(len(items_c) > 0)
        self.assertNotIn("system_qty", items_c[0])

        st_o, items_o, _ = self._req("GET", "/api/inventory/count_items", headers={"Cookie": o_ck})
        self.assertEqual(st_o, 200)
        self.assertIn("system_qty", items_o[0])

        lot_id = items_c[0]["id"]
        st_sub, sub_res, _ = self._req("POST", "/api/inventory/count_batch", {
            "items": [{"lot_id": lot_id, "counted_qty": 0, "note": "Test écart aveugle"}]
        }, headers={"Cookie": c_ck, "X-CSRF-Token": c_csrf})
        self.assertEqual(st_sub, 200, sub_res)
        self.assertEqual(sub_res["submitted"], 1)

    def test_05_role_endpoint_permission_matrix(self):
        c_ck, c_csrf, _ = self._login_cookie("caissier1", "caisse123")
        o_ck, _, _ = self._login_cookie("titulaire", "admin123")
        sa_ck, _, _ = self._login_cookie("superadmin", "admin123")

        # Cashier restrictions
        self.assertEqual(self._req("GET", "/api/branches", headers={"Cookie": c_ck})[0], 403)
        self.assertEqual(self._req("GET", "/prescriptions", headers={"Cookie": c_ck})[0], 403)
        self.assertEqual(self._req("GET", "/api/receive/history", headers={"Cookie": c_ck})[0], 403)
        st_set, set_c, _ = self._req("GET", "/api/settings", headers={"Cookie": c_ck})
        self.assertEqual(st_set, 200)
        self.assertNotIn("tax_id", set_c)

        # Cashier prescription intake works
        _, custs, _ = self._req("GET", "/api/customers", headers={"Cookie": c_ck})
        _, drugs, _ = self._req("GET", "/drugs", headers={"Cookie": c_ck})
        st_rx, rx_res, _ = self._req("POST", "/api/prescriptions/intake", {
            "customer_id": custs[0]["id"],
            "doctor": "Dr Test",
            "drug_id": drugs[0]["id"],
            "posology": "1 cp/j",
            "refills_total": 1,
            "expiry_date": "2027-12-31"
        }, headers={"Cookie": c_ck, "X-CSRF-Token": c_csrf})
        self.assertEqual(st_rx, 200, rx_res)

        # Owner allowed on restricted routes
        self.assertEqual(self._req("GET", "/api/branches", headers={"Cookie": o_ck})[0], 200)
        self.assertEqual(self._req("GET", "/prescriptions", headers={"Cookie": o_ck})[0], 200)
        st_oset, set_o, _ = self._req("GET", "/api/settings", headers={"Cookie": o_ck})
        self.assertEqual(st_oset, 200)
        self.assertIn("tax_id", set_o)

        # Superadmin allowed on platform, denied on pharmacy operational data
        self.assertEqual(self._req("GET", "/api/platform/dashboard", headers={"Cookie": sa_ck})[0], 200)
        self.assertEqual(self._req("GET", "/drugs", headers={"Cookie": sa_ck})[0], 403)


if __name__ == "__main__":
    unittest.main()
