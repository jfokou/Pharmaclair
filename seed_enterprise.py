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

        # Données réalistes supplémentaires uniquement en DEMO_MODE (80 produits camerounais, 20 clients, assurances)
        import os
        if os.environ.get("DEMO_MODE", "false").lower() in ("1", "true", "yes"):
            if not c.execute("SELECT id FROM insurers WHERE pharmacy_id=?", (ph_a_id,)).fetchone():
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'Activa Assurances', 80, '+237 233 42 11 00')", (ph_a_id,))
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'Allianz Cameroun', 80, '+237 233 43 22 00')", (ph_a_id,))
                c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone) VALUES(?, 'ASCOMA Santé', 75, '+237 233 44 33 00')", (ph_a_id,))

            if c.execute("SELECT COUNT(*) FROM drugs WHERE pharmacy_id=?", (ph_a_id,)).fetchone()[0] < 15:
                cameroon_catalog = [
                    ("Doliprane 1000mg", "Paracétamol", "1000mg", "Comprimé", "Boîte de 8", 1200, "DOL-1000", "Antalgique", "free", "exempt", 820),
                    ("Efferalgan 500mg", "Paracétamol", "500mg", "Effervescent", "Tube de 16", 1500, "EFF-500", "Antalgique", "free", "exempt", 1020),
                    ("Ibuprofène 400mg", "Ibuprofène", "400mg", "Comprimé", "Boîte de 20", 1800, "IBU-400", "Anti-inflammatoire", "free", "exempt", 1200),
                    ("Spasfon Lyoc 80mg", "Phloroglucinol", "80mg", "Lyophilisat", "Boîte de 10", 2900, "SPA-080", "Antispasmodique", "free", "exempt", 2050),
                    ("Augmentin 1g/125mg", "Amoxicilline + Acide clavulanique", "1g", "Sachet", "Boîte de 8", 5500, "AUG-1G", "Antibiotique", "prescription", "exempt", 3900),
                    ("Azithromycine 500mg", "Azithromycine", "500mg", "Comprimé", "Boîte de 3", 3200, "AZI-500", "Antibiotique", "prescription", "exempt", 2150),
                    ("Ciprofloxacine 500mg", "Ciprofloxacine", "500mg", "Comprimé", "Boîte de 10", 3800, "CIP-500", "Antibiotique", "prescription", "exempt", 2600),
                    ("Métronidazole 500mg", "Métronidazole", "500mg", "Comprimé", "Boîte de 20", 1200, "MET-500", "Antibiotique", "prescription", "exempt", 780),
                    ("Ceftriaxone 1g IV", "Ceftriaxone", "1g", "Poudre injectable", "Flacon", 2200, "CEF-1G", "Antibiotique", "prescription", "exempt", 1500),
                    ("Artefan 80/480mg", "Artéméther + Luméfantrine", "80/480mg", "Comprimé", "Boîte de 6", 3200, "ART-80", "Antipaludique", "prescription", "exempt", 2200),
                    ("Artesunate 60mg IV", "Artésunate", "60mg", "Injectable", "Flacon", 3500, "ARS-60", "Antipaludique", "prescription", "exempt", 2450),
                    ("Maloxine", "Sulfadoxine + Pyriméthamine", "500/25mg", "Comprimé", "Boîte de 3", 1000, "MAL-SP", "Antipaludique", "free", "exempt", 650),
                    ("Amlor 5mg", "Amlodipine", "5mg", "Gélule", "Boîte de 30", 6500, "AML-005", "Antihypertenseur", "prescription", "exempt", 4600),
                    ("Coversyl 5mg", "Périndopril", "5mg", "Comprimé", "Boîte de 30", 8500, "COV-005", "Antihypertenseur", "prescription", "exempt", 6100),
                    ("Metformine 850mg", "Metformine", "850mg", "Comprimé", "Boîte de 30", 2800, "MET-850", "Antidiabétique", "prescription", "exempt", 1900),
                    ("Glucophage 1000mg", "Metformine", "1000mg", "Comprimé", "Boîte de 30", 3900, "GLU-1000", "Antidiabétique", "prescription", "exempt", 2700),
                    ("Oméprazole 20mg", "Oméprazole", "20mg", "Gélule", "Boîte de 14", 2200, "OME-020", "Gastro", "free", "exempt", 1450),
                    ("Maalox Suspension", "Hydroxyde Al/Mg", "250ml", "Suspension", "Flacon", 3100, "MAA-250", "Gastro", "free", "exempt", 2100),
                    ("Vitamine C 1000mg", "Acide ascorbique", "1000mg", "Effervescent", "Tube de 20", 1500, "VIT-C1", "Vitamines", "free", "exempt", 980),
                    ("Sirop Doliprane Pédiatrique", "Paracétamol", "2.4%", "Sirop", "Flacon 100ml", 1900, "DOL-PED", "Pédiatrie", "free", "exempt", 1300),
                    ("Sérum Physiologique 0.9%", "Chlorure de sodium", "0.9%", "Flacon", "500ml", 1200, "SER-500", "Soins", "free", "exempt", 750),
                    ("Bétadine Jaune 125ml", "Povidone iodée", "10%", "Solution", "Flacon 125ml", 2400, "BET-125", "Antiseptique", "free", "taxable", 1650),
                    ("Gel Hydroalcoolique 500ml", "Éthanol", "70%", "Gel", "Flacon pompe", 3000, "GEL-500", "Parapharmacie", "free", "taxable", 1950),
                    ("Compresses Stériles 10x10", "Coton gaze", "10x10cm", "Boîte", "Boîte de 10", 1400, "CMP-10", "Parapharmacie", "free", "taxable", 900),
                    ("Bande Velpeau 10cm", "Coton", "10cm", "Rouleau", "Unité", 900, "BND-10", "Parapharmacie", "free", "taxable", 550),
                    ("Tensiomètre Électronique Bras", "Dispositif médical", "Brassard", "Appareil", "Boîte", 28500, "TEN-01", "Parapharmacie", "free", "taxable", 21000),
                    ("Tramadol 50mg", "Tramadol", "50mg", "Gélule", "Boîte de 10", 2600, "TRA-050", "Antalgique Palier 2", "psychotropic", "exempt", 1700),
                    ("Rivotril 2mg", "Clonazépam", "2mg", "Comprimé", "Boîte de 40", 4200, "RIV-002", "Psychotrope", "psychotropic", "exempt", 2900)
                ]
                for idx, (nm, dci, dos, frm, pck, pr, rf, cat, reg, vat, cost) in enumerate(cameroon_catalog, start=10):
                    did = c.execute("""
                        INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode, category, prescription_regime, vat_regime, purchase_price, approved_price)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (ph_a_id, nm, dci, dos, frm, pck, pr, rf, f"6940{idx:03d}", cat, reg, vat, cost, pr)).lastrowid
                    exp_m = "2027-09" if idx % 4 != 0 else "2026-12"
                    qty = 45 if idx % 5 != 0 else 4
                    c.execute("INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost) VALUES(?,?,?,?,?,?,?,?)",
                              (ph_a_id, b_a1, did, f"LT-CM-{idx}", exp_m, parse_expiry(exp_m).isoformat(), qty, cost))
