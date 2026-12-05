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


class TestComplement3(unittest.TestCase):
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

    def test_01_tiers_payant_mixed_sale_receivables_and_z_report(self):
        o_hdrs = self._login("titulaire", "admin123")
        c_hdrs = self._login("caissier1", "caisse123")

        st_ins, ins_res, _ = self._req("POST", "/api/insurers/create", {
            "name": "Mutuelle Santé Démo", "default_coverage_pct": 80
        }, headers=o_hdrs)
        self.assertEqual(st_ins, 200, ins_res)
        ins_id = ins_res["insurer_id"]

        # Ensure register is open
        _, reg, _ = self._req("GET", "/api/cash_register/me", headers=c_hdrs)
        if not reg.get("session") or reg["session"]["status"] != "open":
            self._req("POST", "/api/cash_register/open", {"opening_balance": 20000}, headers=c_hdrs)

        _, drugs, _ = self._req("GET", "/drugs", headers=c_hdrs)
        free_d = next(d for d in drugs if d["sellable"] > 0 and d["prescription_regime"] == "free")
        tot = free_d["price"]
        ins_part = int(tot * 0.8)
        pat_part = tot - ins_part

        st_s, s_res, _ = self._req("POST", "/sale", {
            "idem": "TP-TEST-1",
            "items": [[free_d["id"], 1]],
            "method": "cash",
            "paid": pat_part,
            "insurer_id": ins_id,
            "insurer_part": ins_part,
            "patient_part": pat_part
        }, headers=c_hdrs)
        self.assertEqual(st_s, 200, s_res)

        _, rec, _ = self._req("GET", f"/receipt/{s_res['sale_id']}", headers=c_hdrs)
        self.assertEqual(rec["insurer_part"], ins_part)
        self.assertEqual(rec["patient_part"], pat_part)

        _, recv, _ = self._req("GET", "/api/insurers/receivables", headers=o_hdrs)
        self.assertTrue(any(r["id"] == s_res["sale_id"] and r["insurer_part"] == ins_part for r in recv))

        # Close register and verify Z report includes expected_insurance
        st_cl, z, _ = self._req("POST", "/api/cash_register/close", {
            "counted_cash": 20000 + pat_part,
            "declared_insurance": ins_part,
            "comments": "Clôture TP"
        }, headers=c_hdrs)
        self.assertEqual(st_cl, 200, z)
        self.assertEqual(z["expected_insurance"], ins_part)
        self.assertEqual(z["diff_insurance"], 0)

    def test_02_unified_expiry_status_across_endpoints(self):
        c_hdrs = self._login("caissier1", "caisse123")
        _, drugs, _ = self._req("GET", "/drugs", headers=c_hdrs)
        _, exp, _ = self._req("GET", "/api/lots/expiring?days=90", headers=c_hdrs)
        co_d = next(d for d in drugs if "Coartem" in d["name"])
        co_e = next(l for l in exp if "Coartem" in l["drug_name"])
        self.assertEqual(co_d["next_expiry_status"], co_e["status"])
        self.assertEqual(co_d["next_expiry_label"], co_e["label"])
        self.assertEqual(co_e["status"], "critical")

    def test_03_multi_drug_prescription_and_pos_load(self):
        c_hdrs = self._login("caissier1", "caisse123")
        _, custs, _ = self._req("GET", "/api/customers", headers=c_hdrs)
        _, drugs, _ = self._req("GET", "/drugs", headers=c_hdrs)
        items = [
            {"drug_id": drugs[0]["id"], "posology": "1 cp/j", "qty": 1, "refills_total": 1},
            {"drug_id": drugs[1]["id"], "posology": "1 cp x 2/j", "qty": 2, "refills_total": 1},
            {"drug_id": drugs[2]["id"], "posology": "1 cp le soir", "qty": 1, "refills_total": 1},
        ]
        st_rx, rx_res, _ = self._req("POST", "/api/prescriptions/intake", {
            "customer_id": custs[0]["id"],
            "doctor": "Dr Multi",
            "expiry_date": "2027-12-31",
            "items": items
        }, headers=c_hdrs)
        self.assertEqual(st_rx, 200, rx_res)
        self.assertEqual(rx_res["items_count"], 3)

        st_pos, pos_rxs, _ = self._req("GET", "/api/prescriptions/pos", headers=c_hdrs)
        self.assertEqual(st_pos, 200)
        found = next(p for p in pos_rxs if p["id"] == rx_res["prescription_id"])
        self.assertEqual(len(found["items"]), 3)

    def test_04_api_blocks_prescription_and_psychotropic_without_rx(self):
        o_hdrs = self._login("titulaire", "admin123")
        _, drugs, _ = self._req("GET", "/drugs", headers=o_hdrs)
        amox = next(d for d in drugs if d["prescription_regime"] == "prescription" and d["sellable"] > 0)
        diaz = next(d for d in drugs if d["prescription_regime"] == "psychotropic" and d["sellable"] > 0)

        # Must reject Amoxicilline without prescription
        st_bad1, b1, _ = self._req("POST", "/sale", {
            "idem": "NO-RX-AMOX", "items": [[amox["id"], 1]], "method": "cash", "paid": amox["price"]
        }, headers=o_hdrs)
        self.assertEqual(st_bad1, 409, b1)

        # Must reject Diazepam without register_no
        st_bad2, b2, _ = self._req("POST", "/sale", {
            "idem": "NO-RX-DIAZ", "items": [[diaz["id"], 1]], "method": "cash", "paid": diaz["price"],
            "prescription_info": {"patient_name": "Test", "doctor_name": "Dr X", "prescription_date": "2026-12-05"}
        }, headers=o_hdrs)
        self.assertEqual(st_bad2, 409, b2)

        # Valid Diazepam sale inserts into psychotropic_register
        st_ok, s_res, _ = self._req("POST", "/sale", {
            "idem": "OK-RX-DIAZ", "items": [[diaz["id"], 1]], "method": "cash", "paid": diaz["price"],
            "prescription_info": {"patient_name": "Patient P", "doctor_name": "Dr Y", "prescription_date": "2026-12-05", "register_no": "ORD-2026-88"}
        }, headers=o_hdrs)
        self.assertEqual(st_ok, 200, s_res)
        _, psy, _ = self._req("GET", "/api/psychotropics", headers=o_hdrs)
        self.assertTrue(any(p["register_no"] == "ORD-2026-88" for p in psy))

    def test_05_audit_logs_login_failed_logout_and_no_localstorage_token(self):
        # Trigger 3 failed logins + 1 success + logout
        for _ in range(3):
            self._req("POST", "/login", {"username": "magasinier", "password": "wrong"})
        m_hdrs = self._login("magasinier", "stock123")
        self._req("POST", "/logout", {}, headers=m_hdrs)

        o_hdrs = self._login("titulaire", "admin123")
        st_a, aud, _ = self._req("GET", "/api/audit", headers=o_hdrs)
        self.assertEqual(st_a, 200)
        actions = [l["action"] for l in aud["logs"]]
        self.assertIn("login", actions)
        self.assertIn("login_failed", actions)
        self.assertIn("logout", actions)
        self.assertTrue(any("échecs" in a["type"].lower() for a in aud["anomalies"]))

        # Point 6: zero localStorage token usage in HTML_PAGE
        self.assertNotIn("localStorage.getItem('token')", pharmaclair.HTML_PAGE)
        self.assertNotIn("localStorage.setItem('token'", pharmaclair.HTML_PAGE)

    def test_06_demo_mode_seeding_volume(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        tmp.close()
        old = os.environ.get("DEMO_MODE")
        os.environ["DEMO_MODE"] = "true"
        try:
            c2 = schema.connect(tmp.name)
            seed_enterprise.seed_enterprise_data(c2)
            ph_a = c2.execute("SELECT id FROM pharmacies LIMIT 1").fetchone()["id"]
            n_drugs = c2.execute("SELECT COUNT(*) FROM drugs WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            n_custs = c2.execute("SELECT COUNT(*) FROM customers WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            n_sales = c2.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            n_ins = c2.execute("SELECT COUNT(*) FROM insurers WHERE pharmacy_id=?", (ph_a,)).fetchone()[0]
            self.assertGreaterEqual(n_drugs, 75)
            self.assertGreaterEqual(n_custs, 20)
            self.assertGreaterEqual(n_sales, 30)
            self.assertGreaterEqual(n_ins, 2)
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

    def test_07_tiers_payant_server_enforces_insurer_rate_and_partial_rx(self):
        o_hdrs = self._login("titulaire", "admin123")
        c_hdrs = self._login("caissier1", "caisse123")

        # 1. Server recalculates 85% insurer rate even if client sends wrong insurer_part
        st_ins, ins_res, _ = self._req("POST", "/api/insurers/create", {
            "name": "Assurance Entreprise Démo", "default_coverage_pct": 85
        }, headers=o_hdrs)
        self.assertEqual(st_ins, 200)
        ins_id = ins_res["insurer_id"]

        _, drugs, _ = self._req("GET", "/drugs", headers=c_hdrs)
        free_d = next(d for d in drugs if d["sellable"] >= 2 and d["prescription_regime"] == "free")
        tot = free_d["price"]
        expected_ins = int(round(tot * 85 / 100.0))
        expected_pat = tot - expected_ins

        st_s, s_res, _ = self._req("POST", "/sale", {
            "idem": "TP-85-ENFORCE",
            "items": [[free_d["id"], 1]],
            "method": "cash",
            "paid": expected_pat,
            "insurer_id": ins_id,
            "insurer_part": 100,  # bogus client rate
            "patient_part": tot - 100
        }, headers=c_hdrs)
        self.assertEqual(st_s, 200, s_res)
        _, rec, _ = self._req("GET", f"/receipt/{s_res['sale_id']}", headers=c_hdrs)
        self.assertEqual(rec["insurer_part"], expected_ins)
        self.assertEqual(rec["patient_part"], expected_pat)
        # Ticket expiry formatted DD/MM/YYYY
        self.assertRegex(rec["lines"][0]["label"], r"Exp \d{2}/\d{2}/\d{4}")

        # 2. Partial prescription delivery & rejection of non-prescribed item
        _, custs, _ = self._req("GET", "/api/customers", headers=c_hdrs)
        amox = next(d for d in drugs if d["prescription_regime"] == "prescription" and d["sellable"] > 0)
        coar = next(d for d in drugs if "Coartem" in d["name"] and d["sellable"] > 0)
        st_rx, rx_res, _ = self._req("POST", "/api/prescriptions/intake", {
            "customer_id": custs[0]["id"],
            "doctor": "Dr Partial",
            "expiry_date": "2027-12-31",
            "items": [
                {"drug_id": free_d["id"], "posology": "1/j", "qty": 1},
                {"drug_id": coar["id"], "posology": "2/j", "qty": 1},
            ]
        }, headers=c_hdrs)
        self.assertEqual(st_rx, 200)
        rx_id = rx_res["prescription_id"]

        # Attempt to sell Amoxicilline (NOT in rx_id) under rx_id -> 409
        st_bad, bad_res, _ = self._req("POST", "/sale", {
            "idem": "RX-WRONG-DRUG", "items": [[amox["id"], 1]], "method": "cash", "paid": amox["price"],
            "prescription_id": rx_id
        }, headers=c_hdrs)
        self.assertEqual(st_bad, 409, bad_res)

        # Deliver only 1 of 2 items -> status becomes 'partial' (not 'completed')
        st_p1, _, _ = self._req("POST", "/sale", {
            "idem": "RX-PART-1", "items": [[free_d["id"], 1]], "method": "cash", "paid": free_d["price"],
            "prescription_id": rx_id
        }, headers=c_hdrs)
        self.assertEqual(st_p1, 200)
        _, rxs_after_1, _ = self._req("GET", "/prescriptions", headers=o_hdrs)
        rx_obj_1 = next(r for r in rxs_after_1 if r["id"] == rx_id)
        self.assertEqual(rx_obj_1["status"], "partial")

        # Audit labels in French (no raw 'insurer_create')
        _, aud, _ = self._req("GET", "/api/audit", headers=o_hdrs)
        ins_aud = next(l for l in aud["logs"] if l["action"] == "insurer_create")
        self.assertEqual(ins_aud["action_label"], "Création d'un organisme payeur")


if __name__ == "__main__":
    unittest.main()
