"""
Tests automatisés pour la PHASE P0 (P0.1 à P0.7) :
- P0.1 : Calcul unifié des jours avant péremption (fin du mois, Africa/Douala)
- P0.2 / P0.3 : Panier, validation stock max, monnaie à rendre et montant insuffisant
- P0.4 : Contrôle d'ordonnance obligatoire & ordonnancier des psychotropes
- P0.5 : Blocage des lots périmés et passage au lot suivant
- P0.6 : Politique de mot de passe en production (DEMO_MODE=false)
- P0.7 : Séparation des tâches antifraude (caissier bloqué en réception par défaut)
"""
import unittest
import os
import datetime as dt
import schema
import security
import pharmacy_ops
import seed_enterprise

class TestPhaseP0Critical(unittest.TestCase):
    def setUp(self):
        os.environ["DEMO_MODE"] = "true"
        self.conn = schema.connect(":memory:")
        seed_enterprise.seed_enterprise_data(self.conn)
        self.owner = dict(self.conn.execute("SELECT * FROM users WHERE username='titulaire'").fetchone())
        self.cashier = dict(self.conn.execute("SELECT * FROM users WHERE username='caissier1'").fetchone())
        self.stock = dict(self.conn.execute("SELECT * FROM users WHERE username='magasinier'").fetchone())
        self.owner_b = dict(self.conn.execute("SELECT * FROM users WHERE username='titulaire_b'").fetchone())

    def tearDown(self):
        self.conn.close()

    def test_p0_1_expiry_calculation_and_consistency(self):
        """Au 05/12/2026, le lot Coartem 2026-12 doit afficher 26 jours, statut Critique, et être cohérent partout."""
        ref_date = dt.date(2026, 12, 5)
        info = pharmacy_ops.compute_expiry_info("2026-12", ref_date=ref_date)
        self.assertEqual(info["expiry_date"], "2026-12-31")
        self.assertEqual(info["days_left"], 26)
        self.assertEqual(info["status_code"], "critical")
        self.assertEqual(info["status_label"], "Critique")

        # Vérifier sur les filtres 30, 90, 180 et Dashboard
        exp30 = pharmacy_ops.list_expiring_lots(self.conn, self.owner, "30")
        exp90 = pharmacy_ops.list_expiring_lots(self.conn, self.owner, "90")
        exp180 = pharmacy_ops.list_expiring_lots(self.conn, self.owner, "180")
        self.assertTrue(any(l["lot_no"] == "LT-A03" for l in exp30))
        self.assertTrue(any(l["lot_no"] == "LT-A03" for l in exp90))
        self.assertTrue(any(l["lot_no"] == "LT-A03" for l in exp180))

        dash = pharmacy_ops.owner_dashboard_stats(self.conn, self.owner)
        self.assertEqual(dash["expiring_count"], len(exp90))
        self.assertGreaterEqual(dash["expiring_count"], 1)

    def test_p0_2_p0_3_change_and_insufficient_cash(self):
        """Monnaie à rendre pour 10 000 FCFA sur 6 000 FCFA = 4 000 FCFA ; rejet si montant insuffisant."""
        par = self.conn.execute("SELECT id, price FROM drugs WHERE pharmacy_id=? AND ref='PAR-500'", (self.owner["pharmacy_id"],)).fetchone()
        # 12 * 500 = 6 000 FCFA
        with self.assertRaises(security.Conflict):
            pharmacy_ops.sell(self.conn, self.cashier, "P03-INSUFF", [[par["id"], 12]], "cash", 5000)

        sid = pharmacy_ops.sell(self.conn, self.cashier, "P03-OK", [[par["id"], 12]], "cash", 10000)
        rcpt = pharmacy_ops.receipt(self.conn, self.cashier, sid)
        self.assertEqual(rcpt["total"], 6000)
        self.assertEqual(rcpt["paid"], 10000)
        self.assertEqual(rcpt["change"], 4000)

    def test_p0_4_prescription_and_psychotropic_control(self):
        """Amoxicilline exige une ordonnance ; Diazépam exige en plus un N° d'ordonnancier."""
        amo = self.conn.execute("SELECT id, price FROM drugs WHERE pharmacy_id=? AND ref='AMO-500'", (self.owner["pharmacy_id"],)).fetchone()
        dia = self.conn.execute("SELECT id, price FROM drugs WHERE pharmacy_id=? AND ref='DIA-010'", (self.owner["pharmacy_id"],)).fetchone()

        # Sans ordonnance -> bloqué
        with self.assertRaises(security.Conflict):
            pharmacy_ops.sell(self.conn, self.cashier, "P04-AMO-FAIL", [[amo["id"], 1]], "cash", amo["price"])

        # Avec ordonnance -> autorisé
        sid = pharmacy_ops.sell(
            self.conn, self.cashier, "P04-AMO-OK", [[amo["id"], 1]], "cash", amo["price"],
            prescription_info={"patient_name": "M. Tamo", "doctor_name": "Dr. Ndi", "prescription_date": "2026-12-05"}
        )
        self.assertGreater(sid, 0)

        # Psychotrope sans n° d'ordonnancier -> bloqué
        with self.assertRaises(security.Conflict):
            pharmacy_ops.sell(
                self.conn, self.cashier, "P04-DIA-FAIL", [[dia["id"], 1]], "cash", dia["price"],
                prescription_info={"patient_name": "M. Tamo", "doctor_name": "Dr. Ndi", "prescription_date": "2026-12-05"}
            )

        # Psychotrope avec n° d'ordonnancier -> inscrit dans psychotropic_register
        sid_d = pharmacy_ops.sell(
            self.conn, self.cashier, "P04-DIA-OK", [[dia["id"], 1]], "cash", dia["price"],
            prescription_info={"patient_name": "M. Tamo", "doctor_name": "Dr. Ndi", "prescription_date": "2026-12-05", "register_no": "ORD-2026-001"}
        )
        self.assertGreater(sid_d, 0)
        reg = pharmacy_ops.list_psychotropic_register(self.conn, self.owner)
        self.assertTrue(any(r["register_no"] == "ORD-2026-001" for r in reg))

    def test_p0_5_expired_lot_blocked_and_fallback_to_next(self):
        """Un lot périmé ne peut jamais être vendu et la vente passe automatiquement au lot suivant valide."""
        ph = self.owner["pharmacy_id"]
        par = self.conn.execute("SELECT id, price FROM drugs WHERE pharmacy_id=? AND ref='PAR-500'", (ph,)).fetchone()
        # Ajouter un lot déjà périmé
        exp_lot_id = self.conn.execute("INSERT INTO lots(pharmacy_id, drug_id, lot_no, expiry, expiry_date, qty, status) VALUES(?, ?, 'LT-EXPIRED', '2025-01', '2025-01-31', 50, 'ok')", (ph, par["id"])).lastrowid
        sid = pharmacy_ops.sell(self.conn, self.cashier, "P05-SKIP-EXP", [[par["id"], 1]], "cash", par["price"])
        line = self.conn.execute("SELECT lot_id FROM sale_lines WHERE sale_id=?", (sid,)).fetchone()
        self.assertNotEqual(line["lot_id"], exp_lot_id)

    def test_p0_6_password_policy_in_production(self):
        """En production (DEMO_MODE=false), les mots de passe faibles sont refusés."""
        os.environ["DEMO_MODE"] = "false"
        try:
            with self.assertRaises(security.Conflict):
                pharmacy_ops.create_user(self.conn, self.owner, "newuser1", "admin123", "cashier")
            with self.assertRaises(security.Conflict):
                pharmacy_ops.create_user(self.conn, self.owner, "newuser2", "abc", "cashier")
            pharmacy_ops.create_user(self.conn, self.owner, "newuser3", "Ph@rma2026!Secure", "cashier")
        finally:
            os.environ["DEMO_MODE"] = "true"

    def test_p0_7_separation_of_duties_cashier_receive_blocked_by_default(self):
        """Par défaut, un caissier ne peut pas réceptionner une livraison ; le magasinier si ; le titulaire peut autoriser."""
        par = self.conn.execute("SELECT id FROM drugs WHERE pharmacy_id=? AND ref='PAR-500'", (self.owner["pharmacy_id"],)).fetchone()
        payload = {
            "supplier_name": "Laborex Cameroun",
            "bl_number": "BL-SEP-01",
            "items": [{"drug_id": par["id"], "lot_no": "LT-SEP-1", "expiry": "2028-06", "qty": 10}]
        }
        # Caissier bloqué par défaut
        with self.assertRaises(security.Denied):
            pharmacy_ops.receive_supplier_delivery(self.conn, self.cashier, payload)

        # Magasinier autorisé
        res_stk = pharmacy_ops.receive_supplier_delivery(self.conn, self.stock, payload)
        self.assertEqual(res_stk["status"], "accepted")

        # Titulaire active l'exception dans Paramètres -> audité et caissier autorisé
        pharmacy_ops.update_pharmacy_settings(self.conn, self.owner, {"allow_cashier_receive": 1})
        payload["bl_number"] = "BL-SEP-02"
        payload["items"][0]["lot_no"] = "LT-SEP-2"
        res_cash = pharmacy_ops.receive_supplier_delivery(self.conn, self.cashier, payload)
        self.assertEqual(res_cash["status"], "accepted")

if __name__ == "__main__":
    unittest.main()
