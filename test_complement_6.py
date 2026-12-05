import csv
import datetime as dt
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


class TestComplement6(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        cls.tmp.close()
        cls.conn = schema.connect(cls.tmp.name)
        seed_enterprise.seed_enterprise_data(cls.conn)
        seed_enterprise.seed_demo_catalog(cls.conn)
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
        raw = resp.read().decode("utf-8")
        return resp.status, resp.getheaders(), raw

    def _login(self, username, password):
        st, hdrs, raw = self._req("POST", "/login", {"username": username, "password": password})
        self.assertEqual(st, 200, raw)
        cookies = [v.split(";")[0] for k, v in hdrs if k.lower() == "set-cookie"]
        data = json.loads(raw)
        return {"Cookie": "; ".join(cookies), "X-CSRF-Token": data.get("csrf_token", "")}

    def test_01_monthly_expenses_recurrence_prorata_and_syscohada(self):
        hdrs = self._login("comptable_a", "compta123")

        # Novembre : 6 750 000 FCFA (mois entier)
        st, _, raw = self._req("GET", "/api/finance/pnl?period=prev_month", headers=hdrs)
        self.assertEqual(st, 200)
        pnl_nov = json.loads(raw)
        self.assertEqual(pnl_nov["operating_expenses"], 6750000)
        self.assertEqual(pnl_nov["expense_rule_label"], "Charges du mois imputées en totalité")

        # Tout l'historique (octobre, novembre, décembre = 3 mois entiers)
        st, _, raw = self._req("GET", "/api/finance/pnl?period=all", headers=hdrs)
        self.assertEqual(st, 200)
        pnl_all = json.loads(raw)
        self.assertEqual(pnl_all["operating_expenses"], 3 * 6750000)

        # Ajouter une charge ponctuelle en novembre + une charge Gardiennage
        st, _, raw = self._req("POST", "/api/expenses/create", {
            "category": "Gardiennage",
            "description": "Gardiennage novembre",
            "frequency": "ponctuelle",
            "start_date": "2026-11-15",
            "amount": 50000
        }, headers=hdrs)
        self.assertEqual(st, 200, raw)
        eid = json.loads(raw)["expense_id"]

        # Novembre inclut la ponctuelle une seule fois
        _, _, raw = self._req("GET", "/api/finance/pnl?period=prev_month", headers=hdrs)
        self.assertEqual(json.loads(raw)["operating_expenses"], 6750000 + 50000)

        # Décembre (ce mois) n'inclut pas la ponctuelle de novembre
        _, _, raw = self._req("GET", "/api/finance/pnl?period=month", headers=hdrs)
        self.assertEqual(json.loads(raw)["operating_expenses"], 6750000)

        # Période personnalisée 01/11 -> 15/11 (15/30 jours) => prorata 3 375 000 + ponctuelle 50 000
        _, _, raw = self._req("GET", "/api/finance/pnl?period=custom&start=2026-11-01&end=2026-11-15", headers=hdrs)
        pnl_cust = json.loads(raw)
        self.assertEqual(pnl_cust["operating_expenses"], 3375000 + 50000)
        self.assertEqual(pnl_cust["expense_rule_label"], "Charges mensuelles calculées au prorata des jours")

        # Export SYSCOHADA : équilibré, une écriture/mois pour les mensuelles, et Gardiennage=637000
        st, _, sys_csv = self._req("GET", "/api/finance/export/syscohada", headers=hdrs)
        self.assertEqual(st, 200)
        rows = list(csv.DictReader(io.StringIO(sys_csv.lstrip("\ufeff")), delimiter=";"))
        debit = sum(int(float(r["Debit"])) for r in rows)
        credit = sum(int(float(r["Credit"])) for r in rows)
        self.assertEqual(debit, credit)
        accounts = {r["Compte"] for r in rows}
        self.assertIn("637000", accounts)
        self.assertNotIn("628100", accounts)
        loyer_rows = [r for r in rows if r["Compte"] == "622200" and int(float(r["Debit"])) > 0]
        self.assertGreaterEqual(len(loyer_rows), 3)

        # Nettoyage charge ponctuelle
        self._req("POST", "/api/expenses/delete", {"expense_id": eid}, headers=hdrs)

        # Vérifier défauts SYSCOHADA dans /api/settings
        own_hdrs = self._login("titulaire", "admin123")
        st, _, s_raw = self._req("GET", "/api/settings", headers=own_hdrs)
        self.assertEqual(st, 200)
        s_data = json.loads(s_raw)
        self.assertEqual(s_data["syscohada_defaults"]["Gardiennage"], "637000")
        self.assertEqual(s_data["syscohada_defaults"]["Internet"], "628800")

    def test_02_equivalent_period_comparison_and_owner_payment_methods(self):
        hdrs = self._login("comptable_a", "compta123")
        _, _, dash_raw = self._req("GET", "/api/finance/dashboard", headers=hdrs)
        dash = json.loads(dash_raw)
        _, _, equiv_raw = self._req(
            "GET",
            f"/api/finance/pnl?period=custom&start={dash['prev_period_start']}&end={dash['prev_period_end']}",
            headers=hdrs
        )
        equiv_pnl = json.loads(equiv_raw)
        self.assertEqual(dash["prev_month_revenue"], equiv_pnl["total_revenue"])

        own_hdrs = self._login("titulaire", "admin123")
        st, _, stats_raw = self._req("GET", "/owner/stats", headers=own_hdrs)
        self.assertEqual(st, 200)
        stats = json.loads(stats_raw)
        self.assertIn("month_revenue", stats)
        self.assertIn("prev_month_equiv_revenue", stats)
        self.assertGreater(stats["payment_methods"].get("mtn_momo", 0), 0)

    def test_03_demo_stock_coherence_tax_mix_tp_and_closings(self):
        # Aucun lot négatif
        neg_cnt = self.conn.execute("SELECT COUNT(*) FROM lots WHERE pharmacy_id=1 AND qty < 0").fetchone()[0]
        self.assertEqual(neg_cnt, 0)

        # Réceptions >= 15
        rec_cnt = self.conn.execute("SELECT COUNT(*) FROM goods_receipts WHERE pharmacy_id=1").fetchone()[0]
        self.assertGreaterEqual(rec_cnt, 15)

        # Part taxable entre 15% et 25%
        hdrs = self._login("comptable_a", "compta123")
        _, _, pnl_raw = self._req("GET", "/api/finance/pnl?period=all", headers=hdrs)
        pnl = json.loads(pnl_raw)
        tax_ratio = pnl["taxable_revenue"] / pnl["total_revenue"]
        self.assertGreaterEqual(tax_ratio, 0.15, f"Tax ratio too low: {tax_ratio:.3f}")
        self.assertLessEqual(tax_ratio, 0.25, f"Tax ratio too high: {tax_ratio:.3f}")

        # Part tiers payant ~12%
        tot_sales = self.conn.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=1").fetchone()[0]
        tp_sales = self.conn.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=1 AND method='tiers_payant'").fetchone()[0]
        tp_ratio = tp_sales / tot_sales
        self.assertGreaterEqual(tp_ratio, 0.09, f"TP ratio too low: {tp_ratio:.3f}")
        self.assertLessEqual(tp_ratio, 0.16, f"TP ratio too high: {tp_ratio:.3f}")

        # Clôtures des 14 derniers jours cohérentes avec les ventes du jour
        st, _, cl_raw = self._req("GET", "/api/cash_closings", headers=hdrs)
        self.assertEqual(st, 200)
        closed = [c for c in json.loads(cl_raw) if c["status"] == "closed"]
        self.assertGreaterEqual(len(closed), 14)
        for cl in closed[:14]:
            day_iso = cl["closed_at"][:10]
            day_sales = self.conn.execute(
                "SELECT method, total, insurer_part, patient_part FROM sales WHERE pharmacy_id=1 AND substr(ts,1,10)=?",
                (day_iso,)
            ).fetchall()
            exp_cash_sales = sum(
                (s["patient_part"] if s["method"] == "tiers_payant" else s["total"])
                for s in day_sales if s["method"] in ("cash", "tiers_payant")
            )
            exp_om = sum(s["total"] for s in day_sales if s["method"] in ("om", "orange_money"))
            exp_momo = sum(s["total"] for s in day_sales if s["method"] == "mtn_momo")
            exp_card = sum(s["total"] for s in day_sales if s["method"] == "card")
            exp_ins = sum(s["insurer_part"] or 0 for s in day_sales)
            self.assertEqual(cl["expected_cash"], cl["opening_balance"] + exp_cash_sales)
            self.assertEqual(cl["declared_om"], exp_om)
            self.assertEqual(cl["declared_momo"], exp_momo)
            self.assertEqual(cl["declared_card"], exp_card)
            self.assertEqual(cl["declared_insurance"], exp_ins)


if __name__ == "__main__":
    unittest.main()
