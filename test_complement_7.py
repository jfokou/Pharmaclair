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


class TestComplement7(unittest.TestCase):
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

    def test_01_realistic_expenses_variable_margins_and_december_projection(self):
        hdrs = self._login("comptable_a", "compta123")

        # Octobre (custom 01/10 -> 31/10)
        _, _, oct_raw = self._req("GET", "/api/finance/pnl?period=custom&start=2026-10-01&end=2026-10-31", headers=hdrs)
        pnl_oct = json.loads(oct_raw)
        # Novembre (prev_month)
        _, _, nov_raw = self._req("GET", "/api/finance/pnl?period=prev_month", headers=hdrs)
        pnl_nov = json.loads(nov_raw)
        # Décembre (month)
        _, _, dec_raw = self._req("GET", "/api/finance/pnl?period=month", headers=hdrs)
        pnl_dec = json.loads(dec_raw)

        # Charges mensuelles entre 5M et 7M (6 750 000 FCFA)
        self.assertEqual(pnl_nov["operating_expenses"], 6750000)
        self.assertEqual(pnl_dec["operating_expenses"], 6750000)

        # Marges brutes variables entre ~28% et ~32% et différentes selon les mois
        m_oct = pnl_oct["gross_margin_pct"]
        m_nov = pnl_nov["gross_margin_pct"]
        m_dec = pnl_dec["gross_margin_pct"]
        for m in (m_oct, m_nov, m_dec):
            self.assertGreaterEqual(m, 27.0, f"Margin too low: {m}")
            self.assertLessEqual(m, 33.5, f"Margin too high: {m}")
        self.assertGreaterEqual(len({m_oct, m_nov, m_dec}), 2, f"Margins identical: {m_oct}, {m_nov}, {m_dec}")

        # Résultat net mensuel (Novembre ~5-10% du CA, Octobre positif)
        nov_net_pct = (pnl_nov["net_profit"] / pnl_nov["total_revenue"]) * 100
        self.assertGreaterEqual(nov_net_pct, 4.5, f"Nov net% too low: {nov_net_pct:.1f}%")
        self.assertLessEqual(nov_net_pct, 12.0, f"Nov net% too high: {nov_net_pct:.1f}%")
        self.assertGreater(pnl_oct["net_profit"], 0)

        # Décembre : projection fin de mois positive
        self.assertGreater(pnl_dec["projected_month_net_profit"], 0)

        # SYSCOHADA contient 664000 (Charges sociales / CNPS) et reste équilibré
        _, _, sys_csv = self._req("GET", "/api/finance/export/syscohada", headers=hdrs)
        rows = list(csv.DictReader(io.StringIO(sys_csv.lstrip("\ufeff")), delimiter=";"))
        debit = sum(int(float(r["Debit"])) for r in rows)
        credit = sum(int(float(r["Credit"])) for r in rows)
        self.assertEqual(debit, credit)
        self.assertIn("664000", {r["Compte"] for r in rows})


if __name__ == "__main__":
    unittest.main()
