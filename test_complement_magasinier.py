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
import seed_enterprise


class TestComplementMagasinier(unittest.TestCase):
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

    def test_01_menu_permissions_return_200_for_all_roles(self):
        # Create an accountant user in pharmacy A to test all 4 roles
        o_hdrs = self._login("titulaire", "admin123")
        self._req("POST", "/user/create", {
            "username": "compta1", "password": "Password123!", "role": "accountant", "full_name": "Claire Compta"
        }, headers=o_hdrs)

        role_creds = [
            ("titulaire", "admin123"),
            ("caissier1", "caisse123"),
            ("magasinier", "stock123"),
            ("compta1", "Password123!"),
        ]
        perm_endpoints = {
            "stock_view": ["/drugs", "/api/lots/expiring?days=90", "/api/lots/search"],
            "receive": ["/api/receive/history"],
            "count": ["/api/inventory/count_items"],
            "purchase_orders": ["/api/purchase_orders", "/api/purchase_orders/suggestions"],
            "block": ["/api/quarantine/destruction"],
            "customers": ["/api/customers"],
            "prescription_view_all": ["/prescriptions"],
            "cash_count": ["/api/cash_register/me"],
            "own_sales": ["/sales"],
            "tasks": ["/api/tasks"],
            "requests": ["/api/approvals"],
            "finance_view": ["/api/finance/pnl"],
        }

        for uname, pw in role_creds:
            hdrs = self._login(uname, pw)
            st_me, me, _ = self._req("GET", "/me", headers=hdrs)
            self.assertEqual(st_me, 200)
            perms = set(me["permissions"])
            is_all = "pharmacy_all" in perms

            for perm, eps in perm_endpoints.items():
                if is_all or perm in perms:
                    for ep in eps:
                        st, body, _ = self._req("GET", ep, headers=hdrs)
                        self.assertEqual(st, 200, f"{uname} ({me['role']}) failed on {ep}: {body}")

        # Verify stock restrictions explicitly (Point E)
        m_hdrs = self._login("magasinier", "stock123")
        for forbidden in ["/api/customers", "/prescriptions", "/sales", "/api/cash_register/me", "/api/branches", "/api/finance/pnl", "/api/audit", "/users"]:
            self.assertEqual(self._req("GET", forbidden, headers=m_hdrs)[0], 403, f"magasinier must get 403 on {forbidden}")
        st_set, sets, _ = self._req("GET", "/api/settings", headers=m_hdrs)
        self.assertEqual(st_set, 200)
        self.assertNotIn("tax_id", sets)

    def test_02_magasinier_workspace_counters_and_tasks(self):
        m_hdrs = self._login("magasinier", "stock123")
        st_ws, ws, _ = self._req("GET", "/api/employee/workspace", headers=m_hdrs)
        self.assertEqual(st_ws, 200)
        for k in ("expired_count", "expiring_30_count", "expiring_90_count", "low_stock_count", "draft_receipts_count", "pending_requests_count"):
            self.assertIn(k, ws)

        # Consistency with /api/lots/expiring
        _, exp_90, _ = self._req("GET", "/api/lots/expiring?days=90", headers=m_hdrs)
        exp_non_expired_90 = [l for l in exp_90 if 31 <= l["days_left"] <= 90]
        self.assertEqual(ws["expiring_90_count"], len(exp_non_expired_90))

        # Demo stock tasks assigned to magasinier
        _, tasks, _ = self._req("GET", "/api/tasks", headers=m_hdrs)
        titles = [t["title"] for t in tasks]
        self.assertTrue(any("expirent" in t.lower() or "péremption" in t.lower() for t in titles), titles)

    def test_03_stock_adjustment_requires_owner_approval(self):
        m_hdrs = self._login("magasinier", "stock123")
        o_hdrs = self._login("titulaire", "admin123")

        _, lots, _ = self._req("GET", "/api/lots/search", headers=m_hdrs)
        lot = next(l for l in lots if l["qty"] >= 3)
        orig_qty = lot["qty"]

        st_adj, adj_res, _ = self._req("POST", "/api/stock/adjustment_request", {
            "lot_id": lot["id"], "qty_delta": -2, "reason_code": "casse", "note": "2 boîtes cassées"
        }, headers=m_hdrs)
        self.assertEqual(st_adj, 200, adj_res)

        # Stock must NOT change before owner approval
        _, lots_after_req, _ = self._req("GET", "/api/lots/search?q=" + lot["lot_no"], headers=m_hdrs)
        same_lot = next(l for l in lots_after_req if l["id"] == lot["id"])
        self.assertEqual(same_lot["qty"], orig_qty)

        # Owner approves
        st_rev, rev_res, _ = self._req("POST", "/api/approvals/review", {
            "request_id": adj_res["request_id"], "decision": "approved", "review_note": "Validé"
        }, headers=o_hdrs)
        self.assertEqual(st_rev, 200, rev_res)

        _, lots_after_app, _ = self._req("GET", "/api/lots/search?q=" + lot["lot_no"], headers=m_hdrs)
        same_lot_2 = next(l for l in lots_after_app if l["id"] == lot["id"])
        self.assertEqual(same_lot_2["qty"], orig_qty - 2)

    def test_04_block_lot_destruction_pv_po_and_return(self):
        m_hdrs = self._login("magasinier", "stock123")
        o_hdrs = self._login("titulaire", "admin123")

        # 1. Block lot removes it from sellable stock
        _, drugs, _ = self._req("GET", "/drugs", headers=m_hdrs)
        drug = next(d for d in drugs if d["sellable"] > 0)
        _, stock_d, _ = self._req("GET", f"/stock/{drug['id']}", headers=m_hdrs)
        lot_to_block = next(l for l in stock_d["lots"] if l["status"] == "ok" and l["qty"] > 0)
        st_blk, _, _ = self._req("POST", "/api/lots/block", {
            "lot_id": lot_to_block["id"], "status": "blocked", "reason": "Rappel lot test"
        }, headers=m_hdrs)
        self.assertEqual(st_blk, 200)

        # 2. Destruction PV for blocked/expired lot -> quarantine + approval request
        st_pv, pv_res, _ = self._req("POST", "/api/quarantine/destruction", {
            "lot_ids": [lot_to_block["id"]], "notes": "Destruction lot bloqué"
        }, headers=m_hdrs)
        self.assertEqual(st_pv, 200, pv_res)
        self.assertTrue(pv_res["pv_number"].startswith("PV-DEST-"))

        # Owner sees PV in approvals
        _, approvals, _ = self._req("GET", "/api/approvals", headers=o_hdrs)
        self.assertTrue(any(a["request_type"] == "destruction_pv" and a["target_id"] == pv_res["pv_id"] for a in approvals))

        # 3. Purchase Order + Supplier Return
        st_po, po_res, _ = self._req("POST", "/api/purchase_orders/create", {
            "supplier_name": "Laborex Cameroun",
            "items": [{"drug_id": drug["id"], "qty": 10, "unit_cost": 500}]
        }, headers=m_hdrs)
        self.assertEqual(st_po, 200, po_res)
        self.assertTrue(po_res["po_no"].startswith("BC-"))

        st_ret, ret_res, _ = self._req("POST", "/api/returns_supplier/create", {
            "supplier_name": "Laborex Cameroun", "bl_number": "BL-999",
            "items": [{"drug_name": drug["name"], "qty": 1, "unit_cost": 500}]
        }, headers=m_hdrs)
        self.assertEqual(st_ret, 200, ret_res)
        st_cr, _, _ = self._req("POST", "/api/returns_supplier/credit", {
            "return_id": ret_res["return_id"], "status": "received", "credit_note_ref": "AV-999"
        }, headers=m_hdrs)
        self.assertEqual(st_cr, 200)


if __name__ == "__main__":
    unittest.main()
