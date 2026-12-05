"""
PharmaClair — Données de Démonstration Synthétiques Multi-Tenant.
Crée : 1 Super Admin Plateforme, 1 Commercial CRM, 1 Support,
et 3 Pharmacies complètement isolées (Pharmacie A avec succursales, Pharmacie B, Pharmacie C).
"""
import secrets
import datetime as dt
from schema import DB_LOCK, TZ, now
from security import hpw

def seed_enterprise_data(c):
    with DB_LOCK:
        # 1. Plans d'abonnement SaaS configurables
        if not c.execute("SELECT id FROM subscription_plans LIMIT 1").fetchone():
            c.execute("INSERT INTO subscription_plans(code, name, monthly_price, quarterly_price, annual_price, max_branches, max_users) VALUES(?,?,?,?,?,?,?)",
                      ("essential", "Essential", 25000, 68000, 250000, 1, 5))
            c.execute("INSERT INTO subscription_plans(code, name, monthly_price, quarterly_price, annual_price, max_branches, max_users) VALUES(?,?,?,?,?,?,?)",
                      ("professional", "Professional", 35000, 95000, 350000, 3, 15))
            c.execute("INSERT INTO subscription_plans(code, name, monthly_price, quarterly_price, annual_price, max_branches, max_users) VALUES(?,?,?,?,?,?,?)",
                      ("enterprise", "Enterprise Groupe", 65000, 175000, 650000, 20, 100))

        # 2. Comptes Plateforme (Strictement sans pharmacy_id)
        platform_accounts = [
            ("superadmin", "admin123", "superadmin", "Fondateur PharmaClair"),
            ("commercial1", "rep123", "sales_rep", "Jean-Marc Commercial"),
            ("support1", "sup123", "support", "Support Technique N1")
        ]
        for uname, pw, role, fname in platform_accounts:
            if not c.execute("SELECT id FROM users WHERE username=?", (uname,)).fetchone():
                salt = secrets.token_hex(8)
                uid = c.execute("INSERT INTO users(pharmacy_id, branch_id, username, full_name, salt, pw, role) VALUES(NULL,NULL,?,?,?,?,?)",
                                (uname, fname, salt, hpw(pw, salt), role)).lastrowid
                if role == "sales_rep":
                    c.execute("INSERT INTO sales_reps(user_id, full_name, territory, phone) VALUES(?,?,?,?)",
                              (uid, fname, "Littoral & Centre", "+237 690 00 00 01"))
            else:
                # S'assurer que superadmin n'a aucun pharmacy_id hérité
                if role == "superadmin":
                    c.execute("UPDATE users SET pharmacy_id=NULL, branch_id=NULL, role='superadmin' WHERE username=?", (uname,))

        # 3. Pharmacies Isolées (A, B, C)
        exp_active = (dt.datetime.now(TZ).date() + dt.timedelta(days=30)).isoformat()
        exp_trial = (dt.datetime.now(TZ).date() + dt.timedelta(days=14)).isoformat()
        exp_overdue = (dt.datetime.now(TZ).date() - dt.timedelta(days=5)).isoformat()

        # Pharmacie A (Groupe)
        ph_a = c.execute("SELECT id FROM pharmacies WHERE id=1").fetchone()
        if not ph_a:
            ph_a_id = c.execute("""
                INSERT INTO pharmacies(id, name, org_type, address, city, phone, email, tax_id, rccm, footer, subscription_plan_id, subscription_status, subscription_expires_at, created_at)
                VALUES(1, 'Grande Pharmacie du Centre (A)', 'group', 'Avenue de la Liberté, Akwa', 'Douala', '+237 233 42 00 00', 'contact@centre-pharma.cm', 'M051812345678X', 'RC/DLA/2018/B/142', 'Merci pour votre confiance', 2, 'active', ?, ?)
            """, (exp_active, now())).lastrowid
        else:
            ph_a_id = ph_a["id"]
            c.execute("UPDATE pharmacies SET subscription_status='active', subscription_plan_id=2 WHERE id=1 AND (subscription_status IS NULL OR subscription_status='')")

        if not c.execute("SELECT id FROM branches WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
            b_a1 = c.execute("INSERT INTO branches(pharmacy_id, name, city, address, is_main) VALUES(?, 'Succursale Akwa (Siège)', 'Douala', 'Avenue de la Liberté', 1)", (ph_a_id,)).lastrowid
            b_a2 = c.execute("INSERT INTO branches(pharmacy_id, name, city, address, is_main) VALUES(?, 'Succursale Bonapriso', 'Douala', 'Rue des Palmiers', 0)", (ph_a_id,)).lastrowid
        else:
            b_a1 = c.execute("SELECT id FROM branches WHERE pharmacy_id=? ORDER BY id LIMIT 1", (ph_a_id,)).fetchone()["id"]

        # Pharmacie B (Indépendante)
        ph_b = c.execute("SELECT id FROM pharmacies WHERE name LIKE '%Pharmacie de la Paix%'").fetchone()
        if not ph_b:
            ph_b_id = c.execute("""
                INSERT INTO pharmacies(name, org_type, address, city, phone, email, tax_id, rccm, subscription_plan_id, subscription_status, subscription_expires_at, created_at)
                VALUES('Pharmacie de la Paix (B)', 'independent', 'Quartier Bastos', 'Yaoundé', '+237 222 20 11 00', 'paix@pharma.cm', 'M092098765432Y', 'RC/YAO/2020/B/88', 1, 'active', ?, ?)
            """, (exp_active, now())).lastrowid
            b_b1 = c.execute("INSERT INTO branches(pharmacy_id, name, city, address, is_main) VALUES(?, 'Officine Principale Bastos', 'Yaoundé', 'Quartier Bastos', 1)", (ph_b_id,)).lastrowid
        else:
            ph_b_id = ph_b["id"]
            b_b1 = c.execute("SELECT id FROM branches WHERE pharmacy_id=? LIMIT 1", (ph_b_id,)).fetchone()["id"]

        # Pharmacie C (En essai ou retard)
        ph_c = c.execute("SELECT id FROM pharmacies WHERE name LIKE '%Pharmacie Espoir%'").fetchone()
        if not ph_c:
            ph_c_id = c.execute("""
                INSERT INTO pharmacies(name, org_type, address, city, phone, email, tax_id, subscription_plan_id, subscription_status, subscription_expires_at, created_at)
                VALUES('Pharmacie Espoir (C)', 'independent', 'Avenue Principale', 'Bafoussam', '+237 677 11 22 33', 'espoir@pharma.cm', 'M012255443322Z', 2, 'overdue', ?, ?)
            """, (exp_overdue, now())).lastrowid
            b_c1 = c.execute("INSERT INTO branches(pharmacy_id, name, city, address, is_main) VALUES(?, 'Officine Bafoussam', 'Bafoussam', 'Avenue Principale', 1)", (ph_c_id,)).lastrowid
        else:
            ph_c_id = ph_c["id"]
            b_c1 = c.execute("SELECT id FROM branches WHERE pharmacy_id=? LIMIT 1", (ph_c_id,)).fetchone()["id"]

        # Utilisateurs de Pharmacie A, B et C
        ph_users = [
            (ph_a_id, b_a1, "titulaire", "admin123", "owner", "Dr. Alain Fokou", 1, 1),
            (ph_a_id, b_a1, "caissier1", "caisse123", "cashier", "Sarah Caisse", 0, 1),
            (ph_a_id, b_a1, "magasinier", "stock123", "stock", "Marc Stock", 1, 0),
            (ph_a_id, b_a1, "comptable_a", "compta123", "accountant", "Pauline Compta", 0, 0),
            (ph_b_id, b_b1, "titulaire_b", "admin123", "owner", "Dr. Beatrice Ndi", 1, 1),
            (ph_b_id, b_b1, "caissier_b", "caisse123", "cashier", "Eric Caisse B", 0, 1),
            (ph_c_id, b_c1, "titulaire_c", "admin123", "owner", "Dr. Kamga C", 1, 1)
        ]
        for ph_id, br_id, uname, pw, role, fname, cb, cc in ph_users:
            if not c.execute("SELECT id FROM users WHERE username=?", (uname,)).fetchone():
                salt = secrets.token_hex(8)
                c.execute("""
                    INSERT INTO users(pharmacy_id, branch_id, username, full_name, salt, pw, role, can_block, can_cash)
                    VALUES(?,?,?,?,?,?,?,?,?)
                """, (ph_id, br_id, uname, fname, salt, hpw(pw, salt), role, cb, cc))

        # Médicaments isolés pour Pharmacie A et Pharmacie B
        from pharmacy_ops import parse_expiry
        today = dt.datetime.now(TZ).date()
        if not c.execute("SELECT id FROM drugs WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
            d1 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime, vat_regime, purchase_price, approved_price) VALUES(?, 'Paracétamol 500mg', 'Paracétamol', '500mg', 'Comprimé', 'Boîte de 16', 500, 'PAR-500', '6940001', 'free', 'exempt', 320, 500)",(ph_a_id,)).lastrowid
            d2 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime, vat_regime, purchase_price, approved_price) VALUES(?, 'Amoxicilline 500mg', 'Amoxicilline', '500mg', 'Gélule', 'Boîte de 12', 2500, 'AMO-500', '6940002', 'prescription', 'exempt', 1750, 2500)",(ph_a_id,)).lastrowid
            d3 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime, vat_regime, purchase_price, approved_price) VALUES(?, 'Coartem 20/120mg', 'Artéméther+Luméfantrine', '20/120mg', 'Comprimé', 'Plaquette 24', 3500, 'COA-ACT', '6940003', 'prescription', 'exempt', 2400, 3500)",(ph_a_id,)).lastrowid
            d4 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime, vat_regime, purchase_price, approved_price) VALUES(?, 'Diazépam 10mg', 'Diazépam', '10mg', 'Comprimé', 'Boîte de 30', 1800, 'DIA-010', '6940004', 'psychotropic', 'exempt', 1100, 1800)",(ph_a_id,)).lastrowid
            c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-A01', '2027-08', ?, 120, 320)", (ph_a_id, b_a1, d1, parse_expiry("2027-08").isoformat()))
            c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-A02', '2027-04', ?, 60, 1750)", (ph_a_id, b_a1, d2, parse_expiry("2027-04").isoformat()))
            c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-A03', '2026-12', ?, 45, 2400)", (ph_a_id, b_a1, d3, parse_expiry("2026-12").isoformat()))
            c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-A04', '2027-06', ?, 30, 1100)", (ph_a_id, b_a1, d4, parse_expiry("2027-06").isoformat()))
        else:
            # Mise à jour des régimes d'ordonnance sur une base déjà existante
            c.execute("UPDATE drugs SET prescription_regime='prescription' WHERE pharmacy_id=? AND (name LIKE '%Amoxicilline%' OR name LIKE '%Coartem%' OR name LIKE '%Artéméther%')", (ph_a_id,))
            if not c.execute("SELECT id FROM drugs WHERE pharmacy_id=? AND ref='DIA-010'", (ph_a_id,)).fetchone():
                d4 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime, vat_regime, purchase_price, approved_price) VALUES(?, 'Diazépam 10mg', 'Diazépam', '10mg', 'Comprimé', 'Boîte de 30', 1800, 'DIA-010', '6940004', 'psychotropic', 'exempt', 1100, 1800)",(ph_a_id,)).lastrowid
                c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-A04', '2027-06', ?, 30, 1100)", (ph_a_id, b_a1, d4, parse_expiry("2027-06").isoformat()))

        if not c.execute("SELECT id FROM drugs WHERE pharmacy_id=?", (ph_b_id,)).fetchone():
            db1 = c.execute("INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, prescription_regime) VALUES(?, 'Doliprane 1000mg', 'Paracétamol', '1000mg', 'Comprimé', 'Boîte de 8', 1200, 'DOL-1000', '6950001', 'free')",(ph_b_id,)).lastrowid
            c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?, 'LT-B01', '2027-10', ?, 90, 800)", (ph_b_id, b_b1, db1, parse_expiry("2027-10").isoformat()))

        # Patients isolés (Pharmacie A vs Pharmacie B)
        if not c.execute("SELECT id FROM customers WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
            ca1 = c.execute("INSERT INTO customers(pharmacy_id, name, phone, allergies, ts) VALUES(?, 'Patient Privé A1', '+237 699 11 11 11', 'Pénicilline', ?)", (ph_a_id, now())).lastrowid
            da = c.execute("SELECT id FROM drugs WHERE pharmacy_id=? LIMIT 1", (ph_a_id,)).fetchone()["id"]
            c.execute("INSERT INTO prescriptions(pharmacy_id, customer_id, doctor, drug_id, posology, refills_total, refills_left, expiry_date, ts) VALUES(?,?, 'Dr. Mbarga', ?, '1 cp x 3/j', 3, 2, ?, ?)",
                      (ph_a_id, ca1, da, (today + dt.timedelta(days=90)).isoformat(), now()))

        if not c.execute("SELECT id FROM customers WHERE pharmacy_id=?", (ph_b_id,)).fetchone():
            cb1 = c.execute("INSERT INTO customers(pharmacy_id, name, phone, allergies, ts) VALUES(?, 'Patient Secret B1', '+237 677 22 22 22', 'Aucune', ?)", (ph_b_id, now())).lastrowid
            db_id = c.execute("SELECT id FROM drugs WHERE pharmacy_id=? LIMIT 1", (ph_b_id,)).fetchone()["id"]
            c.execute("INSERT INTO prescriptions(pharmacy_id, customer_id, doctor, drug_id, posology, refills_total, refills_left, expiry_date, ts) VALUES(?,?, 'Dr. Tchoua', ?, '1 cp matin', 2, 2, ?, ?)",
                      (ph_b_id, cb1, db_id, (today + dt.timedelta(days=60)).isoformat(), now()))

        # Prospects CRM Commerciaux
        if not c.execute("SELECT id FROM crm_prospects LIMIT 1").fetchone():
            rep = c.execute("SELECT id FROM sales_reps LIMIT 1").fetchone()
            rid = rep["id"] if rep else None
            c.execute("INSERT INTO crm_prospects(sales_rep_id, pharmacy_name, contact_name, phone, city, stage, created_at) VALUES(?, 'Pharmacie du Wouri', 'Dr. Nguema', '+237 691 22 33 44', 'Douala', 'demo_completed', ?)", (rid, now()))
            c.execute("INSERT INTO crm_prospects(sales_rep_id, pharmacy_name, contact_name, phone, city, stage, created_at) VALUES(?, 'Pharmacie des Montagnes', 'Dr. Fotso', '+237 675 44 55 66', 'Bafoussam', 'negotiation', ?)", (rid, now()))

        # Tâches opérationnelles stock -> magasinier & session caisse démo -> caissier1 (Pharmacie A)
        caissier1_row = c.execute("SELECT id FROM users WHERE username='caissier1'").fetchone()
        magasinier_row = c.execute("SELECT id FROM users WHERE username='magasinier'").fetchone()
        owner_row = c.execute("SELECT id FROM users WHERE username='titulaire'").fetchone()
        if not c.execute("SELECT id FROM employee_tasks WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
            if owner_row:
                oid = owner_row["id"]
                mid = magasinier_row["id"] if magasinier_row else (caissier1_row["id"] if caissier1_row else oid)
                c.execute("INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (ph_a_id, b_a1, mid, oid, "Vérifier les produits proches de la péremption", "Contrôler les rayons et confirmer les quantités physiques.", "high", "pending", now()))
                c.execute("INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (ph_a_id, b_a1, mid, oid, "Réceptionner une livraison fournisseur", "Livraison Laborex attendue ce matin, vérifier les numéros de lot.", "normal", "pending", now()))
                c.execute("INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (ph_a_id, b_a1, mid, oid, "Signaler les ruptures de stock", "Faire l'inventaire rapide des produits à stock critique.", "normal", "pending", now()))
                if caissier1_row:
                    c.execute("INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                              (ph_a_id, b_a1, caissier1_row["id"], oid, "Vérifier le fond de caisse et les encaissements", "Contrôler le tiroir-caisse et rapprocher les paiements Orange Money / MTN MoMo en fin de journée.", "normal", "pending", now()))
        elif caissier1_row and magasinier_row:
            # Réassigner les tâches stock démo si elles étaient encore sur caissier1
            c.execute("""
                UPDATE employee_tasks SET assigned_to=?
                WHERE pharmacy_id=? AND assigned_to=? AND title IN (
                    'Vérifier les produits proches de la péremption',
                    'Réceptionner une livraison fournisseur',
                    'Signaler les ruptures de stock'
                )
            """, (magasinier_row["id"], ph_a_id, caissier1_row["id"]))
        if caissier1_row and not c.execute("SELECT id FROM cash_sessions WHERE pharmacy_id=? AND user_id=?", (ph_a_id, caissier1_row["id"])).fetchone():
            c.execute("INSERT INTO cash_sessions(pharmacy_id, branch_id, user_id, opening_balance, status, opened_at) VALUES(?,?,?, 50000, 'open', ?)",
                      (ph_a_id, b_a1, caissier1_row["id"], now()))

        # Données réalistes supplémentaires uniquement en DEMO_MODE (~80 produits camerounais, 20 clients, 3 mois ventes, assurances)
        import os
        if os.environ.get("DEMO_MODE", "false").lower() in ("1", "true", "yes"):
            seed_demo_catalog(c)


def seed_demo_catalog(c):
    """Peuple le catalogue réaliste (~80 produits, 20 clients, 3 mois de ventes) uniquement pour la pharmacie de démonstration A."""
    import json as _json
    from pharmacy_ops import parse_expiry
    with DB_LOCK:
        ph_a = c.execute("SELECT id FROM pharmacies WHERE id=1 AND tax_id='M051812345678X'").fetchone()
        if not ph_a:
            return {"seeded": False, "reason": "Pharmacie de démonstration introuvable"}
        ph_a_id = ph_a["id"]
        b_row = c.execute("SELECT id FROM branches WHERE pharmacy_id=? ORDER BY id LIMIT 1", (ph_a_id,)).fetchone()
        b_a1 = b_row["id"] if b_row else None
        caissier1_row = c.execute("SELECT id FROM users WHERE username='caissier1'").fetchone()
        magasinier_row = c.execute("SELECT id FROM users WHERE username='magasinier'").fetchone()
        owner_row = c.execute("SELECT id FROM users WHERE username='titulaire'").fetchone()

        if True:
            if not c.execute("SELECT id FROM insurers WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'Mutuelle Santé Démo', 80, '+237 233 42 11 00')", (ph_a_id,))
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'Assurance Entreprise Démo', 85, '+237 233 43 22 00')", (ph_a_id,))
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'Activa Assurances', 80, '+237 233 44 33 00')", (ph_a_id,))

            ins_rows = c.execute("SELECT id, name FROM insurers WHERE pharmacy_id=? ORDER BY id ASC", (ph_a_id,)).fetchall()
            if c.execute("SELECT COUNT(*) FROM customers WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0] < 15:
                demo_custs = [
                    ("Jean Mbarga", "+237 690 11 22 33", "Pénicilline", "Mutuelle Santé Démo", ins_rows[0]["id"] if ins_rows else None, "MSD-2026-001"),
                    ("Aïssatou Bello", "+237 677 22 33 44", "", "Assurance Entreprise Démo", ins_rows[1]["id"] if len(ins_rows)>1 else None, "AED-2026-014"),
                    ("Pauline Ngo Bassong", "+237 699 33 44 55", "", "Activa Assurances", ins_rows[2]["id"] if len(ins_rows)>2 else None, "ACT-2026-089"),
                    ("Samuel Eto'o Ndjock", "+237 655 44 55 66", "", "", None, ""),
                    ("Clarisse Fotso", "+237 678 55 66 77", "Sulfamides", "", None, ""),
                    ("Hervé Kamdem", "+237 691 66 77 88", "", "", None, ""),
                    ("Nadine Tchuenté", "+237 670 77 88 99", "", "", None, ""),
                    ("Emmanuel Biya'a", "+237 694 88 99 00", "", "", None, ""),
                    ("Mireille Eyenga", "+237 672 99 00 11", "", "", None, ""),
                    ("Franck Atangana", "+237 698 10 20 30", "", "", None, ""),
                    ("Estelle Moukoko", "+237 675 20 30 40", "", "", None, ""),
                    ("Cédric Njoya", "+237 693 30 40 50", "", "", None, ""),
                    ("Sandrine Abena", "+237 671 40 50 60", "", "", None, ""),
                    ("Brice Talla", "+237 692 50 60 70", "", "", None, ""),
                    ("Vanessa Mballa", "+237 679 60 70 80", "", "", None, ""),
                    ("Patrick Essomba", "+237 697 70 80 90", "", "", None, ""),
                    ("Carine Ondoa", "+237 674 80 90 10", "", "", None, ""),
                    ("Olivier Nkeng", "+237 696 90 10 20", "", "", None, ""),
                    ("Josiane Biloa", "+237 673 12 23 34", "", "", None, ""),
                    ("Thierry Kouam", "+237 695 23 34 45", "", "", None, ""),
                ]
                for cname, cphone, callerg, cinfo, cid_ins, cnum in demo_custs:
                    c.execute("INSERT INTO customers(pharmacy_id, name, phone, allergies, insurance_info, insurer_id, insured_number, ts) VALUES(?,?,?,?,?,?,?,?)",
                              (ph_a_id, cname, cphone, callerg, cinfo, cid_ins, cnum, now()))

            if c.execute("SELECT COUNT(*) FROM drugs WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0] < 50:
                cameroon_catalog = [
                    ("Doliprane 1000mg", "Paracétamol", "1000mg", "Comprimé", "Boîte de 8", 1200, "DOL-1000", "Antalgique", "free", "exempt", 820),
                    ("Efferalgan 500mg", "Paracétamol", "500mg", "Effervescent", "Tube de 16", 1500, "EFF-500", "Antalgique", "free", "exempt", 1020),
                    ("Ibuprofène 400mg", "Ibuprofène", "400mg", "Comprimé", "Boîte de 20", 1800, "IBU-400", "Anti-inflammatoire", "free", "exempt", 1200),
                    ("Spasfon Lyoc 80mg", "Phloroglucinol", "80mg", "Lyophilisat", "Boîte de 10", 2900, "SPA-080", "Antispasmodique", "free", "exempt", 2050),
                    ("Diclofénac 50mg", "Diclofénac", "50mg", "Comprimé", "Boîte de 20", 1400, "DIC-050", "Anti-inflammatoire", "free", "exempt", 950),
                    ("Kétoprofène 100mg", "Kétoprofène", "100mg", "Comprimé", "Boîte de 20", 2500, "KET-100", "Anti-inflammatoire", "free", "exempt", 1700),
                    ("Augmentin 1g/125mg", "Amoxicilline + Acide clavulanique", "1g", "Sachet", "Boîte de 8", 5500, "AUG-1G", "Antibiotique", "prescription", "exempt", 3900),
                    ("Azithromycine 500mg", "Azithromycine", "500mg", "Comprimé", "Boîte de 3", 3200, "AZI-500", "Antibiotique", "prescription", "exempt", 2150),
                    ("Ciprofloxacine 500mg", "Ciprofloxacine", "500mg", "Comprimé", "Boîte de 10", 3800, "CIP-500", "Antibiotique", "prescription", "exempt", 2600),
                    ("Métronidazole 500mg", "Métronidazole", "500mg", "Comprimé", "Boîte de 20", 1200, "MET-500", "Antibiotique", "prescription", "exempt", 780),
                    ("Ceftriaxone 1g IV", "Ceftriaxone", "1g", "Poudre injectable", "Flacon", 2200, "CEF-1G", "Antibiotique", "prescription", "exempt", 1500),
                    ("Ofloxacine 200mg", "Ofloxacine", "200mg", "Comprimé", "Boîte de 10", 3100, "OFL-200", "Antibiotique", "prescription", "exempt", 2100),
                    ("Doxycycline 100mg", "Doxycycline", "100mg", "Gélule", "Boîte de 10", 1600, "DOX-100", "Antibiotique", "prescription", "exempt", 1050),
                    ("Clamoxyl 500mg", "Amoxicilline", "500mg", "Gélule", "Boîte de 12", 2400, "CLA-500", "Antibiotique", "prescription", "exempt", 1650),
                    ("Cotrimoxazole 480mg", "Sulfaméthoxazole + Triméthoprime", "480mg", "Comprimé", "Boîte de 20", 1100, "COT-480", "Antibiotique", "prescription", "exempt", 700),
                    ("Artefan 80/480mg", "Artéméther + Luméfantrine", "80/480mg", "Comprimé", "Boîte de 6", 3200, "ART-80", "Antipaludique", "prescription", "exempt", 2200),
                    ("Artesunate 60mg IV", "Artésunate", "60mg", "Injectable", "Flacon", 3500, "ARS-60", "Antipaludique", "prescription", "exempt", 2450),
                    ("Maloxine", "Sulfadoxine + Pyriméthamine", "500/25mg", "Comprimé", "Boîte de 3", 1000, "MAL-SP", "Antipaludique", "free", "exempt", 650),
                    ("Lonart DS", "Artéméther + Luméfantrine", "80/480mg", "Comprimé", "Boîte de 6", 3600, "LON-DS", "Antipaludique", "prescription", "exempt", 2500),
                    ("Duo-Cotecxin", "Dihydroartémisinine + Pipéraquine", "40/320mg", "Comprimé", "Boîte de 8", 4100, "DUO-COT", "Antipaludique", "prescription", "exempt", 2900),
                    ("Quinine 300mg", "Quinine", "300mg", "Comprimé", "Boîte de 20", 2100, "QUI-300", "Antipaludique", "prescription", "exempt", 1400),
                    ("Amlor 5mg", "Amlodipine", "5mg", "Gélule", "Boîte de 30", 6500, "AML-005", "Antihypertenseur", "prescription", "exempt", 4600),
                    ("Coversyl 5mg", "Périndopril", "5mg", "Comprimé", "Boîte de 30", 8500, "COV-005", "Antihypertenseur", "prescription", "exempt", 6100),
                    ("Losartan 50mg", "Losartan", "50mg", "Comprimé", "Boîte de 30", 4800, "LOS-050", "Antihypertenseur", "prescription", "exempt", 3300),
                    ("Lasilix 40mg", "Furosémide", "40mg", "Comprimé", "Boîte de 20", 2300, "LAS-040", "Antihypertenseur", "prescription", "exempt", 1550),
                    ("Ténormine 100mg", "Aténolol", "100mg", "Comprimé", "Boîte de 28", 5200, "TEN-100", "Antihypertenseur", "prescription", "exempt", 3600),
                    ("Nifédipine LP 20mg", "Nifédipine", "20mg", "Comprimé", "Boîte de 30", 3400, "NIF-020", "Antihypertenseur", "prescription", "exempt", 2300),
                    ("Metformine 850mg", "Metformine", "850mg", "Comprimé", "Boîte de 30", 2800, "MET-850", "Antidiabétique", "prescription", "exempt", 1900),
                    ("Glucophage 1000mg", "Metformine", "1000mg", "Comprimé", "Boîte de 30", 3900, "GLU-1000", "Antidiabétique", "prescription", "exempt", 2700),
                    ("Daonil 5mg", "Glibenclamide", "5mg", "Comprimé", "Boîte de 20", 2600, "DAO-005", "Antidiabétique", "prescription", "exempt", 1800),
                    ("Amarel 2mg", "Glimépiride", "2mg", "Comprimé", "Boîte de 30", 4700, "AMA-002", "Antidiabétique", "prescription", "exempt", 3200),
                    ("Insuline Mixtard 30", "Insuline humaine", "100 UI/ml", "Injectable", "Flacon 10ml", 7800, "INS-MIX", "Antidiabétique", "prescription", "exempt", 5500),
                    ("Oméprazole 20mg", "Oméprazole", "20mg", "Gélule", "Boîte de 14", 2200, "OME-020", "Gastro", "free", "exempt", 1450),
                    ("Maalox Suspension", "Hydroxyde Al/Mg", "250ml", "Suspension", "Flacon", 3100, "MAA-250", "Gastro", "free", "exempt", 2100),
                    ("Smecta 3g", "Diosmectite", "3g", "Sachet", "Boîte de 10", 2500, "SME-003", "Gastro", "free", "exempt", 1700),
                    ("Imodium 2mg", "Lopéramide", "2mg", "Gélule", "Boîte de 12", 2400, "IMO-002", "Gastro", "free", "exempt", 1600),
                    ("Vogalène Lyoc 7.5mg", "Métopimazine", "7.5mg", "Lyophilisat", "Boîte de 16", 3600, "VOG-75", "Gastro", "free", "exempt", 2500),
                    ("Gaviscon Menthe", "Alginate de sodium", "10ml", "Sachet", "Boîte de 24", 4200, "GAV-24", "Gastro", "free", "exempt", 2950),
                    ("Vitamine C 1000mg", "Acide ascorbique", "1000mg", "Effervescent", "Tube de 20", 1500, "VIT-C1", "Vitamines", "free", "exempt", 980),
                    ("Fer + Acide Folique", "Sulfate ferreux", "200mg", "Comprimé", "Boîte de 30", 1100, "FER-AF", "Vitamines", "free", "exempt", 700),
                    ("Alvityl Sirop", "Multivitamines", "150ml", "Sirop", "Flacon", 4900, "ALV-150", "Vitamines", "free", "exempt", 3400),
                    ("Calcium Sandoz 500mg", "Calcium", "500mg", "Effervescent", "Tube de 20", 3800, "CAL-500", "Vitamines", "free", "exempt", 2600),
                    ("Magné B6", "Magnésium + Vit B6", "470mg", "Comprimé", "Boîte de 50", 4500, "MAG-B6", "Vitamines", "free", "exempt", 3100),
                    ("Sirop Doliprane Pédiatrique", "Paracétamol", "2.4%", "Sirop", "Flacon 100ml", 1900, "DOL-PED", "Pédiatrie", "free", "exempt", 1300),
                    ("Coartem Dispersible Enfant", "Artéméther + Luméfantrine", "20/120mg", "Dispersible", "Boîte de 6", 1800, "COA-PED", "Pédiatrie", "prescription", "exempt", 1200),
                    ("Amoxicilline Sirop 250mg", "Amoxicilline", "250mg/5ml", "Suspension", "Flacon 60ml", 2100, "AMO-PED", "Pédiatrie", "prescription", "exempt", 1450),
                    ("SRO Sachet Réhydratation", "Sels de réhydratation", "20.5g", "Sachet", "Boîte de 10", 1500, "SRO-10", "Pédiatrie", "free", "exempt", 950),
                    ("Zinc 20mg Pédiatrique", "Sulfate de zinc", "20mg", "Dispersible", "Boîte de 10", 1200, "ZIN-20", "Pédiatrie", "free", "exempt", 750),
                    ("Carbocistéine Sirop Enfant", "Carbocistéine", "2%", "Sirop", "Flacon 125ml", 2300, "CAR-PED", "Pédiatrie", "free", "exempt", 1550),
                    ("Célestène Gouttes 0.05%", "Bétaméthasone", "0.05%", "Gouttes", "Flacon 30ml", 2900, "CEL-GTT", "Pédiatrie", "prescription", "exempt", 2000),
                    ("Cétirizine 10mg", "Cétirizine", "10mg", "Comprimé", "Boîte de 10", 1600, "CET-010", "Allergie", "free", "exempt", 1050),
                    ("Loratadine 10mg", "Loratadine", "10mg", "Comprimé", "Boîte de 10", 1500, "LOR-010", "Allergie", "free", "exempt", 980),
                    ("Ventoline Spray 100µg", "Salbutamol", "100µg", "Aérosol", "Flacon 200 doses", 3500, "VEN-100", "Pneumologie", "prescription", "exempt", 2400),
                    ("Humex Rhume", "Paracétamol + Pseudoéphédrine", "500mg", "Comprimé", "Boîte de 16", 2800, "HUM-RH", "ORL", "free", "exempt", 1900),
                    ("Physiomer Spray Nasal", "Eau de mer", "135ml", "Spray", "Flacon", 3900, "PHY-135", "ORL", "free", "taxable", 2700),
                    ("Strepsils Miel Citron", "Amylmétacrésol", "24 pastilles", "Pastille", "Boîte de 24", 2400, "STR-24", "ORL", "free", "exempt", 1650),
                    ("Collyre Tobramycine", "Tobramycine", "0.3%", "Collyre", "Flacon 5ml", 3200, "TOB-005", "Ophtalmologie", "prescription", "exempt", 2200),
                    ("Fucidine Crème 2%", "Acide fusidique", "2%", "Crème", "Tube 15g", 3400, "FUC-015", "Dermatologie", "prescription", "exempt", 2350),
                    ("Diprosone Crème 0.05%", "Bétaméthasone", "0.05%", "Crème", "Tube 30g", 3100, "DIP-030", "Dermatologie", "prescription", "exempt", 2150),
                    ("Kétoconazole Crème 2%", "Kétoconazole", "2%", "Crème", "Tube 15g", 1900, "KET-CR", "Dermatologie", "free", "exempt", 1250),
                    ("Albendazole 400mg", "Albendazole", "400mg", "Comprimé", "Boîte de 1", 900, "ALB-400", "Antiparasitaire", "free", "exempt", 550),
                    ("Mébendazole 100mg", "Mébendazole", "100mg", "Comprimé", "Boîte de 6", 1000, "MEB-100", "Antiparasitaire", "free", "exempt", 600),
                    ("Sérum Physiologique 0.9%", "Chlorure de sodium", "0.9%", "Flacon", "500ml", 1200, "SER-500", "Soins", "free", "exempt", 750),
                    ("Bétadine Jaune 125ml", "Povidone iodée", "10%", "Solution", "Flacon 125ml", 2400, "BET-125", "Antiseptique", "free", "taxable", 1650),
                    ("Gel Hydroalcoolique 500ml", "Éthanol", "70%", "Gel", "Flacon pompe", 3000, "GEL-500", "Parapharmacie", "free", "taxable", 1950),
                    ("Compresses Stériles 10x10", "Coton gaze", "10x10cm", "Boîte", "Boîte de 10", 1400, "CMP-10", "Parapharmacie", "free", "taxable", 900),
                    ("Bande Velpeau 10cm", "Coton", "10cm", "Rouleau", "Unité", 900, "BND-10", "Parapharmacie", "free", "taxable", 550),
                    ("Tensiomètre Électronique Bras", "Dispositif médical", "Brassard", "Appareil", "Boîte", 28500, "TEN-01", "Parapharmacie", "free", "taxable", 21000),
                    ("Thermomètre Digital", "Dispositif médical", "Digital", "Appareil", "Unité", 3500, "THE-01", "Parapharmacie", "free", "taxable", 2200),
                    ("Glucomètre + 25 Bandelettes", "Dispositif médical", "Kit", "Appareil", "Boîte", 24000, "GLU-KIT", "Parapharmacie", "free", "taxable", 17500),
                    ("Test Rapide Paludisme TDR", "Diagnostic", "Cassette", "Test", "Unité", 1000, "TDR-PAL", "Parapharmacie", "free", "taxable", 600),
                    ("Test de Grossesse Bandelette", "Diagnostic", "HCG", "Test", "Unité", 1000, "HCG-01", "Parapharmacie", "free", "taxable", 550),
                    ("Préservatifs Boîte de 12", "Latex", "Boîte", "Protection", "Boîte de 12", 2000, "PRE-12", "Parapharmacie", "free", "taxable", 1200),
                    ("Lait Hydratant Bébé 500ml", "Cosmétique", "500ml", "Lait", "Flacon", 5500, "LAI-BEB", "Parapharmacie", "free", "taxable", 3800),
                    ("Crème Solaire SPF50+", "Protection solaire", "50ml", "Crème", "Tube", 8500, "SOL-50", "Parapharmacie", "free", "taxable", 6000),
                    ("Brosse à Dents Souple + Dentifrice", "Hygiène buccale", "Kit", "Hygiène", "Lot", 2500, "DEN-KIT", "Parapharmacie", "free", "taxable", 1600),
                    ("Gants d'Examen Latex (Boîte 100)", "Latex", "Moyen", "Boîte", "Boîte de 100", 6500, "GAN-100", "Parapharmacie", "free", "taxable", 4500),
                    ("Seringue Stérile 5ml (Lot 10)", "Polypropylène", "5ml", "Seringue", "Lot de 10", 1500, "SER-5ML", "Parapharmacie", "free", "taxable", 900),
                    ("Tramadol 50mg", "Tramadol", "50mg", "Gélule", "Boîte de 10", 2600, "TRA-050", "Antalgique Palier 2", "psychotropic", "exempt", 1700),
                    ("Rivotril 2mg", "Clonazépam", "2mg", "Comprimé", "Boîte de 40", 4200, "RIV-002", "Psychotrope", "psychotropic", "exempt", 2900)
                ]
                for idx, (nm, dci, dos, frm, pck, pr, rf, cat, reg, vat, cost) in enumerate(cameroon_catalog, start=10):
                    min_stk = 10
                    did = c.execute("""
                        INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, category, prescription_regime, vat_regime, purchase_price, approved_price, min_stock)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (ph_a_id, nm, dci, dos, frm, pck, pr, rf, f"6940{idx:03d}", cat, reg, vat, cost, pr, min_stk)).lastrowid
                    # Lots variés : périmé (2026-09), <=30j (2026-12), <=90j (2027-02), sain (2027-10), et sous le seuil
                    if idx % 11 == 0:
                        exp_m, qty = "2026-09", 6
                    elif idx % 7 == 0:
                        exp_m, qty = "2026-12", 18
                    elif idx % 5 == 0:
                        exp_m, qty = "2027-02", 25
                    elif idx % 6 == 0:
                        exp_m, qty = "2027-10", 4
                    else:
                        exp_m, qty = "2027-10", 45
                    c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?,?,?,?,?,?)",
                              (ph_a_id, b_a1, did, f"LT-CM-{idx}A", exp_m, parse_expiry(exp_m).isoformat(), qty, cost))
                    if idx % 3 == 0:
                        c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?,?,?,?,?,?)",
                                  (ph_a_id, b_a1, did, f"LT-CM-{idx}B", "2028-03", parse_expiry("2028-03").isoformat(), 30, cost))

            # Mise à jour plan SYSCOHADA démo si ancienne valeur 628100 (Gardiennage) présente
            ph_sysc_row = c.execute("SELECT syscohada_accounts_json FROM pharmacies WHERE id=?", (ph_a_id,)).fetchone()
            if ph_sysc_row and ph_sysc_row["syscohada_accounts_json"]:
                try:
                    sysc_d = _json.loads(ph_sysc_row["syscohada_accounts_json"])
                    changed_sysc = False
                    if sysc_d.get("Gardiennage") == "628100":
                        sysc_d["Gardiennage"] = "637000"
                        changed_sysc = True
                    if sysc_d.get("Internet") == "628300":
                        sysc_d["Internet"] = "628800"
                        changed_sysc = True
                    if changed_sysc:
                        c.execute("UPDATE pharmacies SET syscohada_accounts_json=? WHERE id=?", (_json.dumps(sysc_d), ph_a_id))
                except Exception:
                    pass

            # 3 mois d'historique de ventes réalistes + mouvements de stock FEFO + réceptions + clôtures
            now_dt = dt.datetime.now(TZ)
            today_d = now_dt.date()
            cur_month_sales = c.execute(
                "SELECT COUNT(*) FROM sales WHERE pharmacy_id=? AND substr(ts,1,7)=?",
                (ph_a_id, today_d.strftime("%Y-%m"))
            ).fetchone()[0]
            rec_cnt = c.execute("SELECT COUNT(*) FROM goods_receipts WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0]
            closed_cnt = c.execute("SELECT COUNT(*) FROM cash_sessions WHERE pharmacy_id=? AND status='closed'", (ph_a_id,)).fetchone()[0]
            exp_cnt = c.execute("SELECT COUNT(*) FROM expenses WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0]
            if cur_month_sales < 100 or rec_cnt < 15 or closed_cnt < 10 or exp_cnt < 10:
                c.execute("DELETE FROM sale_lines WHERE pharmacy_id=? AND sale_id IN (SELECT id FROM sales WHERE pharmacy_id=? AND idem LIKE 'DEMO-SALE-%')", (ph_a_id, ph_a_id))
                c.execute("DELETE FROM sales WHERE pharmacy_id=? AND idem LIKE 'DEMO-SALE-%'", (ph_a_id,))
                c.execute("DELETE FROM goods_receipts WHERE pharmacy_id=? AND (bl_number LIKE 'BL-LAB-%' OR bl_number LIKE 'BL-UBI-%' OR bl_number LIKE 'BL-CEN-%')", (ph_a_id,))
                c.execute("DELETE FROM cash_sessions WHERE pharmacy_id=? AND status='closed'", (ph_a_id,))
                c.execute("DELETE FROM lots WHERE pharmacy_id=? AND lot_no LIKE 'LT-REC-%'", (ph_a_id,))

                # Réinitialiser les lots du catalogue démo (LT-CM-*) à leur stock initial propre avant simulation
                for lr in c.execute("SELECT id, lot_no FROM lots WHERE pharmacy_id=? AND lot_no LIKE 'LT-CM-%'", (ph_a_id,)).fetchall():
                    lno = lr["lot_no"]
                    if lno.endswith("B"):
                        base_q = 30
                    else:
                        try:
                            idx_num = int(lno.replace("LT-CM-", "").rstrip("A"))
                        except Exception:
                            idx_num = 10
                        if idx_num % 11 == 0:
                            base_q = 6
                        elif idx_num % 7 == 0:
                            base_q = 18
                        elif idx_num % 5 == 0:
                            base_q = 25
                        elif idx_num % 6 == 0:
                            base_q = 4
                        else:
                            base_q = 45
                    c.execute("UPDATE lots SET qty=? WHERE id=?", (base_q, lr["id"]))

                exempt_drugs = list(c.execute("SELECT id, name, price, purchase_price, vat_regime FROM drugs WHERE pharmacy_id=? AND prescription_regime='free' AND (vat_regime IS NULL OR vat_regime='exempt')", (ph_a_id,)).fetchall())
                tax_drugs_all = list(c.execute("SELECT id, name, price, purchase_price, vat_regime FROM drugs WHERE pharmacy_id=? AND prescription_regime='free' AND vat_regime='taxable'", (ph_a_id,)).fetchall())
                tax_drugs = [d for d in tax_drugs_all if (d["price"] or 0) <= 9000] or tax_drugs_all
                cust_ids = [r["id"] for r in c.execute("SELECT id FROM customers WHERE pharmacy_id=?", (ph_a_id,)).fetchall()]
                cid_user = caissier1_row["id"] if caissier1_row else owner_row["id"]
                uid_rec = magasinier_row["id"] if magasinier_row else (owner_row["id"] if owner_row else 1)

                # Charger tous les lots vendables en mémoire par drug_id (FEFO)
                drug_lots = {}
                healthy_lot_by_drug = {}
                today_iso = today_d.isoformat()
                for lr in c.execute("""
                    SELECT id, drug_id, qty, purchase_cost, expiry_date
                    FROM lots
                    WHERE pharmacy_id=? AND status='ok' AND expiry_date>=?
                    ORDER BY expiry_date ASC, id ASC
                """, (ph_a_id, today_iso)).fetchall():
                    entry = {"id": lr["id"], "drug_id": lr["drug_id"], "qty": int(lr["qty"] or 0), "cost": int(lr["purchase_cost"] or 0), "expiry_date": lr["expiry_date"]}
                    drug_lots.setdefault(lr["drug_id"], []).append(entry)
                    healthy_lot_by_drug[lr["drug_id"]] = entry  # dernier lot (échéance la plus lointaine) pour réceptions

                suppliers = ["Laborex Cameroun", "UbiPharm Cameroun", "CENAME"]
                reception_days = set(range(58, 0, -3))  # 20 réceptions (~2.3 / semaine)
                rec_seq = 0
                sale_seq = 0
                cur_hour_max = max(8, min(21, now_dt.hour))

                def _avail_qty(did):
                    return sum(max(0, l["qty"]) for l in drug_lots.get(did, []))

                def _consume_fefo(did, need_q, fallback_cost):
                    rem = need_q
                    used = []
                    for l in drug_lots.get(did, []):
                        if rem <= 0:
                            break
                        if l["qty"] > 0:
                            take = min(l["qty"], rem)
                            l["qty"] -= take
                            rem -= take
                            used.append((l["id"], take, l["cost"] or fallback_cost))
                    return used, rem

                c.execute("BEGIN IMMEDIATE")
                try:
                    for days_ago in range(60, -1, -1):
                        s_day = today_d - dt.timedelta(days=days_ago)
                        # Réapprovisionnement planifié 2-3x/semaine avant les ventes du jour (nouveaux lots à coût variable ±3-5%)
                        if days_ago in reception_days:
                            rec_seq += 1
                            sup_n = suppliers[rec_seq % len(suppliers)]
                            rec_total = 0
                            rec_items = []
                            month_base = 1.075 if s_day.month == 10 else (1.045 if s_day.month == 11 else 1.01)
                            exp_m_rec = f"2028-{((rec_seq % 9) + 3):02d}"
                            exp_d_rec = parse_expiry(exp_m_rec).isoformat()
                            for did, target_lot in list(healthy_lot_by_drug.items()):
                                cur_q = _avail_qty(did)
                                if cur_q < 95:
                                    add_q = 85 if cur_q < 40 else 60
                                    base_uc = target_lot["cost"] or 1000
                                    jitter = (((did * 3 + rec_seq) % 7) - 3) * 0.012
                                    rec_uc = max(100, int(round(base_uc * (month_base + jitter))))
                                    new_lid = c.execute(
                                        "INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?,?,?,?,?,?)",
                                        (ph_a_id, b_a1, did, f"LT-REC-{rec_seq:02d}-{did}", exp_m_rec, exp_d_rec, add_q, rec_uc)
                                    ).lastrowid
                                    drug_lots.setdefault(did, []).append({
                                        "id": new_lid, "drug_id": did, "qty": add_q, "cost": rec_uc, "expiry_date": exp_d_rec
                                    })
                                    rec_total += add_q * rec_uc
                                    rec_items.append({"drug_id": did, "lot_id": new_lid, "qty": add_q, "unit_cost": rec_uc})
                            if rec_total > 0:
                                r_ts = f"{s_day.isoformat()}T09:15:00+01:00"
                                bl_pfx = "LAB" if "Laborex" in sup_n else ("UBI" if "UbiPharm" in sup_n else "CEN")
                                c.execute("""
                                    INSERT INTO goods_receipts(pharmacy_id, branch_id, supplier_name, bl_number, invoice_number, total_amount, status, user_id, items_json, created_at)
                                    VALUES(?,?,?,?,?,?, 'accepted', ?, ?, ?)
                                """, (ph_a_id, b_a1, sup_n, f"BL-{bl_pfx}-2026-{rec_seq:02d}", f"FA-{bl_pfx}-{rec_seq:02d}",
                                      rec_total, uid_rec, _json.dumps(rec_items[:15]), r_ts))

                        n_day = 28 if days_ago == 0 else 88
                        if days_ago == 0:
                            day_methods = ["cash"] * 15 + ["orange_money"] * 4 + ["mtn_momo"] * 4 + ["tiers_payant"] * 3 + ["card"] * 2
                        else:
                            day_methods = ["cash"] * 48 + ["orange_money"] * 13 + ["mtn_momo"] * 11 + ["tiers_payant"] * 11 + ["card"] * 5

                        day_cash_in = 0
                        day_om = 0
                        day_momo = 0
                        day_card = 0
                        day_ins = 0

                        for j in range(n_day):
                            sale_seq += 1
                            if days_ago == 0:
                                hh = 8 + (j * (cur_hour_max - 8 + 1)) // n_day
                            else:
                                hh = 8 + (j * 13) // n_day
                            mm = (j * 17 + days_ago * 7) % 60
                            s_ts = f"{s_day.isoformat()}T{hh:02d}:{mm:02d}:00+01:00"

                            n_lines = 2 + (sale_seq % 3)
                            tot, tot_cost, vat_amt = 0, 0, 0
                            line_buf = []
                            for li in range(n_lines):
                                is_tax_pick = bool(tax_drugs) and ((sale_seq + li) % 5 == 0)
                                pool = tax_drugs if is_tax_pick else exempt_drugs
                                if not pool:
                                    pool = exempt_drugs or tax_drugs
                                base_idx = (sale_seq * 7 + li * 13) % len(pool)
                                dr = None
                                for step in range(len(pool)):
                                    cand = pool[(base_idx + step) % len(pool)]
                                    if _avail_qty(cand["id"]) >= 1:
                                        dr = cand
                                        break
                                if not dr:
                                    continue
                                avail = _avail_qty(dr["id"])
                                qty = min(avail, 1 + ((sale_seq + li) % 3))
                                if qty <= 0:
                                    continue
                                ucost_def = dr["purchase_price"] or int(dr["price"] * 0.7)
                                used_lots, rem = _consume_fefo(dr["id"], qty, ucost_def)
                                actual_qty = qty - rem
                                if actual_qty <= 0:
                                    continue
                                vreg = dr["vat_regime"] or "exempt"
                                for lid_u, q_u, uc_u in used_lots:
                                    l_tot = dr["price"] * q_u
                                    if vreg == "taxable":
                                        vat_amt += int(round(l_tot * 19.25 / 119.25))
                                    tot += l_tot
                                    tot_cost += uc_u * q_u
                                    line_buf.append((dr["id"], lid_u, q_u, dr["price"], uc_u, vreg, dr["name"]))

                            if not line_buf:
                                continue

                            # Distribution répartie sur la journée
                            m_idx = (j * 37) % len(day_methods)
                            meth = day_methods[m_idx]
                            is_tp = (meth == "tiers_payant" and bool(ins_rows))
                            if not is_tp and meth == "tiers_payant":
                                meth = "cash"
                            ins_id = ins_rows[sale_seq % len(ins_rows)]["id"] if is_tp else None
                            ins_part = int(round(tot * 0.8)) if is_tp else 0
                            pat_part = tot - ins_part
                            ins_paid = 1 if (is_tp and days_ago > 15) else 0
                            ins_billed = 1 if (is_tp and (ins_paid or days_ago > 7)) else 0
                            ins_ref = f"VIR-{s_day.strftime('%m%d')}-{sale_seq}" if ins_paid else ""
                            ins_pdate = (s_day + dt.timedelta(days=10)).isoformat() if ins_paid else ""

                            if meth == "cash":
                                day_cash_in += pat_part
                            elif meth == "orange_money":
                                day_om += pat_part
                            elif meth == "mtn_momo":
                                day_momo += pat_part
                            elif meth == "card":
                                day_card += pat_part
                            elif meth == "tiers_payant":
                                day_cash_in += pat_part
                                day_ins += ins_part

                            sid_sale = c.execute("""
                                INSERT INTO sales(pharmacy_id, branch_id, receipt_no, idem, total, total_cost, method, paid, change,
                                                  user_id, customer_id, insurer_id, insurer_part, patient_part,
                                                  insurer_billed, insurer_paid, insurer_paid_ref, insurer_paid_date, vat_amount, ts)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            """, (ph_a_id, b_a1, f"FAC-DEMO-{sale_seq:04d}", f"DEMO-SALE-{sale_seq}", tot, tot_cost,
                                  meth, pat_part, 0, cid_user, cust_ids[sale_seq % len(cust_ids)] if cust_ids else None,
                                  ins_id, ins_part, pat_part, ins_billed, ins_paid, ins_ref, ins_pdate, vat_amt, s_ts)).lastrowid
                            for d_id, l_id, q_l, pr_l, uc_l, vr_l, nm_l in line_buf:
                                c.execute("INSERT INTO sale_lines(sale_id, pharmacy_id, drug_id, lot_id, qty, price, unit_cost, vat_regime, label) VALUES(?,?,?,?,?,?,?,?,?)",
                                          (sid_sale, ph_a_id, d_id, l_id, q_l, pr_l, uc_l, vr_l, nm_l))

                        # Clôtures de caisse calculées sur les ventes réelles des 14 derniers jours
                        if 1 <= days_ago <= 14:
                            op_b = 50000
                            exp_c = op_b + day_cash_in
                            discrepancies = {
                                1: (-1500, "Erreur de rendu monnaie tranche 500 FCFA"),
                                2: (-1000, "Billet 1 000 FCFA manquant au comptage"),
                                4: (500, "Excédent caisse (arrondi rendu client)")
                            }
                            diff_c, comm = discrepancies.get(days_ago, (0, "RAS — Journée conforme"))
                            cnt_c = exp_c + diff_c
                            c_day = s_day.isoformat()
                            c.execute("""
                                INSERT INTO cash_sessions(pharmacy_id, branch_id, user_id, opening_balance, counted_cash, expected_cash, diff_cash,
                                                          declared_om, declared_momo, declared_card, declared_insurance, status, comments, opened_at, closed_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?, 'closed', ?, ?, ?)
                            """, (ph_a_id, b_a1, cid_user, op_b, cnt_c, exp_c, diff_c, day_om, day_momo, day_card, day_ins, comm,
                                  f"{c_day}T08:00:00+01:00", f"{c_day}T21:05:00+01:00"))

                    # Persister les quantités finales des lots après mouvements FEFO + réceptions
                    for l_list in drug_lots.values():
                        for l in l_list:
                            c.execute("UPDATE lots SET qty=? WHERE id=?", (l["qty"], l["id"]))
                    c.execute("COMMIT")
                except Exception:
                    c.execute("ROLLBACK")
                    raise

            # Charges mensuelles réalistes (~6 750 000 FCFA/mois) datées à partir du 01/10/2026
            c.execute("UPDATE expenses SET category='Électricité / ENEO' WHERE pharmacy_id=? AND category='ENEO / Électricité'", (ph_a_id,))
            c.execute("UPDATE expenses SET category='Carburant groupe' WHERE pharmacy_id=? AND category='Groupe électrogène'", (ph_a_id,))
            if c.execute("SELECT COUNT(*) FROM expenses WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0] < 10:
                c.execute("DELETE FROM expenses WHERE pharmacy_id=? AND frequency='mensuelle'", (ph_a_id,))
                uid_exp = owner_row["id"] if owner_row else 1
                demo_exps = [
                    (4100000, "Salaires", "Salaires (2 pharmaciens, 4 caissiers, 1 magasinier, 1 entretien)", "mensuelle"),
                    (700000, "Charges sociales / CNPS", "Cotisations sociales CNPS", "mensuelle"),
                    (700000, "Loyer", "Loyer mensuel officine Akwa", "mensuelle"),
                    (220000, "Électricité / ENEO", "Facture électricité ENEO", "mensuelle"),
                    (150000, "Carburant groupe", "Carburant et entretien groupe électrogène", "mensuelle"),
                    (180000, "Gardiennage", "Prestataire sécurité & gardiennage", "mensuelle"),
                    (55000, "Internet", "Internet fibre & téléphonie officine", "mensuelle"),
                    (45000, "Abonnement logiciel", "Abonnement PharmaClair Pro", "mensuelle"),
                    (150000, "Autres", "Entretien, nettoyage et petites fournitures", "mensuelle"),
                    (450000, "Impôts & taxes", "Patente et taxes municipales mensualisées", "mensuelle"),
                ]
                for amt, cat, desc, freq in demo_exps:
                    c.execute("INSERT INTO expenses(pharmacy_id, branch_id, user_id, amount, category, description, frequency, start_date, end_date, ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (ph_a_id, b_a1, uid_exp, amt, cat, desc, freq, "2026-10-01", "", "2026-10-01T08:00:00+01:00"))

            if not c.execute("SELECT id FROM approval_requests WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
                first_lot = c.execute("SELECT id FROM lots WHERE pharmacy_id=? LIMIT 1", (ph_a_id,)).fetchone()
                if first_lot and magasinier_row:
                    c.execute("""
                        INSERT INTO approval_requests(pharmacy_id, branch_id, user_id, request_type, target_id, payload_json, reason, status, created_at)
                        VALUES(?,?,?,?,?,?,?, 'pending', ?)
                    """, (ph_a_id, b_a1, magasinier_row["id"], "stock_adjustment", first_lot["id"],
                          _json.dumps({"lot_id": first_lot["id"], "qty_delta": -1, "reason_code": "casse", "note": "Flacon endommagé en rayon"}),
                          "[CASSE] Flacon endommagé en rayon (-1 unité)", now()))


def reset_demo_database(db_path):
    """Réinitialise proprement la base de démonstration (usage nocturne / DEMO_MODE)."""
    import os
    if os.path.exists(db_path):
        os.remove(db_path)
    c = schema.connect(db_path)
    seed_enterprise_data(c)
    c.close()
