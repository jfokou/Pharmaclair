"""
PharmaClair — Opérations Privées de l'Officine (/workspace).
Strictement isolé par organisation (pharmacy_id) et succursale (branch_id).
"""
import secrets
import json
import csv
import io
import calendar
import os
import datetime as dt
from schema import DB_LOCK, TZ, now
from security import need_pharmacy, verify_branch_access, audit_pharmacy, hpw, validate_password_policy, Denied, Conflict
from platform_saas import redact_pii

EXPIRY_MONTH_RULE = os.environ.get("EXPIRY_MONTH_RULE", "end")

def parse_expiry(s):
    """
    Convertit une date de péremption en date ISO réelle.
    Convention officinale : le format AAAA-MM (ex: 2026-12) correspond au dernier jour du mois (2026-12-31).
    """
    s = (s or "").strip()
    if "/" in s:
        parts = s.split("/")
        if len(parts) == 2:
            m, y = int(parts[0]), int(parts[1])
            if y < 100: y += 2000
            s = f"{y:04d}-{m:02d}"
    if len(s) == 7:
        y, m = int(s[:4]), int(s[5:])
        return dt.date(y, m, calendar.monthrange(y, m)[1] if EXPIRY_MONTH_RULE == "end" else 1)
    return dt.date.fromisoformat(s)

def compute_expiry_info(expiry_str, expiry_date_str=None, crit_days=30, warn_days=90, ref_date=None):
    """
    Fonction utilitaire unique pour calculer les jours restants et le statut de péremption
    dans le fuseau Africa/Douala (GMT+1). Utilisée partout (Dashboard, Mobile, POS, Péremptions).
    """
    today = ref_date or dt.datetime.now(TZ).date()
    ed_date = None
    if expiry_str and len(expiry_str.strip()) == 7:
        try:
            ed_date = parse_expiry(expiry_str)
        except Exception:
            ed_date = None
    if ed_date is None and expiry_date_str:
        try:
            ed_date = dt.date.fromisoformat(expiry_date_str[:10])
        except Exception:
            ed_date = None
    if ed_date is None and expiry_str:
        try:
            ed_date = parse_expiry(expiry_str)
        except Exception:
            ed_date = today

    days_left = (ed_date - today).days
    if days_left < 0:
        code, label = "expired", "Périmé"
    elif days_left <= crit_days:
        code, label = "critical", "Critique"
    elif days_left <= warn_days:
        code, label = "warning", "À surveiller"
    else:
        code, label = "ok", "OK"

    return {
        "expiry_date": ed_date.isoformat(),
        "expiry_fr": ed_date.strftime("%d/%m/%Y"),
        "days_left": days_left,
        "status": code,
        "label": label,
        "status_code": code,
        "status_label": label
    }

def format_ts_details(iso_str):
    try:
        parsed = dt.datetime.fromisoformat(iso_str)
        date_str = parsed.strftime("%d/%m/%Y")
        time_str = parsed.strftime("%H:%M")
        full_str = f"{date_str} à {time_str}"
        return date_str, time_str, full_str
    except Exception:
        return iso_str[:10], iso_str[11:16] if len(iso_str) > 16 else iso_str, iso_str

# --- GESTION UTILISATEURS & RÔLES PERSONNALISÉS ---

def list_users(c, u):
    need_pharmacy(c, u, "users_view")
    with DB_LOCK:
        return [dict(r) for r in c.execute("""
            SELECT id, pharmacy_id, branch_id, username, full_name, email, role, active, can_block, can_cash, fails
            FROM users WHERE pharmacy_id=? ORDER BY id
        """, (u["pharmacy_id"],)).fetchall()]

def create_user(c, u, username, pw, role, branch_id=None, full_name="", email="", **flags):
    need_pharmacy(c, u, "pharmacy_all")
    if role in ("superadmin", "sales_rep", "support"):
        raise Denied("Impossible de créer un compte plateforme depuis une officine.")
    validate_password_policy(pw)
    bid = verify_branch_access(c, u, branch_id)
    salt = secrets.token_hex(8)
    with DB_LOCK:
        try:
            c.execute("""
                INSERT INTO users(pharmacy_id, branch_id, username, full_name, email, salt, pw, role, can_block, can_cash)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (u["pharmacy_id"], bid, username, full_name, email, salt, hpw(pw, salt), role,
                  int(flags.get("can_block", 0)), int(flags.get("can_cash", 0))))
        except Exception:
            raise Conflict("Ce nom d'utilisateur est déjà utilisé.")
    audit_pharmacy(c, u, "user_create", {"username": username, "role": role, "branch_id": bid})

def toggle_user_active(c, u, user_id, active_state):
    need_pharmacy(c, u, "pharmacy_all")
    with DB_LOCK:
        target = c.execute("SELECT id FROM users WHERE id=? AND pharmacy_id=?", (user_id, u["pharmacy_id"])).fetchone()
        if not target:
            raise Denied("Utilisateur introuvable dans votre organisation.")
        c.execute("UPDATE users SET active=? WHERE id=? AND pharmacy_id=?", (int(active_state), user_id, u["pharmacy_id"]))
        if not active_state:
            c.execute("DELETE FROM sessions WHERE user_id=? AND pharmacy_id=?", (user_id, u["pharmacy_id"]))
    audit_pharmacy(c, u, "user_toggle_active", {"target_user_id": user_id, "active": active_state})

def reset_user_fails(c, u, user_id):
    need_pharmacy(c, u, "pharmacy_all")
    with DB_LOCK:
        c.execute("UPDATE users SET fails=0 WHERE id=? AND pharmacy_id=?", (user_id, u["pharmacy_id"]))
    audit_pharmacy(c, u, "user_reset_fails", {"target_user_id": user_id})

# --- SUCCURSALES & TRANSFERTS INTER-SUCCURSALES ---

def list_branches(c, u):
    need_pharmacy(c, u, "reports")
    if u.get("role") not in ("owner", "branch_manager", "accountant", "auditor"):
        raise Denied("Accès aux succursales réservé à la direction.")
    with DB_LOCK:
        return [dict(r) for r in c.execute("SELECT * FROM branches WHERE pharmacy_id=? ORDER BY is_main DESC, id ASC", (u["pharmacy_id"],)).fetchall()]

def create_branch(c, u, name, city, address="", phone=""):
    need_pharmacy(c, u, "pharmacy_all")
    with DB_LOCK:
        bid = c.execute("INSERT INTO branches(pharmacy_id, name, city, address, phone, is_main) VALUES(?,?,?,?,?,0)",
                        (u["pharmacy_id"], name, city, address, phone)).lastrowid
    audit_pharmacy(c, u, "branch_create", {"branch_id": bid, "name": name, "city": city})
    return bid

# --- CATALOGUE, STOCKS & LOTS (FEFO) ---

def _sellable_lots(c, ph, drug_id, branch_id=None):
    today = dt.datetime.now(TZ).date().isoformat()
    if branch_id:
        return c.execute("""
            SELECT * FROM lots
            WHERE pharmacy_id=? AND (branch_id=? OR branch_id IS NULL) AND drug_id=? AND status='ok' AND qty>0 AND expiry_date>=?
            ORDER BY expiry_date ASC, id ASC
        """, (ph, branch_id, drug_id, today)).fetchall()
    return c.execute("""
        SELECT * FROM lots
        WHERE pharmacy_id=? AND drug_id=? AND status='ok' AND qty>0 AND expiry_date>=?
        ORDER BY expiry_date ASC, id ASC
    """, (ph, drug_id, today)).fetchall()

def list_drugs_with_stock(c, u):
    need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        p_cfg = c.execute("SELECT expiry_crit_days, expiry_warn_days FROM pharmacies WHERE id=?", (ph,)).fetchone()
        crit_d = (p_cfg["expiry_crit_days"] if p_cfg and p_cfg["expiry_crit_days"] else 30)
        warn_d = (p_cfg["expiry_warn_days"] if p_cfg and p_cfg["expiry_warn_days"] else 90)
        drugs = c.execute("SELECT * FROM drugs WHERE pharmacy_id=? AND (active IS NULL OR active=1) ORDER BY name", (ph,)).fetchall()
        result = []
        for d in drugs:
            phys = c.execute("SELECT COALESCE(SUM(qty),0) FROM lots WHERE pharmacy_id=? AND drug_id=?", (ph, d["id"])).fetchone()[0]
            sellable_lots = _sellable_lots(c, ph, d["id"], u.get("branch_id"))
            sellable = sum(l["qty"] for l in sellable_lots)
            next_lot = sellable_lots[0] if sellable_lots else None
            exp_info = compute_expiry_info(next_lot["expiry"], next_lot["expiry_date"], crit_days=crit_d, warn_days=warn_d) if next_lot else None
            result.append({
                "id": d["id"], "pharmacy_id": ph, "name": d["name"], "generic_name": d["generic_name"] or "",
                "dosage": d["dosage"] or "", "form": d["form"] or "", "category": d["category"] or "Général",
                "pack": d["pack"], "price": d["price"], "ref": d["ref"], "barcode": d["barcode"],
                "min_stock": d["min_stock"] or 10, "reorder_threshold": d["reorder_threshold"] or 15,
                "prescription_regime": d["prescription_regime"] or "free",
                "vat_regime": d["vat_regime"] or "exempt",
                "purchase_price": d["purchase_price"] or 0,
                "approved_price": d["approved_price"] or 0,
                "cold_chain": d["cold_chain"] or 0,
                "main_supplier": d["main_supplier"] or "",
                "physical": phys, "sellable": sellable,
                "next_expiry": next_lot["expiry"] if next_lot else None,
                "next_expiry_date": exp_info["expiry_date"] if exp_info else None,
                "next_expiry_fr": exp_info["expiry_fr"] if exp_info else None,
                "next_expiry_days": exp_info["days_left"] if exp_info else None,
                "next_expiry_status": exp_info["status_code"] if exp_info else None,
                "next_expiry_label": exp_info["status_label"] if exp_info else None,
                "next_lot_no": next_lot["lot_no"] if next_lot else None
            })
        return result

def stock(c, u, drug_id):
    need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        d = c.execute("SELECT id FROM drugs WHERE id=? AND pharmacy_id=?", (drug_id, ph)).fetchone()
        if not d:
            raise Denied("Médicament introuvable dans votre organisation.")
        phys = c.execute("SELECT COALESCE(SUM(qty),0) FROM lots WHERE pharmacy_id=? AND drug_id=?", (ph, drug_id)).fetchone()[0]
        sellable_lots = _sellable_lots(c, ph, drug_id, u.get("branch_id"))
        all_lots = c.execute("SELECT * FROM lots WHERE pharmacy_id=? AND drug_id=? ORDER BY expiry_date,id", (ph, drug_id)).fetchall()
        return {
            "physical": phys,
            "sellable": sum(l["qty"] for l in sellable_lots),
            "lots": [dict(l) for l in all_lots]
        }

def receive(c, u, drug_id, lot_no, expiry, qty, purchase_cost=0, supplier="", bl=""):
    need_pharmacy(c, u, "receive")
    if qty <= 0:
        raise Conflict("Quantité invalide (doit être > 0)")
    ph = u["pharmacy_id"]
    bid = u.get("branch_id")
    with DB_LOCK:
        if not c.execute("SELECT 1 FROM drugs WHERE id=? AND pharmacy_id=?", (drug_id, ph)).fetchone():
            raise Denied("Médicament introuvable dans votre organisation.")
        ed = parse_expiry(expiry).isoformat()
        c.execute("BEGIN IMMEDIATE")
        try:
            l = c.execute("SELECT * FROM lots WHERE pharmacy_id=? AND drug_id=? AND lot_no=?", (ph, drug_id, lot_no)).fetchone()
            if l:
                if l["expiry_date"] != ed:
                    raise Conflict("Lot existant avec une autre péremption : vérification titulaire requise.")
                c.execute("UPDATE lots SET qty=qty+?, purchase_cost=CASE WHEN ?>0 THEN ? ELSE purchase_cost END WHERE id=?",
                          (qty, purchase_cost, purchase_cost, l["id"]))
                lid = l["id"]
            else:
                lid = c.execute("""
                    INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost)
                    VALUES(?,?,?,?,?,?,?,?)
                """, (ph, bid, drug_id, lot_no, expiry, ed, qty, purchase_cost)).lastrowid
            c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                      (ph, bid, lid, "in", qty, f"BL:{bl} Fournisseur:{supplier}", u["id"], now()))
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    audit_pharmacy(c, u, "receive", {"drug_id": drug_id, "lot_id": lid, "qty": qty, "cost": purchase_cost, "bl": bl})
    return lid

def block_lot(c, u, lot_id, status="blocked", reason=""):
    need_pharmacy(c, u, "block")
    if status not in ("ok", "blocked", "recalled", "damaged"):
        raise Conflict("Statut de lot invalide")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        l = c.execute("SELECT status FROM lots WHERE id=? AND pharmacy_id=?", (lot_id, ph)).fetchone()
        if not l:
            raise Denied("Lot introuvable dans votre organisation.")
        prev = l["status"]
        if status == "ok":
            c.execute("UPDATE lots SET status='ok', blocked_reason='', blocked_by=NULL, blocked_at=NULL WHERE id=? AND pharmacy_id=?", (lot_id, ph))
        else:
            c.execute("UPDATE lots SET status=?, blocked_reason=?, blocked_by=?, blocked_at=? WHERE id=? AND pharmacy_id=?",
                      (status, (reason or "").strip(), u["id"], now(), lot_id, ph))
    audit_pharmacy(c, u, "lot_status_change", {"lot_id": lot_id, "reason": reason}, prev_val=prev, new_val=status)

def update_lot_location(c, u, lot_id, storage_location):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "count")
    ph = u["pharmacy_id"]
    loc = (storage_location or "").strip() or "Rayon Principal"
    with DB_LOCK:
        l = c.execute("SELECT id FROM lots WHERE id=? AND pharmacy_id=?", (lot_id, ph)).fetchone()
        if not l:
            raise Denied("Lot introuvable.")
        c.execute("UPDATE lots SET storage_location=? WHERE id=? AND pharmacy_id=?", (loc, lot_id, ph))
    audit_pharmacy(c, u, "lot_location_update", {"lot_id": lot_id, "storage_location": loc})
    return {"status": "ok", "storage_location": loc}

def search_lots(c, u, query="", location=""):
    need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    q = f"%{(query or '').strip().lower()}%"
    with DB_LOCK:
        sql = """
            SELECT l.*, d.name as drug_name, d.ref as drug_ref, d.purchase_price
            FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.pharmacy_id=?
        """
        params = [ph]
        if query and query.strip():
            sql += " AND (LOWER(l.lot_no) LIKE ? OR LOWER(d.name) LIKE ? OR LOWER(d.ref) LIKE ?)"
            params.extend([q, q, q])
        if location and location.strip():
            sql += " AND l.storage_location=?"
            params.append(location.strip())
        sql += " ORDER BY l.expiry_date ASC LIMIT 200"
        rows = c.execute(sql, tuple(params)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            info = compute_expiry_info(r["expiry"], r["expiry_date"])
            d["days_left"] = info["days_left"]
            d["expiry_status"] = info["status_code"]
            d["expiry_fr"] = info["expiry_fr"]
            out.append(d)
        return out

# --- FOURNISSEURS & COMMANDES D'ACHAT ---

def list_suppliers(c, u):
    need_pharmacy(c, u, "suppliers_view")
    with DB_LOCK:
        return [dict(r) for r in c.execute("SELECT * FROM suppliers WHERE pharmacy_id=? ORDER BY name", (u["pharmacy_id"],)).fetchall()]

def create_supplier(c, u, name, contact="", phone="", email="", payment_terms="30 jours"):
    need_pharmacy(c, u, "purchase_orders")
    with DB_LOCK:
        sid = c.execute("INSERT INTO suppliers(pharmacy_id, name, contact, phone, email, payment_terms) VALUES(?,?,?,?,?,?)",
                        (u["pharmacy_id"], name, contact, phone, email, payment_terms)).lastrowid
    audit_pharmacy(c, u, "supplier_create", {"supplier_id": sid, "name": name})
    return sid

def create_purchase_order(c, u, supplier_id, items):
    need_pharmacy(c, u, "purchase_orders")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        sup = c.execute("SELECT id FROM suppliers WHERE id=? AND pharmacy_id=?", (supplier_id, ph)).fetchone()
        if not sup:
            raise Denied("Fournisseur introuvable.")
        po_no = f"PO-{dt.datetime.now(TZ).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
        total_amt = sum(int(it["qty"]) * int(it["unit_cost"]) for it in items)
        po_id = c.execute("""
            INSERT INTO purchase_orders(pharmacy_id, branch_id, supplier_id, po_no, status, total_amount, created_by, ts)
            VALUES(?,?,?,?, 'approved', ?,?,?)
        """, (ph, u.get("branch_id"), supplier_id, po_no, total_amt, u["id"], now())).lastrowid
        for it in items:
            c.execute("""
                INSERT INTO purchase_order_lines(po_id, pharmacy_id, drug_id, qty_ordered, unit_cost)
                VALUES(?,?,?,?,?)
            """, (po_id, ph, int(it["drug_id"]), int(it["qty"]), int(it["unit_cost"])))
    audit_pharmacy(c, u, "po_create", {"po_id": po_id, "po_no": po_no, "total": total_amt})
    return po_id

# --- POINT DE VENTE (POS), COGS & REÇUS ---

def sell(c, u, idem, items, method, paid=None, customer_id=None, prescription_id=None, discount=0, is_offline=0, payment_status=None, prescription_info=None, momo_operator="", payment_ref="", insurer_id=None, insurer_part=0, patient_part=None):
    need_pharmacy(c, u, "sell")
    ph = u["pharmacy_id"]
    bid = u.get("branch_id")

    with DB_LOCK:
        c.execute("BEGIN IMMEDIATE")
        try:
            old = c.execute("SELECT id FROM sales WHERE pharmacy_id=? AND idem=?", (ph, idem)).fetchone()
            if old:
                c.execute("COMMIT")
                return old["id"]

            p_cfg = c.execute("SELECT vat_rate, block_unclosed_register FROM pharmacies WHERE id=?", (ph,)).fetchone()
            vat_rate = float(p_cfg["vat_rate"]) if p_cfg and p_cfg["vat_rate"] is not None else 19.25

            # Point C : blocage si caisse ouverte d'un jour précédent non clôturée
            if u.get("role") == "cashier" and (not p_cfg or p_cfg["block_unclosed_register"] != 0):
                today_iso = dt.datetime.now(TZ).date().isoformat()
                old_open = c.execute("""
                    SELECT opened_at FROM cash_sessions
                    WHERE pharmacy_id=? AND user_id=? AND status='open' AND substr(opened_at,1,10)<?
                """, (ph, u["id"], today_iso)).fetchone()
                if old_open:
                    raise Conflict("Caisse de la veille non clôturée : veuillez effectuer votre clôture avant de réaliser de nouvelles ventes.")

            lines, total, total_cost, vat_total = [], 0, 0, 0
            needs_prescription = False
            needs_psychotropic = False
            psychotropic_lines = []

            for drug_id, qty in items:
                if qty <= 0:
                    raise Conflict("Quantité invalide")
                d = c.execute("SELECT name, price, prescription_regime, vat_regime FROM drugs WHERE id=? AND pharmacy_id=?", (drug_id, ph)).fetchone()
                if not d:
                    raise Conflict(f"Médicament introuvable dans votre officine (ID: {drug_id})")
                regime = d["prescription_regime"] or "free"
                if regime == "prescription":
                    needs_prescription = True
                elif regime == "psychotropic":
                    needs_prescription = True
                    needs_psychotropic = True

                needed = qty
                for l in _sellable_lots(c, ph, drug_id, bid):
                    take = min(needed, l["qty"])
                    if take > 0:
                        ucost = l["purchase_cost"] if l["purchase_cost"] is not None else 0
                        vreg = d["vat_regime"] or "exempt"
                        exp_fr = compute_expiry_info(l["expiry"], l["expiry_date"])["expiry_fr"]
                        lines.append((drug_id, l["id"], take, d["price"], ucost, vreg, f"{d['name']} (Lot {l['lot_no']} - Exp {exp_fr})"))
                        if regime == "psychotropic":
                            psychotropic_lines.append((drug_id, l["id"], take))
                        total_cost += ucost * take
                        if vreg == "taxable":
                            line_amt = d["price"] * take
                            vat_total += int(round(line_amt * vat_rate / (100.0 + vat_rate)))
                        needed -= take
                        if needed == 0:
                            break
                if needed > 0:
                    raise Conflict(f"Stock insuffisant ou lots périmés pour : {d['name']} (manque {needed} boîte(s))")
                total += d["price"] * qty

            # Contrôle réglementaire ordonnance / psychotropes (P0.4 + Complément 3)
            pinfo = prescription_info or {}
            presc_row = None
            prescribed_ids = set()
            if prescription_id:
                presc_row = c.execute(
                    "SELECT id, drug_id, items_json, delivered_items_json, refills_left, status FROM prescriptions WHERE id=? AND pharmacy_id=?",
                    (prescription_id, ph)
                ).fetchone()
                if not presc_row:
                    raise Denied("Ordonnance introuvable dans votre organisation.")
                try:
                    p_items = json.loads(presc_row["items_json"] or "[]")
                except Exception:
                    p_items = []
                prescribed_ids = {int(x["drug_id"]) for x in p_items if x.get("drug_id")}
                if not prescribed_ids and presc_row["drug_id"]:
                    prescribed_ids = {int(presc_row["drug_id"])}
                for did_sold, _, _, _, _, _, _ in lines:
                    dr_reg = c.execute("SELECT name, prescription_regime FROM drugs WHERE id=? AND pharmacy_id=?", (did_sold, ph)).fetchone()
                    if dr_reg and (dr_reg["prescription_regime"] or "free") in ("prescription", "psychotropic"):
                        if did_sold not in prescribed_ids:
                            raise Conflict(f"Le médicament « {dr_reg['name']} » ne figure pas sur l'ordonnance #{prescription_id}.")
            elif needs_prescription:
                if not (pinfo.get("patient_name") and pinfo.get("doctor_name") and pinfo.get("prescription_date")):
                    raise Conflict("Ordonnance obligatoire : renseignez le patient, le médecin prescripteur et la date de l'ordonnance.")
            if needs_psychotropic and not (pinfo.get("register_no")):
                raise Conflict("Ordonnancier obligatoire : saisissez le numéro d'ordonnancier pour ce produit psychotrope / stupéfiant.")

            total_after_discount = max(0, total - int(discount))
            if insurer_id:
                ins_row = c.execute("SELECT default_coverage_pct FROM insurers WHERE id=? AND pharmacy_id=?", (int(insurer_id), ph)).fetchone()
                if not ins_row:
                    raise Denied("Organisme payeur introuvable dans votre organisation.")
                cov_pct = int(ins_row["default_coverage_pct"] or 0)
                ins_part = int(round(total_after_discount * cov_pct / 100.0))
                pat_part = total_after_discount - ins_part
            else:
                ins_part = max(0, min(total_after_discount, int(insurer_part or 0)))
                pat_part = total_after_discount - ins_part if patient_part is None else int(patient_part)

            paid_amt = pat_part if paid is None else int(paid)
            if paid_amt < pat_part:
                raise Conflict(f"Montant payé insuffisant ({paid_amt} < {pat_part})")
            change = paid_amt - pat_part

            if not payment_status:
                if is_offline and method in ("om", "mtn_momo", "orange_money"):
                    payment_status = "manually_recorded"
                else:
                    payment_status = "provider_confirmed"

            prefix = "OFF-" if is_offline else "CL-"
            seq = c.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=?", (ph,)).fetchone()[0] + 1
            rcpt_no = f"{prefix}{dt.datetime.now(TZ).strftime('%Y%m%d')}-{seq:04d}"

            sid = c.execute("""
                INSERT INTO sales(pharmacy_id, branch_id, user_id, customer_id, idem, receipt_no, total, total_cost, discount, method, paid, change, payment_status, is_offline, insurer_id, insurer_part, patient_part, momo_operator, payment_ref, vat_amount, ts)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (ph, bid, u["id"], customer_id, idem, rcpt_no, total_after_discount, total_cost, int(discount), method, paid_amt, change, payment_status, is_offline, insurer_id, ins_part, pat_part, momo_operator, payment_ref, vat_total, now())).lastrowid

            for did, lid, q, pr, uc, vreg, lbl in lines:
                c.execute("INSERT INTO sale_lines(sale_id, pharmacy_id, drug_id, lot_id, qty, price, unit_cost, vat_regime, label) VALUES(?,?,?,?,?,?,?,?,?)",
                          (sid, ph, did, lid, q, pr, uc, vreg, lbl))
                c.execute("UPDATE lots SET qty=qty-? WHERE id=? AND pharmacy_id=?", (q, lid, ph))
                c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                          (ph, bid, lid, "out", q, f"Vente #{rcpt_no}", u["id"], now()))

            for did, lid, q in psychotropic_lines:
                c.execute("""
                    INSERT INTO psychotropic_register(pharmacy_id, branch_id, sale_id, drug_id, lot_id, qty, patient_name, doctor_name, prescription_date, register_no, user_id, ts)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """, (ph, bid, sid, did, lid, q, pinfo.get("patient_name", ""), pinfo.get("doctor_name", ""),
                      pinfo.get("prescription_date", ""), pinfo.get("register_no", ""), u["id"], now()))

            if prescription_id and presc_row:
                try:
                    prev_deliv = set(int(x) for x in json.loads(presc_row["delivered_items_json"] or "[]"))
                except Exception:
                    prev_deliv = set()
                sold_ids = {int(ln[0]) for ln in lines}
                all_deliv = prev_deliv | (sold_ids & prescribed_ids)
                if prescribed_ids and not prescribed_ids.issubset(all_deliv):
                    c.execute(
                        "UPDATE prescriptions SET delivered_items_json=?, status='partial' WHERE id=? AND pharmacy_id=?",
                        (json.dumps(sorted(all_deliv)), prescription_id, ph)
                    )
                elif presc_row["refills_left"] > 0:
                    new_refills = presc_row["refills_left"] - 1
                    new_status = "completed" if new_refills == 0 else "active"
                    c.execute(
                        "UPDATE prescriptions SET refills_left=?, status=?, delivered_items_json='[]' WHERE id=? AND pharmacy_id=?",
                        (new_refills, new_status, prescription_id, ph)
                    )

            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise

    audit_pharmacy(c, u, "sale", {
        "sale_id": sid, "receipt_no": rcpt_no, "total": total_after_discount,
        "method": method, "momo_operator": momo_operator, "payment_ref": payment_ref,
        "is_offline": is_offline, "prescription": needs_prescription, "psychotropic": needs_psychotropic
    })
    return sid

def receipt(c, u, sale_id, reprint=False):
    need_pharmacy(c, u, "own_sales")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        s = c.execute("""
            SELECT s.*, u.username as cashier_name
            FROM sales s JOIN users u ON u.id=s.user_id
            WHERE s.id=? AND s.pharmacy_id=?
        """, (sale_id, ph)).fetchone()
        if not s:
            raise Denied("Reçu introuvable ou accès non autorisé.")
        p = c.execute("SELECT * FROM pharmacies WHERE id=?", (ph,)).fetchone()
        lines = c.execute("SELECT * FROM sale_lines WHERE sale_id=? AND pharmacy_id=?", (sale_id, ph)).fetchall()
        customer = None
        if s["customer_id"]:
            cust = c.execute("SELECT name, phone FROM customers WHERE id=? AND pharmacy_id=?", (s["customer_id"], ph)).fetchone()
            if cust:
                customer = dict(cust)

        if reprint:
            audit_pharmacy(c, u, "receipt_reprint", {"sale_id": sale_id, "receipt_no": s["receipt_no"]})

        d_str, t_str, full_ts = format_ts_details(s["ts"])
        return {
            "pharmacy": {
                "name": p["name"], "address": p["address"], "tax_id": p["tax_id"], "rccm": p["rccm"] or "",
                "phone": p["phone"] or "", "footer": p["footer"], "currency": p["currency"] or "FCFA",
                "format": p["receipt_format"] or "80mm"
            },
            "receipt_no": s["receipt_no"],
            "date": d_str,
            "time": t_str,
            "full_timestamp": full_ts,
            "cashier": s["cashier_name"],
            "customer": customer,
            "is_offline": bool(s["is_offline"]),
            "payment_status": s["payment_status"],
            "reprint": reprint,
            "total": s["total"],
            "discount": s["discount"],
            "method": s["method"],
            "insurer_id": s["insurer_id"],
            "insurer_part": s["insurer_part"] or 0,
            "patient_part": s["patient_part"] if s["patient_part"] is not None else s["total"],
            "paid": s["paid"],
            "change": s["change"],
            "lines": [dict(l) for l in lines]
        }

METHOD_LABELS_FR = {
    "cash": "Espèces", "orange_money": "Orange Money", "om": "Orange Money",
    "mtn_momo": "MTN MoMo", "card": "Carte bancaire", "tiers_payant": "Tiers payant"
}

def sales_list(c, u, limit=200, offset=0):
    if u.get("role") not in ("owner", "branch_manager", "accountant", "auditor"):
        need_pharmacy(c, u, "own_sales")
    ph = u["pharmacy_id"]
    lim = max(1, min(1000, int(limit or 200)))
    off = max(0, int(offset or 0))
    with DB_LOCK:
        if u["role"] in ("owner", "branch_manager", "accountant", "auditor"):
            rows = c.execute("""
                SELECT s.*, u.username as cashier_name
                FROM sales s JOIN users u ON u.id=s.user_id
                WHERE s.pharmacy_id=? ORDER BY s.ts DESC, s.id DESC LIMIT ? OFFSET ?
            """, (ph, lim, off)).fetchall()
        else:
            rows = c.execute("""
                SELECT s.*, u.username as cashier_name
                FROM sales s JOIN users u ON u.id=s.user_id
                WHERE s.pharmacy_id=? AND s.user_id=? ORDER BY s.ts DESC, s.id DESC LIMIT ? OFFSET ?
            """, (ph, u["id"], lim, off)).fetchall()
        results = []
        for r in rows:
            d_str, t_str, full_ts = format_ts_details(r["ts"])
            item = dict(r)
            if u["role"] == "cashier":
                item.pop("total_cost", None)
            item["date_str"] = d_str
            item["time_str"] = t_str
            item["full_ts"] = full_ts
            item["method_label"] = "Tiers payant" if (r["insurer_part"] or 0) > 0 and r["method"] == "tiers_payant" else METHOD_LABELS_FR.get(r["method"], r["method"] or "-")
            results.append(item)
        return results

# --- FINANCES, CLÔTURE DE CAISSE & DÉPENSES ---

def perform_cash_closing(c, u, initial_cash, counted_cash):
    need_pharmacy(c, u, "cash_count")
    ph = u["pharmacy_id"]
    bid = u.get("branch_id")
    with DB_LOCK:
        today_date = dt.datetime.now(TZ).date().isoformat()
        sales_today = c.execute("SELECT method, total FROM sales WHERE pharmacy_id=? AND ts LIKE ?", (ph, f"{today_date}%")).fetchall()
        cash_sales = sum(s["total"] for s in sales_today if s["method"] == "cash")
        total_om = sum(s["total"] for s in sales_today if s["method"] in ("om", "mtn_momo", "orange_money"))
        total_card = sum(s["total"] for s in sales_today if s["method"] == "card")
        total_day = sum(s["total"] for s in sales_today)
        expenses_today = c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE pharmacy_id=? AND ts LIKE ?", (ph, f"{today_date}%")).fetchone()[0]
        theoretical_cash = initial_cash + cash_sales - expenses_today
        diff_cash = counted_cash - theoretical_cash
        cid = c.execute("""
            INSERT INTO cash_closings(pharmacy_id, branch_id, user_id, date_str, initial_cash, counted_cash, theoretical_cash, diff_cash, total_om, total_card, total_day, ts)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (ph, bid, u["id"], today_date, initial_cash, counted_cash, theoretical_cash, diff_cash, total_om, total_card, total_day, now())).lastrowid
    audit_pharmacy(c, u, "cash_closing", {"closing_id": cid, "diff_cash": diff_cash, "total_day": total_day})
    return {
        "closing_id": cid, "date": today_date, "initial_cash": initial_cash, "cash_sales": cash_sales,
        "expenses_today": expenses_today, "counted_cash": counted_cash, "theoretical_cash": theoretical_cash,
        "diff_cash": diff_cash, "total_om": total_om, "total_card": total_card, "total_day": total_day,
        "status": "balanced" if diff_cash == 0 else ("surplus" if diff_cash > 0 else "shortage")
    }

def record_expense(c, u, amount, category, description, frequency="ponctuelle", start_date=None, end_date=None):
    need_pharmacy(c, u, "expenses")
    if amount <= 0:
        raise Conflict("Montant invalide")
    ts_now = now()
    s_date = (start_date or ts_now)[:10]
    e_date = (end_date or "")[:10]
    with DB_LOCK:
        eid = c.execute(
            "INSERT INTO expenses(pharmacy_id, branch_id, user_id, amount, category, description, frequency, start_date, end_date, ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (u["pharmacy_id"], u.get("branch_id"), u["id"], int(amount), category, description, frequency, s_date, e_date, ts_now)
        ).lastrowid
    audit_pharmacy(c, u, "expense_create", {"amount": amount, "category": category, "desc": description, "frequency": frequency, "start_date": s_date, "end_date": e_date})
    return eid

def list_expenses(c, u):
    need_pharmacy(c, u, "finance_view")
    with DB_LOCK:
        rows = c.execute("SELECT * FROM expenses WHERE pharmacy_id=? ORDER BY ts DESC, id DESC LIMIT 200", (u["pharmacy_id"],)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["start_date"] = (d.get("start_date") or d.get("ts") or "")[:10]
            d["end_date"] = (d.get("end_date") or "")[:10]
            d["date_fr"], _, d["ts_fr"] = format_ts_details(r["ts"])
            out.append(d)
        return out

def update_expense(c, u, expense_id, amount, category, description, frequency="ponctuelle", start_date=None, end_date=None):
    need_pharmacy(c, u, "expenses")
    if int(amount) <= 0:
        raise Conflict("Montant invalide")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        old = c.execute("SELECT * FROM expenses WHERE id=? AND pharmacy_id=?", (expense_id, ph)).fetchone()
        if not old:
            raise Denied("Charge introuvable.")
        s_date = (start_date if start_date is not None else (old["start_date"] or old["ts"] or ""))[:10]
        e_date = (end_date if end_date is not None else (old["end_date"] or ""))[:10]
        c.execute("UPDATE expenses SET amount=?, category=?, description=?, frequency=?, start_date=?, end_date=? WHERE id=? AND pharmacy_id=?",
                  (int(amount), category, description, frequency, s_date, e_date, expense_id, ph))
    audit_pharmacy(c, u, "expense_update", {"expense_id": expense_id, "amount": amount, "category": category},
                   prev_val=str(old["amount"]), new_val=str(amount))
    return {"status": "ok"}

def delete_expense(c, u, expense_id):
    need_pharmacy(c, u, "expenses")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        old = c.execute("SELECT * FROM expenses WHERE id=? AND pharmacy_id=?", (expense_id, ph)).fetchone()
        if not old:
            raise Denied("Charge introuvable.")
        c.execute("DELETE FROM expenses WHERE id=? AND pharmacy_id=?", (expense_id, ph))
    audit_pharmacy(c, u, "expense_delete", {"expense_id": expense_id, "amount": old["amount"], "category": old["category"]})
    return {"status": "ok"}

def _prev_month_equiv_dates(today=None):
    """Retourne (cur_start, cur_end, prev_start, prev_end) à période équivalente (ex: 01/12-05/12 vs 01/11-05/11)."""
    if today is None:
        today = dt.datetime.now(TZ).date()
    cur_start = today.replace(day=1)
    last_prev = cur_start - dt.timedelta(days=1)
    prev_start = last_prev.replace(day=1)
    prev_end = prev_start.replace(day=min(today.day, last_prev.day))
    return cur_start.isoformat(), today.isoformat(), prev_start.isoformat(), prev_end.isoformat()

def _compute_period_expenses(c, ph, s_date, e_date, period="all"):
    """Impute les charges ponctuelles à leur date et les charges mensuelles sur chaque mois couvert."""
    import calendar as _cal
    full_months = period in ("month", "prev_month", "all")
    rule_label = "Charges du mois imputées en totalité" if full_months else "Charges mensuelles calculées au prorata des jours"
    s_d = dt.date.fromisoformat(s_date[:10])
    e_d = dt.date.fromisoformat(e_date[:10])
    if e_d < s_d:
        return {}, 0, rule_label
    rows = c.execute("SELECT amount, category, frequency, start_date, end_date, ts FROM expenses WHERE pharmacy_id=?", (ph,)).fetchall()
    by_cat = {}
    for r in rows:
        amt = int(r["amount"] or 0)
        cat = r["category"] or "Autres"
        freq = (r["frequency"] or "ponctuelle").strip().lower()
        exp_s = (r["start_date"] or r["ts"] or "")[:10]
        if not exp_s:
            continue
        exp_sd = dt.date.fromisoformat(exp_s)
        exp_e = (r["end_date"] or "")[:10]
        exp_ed = dt.date.fromisoformat(exp_e) if exp_e else None
        if freq != "mensuelle":
            if s_d <= exp_sd <= e_d:
                by_cat[cat] = by_cat.get(cat, 0) + amt
        else:
            eff_s = max(s_d, exp_sd)
            eff_e = min(e_d, exp_ed) if exp_ed else e_d
            if eff_e < eff_s:
                continue
            y, m = eff_s.year, eff_s.month
            while (y, m) <= (eff_e.year, eff_e.month):
                m_days = _cal.monthrange(y, m)[1]
                m_first = dt.date(y, m, 1)
                m_last = dt.date(y, m, m_days)
                cov_s = max(eff_s, m_first)
                cov_e = min(eff_e, m_last)
                if cov_e >= cov_s:
                    if full_months:
                        by_cat[cat] = by_cat.get(cat, 0) + amt
                    else:
                        days_cov = (cov_e - cov_s).days + 1
                        by_cat[cat] = by_cat.get(cat, 0) + int(round(amt * days_cov / m_days))
                if m == 12:
                    y, m = y + 1, 1
                else:
                    m += 1
    return by_cat, sum(by_cat.values()), rule_label

def get_finance_pnl(c, u, period="all", start_date=None, end_date=None):
    """Compte de résultat réel basé sur le coût d'achat des lots, avec période, charges et ventilation TVA."""
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    today = dt.datetime.now(TZ).date()

    if period == "today":
        s_date = e_date = today.isoformat()
    elif period == "7d":
        s_date = (today - dt.timedelta(days=6)).isoformat()
        e_date = today.isoformat()
    elif period == "month":
        s_date = today.replace(day=1).isoformat()
        e_date = today.isoformat()
    elif period == "prev_month":
        first_this = today.replace(day=1)
        last_prev = first_this - dt.timedelta(days=1)
        s_date = last_prev.replace(day=1).isoformat()
        e_date = last_prev.isoformat()
    elif period == "custom" and start_date and end_date:
        s_date, e_date = start_date[:10], end_date[:10]
    else:
        min_row = c.execute("SELECT MIN(substr(ts,1,10)) as min_d FROM sales WHERE pharmacy_id=?", (ph,)).fetchone()
        s_date = (min_row["min_d"] if min_row and min_row["min_d"] else today.isoformat())
        e_date = today.isoformat()

    with DB_LOCK:
        sales_rows = c.execute("""
            SELECT id, total, total_cost, vat_amount
            FROM sales
            WHERE pharmacy_id=? AND substr(ts,1,10)>=? AND substr(ts,1,10)<=?
        """, (ph, s_date, e_date)).fetchall()

        revenue = sum(r["total"] for r in sales_rows)
        cogs = sum(r["total_cost"] for r in sales_rows)
        vat_collected = sum(r["vat_amount"] or 0 for r in sales_rows)

        sale_ids = [r["id"] for r in sales_rows]
        exempt_rev, taxable_rev, missing_cost_cnt = 0, 0, 0
        if sale_ids:
            placeholders = ",".join("?" for _ in sale_ids)
            lines = c.execute(f"SELECT qty, price, unit_cost, vat_regime FROM sale_lines WHERE pharmacy_id=? AND sale_id IN ({placeholders})", (ph, *sale_ids)).fetchall()
            for ln in lines:
                amt = ln["qty"] * ln["price"]
                if (ln["vat_regime"] or "exempt") == "taxable":
                    taxable_rev += amt
                else:
                    exempt_rev += amt
                if ln["unit_cost"] is None or ln["unit_cost"] <= 0:
                    missing_cost_cnt += 1

        gross_profit = revenue - cogs
        margin_pct = round((gross_profit / revenue) * 100, 1) if revenue > 0 else 0.0

        expenses_by_cat, expenses, expense_rule_label = _compute_period_expenses(c, ph, s_date, e_date, period)
        net_profit = gross_profit - expenses
        days_in_m = calendar.monthrange(today.year, today.month)[1]
        elapsed_d = max(1, today.day)
        if period == "month" and elapsed_d < days_in_m:
            proj_rev = int(round(revenue * days_in_m / elapsed_d))
            proj_gp = int(round(gross_profit * days_in_m / elapsed_d))
            proj_net = proj_gp - expenses
        else:
            proj_rev = revenue
            proj_net = net_profit

        inv_val = c.execute("SELECT COALESCE(SUM(qty * purchase_cost), 0) FROM lots WHERE pharmacy_id=? AND qty>0 AND status='ok'", (ph,)).fetchone()[0]
        p_cfg = c.execute("SELECT vat_rate FROM pharmacies WHERE id=?", (ph,)).fetchone()
        vat_rate = float(p_cfg["vat_rate"]) if p_cfg and p_cfg["vat_rate"] is not None else 19.25

        return {
            "period": period,
            "start_date": s_date,
            "end_date": e_date,
            "total_revenue": revenue,
            "exempt_revenue": exempt_rev,
            "taxable_revenue": taxable_rev,
            "vat_rate": vat_rate,
            "vat_collected": vat_collected,
            "cogs": cogs,
            "gross_profit": gross_profit,
            "gross_margin_pct": margin_pct,
            "incomplete_cost_data": missing_cost_cnt > 0,
            "missing_cost_lines_count": missing_cost_cnt,
            "operating_expenses": expenses,
            "expenses_by_category": expenses_by_cat,
            "expense_rule_label": expense_rule_label,
            "net_profit": net_profit,
            "projected_month_revenue": proj_rev,
            "projected_month_net_profit": proj_net,
            "inventory_valuation": inv_val
        }

# --- TABLEAU DE BORD PROPRIÉTAIRE OFFICINE ---

def owner_dashboard_stats(c, u):
    need_pharmacy(c, u, "reports")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        today = dt.datetime.now(TZ).date()
        today_date = today.isoformat()
        yesterday_date = (today - dt.timedelta(days=1)).isoformat()

        sales_today = c.execute("SELECT s.*, u.username as cashier_name FROM sales s JOIN users u ON u.id=s.user_id WHERE s.pharmacy_id=? AND s.ts LIKE ? ORDER BY s.id DESC", (ph, f"{today_date}%")).fetchall()
        sales_yesterday = c.execute("SELECT total FROM sales WHERE pharmacy_id=? AND ts LIKE ?", (ph, f"{yesterday_date}%")).fetchall()

        total_revenue_today = sum(s["total"] for s in sales_today)
        total_cost_today = sum(s["total_cost"] for s in sales_today)
        gross_profit_today = total_revenue_today - total_cost_today
        missing_cost_today = c.execute("""
            SELECT COUNT(*) FROM sale_lines sl
            JOIN sales s ON s.id=sl.sale_id
            WHERE sl.pharmacy_id=? AND s.ts LIKE ? AND (sl.unit_cost IS NULL OR sl.unit_cost<=0)
        """, (ph, f"{today_date}%")).fetchone()[0]
        total_revenue_yesterday = sum(s["total"] for s in sales_yesterday)

        cur_m_start, cur_m_end, prev_m_start, prev_m_end = _prev_month_equiv_dates(today)
        month_revenue = c.execute("SELECT COALESCE(SUM(total),0) FROM sales WHERE pharmacy_id=? AND substr(ts,1,10)>=? AND substr(ts,1,10)<=?", (ph, cur_m_start, cur_m_end)).fetchone()[0]
        prev_month_equiv_revenue = c.execute("SELECT COALESCE(SUM(total),0) FROM sales WHERE pharmacy_id=? AND substr(ts,1,10)>=? AND substr(ts,1,10)<=?", (ph, prev_m_start, prev_m_end)).fetchone()[0]
        trend_pct = round(((month_revenue - prev_month_equiv_revenue) / prev_month_equiv_revenue) * 100, 1) if prev_month_equiv_revenue > 0 else 0.0
        count_sales_today = len(sales_today)
        avg_basket_today = int(total_revenue_today / count_sales_today) if count_sales_today > 0 else 0

        pay_methods = {"cash": 0, "orange_money": 0, "mtn_momo": 0, "card": 0, "tiers_payant": 0}
        for s in sales_today:
            m = "orange_money" if s["method"] in ("om", "orange_money") else (s["method"] or "cash")
            pay_methods[m] = pay_methods.get(m, 0) + s["total"]

        users = c.execute("SELECT id, username, role, active, fails FROM users WHERE pharmacy_id=?", (ph,)).fetchall()
        logins_today = c.execute("SELECT DISTINCT user_id FROM user_logins WHERE pharmacy_id=? AND ts LIKE ? AND action='login'", (ph, f"{today_date}%")).fetchall()
        active_users_today = len(set(r[0] for r in logins_today)) or 1

        closings_today = c.execute("SELECT * FROM cash_closings WHERE pharmacy_id=? AND date_str=? ORDER BY id DESC LIMIT 1", (ph, today_date)).fetchone()
        cash_discrepancy = closings_today["diff_cash"] if closings_today else 0

        low_stock_drugs = c.execute("""
            SELECT d.id, d.name, d.min_stock, COALESCE(SUM(l.qty),0) as current_stock
            FROM drugs d
            LEFT JOIN lots l ON l.drug_id=d.id AND l.pharmacy_id=? AND l.status='ok' AND l.qty>0 AND l.expiry_date>=?
            WHERE d.pharmacy_id=?
            GROUP BY d.id
            HAVING current_stock <= d.min_stock
        """, (ph, today_date, ph)).fetchall()

        p_info = c.execute("SELECT * FROM pharmacies WHERE id=?", (ph,)).fetchone()
        warn_d = str(p_info["expiry_warn_days"] if p_info and p_info["expiry_warn_days"] else 90)
        expiring_list = list_expiring_lots(c, u, days_filter=warn_d)

        recent_sales = []
        for s in sales_today[:15]:
            d_str, t_str, f_str = format_ts_details(s["ts"])
            recent_sales.append({
                "id": s["id"], "receipt_no": s["receipt_no"], "cashier": s["cashier_name"],
                "total": s["total"], "method": s["method"], "time": t_str, "date": d_str, "full_time": f_str
            })

        return {
            "today_date": today.strftime("%d/%m/%Y"),
            "total_revenue_today": total_revenue_today,
            "month_revenue": month_revenue,
            "prev_month_equiv_revenue": prev_month_equiv_revenue,
            "estimated_profit": gross_profit_today,
            "incomplete_cost_data": missing_cost_today > 0,
            "missing_cost_lines_count": missing_cost_today,
            "trend_pct": trend_pct,
            "count_sales_today": count_sales_today,
            "avg_basket_today": avg_basket_today,
            "payment_methods": pay_methods,
            "active_employees_ratio": f"{active_users_today} / {len(users)}",
            "cash_discrepancy": cash_discrepancy,
            "low_stock_count": len(low_stock_drugs),
            "expiring_count": len(expiring_list),
            "expiring_lots": expiring_list,
            "recent_sales": recent_sales,
            "pharmacy": dict(p_info) if p_info else {}
        }

# --- PATIENTS, ORDONNANCES & CONFIDENTIALITÉ ---

def list_customers(c, u):
    need_pharmacy(c, u, "customers")
    with DB_LOCK:
        rows = [dict(r) for r in c.execute("SELECT * FROM customers WHERE pharmacy_id=? ORDER BY name", (u["pharmacy_id"],)).fetchall()]
    audit_pharmacy(c, u, "patient_list_access", {"count": len(rows)})
    return rows

def create_customer(c, u, name, phone, allergies="", insurance_info="", consent_sms=1):
    need_pharmacy(c, u, "customers")
    with DB_LOCK:
        cid = c.execute("INSERT INTO customers(pharmacy_id, name, phone, allergies, insurance_info, consent_sms, ts) VALUES(?,?,?,?,?,?,?)",
                        (u["pharmacy_id"], name, phone, allergies, insurance_info, int(consent_sms), now())).lastrowid
    audit_pharmacy(c, u, "customer_create", {"customer_id": cid})
    return cid

def list_prescriptions(c, u, customer_id=None):
    need_pharmacy(c, u, "prescriptions")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        sql = """
            SELECT p.*, c.name as customer_name, c.phone as customer_phone, d.name as drug_name
            FROM prescriptions p
            JOIN customers c ON c.id=p.customer_id AND c.pharmacy_id=p.pharmacy_id
            JOIN drugs d ON d.id=p.drug_id AND d.pharmacy_id=p.pharmacy_id
            WHERE p.pharmacy_id=?
        """
        params = [ph]
        if customer_id:
            sql += " AND p.customer_id=?"
            params.append(customer_id)
        sql += " ORDER BY p.id DESC"
        raw = c.execute(sql, tuple(params)).fetchall()
        rows = []
        for r in raw:
            item = dict(r)
            try:
                items = json.loads(item.get("items_json") or "[]")
            except Exception:
                items = []
            if not items:
                items = [{"drug_id": item["drug_id"], "drug_name": item["drug_name"], "posology": item.get("posology", ""), "qty": 1, "refills_total": item.get("refills_total", 1)}]
            item["items"] = items
            rows.append(item)
    audit_pharmacy(c, u, "prescription_access", {"count": len(rows)})
    return rows

def list_prescriptions_for_pos(c, u):
    """Liste les ordonnances actives ou transmises pour chargement en 1 clic au POS."""
    need_pharmacy(c, u, "sell")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        raw = c.execute("""
            SELECT p.*, c.name as customer_name, c.phone as customer_phone, d.name as drug_name
            FROM prescriptions p
            JOIN customers c ON c.id=p.customer_id AND c.pharmacy_id=p.pharmacy_id
            JOIN drugs d ON d.id=p.drug_id AND d.pharmacy_id=p.pharmacy_id
            WHERE p.pharmacy_id=? AND p.status IN ('active','pending_validation','partial')
            ORDER BY p.id DESC LIMIT 50
        """, (ph,)).fetchall()
        out = []
        for r in raw:
            item = dict(r)
            try:
                items = json.loads(item.get("items_json") or "[]")
            except Exception:
                items = []
            if not items:
                items = [{"drug_id": item["drug_id"], "drug_name": item["drug_name"], "posology": item.get("posology", ""), "qty": 1}]
            item["items"] = items
            out.append(item)
        return out

def create_prescription(c, u, customer_id, doctor, drug_id, posology, refills_total, expiry_date):
    need_pharmacy(c, u, "prescriptions")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        if not c.execute("SELECT 1 FROM customers WHERE id=? AND pharmacy_id=?", (customer_id, ph)).fetchone():
            raise Denied("Patient introuvable dans votre organisation.")
        if not c.execute("SELECT 1 FROM drugs WHERE id=? AND pharmacy_id=?", (drug_id, ph)).fetchone():
            raise Denied("Médicament introuvable dans votre organisation.")
        pid = c.execute("""
            INSERT INTO prescriptions(pharmacy_id, customer_id, doctor, drug_id, posology, refills_total, refills_left, expiry_date, ts)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (ph, customer_id, doctor, drug_id, posology, refills_total, refills_total, expiry_date, now())).lastrowid
    audit_pharmacy(c, u, "prescription_create", {"prescription_id": pid})
    return pid

def send_automated_reminders(c, u):
    need_pharmacy(c, u, "notifs")
    sent = 0
    ph = u["pharmacy_id"]
    with DB_LOCK:
        prescs = c.execute("""
            SELECT p.*, c.name as customer_name, c.phone as customer_phone, d.name as drug_name
            FROM prescriptions p
            JOIN customers c ON c.id=p.customer_id AND c.pharmacy_id=p.pharmacy_id
            JOIN drugs d ON d.id=p.drug_id AND d.pharmacy_id=p.pharmacy_id
            WHERE p.pharmacy_id=? AND p.status='active' AND p.refills_left > 0 AND c.consent_sms=1
        """, (ph,)).fetchall()
        for p in prescs:
            msg = f"Bonjour {p['customer_name']}, votre traitement de {p['drug_name']} arrive à renouvellement. Il reste {p['refills_left']} renouvellement(s)."
            c.execute("INSERT INTO sms_notifs(pharmacy_id, customer_id, phone, message, status, ts) VALUES(?,?,?,?,?,?)",
                      (ph, p["customer_id"], p["customer_phone"], msg, "sent", now()))
            sent += 1
    audit_pharmacy(c, u, "reminders_sent", {"count": sent})
    return {"status": "ok", "reminders_sent": sent}

# --- AUDIT INTERNE & DÉTECTION D'ANOMALIES ANTIFRAUDE ---

AUDIT_ACTION_LABELS = {
    "sale": "Vente",
    "goods_receipt": "Réception fournisseur",
    "receipt_reprint": "Réimpression de ticket",
    "prescription_access": "Consultation des ordonnances",
    "prescription_intake": "Saisie d'ordonnance",
    "prescription_validate": "Validation d'ordonnance",
    "customer_create": "Création client",
    "customer_update": "Modification client",
    "patient_list_access": "Consultation répertoire clients",
    "settings_update": "Modification paramètres",
    "cash_closing": "Clôture de caisse",
    "cash_register_open": "Ouverture de caisse",
    "cash_register_close": "Fermeture de caisse",
    "user_create": "Création employé",
    "user_toggle_active": "Activation / Désactivation employé",
    "inventory_count": "Comptage inventaire",
    "approval_review": "Décision d'approbation",
    "expense_create": "Saisie de charge",
    "expense_update": "Modification d'une charge",
    "expense_delete": "Suppression d'une charge",
    "lot_status_change": "Changement statut de lot",
    "lot_location_update": "Changement d'emplacement",
    "subscription_renew": "Renouvellement abonnement",
    "drug_upsert": "Création / Modification médicament",
    "stock_import": "Import initial du stock (Excel/CSV)",
    "insurer_create": "Création d'un organisme payeur",
    "insurance_billed": "Facturation créance assurance",
    "insurance_paid": "Règlement créance assurance",
    "prescription_intake": "Saisie d'ordonnance",
    "prescription_validate": "Validation d'ordonnance",
    "approval_submit": "Soumission d'une demande",
    "user_update": "Modification d'un employé",
    "branch_create": "Création d'une succursale",
    "task_create": "Assignation d'une tâche",
    "task_complete": "Tâche terminée",
    "cash_register_open": "Ouverture de caisse",
    "cash_closing": "Clôture de caisse",
    "supplier_create": "Création fournisseur",
    "po_create": "Émission bon de commande",
    "destruction_pv_create": "PV de destruction des périmés",
    "supplier_return_create": "Retour fournisseur",
    "supplier_return_credit": "Avoir fournisseur",
    "login": "Connexion réussie",
    "login_failed": "Échec de connexion",
    "account_locked": "Compte verrouillé",
    "logout": "Déconnexion"
}

def _format_audit_sentence(action, data_str):
    try:
        d = json.loads(data_str or "{}")
    except Exception:
        return str(data_str or "")
    if action == "sale":
        m_map = {"cash": "Espèces", "orange_money": "Orange Money", "mtn_momo": "MTN MoMo", "om": "Mobile Money", "card": "Carte bancaire", "tiers_payant": "Tiers payant"}
        m_lbl = m_map.get(d.get("method", ""), d.get("method", ""))
        tot = f"{int(d.get('total', 0)):,}".replace(",", " ")
        extra = " (Ordonnance)" if d.get("prescription") else ""
        return f"Vente {d.get('receipt_no', '')} — {tot} FCFA — {m_lbl}{extra}"
    if action == "goods_receipt":
        return f"Réception {d.get('bl', '')} — {d.get('items_count', 0)} ligne(s) — {d.get('status', 'validée')}"
    if action == "receipt_reprint":
        return f"Réimpression du ticket {d.get('receipt_no', '')}"
    if action == "cash_register_close" or action == "cash_closing":
        return f"Clôture caisse — Écart : {d.get('diff_cash', 0)} FCFA"
    if action == "inventory_count":
        return f"Comptage lot #{d.get('lot_id', '')} — Écart : {d.get('discrepancy', 0)}"
    if action == "approval_review":
        return f"Demande #{d.get('request_id', '')} — Décision : {d.get('decision', '')}"
    if action == "expense_create":
        return f"Charge ({d.get('category', '')}) — {d.get('amount', 0)} FCFA"
    if action == "settings_update":
        return "Mise à jour des paramètres de l'officine"
    if action == "user_create":
        return f"Nouvel employé : {d.get('username', '')} ({d.get('role', '')})"
    if action == "prescription_access":
        return f"Consultation de {d.get('count', 0)} ordonnance(s)"
    if action == "customer_create":
        return f"Création du dossier client #{d.get('customer_id', '')}"
    if action == "customer_update":
        return f"Mise à jour du dossier client #{d.get('customer_id', '')}"
    if action == "login":
        return f"Connexion réussie ({d.get('username', '')}) — IP: {d.get('ip', '-')}"
    if action == "login_failed":
        return f"Mot de passe incorrect pour {d.get('username', '')} (échec #{d.get('fails', '')}) — IP: {d.get('ip', '-')}"
    if action == "account_locked":
        return f"Compte verrouillé après tentatives répétées ({d.get('username', '')}) — IP: {d.get('ip', '-')}"
    if action == "logout":
        return f"Déconnexion volontaire — IP: {d.get('ip', '-')}"
    if action == "insurer_create":
        return f"Nouvel organisme : {d.get('name', '')} ({d.get('coverage_pct', 80)} %)"
    if action == "prescription_intake":
        st_lbl = "en attente de validation" if d.get("status") == "pending_validation" else "validée"
        return f"Ordonnance n°{d.get('prescription_id', '')} — {d.get('items_count', 1)} médicament(s) — {st_lbl}"
    if action == "prescription_validate":
        return f"Ordonnance n°{d.get('prescription_id', '')} — {d.get('decision', '')}"
    if action == "lot_location_update":
        return f"Lot #{d.get('lot_id', '')} déplacé vers {d.get('storage_location', '')}"
    if action == "po_create":
        return f"Bon de commande {d.get('po_no', '')} ({d.get('supplier', '')}) — {d.get('total', 0)} FCFA"
    if action == "destruction_pv_create":
        return f"PV {d.get('pv_number', '')} — Valeur achat : {d.get('value', 0)} FCFA"
    if action == "supplier_return_create":
        return f"Retour fournisseur #{d.get('return_id', '')} — {d.get('total', 0)} FCFA"
    if action == "approval_submit":
        return f"Demande #{d.get('request_id', '')} ({d.get('type', '')})"
    if action == "cash_register_open":
        return f"Ouverture session #{d.get('session_id', '')} — Fond : {d.get('opening_balance', 0)} FCFA"
    if action == "insurance_paid":
        return f"Créance vente #{d.get('sale_id', '')} marquée encaissée"
    return ", ".join(f"{k}: {v}" for k, v in d.items()) if isinstance(d, dict) else str(d)

def get_audit_logs_and_anomalies(c, u, date_filter="", user_filter="", action_filter=""):
    need_pharmacy(c, u, "audit_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        sql = """
            SELECT a.*, u.username
            FROM audit a LEFT JOIN users u ON u.id=a.user_id
            WHERE a.pharmacy_id=?
        """
        params = [ph]
        if date_filter:
            sql += " AND substr(a.ts,1,10)=?"
            params.append(date_filter[:10])
        if user_filter:
            sql += " AND u.username=?"
            params.append(user_filter)
        if action_filter:
            sql += " AND a.action=?"
            params.append(action_filter)
        sql += " ORDER BY a.id DESC LIMIT 150"
        raw_logs = c.execute(sql, tuple(params)).fetchall()

        logs = []
        for r in raw_logs:
            item = dict(r)
            _, _, item["ts_fr"] = format_ts_details(r["ts"])
            item["action_label"] = AUDIT_ACTION_LABELS.get(r["action"], r["action"])
            item["detail_text"] = _format_audit_sentence(r["action"], r["data"])
            logs.append(item)

        anomalies = []
        reprints = c.execute("SELECT COUNT(*) FROM audit WHERE pharmacy_id=? AND action='receipt_reprint'", (ph,)).fetchone()[0]
        if reprints >= 3:
            anomalies.append({"type": "Réimpressions fréquentes", "severity": "medium", "detail": f"{reprints} réimpression(s) de tickets détectée(s)."})
        discrepancies = c.execute("SELECT COUNT(*) FROM cash_sessions WHERE pharmacy_id=? AND status='closed' AND diff_cash != 0", (ph,)).fetchone()[0]
        if discrepancies > 0:
            anomalies.append({"type": "Écarts de caisse", "severity": "high", "detail": f"{discrepancies} clôture(s) avec écart de caisse."})
        psycho_cnt = c.execute("SELECT COUNT(*) FROM psychotropic_register WHERE pharmacy_id=?", (ph,)).fetchone()[0]
        if psycho_cnt > 0:
            anomalies.append({"type": "Ventes de psychotropes", "severity": "info", "detail": f"{psycho_cnt} délivrance(s) inscrite(s) à l'ordonnancier."})
        adj_cnt = c.execute("SELECT COUNT(*) FROM approval_requests WHERE pharmacy_id=? AND request_type='inventory_adjustment'", (ph,)).fetchone()[0]
        if adj_cnt > 0:
            anomalies.append({"type": "Ajustements de stock", "severity": "medium", "detail": f"{adj_cnt} demande(s) d'ajustement d'inventaire."})
        fail_rows = c.execute("""
            SELECT u.username, COUNT(*) as cnt FROM audit a
            JOIN users u ON u.id=a.user_id
            WHERE a.pharmacy_id=? AND a.action IN ('login_failed','account_locked')
            GROUP BY a.user_id HAVING cnt >= 3
        """, (ph,)).fetchall()
        for fr in fail_rows:
            anomalies.append({"type": "Échecs de connexion répétés", "severity": "high", "detail": f"{fr['username']} : {fr['cnt']} tentative(s) échouée(s)."})
        off_hours = c.execute("""
            SELECT COUNT(*) FROM audit
            WHERE pharmacy_id=? AND action='login' AND (CAST(substr(ts,12,2) AS INT) < 7 OR CAST(substr(ts,12,2) AS INT) >= 22)
        """, (ph,)).fetchone()[0]
        if off_hours > 0:
            anomalies.append({"type": "Connexions hors horaires", "severity": "medium", "detail": f"{off_hours} connexion(s) détectée(s) entre 22h00 et 07h00."})
        return {"logs": logs, "anomalies": anomalies}

def list_employee_logins(c, u):
    need_pharmacy(c, u, "users_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        rows = c.execute("""
            SELECT ul.*, u.username, u.role
            FROM user_logins ul JOIN users u ON u.id=ul.user_id
            WHERE ul.pharmacy_id=? ORDER BY ul.id DESC LIMIT 40
        """, (ph,)).fetchall()
        results = []
        for r in rows:
            d_str, t_str, full_ts = format_ts_details(r["ts"])
            results.append({"id": r["id"], "username": r["username"], "role": r["role"], "action": r["action"], "date": d_str, "time": t_str})
        return results

# --- PARAMÈTRES, ABONNEMENT SASPAY & SUPPORT CLIENT ---

DEFAULT_SYSCOHADA = {
    "cash": "571100",
    "card": "521100",
    "orange_money": "585100",
    "mtn_momo": "585200",
    "Loyer": "622200",
    "Salaires": "661100",
    "Charges sociales / CNPS": "664000",
    "Électricité / ENEO": "605200",
    "Carburant groupe": "605300",
    "Gardiennage": "637000",
    "Internet": "628800",
    "Abonnement logiciel": "634300",
    "Impôts & taxes": "640000",
    "Autres": "658000"
}

def _get_syscohada_map(c, ph):
    row = c.execute("SELECT syscohada_accounts_json FROM pharmacies WHERE id=?", (ph,)).fetchone()
    cfg = dict(DEFAULT_SYSCOHADA)
    if row and row["syscohada_accounts_json"]:
        try:
            cfg.update(json.loads(row["syscohada_accounts_json"]))
        except Exception:
            pass
    return cfg

def get_pharmacy_settings(c, u):
    if not u or not u.get("pharmacy_id"):
        raise Denied("Accès réservé aux membres de l'officine.")
    with DB_LOCK:
        p = c.execute("SELECT * FROM pharmacies WHERE id=?", (u["pharmacy_id"],)).fetchone()
        res = dict(p) if p else {}
        res["syscohada_accounts"] = _get_syscohada_map(c, u["pharmacy_id"])
        res["syscohada_defaults"] = dict(DEFAULT_SYSCOHADA)
        if u["role"] != "owner":
            safe_keys = {
                "id", "name", "address", "city", "phone", "footer", "currency",
                "receipt_format", "allow_cashier_receive", "branches_enabled",
                "cash_discrepancy_threshold", "block_unclosed_register", "syscohada_accounts"
            }
            return {k: res[k] for k in safe_keys if k in res}
        return res

def update_pharmacy_settings(c, u, data):
    need_pharmacy(c, u, "pharmacy_all")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        fields = [
            "name", "address", "tax_id", "footer", "phone", "email", "city", "rccm",
            "currency", "receipt_format", "saspay_client_id", "saspay_secret", "saspay_mode",
            "allow_cashier_receive", "branches_enabled", "vat_rate", "expiry_crit_days",
            "expiry_warn_days", "owner_name", "ordre_no", "opening_auth", "whatsapp", "opening_hours",
            "cash_discrepancy_threshold", "block_unclosed_register", "cashier_inactivity_mins",
            "syscohada_accounts_json"
        ]
        if "syscohada_accounts" in data and isinstance(data["syscohada_accounts"], dict):
            data["syscohada_accounts_json"] = json.dumps(data["syscohada_accounts"])
        updates, vals = [], []
        for f in fields:
            if f in data:
                updates.append(f"{f}=?")
                if f in ("allow_cashier_receive", "branches_enabled", "expiry_crit_days", "expiry_warn_days",
                         "cash_discrepancy_threshold", "block_unclosed_register", "cashier_inactivity_mins"):
                    vals.append(int(data[f]))
                elif f == "vat_rate":
                    vals.append(float(data[f]))
                else:
                    vals.append(str(data[f]))
        if updates:
            vals.append(ph)
            c.execute(f"UPDATE pharmacies SET {', '.join(updates)} WHERE id=?", tuple(vals))
    audit_pharmacy(c, u, "settings_update", {"fields": list(data.keys()), "allow_cashier_receive": data.get("allow_cashier_receive")})
    return get_pharmacy_settings(c, u)

def pay_subscription_saspay(c, u, months, method, phone="", payment_ref=None):
    need_pharmacy(c, u, "pharmacy_all")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        pay_ref = payment_ref or f"SAS-{secrets.token_hex(4).upper()}-{now()[:10].replace('-','')}"
        # Idempotence contre les doubles callbacks de paiement
        existing = c.execute("SELECT id, amount, created_at FROM subscription_payments WHERE payment_ref=?", (pay_ref,)).fetchone()
        if existing:
            p = c.execute("SELECT subscription_expires_at FROM pharmacies WHERE id=?", (ph,)).fetchone()
            return {"status": "already_processed", "payment_ref": pay_ref, "amount": existing["amount"], "new_expiry": p["subscription_expires_at"]}

        p = c.execute("SELECT * FROM pharmacies WHERE id=?", (ph,)).fetchone()
        plan = c.execute("SELECT * FROM subscription_plans WHERE id=?", (p["subscription_plan_id"] or 1,)).fetchone()
        base_monthly = plan["monthly_price"] if plan else 35000
        amount = months * base_monthly
        if months == 3 and plan: amount = plan["quarterly_price"]
        elif months == 12 and plan: amount = plan["annual_price"]

        base_date = dt.datetime.now(TZ).date()
        if p and p["subscription_expires_at"]:
            try:
                parsed = dt.date.fromisoformat(p["subscription_expires_at"][:10])
                if parsed > base_date:
                    base_date = parsed
            except Exception:
                pass

        new_exp = (base_date + dt.timedelta(days=months * 30)).isoformat()
        inv_no = f"INV-{ph}-{now()[:10].replace('-','')}-{secrets.token_hex(2).upper()}"
        inv_id = c.execute("""
            INSERT INTO saas_invoices(pharmacy_id, invoice_no, plan_id, amount, status, period_start, period_end, created_at)
            VALUES(?,?,?,?,'paid',?,?,?)
        """, (ph, inv_no, p["subscription_plan_id"] or 1, amount, base_date.isoformat(), new_exp, now())).lastrowid

        c.execute("""
            INSERT INTO subscription_payments(pharmacy_id, invoice_id, amount, months, payment_method, payment_ref, provider, status, created_at)
            VALUES(?,?,?,?,?,?,'saspay','completed',?)
        """, (ph, inv_id, amount, months, method, pay_ref, now()))

        c.execute("UPDATE pharmacies SET subscription_status='active', subscription_expires_at=? WHERE id=?", (new_exp, ph))
    audit_pharmacy(c, u, "subscription_renew", {"months": months, "amount": amount, "ref": pay_ref})
    return {"status": "ok", "payment_ref": pay_ref, "invoice_no": inv_no, "amount": amount, "new_expiry": new_exp}

def submit_support_ticket(c, u, category, priority, subject, description):
    need_pharmacy(c, u, "stock_view")
    # Masquage automatique des éventuels numéros/emails patients avant transmission au support
    redacted = redact_pii(description)
    with DB_LOCK:
        tid = c.execute("""
            INSERT INTO support_tickets(pharmacy_id, created_by_user_id, category, priority, subject, description_redacted, status, created_at)
            VALUES(?,?,?,?,?,?, 'open', ?)
        """, (u["pharmacy_id"], u["id"], category, priority, subject, redacted, now())).lastrowid
    audit_pharmacy(c, u, "support_ticket_create", {"ticket_id": tid})
    return tid

# --- SYNCHRONISATION HORS-LIGNE (Isolation Stricte par Tenant) ---

def sync_push_events(c, u, device_uuid, events):
    need_pharmacy(c, u, "sell")
    ph = u["pharmacy_id"]
    processed_ids, conflicts = [], []
    with DB_LOCK:
        for ev in events:
            # Rejet strict si l'événement tente d'usurper un autre tenant
            ev_ph = ev.get("pharmacy_id")
            if ev_ph is not None and int(ev_ph) != ph:
                raise Denied("Violation d'isolation multi-tenant : tentative de synchronisation vers une autre pharmacie.")

            event_id = ev.get("event_id")
            event_type = ev.get("event_type", "sale")
            payload = ev.get("payload", {})

            existing = c.execute("SELECT id FROM sync_outbox_log WHERE pharmacy_id=? AND event_id=?", (ph, event_id)).fetchone()
            if existing:
                processed_ids.append(event_id)
                continue

            try:
                if event_type == "sale":
                    sell(c, u, payload["idem"], payload["items"], payload["method"],
                         paid=payload.get("paid"), customer_id=payload.get("customer_id"),
                         prescription_id=payload.get("prescription_id"), is_offline=1)
                elif event_type == "cash_closing":
                    perform_cash_closing(c, u, payload.get("initial_cash", 0), payload["counted_cash"])
                c.execute("""
                    INSERT INTO sync_outbox_log(pharmacy_id, device_uuid, event_id, event_type, payload, server_status, processed_at)
                    VALUES(?,?,?,?,?,'processed',?)
                """, (ph, device_uuid, event_id, event_type, json.dumps(payload), now()))
                processed_ids.append(event_id)
            except Exception as e:
                c.execute("""
                    INSERT INTO sync_outbox_log(pharmacy_id, device_uuid, event_id, event_type, payload, server_status, conflict_details, processed_at)
                    VALUES(?,?,?,?,?,'conflict',?,?)
                """, (ph, device_uuid, event_id, event_type, json.dumps(payload), str(e), now()))
                conflicts.append({"event_id": event_id, "error": str(e)})

        if device_uuid:
            dev = c.execute("SELECT id FROM device_enrollments WHERE pharmacy_id=? AND device_uuid=?", (ph, device_uuid)).fetchone()
            if dev:
                c.execute("UPDATE device_enrollments SET last_seen=? WHERE id=?", (now(), dev["id"]))
            else:
                c.execute("INSERT INTO device_enrollments(pharmacy_id, branch_id, device_uuid, device_name, last_seen, created_at) VALUES(?,?,?,?,?,?)",
                          (ph, u.get("branch_id"), device_uuid, "Terminal PWA", now(), now()))
    return {"processed": processed_ids, "conflicts": conflicts, "server_time": now()}

def sync_pull_delta(c, u, since=None, device_uuid=None):
    need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        drugs = list_drugs_with_stock(c, u)
        today = dt.datetime.now(TZ).date().isoformat()
        lots = [dict(r) for r in c.execute("SELECT * FROM lots WHERE pharmacy_id=? AND qty>0 AND expiry_date>=? AND status='ok'", (ph, today)).fetchall()]
        pharmacy = dict(c.execute("SELECT id, name, address, city, phone, tax_id, rccm, currency, receipt_format, footer, subscription_status, subscription_expires_at FROM pharmacies WHERE id=?", (ph,)).fetchone() or {})
        if device_uuid:
            dev = c.execute("SELECT id FROM device_enrollments WHERE pharmacy_id=? AND device_uuid=?", (ph, device_uuid)).fetchone()
            if not dev:
                c.execute("INSERT INTO device_enrollments(pharmacy_id, branch_id, device_uuid, device_name, last_seen, created_at) VALUES(?,?,?,?,?,?)",
                          (ph, u.get("branch_id"), device_uuid, "Terminal PWA", now(), now()))
            else:
                c.execute("UPDATE device_enrollments SET last_seen=? WHERE id=?", (now(), dev["id"]))
        return {"server_time": now(), "pharmacy": pharmacy, "drugs": drugs, "lots": lots}

# --- EXPORTS STRICTEMENT ISOLÉS PAR TENANT ---

def export_sales_csv(c, u):
    need_pharmacy(c, u, "exports")
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["N_Ticket", "Date_Vente", "Heure_Vente", "Employe", "Mode_Paiement", "Total_FCFA", "Recu_FCFA", "Monnaie_FCFA", "Hors_Ligne"])
    with DB_LOCK:
        for r in c.execute("SELECT s.*, u.username as cashier_name FROM sales s JOIN users u ON u.id=s.user_id WHERE s.pharmacy_id=? ORDER BY s.id DESC", (u["pharmacy_id"],)):
            d_str, t_str, _ = format_ts_details(r["ts"])
            w.writerow([r["receipt_no"], d_str, t_str, r["cashier_name"], r["method"], r["total"], r["paid"], r["change"], "OUI" if r["is_offline"] else "NON"])
    return out.getvalue()

def export_pharmacy_backup_json(c, u):
    """Portabilité des données : permet à une pharmacie d'exporter uniquement ses propres données."""
    need_pharmacy(c, u, "pharmacy_all")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        data = {
            "exported_at": now(),
            "pharmacy": dict(c.execute("SELECT * FROM pharmacies WHERE id=?", (ph,)).fetchone() or {}),
            "drugs": [dict(r) for r in c.execute("SELECT * FROM drugs WHERE pharmacy_id=?", (ph,)).fetchall()],
            "lots": [dict(r) for r in c.execute("SELECT * FROM lots WHERE pharmacy_id=?", (ph,)).fetchall()],
            "sales": [dict(r) for r in c.execute("SELECT * FROM sales WHERE pharmacy_id=?", (ph,)).fetchall()],
            "customers": [dict(r) for r in c.execute("SELECT * FROM customers WHERE pharmacy_id=?", (ph,)).fetchall()],
            "suppliers": [dict(r) for r in c.execute("SELECT * FROM suppliers WHERE pharmacy_id=?", (ph,)).fetchall()]
        }
    audit_pharmacy(c, u, "tenant_data_export", {"tables": list(data.keys())})
    return data

# ============================================================================
# WORKFLOWS OPÉRATIONNELS EMPLOYÉS, CAISSE INDIVIDUELLE, APPROBATIONS & TÂCHES
# ============================================================================

def _notify_pharmacy(c, ph, target_role, title, message, category="info", target_user_id=None):
    c.execute("""
        INSERT INTO operational_notifications(pharmacy_id, target_role, target_user_id, title, message, category, created_at)
        VALUES(?,?,?,?,?,?,?)
    """, (ph, target_role, target_user_id, title, message, category, now()))

FR_DAYS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
FR_MONTHS = ["", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

def format_fr_date_long(d):
    return f"{FR_DAYS[d.weekday()]} {d.day} {FR_MONTHS[d.month]} {d.year}"

def employee_workspace_summary(c, u):
    """Tableau de bord opérationnel dédié aux employés (sans exposer CA global ni marges)."""
    need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    today = dt.datetime.now(TZ).date()
    today_iso = today.isoformat()

    with DB_LOCK:
        cash_sess = c.execute("""
            SELECT id, status, opened_at
            FROM cash_sessions WHERE pharmacy_id=? AND user_id=? AND status='open'
            ORDER BY id DESC LIMIT 1
        """, (ph, u["id"])).fetchone()

        cash_info = None
        if cash_sess:
            _, _, open_fr = format_ts_details(cash_sess["opened_at"])
            try:
                open_d = dt.date.fromisoformat(cash_sess["opened_at"][:10])
                days_open = (today - open_d).days
            except Exception:
                days_open = 0
            cash_info = {
                "id": cash_sess["id"],
                "status": cash_sess["status"],
                "opened_at": cash_sess["opened_at"],
                "opened_at_fr": open_fr,
                "days_open": days_open,
                "is_overdue": days_open > 0
            }

        p = c.execute("SELECT name, city, expiry_warn_days FROM pharmacies WHERE id=?", (ph,)).fetchone()
        warn_d = str(p["expiry_warn_days"] if p and p["expiry_warn_days"] else 90)
        all_lots = list_expiring_lots(c, u, days_filter="3650")
        expired_count = sum(1 for l in all_lots if l["days_left"] < 0)
        expiring_30_count = sum(1 for l in all_lots if 0 <= l["days_left"] <= 30)
        expiring_90_count = sum(1 for l in all_lots if 31 <= l["days_left"] <= 90)
        expiring_count = sum(1 for l in all_lots if l["days_left"] <= int(warn_d))

        low_stock_count = c.execute("""
            SELECT COUNT(*) FROM (
                SELECT d.id, d.min_stock, COALESCE(SUM(l.qty),0) as stk
                FROM drugs d
                LEFT JOIN lots l ON l.drug_id=d.id AND l.pharmacy_id=? AND l.status='ok' AND l.qty>0 AND l.expiry_date>=?
                WHERE d.pharmacy_id=?
                GROUP BY d.id
                HAVING stk <= d.min_stock
            )
        """, (ph, today_iso, ph)).fetchone()[0]

        draft_receipts_count = c.execute("SELECT COUNT(*) FROM goods_receipts WHERE pharmacy_id=? AND status='draft'", (ph,)).fetchone()[0]
        pending_requests_count = c.execute("SELECT COUNT(*) FROM approval_requests WHERE pharmacy_id=? AND user_id=? AND status='pending'", (ph, u["id"])).fetchone()[0]
        pending_po = c.execute("SELECT COUNT(*) FROM purchase_orders WHERE pharmacy_id=? AND status IN ('approved','partial')", (ph,)).fetchone()[0]

        # Génération automatique quotidienne des tâches stock pour le magasinier
        if u.get("role") == "stock":
            auto_defs = []
            if expiring_30_count > 0:
                auto_defs.append((
                    f"{expiring_30_count} lot(s) expirent dans moins de 30 jours",
                    "Vérifier les lots critiques et préparer la mise en quarantaine si nécessaire.",
                    "high"
                ))
            if low_stock_count > 0:
                auto_defs.append((
                    f"{low_stock_count} produit(s) sous le seuil minimum",
                    "Contrôler les références en alerte et préparer un bon de commande fournisseur.",
                    "normal"
                ))
            for a_title, a_instr, a_prio in auto_defs:
                exists_auto = c.execute("""
                    SELECT id FROM employee_tasks
                    WHERE pharmacy_id=? AND assigned_to=? AND status='pending' AND created_at LIKE ? AND title=?
                """, (ph, u["id"], today_iso + "%", a_title)).fetchone()
                if not exists_auto:
                    c.execute("""
                        INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, status, created_at)
                        VALUES(?,?,?,?,?,?,?,'pending',?)
                    """, (ph, u.get("branch_id"), u["id"], u["id"], a_title, a_instr, a_prio, now()))

        tasks = [dict(r) for r in c.execute("""
            SELECT * FROM employee_tasks
            WHERE pharmacy_id=? AND (assigned_to=? OR assigned_to=0) AND status='pending'
            ORDER BY id DESC LIMIT 15
        """, (ph, u["id"])).fetchall()]

        notifs = [dict(r) for r in c.execute("""
            SELECT * FROM operational_notifications
            WHERE pharmacy_id=? AND (target_user_id=? OR target_role='all' OR target_role=?)
            ORDER BY id DESC LIMIT 15
        """, (ph, u["id"], u["role"])).fetchall()]

        return {
            "pharmacy_name": p["name"] if p else "Officine",
            "date_display": format_fr_date_long(today),
            "cash_session": cash_info,
            "expired_count": expired_count,
            "expiring_30_count": expiring_30_count,
            "expiring_90_count": expiring_90_count,
            "expiring_count": expiring_count,
            "low_stock_count": low_stock_count,
            "draft_receipts_count": draft_receipts_count,
            "pending_requests_count": pending_requests_count,
            "pending_deliveries_count": pending_po,
            "tasks": tasks,
            "notifications": notifs
        }

def open_cash_register(c, u, opening_balance):
    need_pharmacy(c, u, "cash_count")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        existing = c.execute("SELECT id FROM cash_sessions WHERE pharmacy_id=? AND user_id=? AND status='open'", (ph, u["id"])).fetchone()
        if existing:
            return existing["id"]
        sid = c.execute("""
            INSERT INTO cash_sessions(pharmacy_id, branch_id, user_id, opening_balance, status, opened_at)
            VALUES(?,?,?,?,'open',?)
        """, (ph, u.get("branch_id"), u["id"], int(opening_balance), now())).lastrowid
    audit_pharmacy(c, u, "cash_register_open", {"session_id": sid, "opening_balance": opening_balance})
    return sid

def get_my_cash_register(c, u):
    """Mode À L'AVEUGLE tant que la session est ouverte pour le caissier (Points B & C)."""
    need_pharmacy(c, u, "cash_count")
    ph = u["pharmacy_id"]
    today = dt.datetime.now(TZ).date()
    with DB_LOCK:
        sess = c.execute("SELECT * FROM cash_sessions WHERE pharmacy_id=? AND user_id=? ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END, id DESC LIMIT 1", (ph, u["id"])).fetchone()
        if not sess:
            return {"session": None, "blind_mode": True}
        sess_d = dict(sess)
        _, _, open_fr = format_ts_details(sess["opened_at"])
        try:
            days_open = (today - dt.date.fromisoformat(sess["opened_at"][:10])).days
        except Exception:
            days_open = 0
        sess_d["opened_at_fr"] = open_fr
        sess_d["days_open"] = days_open
        sess_d["is_overdue"] = (sess["status"] == "open" and days_open > 0)

        # Tant que la caisse est OUVERTE, un non-titulaire ne voit NI le fond initial NI les ventes attendues !
        if sess["status"] == "open" and u.get("role") not in ("owner", "accountant", "auditor"):
            return {
                "blind_mode": True,
                "session": {
                    "id": sess_d["id"], "status": "open", "opened_at": sess_d["opened_at"],
                    "opened_at_fr": open_fr, "days_open": days_open, "is_overdue": sess_d["is_overdue"]
                }
            }

        sales = c.execute("SELECT method, total, insurer_part FROM sales WHERE pharmacy_id=? AND user_id=? AND ts>=?",
                          (ph, u["id"], sess["opened_at"])).fetchall()
        cash_sales = sum(s["total"] - (s["insurer_part"] or 0) for s in sales if s["method"] == "cash")
        om_sales = sum(s["total"] for s in sales if s["method"] in ("om", "orange_money"))
        momo_sales = sum(s["total"] for s in sales if s["method"] == "mtn_momo")
        card_sales = sum(s["total"] for s in sales if s["method"] == "card")
        expected_cash = sess["opening_balance"] + cash_sales
        return {
            "blind_mode": False,
            "session": sess_d,
            "cash_sales": cash_sales,
            "om_sales": om_sales,
            "momo_sales": momo_sales,
            "card_sales": card_sales,
            "expected_cash": expected_cash
        }

def close_cash_register(c, u, counted_cash, comments="", billetage=None, declared_om=0, declared_momo=0, declared_card=0, declared_insurance=0):
    need_pharmacy(c, u, "cash_count")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        sess = c.execute("SELECT * FROM cash_sessions WHERE pharmacy_id=? AND user_id=? AND status='open' ORDER BY id DESC LIMIT 1", (ph, u["id"])).fetchone()
        if not sess:
            raise Conflict("Aucune session de caisse ouverte à clôturer.")

        # Calcul via billetage si fourni
        if isinstance(billetage, dict) and billetage:
            computed = (
                int(billetage.get("10000", 0)) * 10000 +
                int(billetage.get("5000", 0)) * 5000 +
                int(billetage.get("2000", 0)) * 2000 +
                int(billetage.get("1000", 0)) * 1000 +
                int(billetage.get("500", 0)) * 500 +
                int(billetage.get("coins", 0))
            )
            if computed > 0 or counted_cash is None:
                counted_cash = computed

        sales = c.execute("SELECT method, total, insurer_part FROM sales WHERE pharmacy_id=? AND user_id=? AND ts>=?", (ph, u["id"], sess["opened_at"])).fetchall()
        cash_sales = sum(s["total"] - (s["insurer_part"] or 0) for s in sales if s["method"] == "cash")
        om_sales = sum(s["total"] - (s["insurer_part"] or 0) for s in sales if s["method"] in ("om", "orange_money"))
        momo_sales = sum(s["total"] - (s["insurer_part"] or 0) for s in sales if s["method"] == "mtn_momo")
        card_sales = sum(s["total"] - (s["insurer_part"] or 0) for s in sales if s["method"] == "card")
        ins_sales = sum((s["insurer_part"] or 0) for s in sales)
        expected_cash = sess["opening_balance"] + cash_sales
        diff_cash = int(counted_cash) - expected_cash

        d_om = int(declared_om or 0)
        d_momo = int(declared_momo or 0)
        d_card = int(declared_card or 0)
        d_ins = int(declared_insurance or 0)

        p_cfg = c.execute("SELECT cash_discrepancy_threshold FROM pharmacies WHERE id=?", (ph,)).fetchone()
        thresh = int(p_cfg["cash_discrepancy_threshold"]) if p_cfg and p_cfg["cash_discrepancy_threshold"] is not None else 1000
        if abs(diff_cash) > thresh and not (comments or "").strip():
            raise Conflict(f"Écart de caisse ({diff_cash} FCFA) supérieur au seuil ({thresh} FCFA) : un commentaire justificatif est obligatoire.")

        c.execute("""
            UPDATE cash_sessions
            SET counted_cash=?, expected_cash=?, diff_cash=?, total_om=?, total_card=?,
                billetage_json=?, declared_om=?, declared_momo=?, declared_card=?, declared_insurance=?,
                status='closed', comments=?, closed_at=?
            WHERE id=? AND pharmacy_id=?
        """, (int(counted_cash), expected_cash, diff_cash, om_sales, card_sales,
              json.dumps(billetage or {}), int(declared_om or 0), int(declared_momo or 0),
              int(declared_card or 0), int(declared_insurance or 0), comments, now(), sess["id"], ph))

        c.execute("""
            INSERT INTO cash_closings(pharmacy_id, branch_id, user_id, date_str, initial_cash, counted_cash, theoretical_cash, diff_cash, total_om, total_card, total_day, ts)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (ph, u.get("branch_id"), u["id"], dt.datetime.now(TZ).date().isoformat(),
              sess["opening_balance"], int(counted_cash), expected_cash, diff_cash, om_sales, card_sales, cash_sales + om_sales + card_sales, now()))

        if diff_cash != 0:
            _notify_pharmacy(c, ph, "owner", "Écart de caisse signalé",
                             f"Clôture caisse par {u['username']} avec un écart de {diff_cash} FCFA.", "warning")

    audit_pharmacy(c, u, "cash_register_close", {"session_id": sess["id"], "diff_cash": diff_cash})
    return {
        "status": "closed", "expected_cash": expected_cash, "counted_cash": int(counted_cash),
        "diff_cash": diff_cash, "cash_sales": cash_sales,
        "expected_om": om_sales, "declared_om": d_om, "diff_om": d_om - om_sales, "om_sales": om_sales,
        "expected_momo": momo_sales, "declared_momo": d_momo, "diff_momo": d_momo - momo_sales,
        "expected_card": card_sales, "declared_card": d_card, "diff_card": d_card - card_sales, "card_sales": card_sales,
        "expected_insurance": ins_sales, "declared_insurance": d_ins, "diff_insurance": d_ins - ins_sales,
        "opening_balance": sess["opening_balance"], "comments": comments
    }

def list_expiring_lots(c, u, days_filter="90"):
    """Module dédié aux péremptions (source unique). Masque les coûts financiers aux employés non autorisés."""
    if u.get("role") not in ("owner", "branch_manager", "accountant", "auditor"):
        need_pharmacy(c, u, "stock_view")
    ph = u["pharmacy_id"]
    show_costs = u.get("role") in ("owner", "accountant", "auditor")

    with DB_LOCK:
        p_cfg = c.execute("SELECT expiry_crit_days, expiry_warn_days FROM pharmacies WHERE id=?", (ph,)).fetchone()
        crit_d = (p_cfg["expiry_crit_days"] if p_cfg and p_cfg["expiry_crit_days"] else 30)
        warn_d = (p_cfg["expiry_warn_days"] if p_cfg and p_cfg["expiry_warn_days"] else 90)

        rows = c.execute("""
            SELECT l.*, d.name as drug_name, d.dosage, d.form, d.pack
            FROM lots l
            JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.pharmacy_id=? AND l.qty>0
            ORDER BY l.expiry_date ASC
        """, (ph,)).fetchall()

        results = []
        for r in rows:
            info = compute_expiry_info(r["expiry"], r["expiry_date"], crit_days=crit_d, warn_days=warn_d)
            days_left = info["days_left"]

            include = False
            if days_filter == "expired":
                include = days_left < 0
            else:
                limit = int(days_filter)
                include = days_left <= limit

            if include:
                item = {
                    "id": r["id"], "drug_id": r["drug_id"], "drug_name": r["drug_name"],
                    "dosage": r["dosage"] or "", "form": r["form"] or "", "pack": r["pack"] or "",
                    "lot_no": r["lot_no"], "expiry": r["expiry"], "expiry_date": info["expiry_date"],
                    "expiry_fr": info["expiry_fr"], "qty": r["qty"],
                    "storage_location": r["storage_location"] or "Rayon Principal",
                    "days_left": days_left,
                    "lot_status": r["status"],
                    "status": info["status"],
                    "label": info["label"],
                    "expiry_status_code": info["status_code"], "expiry_status_label": info["status_label"]
                }
                if show_costs:
                    item["purchase_cost"] = r["purchase_cost"]
                    item["value_at_risk"] = r["qty"] * (r["purchase_cost"] or 0)
                results.append(item)
        return results

def receive_supplier_delivery(c, u, data):
    """Réception fournisseur multi-lignes (brouillon ou validation atomique) sans exposer les dettes."""
    need_pharmacy(c, u, "receive")
    ph = u["pharmacy_id"]
    bid = u.get("branch_id")
    supplier_name = data.get("supplier_name", "Fournisseur Standard")
    bl_number = data.get("bl_number", "")
    invoice_number = data.get("invoice_number", "")
    items = data.get("items", [])
    notes = data.get("notes", "")
    req_status = data.get("status", "accepted")
    if req_status not in ("draft", "accepted", "partial"):
        req_status = "accepted"
    if not items:
        raise Conflict("Aucun article dans le bon de livraison.")

    can_set_cost = u.get("role") in ("owner", "stock", "accountant", "branch_manager")
    today_iso = dt.datetime.now(TZ).date().isoformat()
    total_amount = 0

    with DB_LOCK:
        c.execute("BEGIN IMMEDIATE")
        try:
            if req_status in ("accepted", "partial"):
                for it in items:
                    did = int(it["drug_id"])
                    lot_no = it["lot_no"].strip()
                    expiry = it["expiry"].strip()
                    qty = int(it["qty"])
                    loc = it.get("storage_location", "Rayon Principal")
                    cond = it.get("condition", "ok")
                    if qty <= 0:
                        raise Conflict("Quantité invalide")
                    if not c.execute("SELECT 1 FROM drugs WHERE id=? AND pharmacy_id=?", (did, ph)).fetchone():
                        raise Denied("Médicament introuvable dans votre organisation.")

                    ed = parse_expiry(expiry).isoformat()
                    if ed < today_iso:
                        raise Conflict(f"Date de péremption déjà dépassée ({expiry}) pour le lot {lot_no} — réception refusée.")

                    cost = int(it.get("purchase_cost", 0)) if can_set_cost else 0
                    total_amount += cost * qty
                    status = "ok" if cond == "ok" else "damaged"

                    existing = c.execute("SELECT * FROM lots WHERE pharmacy_id=? AND drug_id=? AND lot_no=?", (ph, did, lot_no)).fetchone()
                    if existing:
                        c.execute("UPDATE lots SET qty=qty+?, storage_location=?, purchase_cost=CASE WHEN ?>0 THEN ? ELSE purchase_cost END WHERE id=?", (qty, loc, cost, cost, existing["id"]))
                        lid = existing["id"]
                    else:
                        lid = c.execute("""
                            INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost, storage_location, status)
                            VALUES(?,?,?,?,?,?,?,?,?,?)
                        """, (ph, bid, did, lot_no, expiry, ed, qty, cost, loc, status)).lastrowid

                    if cost > 0 and can_set_cost:
                        c.execute("UPDATE drugs SET purchase_price=? WHERE id=? AND pharmacy_id=?", (cost, did, ph))

                    c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                              (ph, bid, lid, "in", qty, f"BL:{bl_number} ({supplier_name}) [{status}]", u["id"], now()))

            gr_id = c.execute("""
                INSERT INTO goods_receipts(pharmacy_id, branch_id, user_id, supplier_name, bl_number, invoice_number, total_amount, items_json, notes, status, created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, (ph, bid, u["id"], supplier_name, bl_number, invoice_number, total_amount, json.dumps(items), notes, req_status, now())).lastrowid

            if req_status != "draft":
                _notify_pharmacy(c, ph, "owner", "Réception fournisseur enregistrée",
                                 f"BL {bl_number} ({supplier_name}) réceptionné par {u['username']} ({len(items)} ligne(s)).", "info")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    audit_pharmacy(c, u, "goods_receipt", {"receipt_id": gr_id, "bl": bl_number, "status": req_status, "items_count": len(items)})
    return {"receipt_id": gr_id, "status": req_status, "bl_number": bl_number, "supplier_name": supplier_name, "items_count": len(items), "created_at": now()}

def list_goods_receipts(c, u):
    if u.get("role") not in ("owner", "branch_manager", "stock", "pharmacist", "accountant", "auditor"):
        need_pharmacy(c, u, "receive")
    with DB_LOCK:
        rows = c.execute("""
            SELECT gr.*, u.username as receiver_name
            FROM goods_receipts gr JOIN users u ON u.id=gr.user_id
            WHERE gr.pharmacy_id=? ORDER BY gr.id DESC LIMIT 50
        """, (u["pharmacy_id"],)).fetchall()
        results = []
        for r in rows:
            item = dict(r)
            _, _, item["ts_fr"] = format_ts_details(r["created_at"])
            results.append(item)
        return results

def submit_inventory_count(c, u, lot_id, counted_qty, note=""):
    """L'employé saisit le comptage physique. Tout écart génère une demande d'approbation au titulaire."""
    need_pharmacy(c, u, "count")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        lot = c.execute("SELECT * FROM lots WHERE id=? AND pharmacy_id=?", (lot_id, ph)).fetchone()
        if not lot:
            raise Denied("Lot introuvable dans votre organisation.")
        sys_qty = lot["qty"]
        disc = int(counted_qty) - sys_qty
        cid = c.execute("""
            INSERT INTO inventory_counts(pharmacy_id, branch_id, user_id, drug_id, lot_id, system_qty, counted_qty, discrepancy, note, status, created_at)
            VALUES(?,?,?,?,?,?,?,?,?, ?, ?)
        """, (ph, u.get("branch_id"), u["id"], lot["drug_id"], lot_id, sys_qty, int(counted_qty), disc, note,
              "matched" if disc == 0 else "pending_review", now())).lastrowid

        req_id = None
        if disc != 0:
            payload = {"count_id": cid, "lot_id": lot_id, "lot_no": lot["lot_no"], "system_qty": sys_qty, "counted_qty": int(counted_qty), "discrepancy": disc}
            req_id = c.execute("""
                INSERT INTO approval_requests(pharmacy_id, branch_id, user_id, request_type, target_id, payload_json, reason, status, created_at)
                VALUES(?,?,?,'inventory_adjustment',?,?,?, 'pending', ?)
            """, (ph, u.get("branch_id"), u["id"], lot_id, json.dumps(payload), note or f"Écart inventaire physique ({disc:+d})", now())).lastrowid

            _notify_pharmacy(c, ph, "owner", "Écart d'inventaire à valider",
                             f"{u['username']} a compté {counted_qty} au lieu de {sys_qty} pour le lot {lot['lot_no']}.", "warning")
    audit_pharmacy(c, u, "inventory_count", {"count_id": cid, "lot_id": lot_id, "discrepancy": disc})
    return {"count_id": cid, "discrepancy": disc, "approval_request_id": req_id}

def list_physical_count_items(c, u, category=""):
    """Inventaire à l'aveugle (Point D) : masque la quantité système aux caissiers et magasiniers."""
    need_pharmacy(c, u, "count")
    ph = u["pharmacy_id"]
    show_sys = u.get("role") in ("owner", "auditor")
    with DB_LOCK:
        sql = """
            SELECT l.id, l.drug_id, l.lot_no, l.expiry, l.expiry_date, l.qty, l.storage_location,
                   d.name as drug_name, d.category, d.dosage, d.form
            FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.pharmacy_id=? AND l.qty>=0
        """
        params = [ph]
        if category:
            sql += " AND d.category=?"
            params.append(category)
        sql += " ORDER BY d.name, l.expiry_date"
        rows = c.execute(sql, tuple(params)).fetchall()
        results = []
        for r in rows:
            info = compute_expiry_info(r["expiry"], r["expiry_date"])
            item = {
                "id": r["id"], "drug_id": r["drug_id"], "drug_name": r["drug_name"],
                "category": r["category"] or "Général", "lot_no": r["lot_no"],
                "expiry": r["expiry"], "expiry_fr": info["expiry_fr"],
                "storage_location": r["storage_location"] or "Rayon Principal"
            }
            if show_sys:
                item["system_qty"] = r["qty"]
            results.append(item)
        return results

def submit_inventory_count_batch(c, u, items):
    """Soumission groupée de l'inventaire physique à l'aveugle (Point D)."""
    need_pharmacy(c, u, "count")
    if not items:
        raise Conflict("Aucune quantité saisie.")
    submitted, flagged = 0, 0
    for it in items:
        if it.get("counted_qty") is None or str(it.get("counted_qty")).strip() == "":
            continue
        res = submit_inventory_count(c, u, int(it["lot_id"]), int(it["counted_qty"]), it.get("note", ""))
        submitted += 1
        if res["discrepancy"] != 0:
            flagged += 1
    return {"submitted": submitted, "discrepancies_flagged": flagged}

def submit_approval_request(c, u, request_type, target_id, payload, reason):
    need_pharmacy(c, u, "requests")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        rid = c.execute("""
            INSERT INTO approval_requests(pharmacy_id, branch_id, user_id, request_type, target_id, payload_json, reason, status, created_at)
            VALUES(?,?,?,?,?,?,?, 'pending', ?)
        """, (ph, u.get("branch_id"), u["id"], request_type, target_id, json.dumps(payload), reason, now())).lastrowid
        _notify_pharmacy(c, ph, "owner", "Nouvelle demande d'approbation",
                         f"{u['username']} a soumis une demande ({request_type}).", "info")
    audit_pharmacy(c, u, "approval_submit", {"request_id": rid, "type": request_type})
    return rid

def list_approval_requests(c, u):
    ph = u["pharmacy_id"]
    is_approver = u.get("role") in ("owner", "branch_manager", "pharmacist")
    if not is_approver:
        need_pharmacy(c, u, "requests")
    with DB_LOCK:
        if is_approver:
            rows = c.execute("""
                SELECT ar.*, u.username as requester_name
                FROM approval_requests ar JOIN users u ON u.id=ar.user_id
                WHERE ar.pharmacy_id=? ORDER BY ar.id DESC LIMIT 60
            """, (ph,)).fetchall()
        else:
            rows = c.execute("""
                SELECT ar.*, u.username as requester_name
                FROM approval_requests ar JOIN users u ON u.id=ar.user_id
                WHERE ar.pharmacy_id=? AND ar.user_id=? ORDER BY ar.id DESC LIMIT 40
            """, (ph, u["id"])).fetchall()
        return [dict(r) for r in rows]

def review_approval_request(c, u, request_id, decision, review_note=""):
    """Seul le titulaire ou manager autorisé peut approuver/rejeter et appliquer l'ajustement."""
    if u.get("role") not in ("owner", "branch_manager"):
        raise Denied("Seul le titulaire ou responsable autorisé peut valider les ajustements.")
    if decision not in ("approved", "rejected", "returned"):
        raise Conflict("Décision invalide")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        c.execute("BEGIN IMMEDIATE")
        try:
            req = c.execute("SELECT * FROM approval_requests WHERE id=? AND pharmacy_id=?", (request_id, ph)).fetchone()
            if not req:
                raise Denied("Demande introuvable dans votre organisation.")
            if req["status"] != "pending":
                raise Conflict("Cette demande a déjà été traitée.")

            if decision == "approved" and req["request_type"] == "inventory_adjustment":
                payload = json.loads(req["payload_json"] or "{}")
                lot_id = int(req["target_id"])
                new_qty = int(payload["counted_qty"])
                lot = c.execute("SELECT qty FROM lots WHERE id=? AND pharmacy_id=?", (lot_id, ph)).fetchone()
                if lot:
                    diff = new_qty - lot["qty"]
                    c.execute("UPDATE lots SET qty=? WHERE id=? AND pharmacy_id=?", (new_qty, lot_id, ph))
                    c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                              (ph, req["branch_id"], lot_id, "adjust", diff, f"Ajustement approuvé #{request_id}", u["id"], now()))
                    if payload.get("count_id"):
                        c.execute("UPDATE inventory_counts SET status='approved' WHERE id=?", (payload["count_id"],))
            elif decision == "approved" and req["request_type"] == "stock_adjustment":
                payload = json.loads(req["payload_json"] or "{}")
                lot_id = int(req["target_id"])
                delta = int(payload["qty_delta"])
                lot = c.execute("SELECT qty FROM lots WHERE id=? AND pharmacy_id=?", (lot_id, ph)).fetchone()
                if lot:
                    new_qty = max(0, lot["qty"] + delta)
                    c.execute("UPDATE lots SET qty=? WHERE id=? AND pharmacy_id=?", (new_qty, lot_id, ph))
                    c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                              (ph, req["branch_id"], lot_id, "adjust", new_qty - lot["qty"], f"Ajustement ({payload.get('reason_code','')}) #{request_id}", u["id"], now()))
            elif req["request_type"] == "destruction_pv":
                pv_id = int(req["target_id"])
                c.execute("UPDATE destruction_reports SET status=?, approved_by=?, approved_at=? WHERE id=? AND pharmacy_id=?",
                          (decision, u["id"], now(), pv_id, ph))

            c.execute("""
                UPDATE approval_requests SET status=?, reviewed_by=?, review_note=?, reviewed_at=?
                WHERE id=? AND pharmacy_id=?
            """, (decision, u["id"], review_note, now(), request_id, ph))

            _notify_pharmacy(c, ph, "all", f"Demande {decision}",
                             f"Votre demande #{request_id} a été marquée : {decision}.", "info", target_user_id=req["user_id"])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    audit_pharmacy(c, u, "approval_review", {"request_id": request_id, "decision": decision})
    return {"status": decision}

def create_employee_task(c, u, assigned_to, title, instructions="", priority="normal", due_date=""):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist"):
        raise Denied("Permission requise pour assigner des tâches.")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        tid = c.execute("""
            INSERT INTO employee_tasks(pharmacy_id, branch_id, assigned_to, assigned_by, title, instructions, priority, due_date, status, created_at)
            VALUES(?,?,?,?,?,?,?,?,'pending',?)
        """, (ph, u.get("branch_id"), int(assigned_to), u["id"], title, instructions, priority, due_date, now())).lastrowid
        _notify_pharmacy(c, ph, "all", "Nouvelle tâche assignée", title, "info", target_user_id=int(assigned_to) if int(assigned_to) > 0 else None)
    audit_pharmacy(c, u, "task_create", {"task_id": tid, "title": title})
    return tid

def list_tasks(c, u):
    need_pharmacy(c, u, "tasks")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        if u.get("role") in ("owner", "branch_manager"):
            return [dict(r) for r in c.execute("""
                SELECT t.*, u.username as assignee_name
                FROM employee_tasks t LEFT JOIN users u ON u.id=t.assigned_to
                WHERE t.pharmacy_id=? ORDER BY t.id DESC LIMIT 50
            """, (ph,)).fetchall()]
        return [dict(r) for r in c.execute("""
            SELECT t.*, u.username as assignee_name
            FROM employee_tasks t LEFT JOIN users u ON u.id=t.assigned_to
            WHERE t.pharmacy_id=? AND (t.assigned_to=? OR t.assigned_to=0)
            ORDER BY t.id DESC LIMIT 50
        """, (ph, u["id"])).fetchall()]

def complete_employee_task(c, u, task_id, completion_note=""):
    need_pharmacy(c, u, "tasks")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        t = c.execute("SELECT * FROM employee_tasks WHERE id=? AND pharmacy_id=?", (task_id, ph)).fetchone()
        if not t:
            raise Denied("Tâche introuvable.")
        c.execute("UPDATE employee_tasks SET status='completed', completion_note=?, completed_at=? WHERE id=? AND pharmacy_id=?",
                  (completion_note, now(), task_id, ph))
    audit_pharmacy(c, u, "task_complete", {"task_id": task_id, "note": completion_note})
    return {"status": "completed"}

def list_customers_operational(c, u):
    """Séparation des données administratives (caissier) vs cliniques (pharmacien/titulaire)."""
    need_pharmacy(c, u, "customers")
    ph = u["pharmacy_id"]
    is_clinical = u.get("role") in ("owner", "pharmacist")
    with DB_LOCK:
        rows = [dict(r) for r in c.execute("SELECT * FROM customers WHERE pharmacy_id=? ORDER BY name", (ph,)).fetchall()]
        if not is_clinical:
            for r in rows:
                r.pop("allergies", None)  # Confidentialité clinique pour caissiers
        return rows

def update_customer(c, u, customer_id, data):
    need_pharmacy(c, u, "customers")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        cust = c.execute("SELECT * FROM customers WHERE id=? AND pharmacy_id=?", (customer_id, ph)).fetchone()
        if not cust:
            raise Denied("Client introuvable dans votre organisation.")
        c.execute("""
            UPDATE customers SET name=?, phone=?, insurance_info=?, consent_sms=?
            WHERE id=? AND pharmacy_id=?
        """, (data.get("name", cust["name"]), data.get("phone", cust["phone"]),
              data.get("insurance_info", cust["insurance_info"]), int(data.get("consent_sms", cust["consent_sms"])),
              customer_id, ph))
        if u.get("role") in ("owner", "pharmacist") and "allergies" in data:
            c.execute("UPDATE customers SET allergies=? WHERE id=? AND pharmacy_id=?", (data["allergies"], customer_id, ph))
    audit_pharmacy(c, u, "customer_update", {"customer_id": customer_id})
    return {"status": "ok"}

def get_customer_details(c, u, customer_id):
    need_pharmacy(c, u, "customers")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        cust = c.execute("SELECT * FROM customers WHERE id=? AND pharmacy_id=?", (customer_id, ph)).fetchone()
        if not cust:
            raise Denied("Client introuvable dans votre organisation.")
        cd = dict(cust)
        if u.get("role") not in ("owner", "pharmacist"):
            cd.pop("allergies", None)
        txs = [dict(r) for r in c.execute("SELECT id, receipt_no, total, method, ts FROM sales WHERE pharmacy_id=? AND customer_id=? ORDER BY id DESC LIMIT 20", (ph, customer_id)).fetchall()]
        cd["transactions"] = txs
        return cd

def intake_prescription(c, u, customer_id, doctor, drug_id=None, posology="", refills_total=1, expiry_date="2027-12-31", items=None, photo_data=""):
    """Permet à un employé (ou caissier) d'enregistrer et transmettre une ordonnance multi-médicaments au pharmacien."""
    need_pharmacy(c, u, "prescription_intake")
    ph = u["pharmacy_id"]
    status = "active" if u.get("role") in ("owner", "pharmacist") else "pending_validation"
    with DB_LOCK:
        if not c.execute("SELECT 1 FROM customers WHERE id=? AND pharmacy_id=?", (customer_id, ph)).fetchone():
            raise Denied("Patient introuvable dans votre organisation.")
        norm_items = []
        if items and isinstance(items, list):
            for it in items:
                did = int(it["drug_id"])
                dr = c.execute("SELECT id, name FROM drugs WHERE id=? AND pharmacy_id=?", (did, ph)).fetchone()
                if not dr:
                    raise Denied("Médicament introuvable dans votre organisation.")
                norm_items.append({
                    "drug_id": did,
                    "drug_name": dr["name"],
                    "posology": (it.get("posology") or "").strip(),
                    "qty": max(1, int(it.get("qty") or 1)),
                    "refills_total": max(1, int(it.get("refills_total") or 1))
                })
        elif drug_id:
            did = int(drug_id)
            dr = c.execute("SELECT id, name FROM drugs WHERE id=? AND pharmacy_id=?", (did, ph)).fetchone()
            if not dr:
                raise Denied("Médicament introuvable dans votre organisation.")
            norm_items.append({
                "drug_id": did, "drug_name": dr["name"],
                "posology": posology, "qty": 1, "refills_total": int(refills_total or 1)
            })
        if not norm_items:
            raise Conflict("Ajoutez au moins un médicament à l'ordonnance.")
        first = norm_items[0]
        pid = c.execute("""
            INSERT INTO prescriptions(pharmacy_id, customer_id, doctor, drug_id, posology, refills_total, refills_left, expiry_date, status, items_json, photo_data, ts)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (ph, customer_id, doctor, first["drug_id"], first["posology"], first["refills_total"], first["refills_total"],
              expiry_date, status, json.dumps(norm_items), photo_data or "", now())).lastrowid
        if status == "pending_validation":
            _notify_pharmacy(c, ph, "pharmacist", "Ordonnance à valider",
                             f"Ordonnance #{pid} ({len(norm_items)} médicament(s)) saisie par {u['username']} en attente de validation.", "info")
    audit_pharmacy(c, u, "prescription_intake", {"prescription_id": pid, "status": status, "items_count": len(norm_items)})
    return {"prescription_id": pid, "status": status, "items_count": len(norm_items)}

def validate_prescription(c, u, prescription_id, decision="active"):
    need_pharmacy(c, u, "clinical_validate")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        p = c.execute("SELECT id FROM prescriptions WHERE id=? AND pharmacy_id=?", (prescription_id, ph)).fetchone()
        if not p:
            raise Denied("Ordonnance introuvable.")
        c.execute("UPDATE prescriptions SET status=? WHERE id=? AND pharmacy_id=?", (decision, prescription_id, ph))
    audit_pharmacy(c, u, "prescription_validate", {"prescription_id": prescription_id, "status": decision})
    return {"status": decision}

def list_custom_roles(c, u):
    need_pharmacy(c, u, "pharmacy_all")
    with DB_LOCK:
        return [dict(r) for r in c.execute("SELECT * FROM custom_roles WHERE pharmacy_id=? ORDER BY id", (u["pharmacy_id"],)).fetchall()]

def create_custom_role(c, u, name, permissions_list):
    need_pharmacy(c, u, "pharmacy_all")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        try:
            rid = c.execute("INSERT INTO custom_roles(pharmacy_id, name, permissions_json) VALUES(?,?,?)",
                            (ph, name, json.dumps(list(permissions_list)))).lastrowid
        except Exception:
            raise Conflict("Un rôle personnalisé porte déjà ce nom.")
    audit_pharmacy(c, u, "custom_role_create", {"role_id": rid, "name": name})
    return rid

def list_psychotropic_register(c, u):
    """Ordonnancier des psychotropes / stupéfiants pour inspections."""
    need_pharmacy(c, u, "prescriptions")
    with DB_LOCK:
        rows = c.execute("""
            SELECT pr.*, d.name as drug_name, l.lot_no, s.receipt_no, u.username as dispenser
            FROM psychotropic_register pr
            JOIN drugs d ON d.id=pr.drug_id AND d.pharmacy_id=pr.pharmacy_id
            JOIN lots l ON l.id=pr.lot_id AND l.pharmacy_id=pr.pharmacy_id
            JOIN sales s ON s.id=pr.sale_id AND s.pharmacy_id=pr.pharmacy_id
            JOIN users u ON u.id=pr.user_id
            WHERE pr.pharmacy_id=?
            ORDER BY pr.id DESC LIMIT 200
        """, (u["pharmacy_id"],)).fetchall()
        results = []
        for r in rows:
            item = dict(r)
            _, _, item["ts_fr"] = format_ts_details(r["ts"])
            results.append(item)
        return results

def export_psychotropic_csv(c, u):
    need_pharmacy(c, u, "prescriptions")
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date_Delivrance", "N_Ordonnancier", "Patient", "Medecin", "Date_Ordonnance", "Medicament", "Lot", "Quantite", "Ticket", "Dispensateur"])
    for r in list_psychotropic_register(c, u):
        w.writerow([r["ts_fr"], r["register_no"], r["patient_name"], r["doctor_name"], r["prescription_date"], r["drug_name"], r["lot_no"], r["qty"], r["receipt_no"], r["dispenser"]])
    return out.getvalue()

# ============================================================================
# PHASE P2 : CATALOGUE CRUD, ASSURANCES / TIERS PAYANT, PERSONNEL & EXPORT STOCK
# ============================================================================

def upsert_drug(c, u, data):
    need_pharmacy(c, u, "receive")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        if data.get("id"):
            did = int(data["id"])
            if not c.execute("SELECT 1 FROM drugs WHERE id=? AND pharmacy_id=?", (did, ph)).fetchone():
                raise Denied("Médicament introuvable.")
            c.execute("""
                UPDATE drugs SET name=?, generic_name=?, dosage=?, form=?, pack=?, price=?, ref=?, barcode=?,
                    category=?, min_stock=?, reorder_threshold=?, prescription_regime=?, vat_regime=?,
                    purchase_price=?, approved_price=?, cold_chain=?, main_supplier=?, active=?
                WHERE id=? AND pharmacy_id=?
            """, (data["name"], data.get("generic_name", ""), data.get("dosage", ""), data.get("form", ""),
                  data.get("pack", ""), int(data["price"]), data.get("ref", ""), data.get("barcode", ""),
                  data.get("category", "Général"), int(data.get("min_stock", 10)), int(data.get("reorder_threshold", 15)),
                  data.get("prescription_regime", "free"), data.get("vat_regime", "exempt"),
                  int(data.get("purchase_price", 0)), int(data.get("approved_price", 0)),
                  int(data.get("cold_chain", 0)), data.get("main_supplier", ""), int(data.get("active", 1)),
                  did, ph))
        else:
            did = c.execute("""
                INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode,
                                  category, min_stock, reorder_threshold, prescription_regime, vat_regime,
                                  purchase_price, approved_price, cold_chain, main_supplier, active)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)
            """, (ph, data["name"], data.get("generic_name", ""), data.get("dosage", ""), data.get("form", ""),
                  data.get("pack", ""), int(data["price"]), data.get("ref", ""), data.get("barcode", ""),
                  data.get("category", "Général"), int(data.get("min_stock", 10)), int(data.get("reorder_threshold", 15)),
                  data.get("prescription_regime", "free"), data.get("vat_regime", "exempt"),
                  int(data.get("purchase_price", 0)), int(data.get("approved_price", 0)),
                  int(data.get("cold_chain", 0)), data.get("main_supplier", ""))).lastrowid
    audit_pharmacy(c, u, "drug_upsert", {"drug_id": did, "name": data["name"]})
    return did

def export_stock_valuation_csv(c, u):
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Medicament", "Lot", "Expiration", "Quantite", "Cout_Achat_Unitaire_FCFA", "Valeur_Stock_FCFA", "Statut"])
    with DB_LOCK:
        rows = c.execute("""
            SELECT l.*, d.name as drug_name
            FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.pharmacy_id=? AND l.qty>0 ORDER BY d.name, l.expiry_date
        """, (ph,)).fetchall()
        for r in rows:
            val = r["qty"] * (r["purchase_cost"] or 0)
            w.writerow([r["drug_name"], r["lot_no"], r["expiry"], r["qty"], r["purchase_cost"] or 0, val, r["status"]])
    return out.getvalue()

def list_insurers(c, u):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "cashier", "accountant", "auditor"):
        need_pharmacy(c, u, "stock_view")
    with DB_LOCK:
        return [dict(r) for r in c.execute("SELECT * FROM insurers WHERE pharmacy_id=? AND active=1 ORDER BY name", (u["pharmacy_id"],)).fetchall()]

def create_insurer(c, u, name, default_coverage_pct=80, phone="", email=""):
    need_pharmacy(c, u, "pharmacy_all")
    with DB_LOCK:
        iid = c.execute("INSERT INTO insurers(pharmacy_id, name, default_coverage_pct, phone, email) VALUES(?,?,?,?,?)",
                        (u["pharmacy_id"], name, int(default_coverage_pct), phone, email)).lastrowid
    audit_pharmacy(c, u, "insurer_create", {"insurer_id": iid, "name": name})
    return iid

def list_insurance_receivables(c, u):
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    today = dt.datetime.now(TZ).date()
    with DB_LOCK:
        rows = c.execute("""
            SELECT s.id, s.receipt_no, s.insurer_id, s.insurer_part, s.insurer_paid,
                   s.insurer_billed, s.insurer_paid_ref, s.insurer_paid_date, s.ts, i.name as insurer_name
            FROM sales s JOIN insurers i ON i.id=s.insurer_id AND i.pharmacy_id=s.pharmacy_id
            WHERE s.pharmacy_id=? AND s.insurer_part > 0
            ORDER BY s.ts DESC, s.id DESC
        """, (ph,)).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            try:
                age_days = (today - dt.date.fromisoformat(r["ts"][:10])).days
            except Exception:
                age_days = 0
            d["age_days"] = age_days
            d["bucket"] = "0-30 j" if age_days <= 30 else ("31-60 j" if age_days <= 60 else ("61-90 j" if age_days <= 90 else "> 90 j"))
            d["status_label"] = "Payée" if r["insurer_paid"] else ("Facturée" if r["insurer_billed"] else "À facturer")
            _, _, d["ts_fr"] = format_ts_details(r["ts"])
            results.append(d)
        return results

def mark_insurance_billed(c, u, sale_id):
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        c.execute("UPDATE sales SET insurer_billed=1 WHERE id=? AND pharmacy_id=?", (sale_id, ph))
    audit_pharmacy(c, u, "insurance_billed", {"sale_id": sale_id})
    return {"status": "ok"}

def mark_insurance_paid(c, u, sale_id, paid_ref="", paid_date=""):
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    pdate = (paid_date or "").strip() or dt.datetime.now(TZ).date().isoformat()
    with DB_LOCK:
        c.execute("UPDATE sales SET insurer_paid=1, insurer_billed=1, insurer_paid_ref=?, insurer_paid_date=? WHERE id=? AND pharmacy_id=?",
                  ((paid_ref or "").strip(), pdate, sale_id, ph))
    audit_pharmacy(c, u, "insurance_paid", {"sale_id": sale_id, "ref": paid_ref, "date": pdate})
    return {"status": "ok"}

def list_cash_closings_readonly(c, u):
    if u.get("role") not in ("owner", "branch_manager", "accountant", "auditor"):
        need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        rows = c.execute("""
            SELECT cs.*, u.username as cashier_name, u.full_name as cashier_full_name
            FROM cash_sessions cs JOIN users u ON u.id=cs.user_id
            WHERE cs.pharmacy_id=?
            ORDER BY cs.id DESC LIMIT 60
        """, (ph,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            _, _, d["opened_at_fr"] = format_ts_details(r["opened_at"] or "")
            _, _, d["closed_at_fr"] = format_ts_details(r["closed_at"] or "") if r["closed_at"] else ("", "", "-")
            out.append(d)
        return out

def get_accountant_dashboard(c, u):
    need_pharmacy(c, u, "finance_view")
    ph = u["pharmacy_id"]
    today = dt.datetime.now(TZ).date()
    _, _, prev_s, prev_e = _prev_month_equiv_dates(today)
    pnl_m = get_finance_pnl(c, u, "month")
    pnl_prev = get_finance_pnl(c, u, "custom", prev_s, prev_e)
    m_prefix = today.strftime("%Y-%m")
    with DB_LOCK:
        recv_rows = list_insurance_receivables(c, u)
        unpaid_recv = [r for r in recv_rows if not r.get("insurer_paid")]
        recv_total = sum(r["insurer_part"] for r in unpaid_recv)
        diff_month = c.execute("""
            SELECT COALESCE(SUM(ABS(diff_cash)),0) as abs_diff, COUNT(*) as cnt
            FROM cash_sessions WHERE pharmacy_id=? AND status='closed' AND diff_cash != 0 AND substr(closed_at,1,7)=?
        """, (ph, m_prefix)).fetchone()
    return {
        "month_revenue": pnl_m["total_revenue"],
        "prev_month_revenue": pnl_prev["total_revenue"],
        "prev_period_start": prev_s,
        "prev_period_end": prev_e,
        "expense_rule_label": pnl_m["expense_rule_label"],
        "gross_margin_pct": pnl_m["gross_margin_pct"],
        "vat_collected": pnl_m["vat_collected"],
        "exempt_revenue": pnl_m["exempt_revenue"],
        "taxable_revenue": pnl_m["taxable_revenue"],
        "month_expenses": pnl_m["operating_expenses"],
        "month_net_profit": pnl_m["net_profit"],
        "projected_month_revenue": pnl_m["projected_month_revenue"],
        "projected_month_net_profit": pnl_m["projected_month_net_profit"],
        "receivables_total": recv_total,
        "receivables_count": len(unpaid_recv),
        "cash_discrepancies_abs": diff_month["abs_diff"] if diff_month else 0,
        "cash_discrepancies_count": diff_month["cnt"] if diff_month else 0,
        "inventory_valuation": pnl_m["inventory_valuation"]
    }

def export_syscohada_csv(c, u, start_date=None, end_date=None):
    """Export comptable compatible SYSCOHADA (Date;Journal;Compte;Libellé;Débit;Crédit)."""
    if u.get("role") not in ("owner", "accountant", "auditor"):
        need_pharmacy(c, u, "exports")
    ph = u["pharmacy_id"]
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Date", "Journal", "Compte", "Libelle", "Debit", "Credit"])
    with DB_LOCK:
        acct_map = _get_syscohada_map(c, ph)
        sales = c.execute("""
            SELECT receipt_no, total, vat_amount, method, insurer_part, patient_part,
                   insurer_paid, insurer_paid_date, insurer_paid_ref, ts
            FROM sales WHERE pharmacy_id=? ORDER BY ts ASC
        """, (ph,)).fetchall()
        for s in sales:
            d = (s["ts"] or "")[:10]
            if start_date and d < start_date: continue
            if end_date and d > end_date: continue
            tot = int(s["total"] or 0)
            vat = int(s["vat_amount"] or 0)
            ht = tot - vat
            ins_p = int(s["insurer_part"] or 0)
            pat_p = tot - ins_p
            if pat_p > 0:
                m_key = "orange_money" if s["method"] in ("om", "orange_money") else s["method"]
                acct_pat = acct_map.get(m_key, acct_map.get("cash", "571100"))
                w.writerow([d, "VT", acct_pat, f"Vente {s['receipt_no']} (Part patient)", pat_p, 0])
            if ins_p > 0:
                w.writerow([d, "VT", "411100", f"Créance tiers payant {s['receipt_no']}", ins_p, 0])
            w.writerow([d, "VT", "701100", f"Ventes marchandises {s['receipt_no']}", 0, ht])
            if vat > 0:
                w.writerow([d, "VT", "443100", f"TVA collectée {s['receipt_no']}", 0, vat])
            if ins_p > 0 and s["insurer_paid"]:
                p_date = (s["insurer_paid_date"] or d)[:10]
                p_ref = s["insurer_paid_ref"] or s["receipt_no"]
                w.writerow([p_date, "BQ", acct_map.get("card", "521100"), f"Règlement assurance {p_ref}", ins_p, 0])
                w.writerow([p_date, "BQ", "411100", f"Apurement créance {s['receipt_no']}", 0, ins_p])

        recs = c.execute("SELECT supplier_name, bl_number, total_amount, created_at FROM goods_receipts WHERE pharmacy_id=? AND status='accepted'", (ph,)).fetchall()
        for r in recs:
            d = (r["created_at"] or "")[:10]
            amt = int(r["total_amount"] or 0)
            if amt > 0:
                w.writerow([d, "AC", "601100", f"Achat {r['supplier_name']} BL {r['bl_number']}", amt, 0])
                w.writerow([d, "AC", "401100", f"Fournisseur {r['supplier_name']} BL {r['bl_number']}", 0, amt])

        exps = c.execute("SELECT category, description, amount, payment_method, frequency, start_date, end_date, ts FROM expenses WHERE pharmacy_id=?", (ph,)).fetchall()
        exp_aliases = {
            "loyer": "Loyer", "salaires": "Salaires", "cnps": "Charges sociales / CNPS",
            "charges sociales / cnps": "Charges sociales / CNPS", "eneo": "Électricité / ENEO",
            "carburant": "Carburant groupe", "gardiennage": "Gardiennage", "internet": "Internet",
            "logiciel": "Abonnement logiciel", "impots": "Impôts & taxes", "autres": "Autres"
        }
        today_d = dt.datetime.now(TZ).date()
        max_exp_d = dt.date.fromisoformat(end_date[:10]) if end_date else today_d
        min_exp_d = dt.date.fromisoformat(start_date[:10]) if start_date else None
        for e in exps:
            amt = int(e["amount"] or 0)
            cat_key = exp_aliases.get((e["category"] or "").lower(), e["category"] or "Autres")
            exp_acct = acct_map.get(cat_key, acct_map.get("Autres", "658000"))
            pay_acct = acct_map.get("card", "521100") if (e["payment_method"] or "cash") != "cash" else acct_map.get("cash", "571100")
            exp_s = (e["start_date"] or e["ts"] or "")[:10]
            if not exp_s:
                continue
            exp_sd = dt.date.fromisoformat(exp_s)
            freq = (e["frequency"] or "ponctuelle").strip().lower()
            if freq != "mensuelle":
                if (not min_exp_d or exp_sd >= min_exp_d) and exp_sd <= max_exp_d:
                    w.writerow([exp_s, "CA", exp_acct, f"Charge {cat_key} - {e['description']}", amt, 0])
                    w.writerow([exp_s, "CA", pay_acct, f"Règlement charge {cat_key}", 0, amt])
            else:
                exp_e = (e["end_date"] or "")[:10]
                eff_e = min(max_exp_d, dt.date.fromisoformat(exp_e)) if exp_e else max_exp_d
                eff_s = max(exp_sd, min_exp_d) if min_exp_d else exp_sd
                if eff_e < eff_s:
                    continue
                y, m = eff_s.year, eff_s.month
                while (y, m) <= (eff_e.year, eff_e.month):
                    d_line = max(eff_s, dt.date(y, m, 1)).isoformat()
                    w.writerow([d_line, "CA", exp_acct, f"Charge {cat_key} ({y}-{m:02d}) - {e['description']}", amt, 0])
                    w.writerow([d_line, "CA", pay_acct, f"Règlement charge {cat_key} ({y}-{m:02d})", 0, amt])
                    if m == 12:
                        y, m = y + 1, 1
                    else:
                        m += 1
    return out.getvalue()

def export_finance_table_csv(c, u, kind="pnl", period="all", start_date=None, end_date=None, method_filter="", cashier_filter=""):
    if u.get("role") not in ("owner", "accountant", "auditor"):
        need_pharmacy(c, u, "exports")
    ph = u["pharmacy_id"]
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    if kind == "sales":
        w.writerow(["Ticket", "Date", "Caissier", "Mode", "Client", "Total", "Part assureur", "Part patient", "TVA (FCFA)"])
        with DB_LOCK:
            rows = c.execute("""
                SELECT s.*, u.username as cashier_name, COALESCE(c.name, '-') as customer_name
                FROM sales s
                JOIN users u ON u.id=s.user_id
                LEFT JOIN customers c ON c.id=s.customer_id
                WHERE s.pharmacy_id=?
                ORDER BY s.ts DESC, s.id DESC
            """, (ph,)).fetchall()
        for r in rows:
            d_iso = (r["ts"] or "")[:10]
            if start_date and d_iso < start_date: continue
            if end_date and d_iso > end_date: continue
            ml = "Tiers payant" if (r["insurer_part"] or 0) > 0 and r["method"] == "tiers_payant" else METHOD_LABELS_FR.get(r["method"], r["method"] or "-")
            if method_filter and ml != method_filter and r["method"] != method_filter: continue
            if cashier_filter and r["cashier_name"] != cashier_filter: continue
            _, _, ts_fr = format_ts_details(r["ts"])
            ins_p = int(r["insurer_part"] or 0)
            pat_p = int(r["total"] or 0) - ins_p
            w.writerow([r["receipt_no"], ts_fr, r["cashier_name"], ml, r["customer_name"], r["total"], ins_p, pat_p, r["vat_amount"] or 0])
    elif kind == "pnl":
        p = get_finance_pnl(c, u, period, start_date, end_date)
        w.writerow(["Rubrique", "Montant (FCFA)"])
        w.writerow(["Période", f"{p['start_date']} au {p['end_date']}"])
        w.writerow(["Chiffre d'affaires total", p["total_revenue"]])
        w.writerow(["CA exonéré", p["exempt_revenue"]])
        w.writerow(["CA taxable", p["taxable_revenue"]])
        w.writerow(["TVA collectée", p["vat_collected"]])
        w.writerow(["Coût d'achat des ventes (COGS)", p["cogs"]])
        w.writerow(["Marge brute", p["gross_profit"]])
        w.writerow(["Règle imputation charges", p["expense_rule_label"]])
        w.writerow(["Charges d'exploitation", p["operating_expenses"]])
        w.writerow(["Résultat net", p["net_profit"]])
    elif kind == "expenses":
        w.writerow(["Date", "Catégorie", "Description", "Fréquence", "Montant (FCFA)"])
        for e in list_expenses(c, u):
            freq_lbl = "Mensuelle" if (e.get("frequency") or "").lower() == "mensuelle" else "Ponctuelle"
            w.writerow([e["date_fr"], e["category"], e["description"], freq_lbl, e["amount"]])
    elif kind == "purchases":
        st_fr = {"accepted": "Validée", "draft": "Brouillon", "partial": "Partielle"}
        w.writerow(["Date", "Fournisseur", "N° BL", "N° Facture", "Statut", "Montant (FCFA)"])
        for g in list_goods_receipts(c, u):
            w.writerow([g["ts_fr"], g["supplier_name"], g["bl_number"], g.get("invoice_number", ""), st_fr.get(g["status"], g["status"]), g.get("total_amount", 0)])
    elif kind == "receivables":
        w.writerow(["Date", "Ticket", "Organisme", "Ancienneté (j)", "Statut", "Réf paiement", "Montant (FCFA)"])
        for r in list_insurance_receivables(c, u):
            w.writerow([r["ts_fr"], r["receipt_no"], r["insurer_name"], r["age_days"], r["status_label"], r.get("insurer_paid_ref", ""), r["insurer_part"]])
    return out.getvalue()

def update_user_details(c, u, user_id, data):
    need_pharmacy(c, u, "pharmacy_all")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        target = c.execute("SELECT * FROM users WHERE id=? AND pharmacy_id=?", (user_id, ph)).fetchone()
        if not target:
            raise Denied("Employé introuvable.")
        if data.get("role") in ("superadmin", "sales_rep", "support"):
            raise Denied("Rôle plateforme interdit.")
        if "role" in data or "full_name" in data or "email" in data:
            c.execute("UPDATE users SET role=?, full_name=?, email=? WHERE id=? AND pharmacy_id=?",
                      (data.get("role", target["role"]), data.get("full_name", target["full_name"]),
                       data.get("email", target["email"]), user_id, ph))
        if data.get("new_password"):
            validate_password_policy(data["new_password"])
            salt = secrets.token_hex(8)
            c.execute("UPDATE users SET salt=?, pw=?, fails=0 WHERE id=? AND pharmacy_id=?",
                      (salt, hpw(data["new_password"], salt), user_id, ph))
    audit_pharmacy(c, u, "user_update", {"target_user_id": user_id, "role": data.get("role")})
    return {"status": "ok"}

# --- OUTILS MÉTIER MAGASINIER (COMPLÉMENT 2 - PHASE M2) ---

def submit_stock_adjustment_request(c, u, lot_id, qty_delta, reason_code, note=""):
    need_pharmacy(c, u, "requests")
    if reason_code not in ("casse", "vol", "erreur", "perime"):
        raise Conflict("Motif d'ajustement invalide (casse, vol, erreur ou perime).")
    delta = int(qty_delta)
    if delta == 0:
        raise Conflict("La variation de quantité ne peut pas être nulle.")
    if not (note or "").strip():
        raise Conflict("Un motif détaillé est obligatoire pour demander un ajustement de stock.")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        lot = c.execute("""
            SELECT l.id, l.lot_no, l.qty, d.name as drug_name
            FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.id=? AND l.pharmacy_id=?
        """, (lot_id, ph)).fetchone()
        if not lot:
            raise Denied("Lot introuvable.")
    reason_txt = f"[{reason_code.upper()}] {lot['drug_name']} (Lot {lot['lot_no']}) : {delta:+d} unité(s) — {note.strip()}"
    rid = submit_approval_request(
        c, u, "stock_adjustment", lot_id,
        {"lot_id": lot_id, "qty_delta": delta, "reason_code": reason_code, "note": note.strip()},
        reason_txt
    )
    return {"request_id": rid, "status": "pending"}

_PO_SUGG_CACHE = {}

def suggest_purchase_orders(c, u):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "purchase_orders")
    ph = u["pharmacy_id"]
    br = u.get("branch_id")
    today = dt.datetime.now(TZ).date()
    today_iso = today.isoformat()
    since_30 = (today - dt.timedelta(days=30)).isoformat()
    cache_key = (ph, br, today_iso)
    import time as _time
    cached = _PO_SUGG_CACHE.get(cache_key)
    if cached and (_time.monotonic() - cached[0]) < 30.0:
        return cached[1]
    with DB_LOCK:
        drugs = c.execute(
            "SELECT id, ref, name, min_stock, purchase_price, price FROM drugs WHERE pharmacy_id=? AND (active IS NULL OR active=1) ORDER BY name",
            (ph,)
        ).fetchall()
        if br is not None:
            lot_rows = c.execute(
                "SELECT drug_id, COALESCE(SUM(qty),0) as sellable FROM lots WHERE pharmacy_id=? AND branch_id=? AND status='ok' AND qty>0 AND expiry_date>=? GROUP BY drug_id",
                (ph, br, today_iso)
            ).fetchall()
        else:
            lot_rows = c.execute(
                "SELECT drug_id, COALESCE(SUM(qty),0) as sellable FROM lots WHERE pharmacy_id=? AND status='ok' AND qty>0 AND expiry_date>=? GROUP BY drug_id",
                (ph, today_iso)
            ).fetchall()
        sellable_map = {r["drug_id"]: int(r["sellable"] or 0) for r in lot_rows}

        sold_rows = c.execute("""
            SELECT sl.drug_id, COALESCE(SUM(sl.qty),0) as sold_30
            FROM sale_lines sl
            JOIN sales s ON s.id=sl.sale_id
            WHERE sl.pharmacy_id=? AND s.pharmacy_id=? AND s.ts>=?
            GROUP BY sl.drug_id
        """, (ph, ph, since_30)).fetchall()
        sold_map = {r["drug_id"]: int(r["sold_30"] or 0) for r in sold_rows}

    suggestions = []
    for d in drugs:
        did = d["id"]
        sellable = sellable_map.get(did, 0)
        sold_30 = sold_map.get(did, 0)
        min_s = d["min_stock"] or 10
        target_qty = max(min_s * 2, sold_30)
        suggested = max(0, target_qty - sellable)
        if sellable <= min_s or suggested > 0:
            suggestions.append({
                "drug_id": did, "ref": d["ref"], "name": d["name"],
                "sellable": sellable, "min_stock": min_s, "sold_30d": sold_30,
                "suggested_qty": max(suggested, min_s), "unit_cost": d["purchase_price"] or int((d["price"] or 0) * 0.7)
            })
    _PO_SUGG_CACHE[cache_key] = (_time.monotonic(), suggestions)
    return suggestions

def create_purchase_order_by_name(c, u, supplier_name, items, notes=""):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "purchase_orders")
    sup_name = (supplier_name or "").strip() or "Laborex Cameroun"
    if not items:
        raise Conflict("Le bon de commande doit contenir au moins un produit.")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        sup = c.execute("SELECT id FROM suppliers WHERE pharmacy_id=? AND LOWER(name)=LOWER(?)", (ph, sup_name)).fetchone()
        if not sup:
            sup_id = c.execute("INSERT INTO suppliers(pharmacy_id, name) VALUES(?,?)", (ph, sup_name)).lastrowid
        else:
            sup_id = sup["id"]
        po_no = f"BC-{dt.datetime.now(TZ).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
        total_amt = sum(int(it["qty"]) * int(it.get("unit_cost", 0)) for it in items)
        po_id = c.execute("""
            INSERT INTO purchase_orders(pharmacy_id, branch_id, supplier_id, supplier_name, po_no, status, total_amount, notes, created_by, ts)
            VALUES(?,?,?,?,?,'approved',?,?,?,?)
        """, (ph, u.get("branch_id"), sup_id, sup_name, po_no, total_amt, notes, u["id"], now())).lastrowid
        for it in items:
            c.execute("""
                INSERT INTO purchase_order_lines(po_id, pharmacy_id, drug_id, qty_ordered, unit_cost)
                VALUES(?,?,?,?,?)
            """, (po_id, ph, int(it["drug_id"]), int(it["qty"]), int(it.get("unit_cost", 0))))
    audit_pharmacy(c, u, "po_create", {"po_id": po_id, "po_no": po_no, "supplier": sup_name, "total": total_amt})
    _PO_SUGG_CACHE.clear()
    return {"po_id": po_id, "po_no": po_no, "total_amount": total_amt}

def list_purchase_orders(c, u):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "purchase_orders")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        pos = c.execute("""
            SELECT po.*, COALESCE(NULLIF(po.supplier_name,''), s.name, 'Fournisseur') as sup_label
            FROM purchase_orders po LEFT JOIN suppliers s ON s.id=po.supplier_id
            WHERE po.pharmacy_id=? ORDER BY po.id DESC LIMIT 40
        """, (ph,)).fetchall()
        po_ids = [po["id"] for po in pos]
        lines_by_po = {}
        if po_ids:
            ph_q = ",".join("?" for _ in po_ids)
            all_lines = c.execute(f"""
                SELECT pol.*, dr.name as drug_name, dr.ref as drug_ref
                FROM purchase_order_lines pol JOIN drugs dr ON dr.id=pol.drug_id
                WHERE pol.pharmacy_id=? AND pol.po_id IN ({ph_q})
            """, (ph, *po_ids)).fetchall()
            for x in all_lines:
                lines_by_po.setdefault(x["po_id"], []).append(dict(x))
        out = []
        for po in pos:
            d = dict(po)
            _, _, d["ts_fr"] = format_ts_details(po["ts"])
            d["lines"] = lines_by_po.get(po["id"], [])
            out.append(d)
        return out

def list_destruction_pvs(c, u):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "block")
    ph = u["pharmacy_id"]
    today_iso = dt.datetime.now(TZ).date().isoformat()
    with DB_LOCK:
        expired_lots = c.execute("""
            SELECT l.id, l.drug_id, l.lot_no, l.expiry, l.expiry_date, l.qty, l.storage_location,
                   d.name as drug_name, d.purchase_price
            FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
            WHERE l.pharmacy_id=? AND l.qty>0 AND (l.expiry_date<? OR l.status IN ('blocked','recalled','damaged'))
            ORDER BY l.expiry_date ASC
        """, (ph, today_iso)).fetchall()
        pvs = c.execute("""
            SELECT dr.*, u.username as creator_name
            FROM destruction_reports dr JOIN users u ON u.id=dr.created_by
            WHERE dr.pharmacy_id=? ORDER BY dr.id DESC LIMIT 30
        """, (ph,)).fetchall()
        pv_list = []
        for p in pvs:
            d = dict(p)
            d["items"] = json.loads(p["items_json"] or "[]")
            _, _, d["created_at_fr"] = format_ts_details(p["created_at"])
            pv_list.append(d)
        return {"eligible_lots": [dict(x) for x in expired_lots], "reports": pv_list}

def create_destruction_pv(c, u, lot_ids, notes=""):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "block")
    if not lot_ids:
        raise Conflict("Sélectionnez au moins un lot à mettre en quarantaine / détruire.")
    ph = u["pharmacy_id"]
    pv_no = f"PV-DEST-{dt.datetime.now(TZ).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
    items = []
    total_val = 0
    with DB_LOCK:
        c.execute("BEGIN IMMEDIATE")
        try:
            for lid in lot_ids:
                lot = c.execute("""
                    SELECT l.*, d.name as drug_name, d.purchase_price
                    FROM lots l JOIN drugs d ON d.id=l.drug_id AND d.pharmacy_id=l.pharmacy_id
                    WHERE l.id=? AND l.pharmacy_id=? AND l.qty>0
                """, (int(lid), ph)).fetchone()
                if not lot:
                    continue
                q = lot["qty"]
                cost = lot["purchase_price"] or 0
                val = q * cost
                total_val += val
                items.append({"lot_id": lot["id"], "drug_name": lot["drug_name"], "lot_no": lot["lot_no"],
                              "expiry": lot["expiry"], "qty": q, "unit_cost": cost, "value": val})
                c.execute("""
                    INSERT INTO quarantine(lot_id, pharmacy_id, qty) VALUES(?,?,?)
                    ON CONFLICT(lot_id) DO UPDATE SET qty = quarantine.qty + excluded.qty
                """, (lot["id"], ph, q))
                c.execute("UPDATE lots SET qty=0, status='expired' WHERE id=? AND pharmacy_id=?", (lot["id"], ph))
                c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                          (ph, u.get("branch_id"), lot["id"], "quarantine", -q, pv_no, u["id"], now()))
            if not items:
                raise Conflict("Aucun lot éligible avec quantité > 0.")
            pv_id = c.execute("""
                INSERT INTO destruction_reports(pharmacy_id, pv_number, created_by, status, total_purchase_value, items_json, notes, created_at)
                VALUES(?,?,?,'pending',?,?,?,?)
            """, (ph, pv_no, u["id"], total_val, json.dumps(items), notes, now())).lastrowid
            c.execute("""
                INSERT INTO approval_requests(pharmacy_id, branch_id, user_id, request_type, target_id, payload_json, reason, status, created_at)
                VALUES(?,?,?,?,?,?,?, 'pending', ?)
            """, (ph, u.get("branch_id"), u["id"], "destruction_pv", pv_id, json.dumps({"pv_number": pv_no, "total_value": total_val}),
                  f"Validation PV de destruction {pv_no} ({len(items)} lot(s), valeur achat {total_val} FCFA)", now()))
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    audit_pharmacy(c, u, "destruction_pv_create", {"pv_id": pv_id, "pv_number": pv_no, "value": total_val})
    return {"pv_id": pv_id, "pv_number": pv_no, "total_purchase_value": total_val, "items": items}

def list_supplier_returns(c, u):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "receive")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        rows = c.execute("SELECT * FROM supplier_returns WHERE pharmacy_id=? ORDER BY id DESC LIMIT 40", (ph,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["items"] = json.loads(r["items_json"] or "[]")
            _, _, d["created_at_fr"] = format_ts_details(r["created_at"])
            out.append(d)
        return out

def create_supplier_return(c, u, supplier_name, bl_number, items, receipt_id=None):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock"):
        need_pharmacy(c, u, "receive")
    if not items:
        raise Conflict("Ajoutez au moins un produit à retourner.")
    ph = u["pharmacy_id"]
    tot = sum(int(it.get("qty", 0)) * int(it.get("unit_cost", 0)) for it in items)
    with DB_LOCK:
        rid = c.execute("""
            INSERT INTO supplier_returns(pharmacy_id, supplier_name, bl_number, receipt_id, items_json, total_amount, credit_note_status, created_by, created_at)
            VALUES(?,?,?,?,?,?,'expected',?,?)
        """, (ph, (supplier_name or "").strip() or "Fournisseur", (bl_number or "").strip(), receipt_id, json.dumps(items), tot, u["id"], now())).lastrowid
        for it in items:
            if it.get("lot_id") and int(it.get("qty", 0)) > 0:
                q = int(it["qty"])
                c.execute("UPDATE lots SET qty=MAX(0, qty-?) WHERE id=? AND pharmacy_id=?", (q, int(it["lot_id"]), ph))
                c.execute("INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts) VALUES(?,?,?,?,?,?,?,?)",
                          (ph, u.get("branch_id"), int(it["lot_id"]), "return_supplier", -q, f"Retour fournisseur #{rid}", u["id"], now()))
    audit_pharmacy(c, u, "supplier_return_create", {"return_id": rid, "total": tot})
    return {"return_id": rid, "total_amount": tot}

def update_supplier_return_credit(c, u, return_id, status, credit_note_ref=""):
    if u.get("role") not in ("owner", "branch_manager", "pharmacist", "stock", "accountant"):
        need_pharmacy(c, u, "receive")
    if status not in ("expected", "received", "closed"):
        raise Conflict("Statut d'avoir invalide.")
    ph = u["pharmacy_id"]
    with DB_LOCK:
        c.execute("UPDATE supplier_returns SET credit_note_status=?, credit_note_ref=? WHERE id=? AND pharmacy_id=?",
                  (status, (credit_note_ref or "").strip(), return_id, ph))
    audit_pharmacy(c, u, "supplier_return_credit", {"return_id": return_id, "status": status})
    return {"status": "ok"}

# --- IMPORT EXCEL / CSV DU STOCK INITIAL (PHASE 1) ---

IMPORT_TEMPLATE_HEADERS = [
    "Code produit", "Nom du produit", "Forme", "Conditionnement", "Catégorie",
    "Ordonnance obligatoire", "Prix d'achat (FCFA)", "Prix de vente (FCFA)", "TVA",
    "Fournisseur", "N° de lot", "Date d'expiration", "Quantité en stock", "Seuil d'alerte"
]

def _norm_import_hdr(h):
    import unicodedata, re
    s = unicodedata.normalize("NFD", str(h or "").strip())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s

_IMPORT_HEADER_MAP = {
    "code produit": "ref", "code": "ref", "ref": "ref", "reference": "ref",
    "nom du produit": "name", "nom": "name", "produit": "name", "medicament": "name",
    "forme": "form",
    "conditionnement": "pack",
    "categorie": "category",
    "ordonnance obligatoire": "prescription_regime", "ordonnance": "prescription_regime",
    "prix d achat fcfa": "purchase_price", "prix d achat": "purchase_price", "prix achat": "purchase_price", "pa": "purchase_price",
    "prix de vente fcfa": "price", "prix de vente": "price", "prix vente": "price", "pv": "price",
    "tva": "vat_regime",
    "fournisseur": "supplier",
    "n de lot": "lot_no", "no de lot": "lot_no", "numero de lot": "lot_no", "lot": "lot_no", "n lot": "lot_no",
    "date d expiration": "expiry", "date expiration": "expiry", "expiration": "expiry", "peremption": "expiry", "date de peremption": "expiry",
    "quantite en stock": "qty", "quantite": "qty", "stock": "qty", "qte": "qty",
    "seuil d alerte": "min_stock", "seuil alerte": "min_stock", "seuil": "min_stock", "seuil min": "min_stock",
}

def _parse_fcfa_num(val):
    import re
    if val is None or str(val).strip() == "":
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(round(val))
    s = str(val).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    s = re.sub(r"(?i)fcfa|f$", "", s).strip()
    if not s:
        return None
    if re.match(r"^\d+(\.\d{3})+$", s):
        s = s.replace(".", "")
    elif re.match(r"^\d+(,\d{3})+$", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    return int(round(float(s)))

def _parse_import_expiry(val):
    import re, xlsx_utils
    if isinstance(val, dt.datetime):
        d = val.date()
        return d.isoformat(), d.strftime("%d/%m/%Y")
    if isinstance(val, dt.date):
        return val.isoformat(), val.strftime("%d/%m/%Y")
    s = str(val or "").strip()
    if not s:
        raise ValueError("Date d'expiration vide")
    if re.match(r"^\d+(\.\d+)?$", s):
        num = float(s)
        if 20000 <= num <= 80000:
            d = xlsx_utils.excel_serial_to_date(num)
            return d.isoformat(), d.strftime("%d/%m/%Y")
    m_dmy = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m_dmy:
        day, mon, yr = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        d = dt.date(yr, mon, day)
        return d.isoformat(), d.strftime("%d/%m/%Y")
    m_ymd = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s[:10])
    if m_ymd:
        yr, mon, day = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        d = dt.date(yr, mon, day)
        return d.isoformat(), d.strftime("%d/%m/%Y")
    if re.match(r"^\d{1,2}/\d{2,4}$", s) or re.match(r"^\d{4}-\d{2}$", s):
        d = parse_expiry(s)
        return d.isoformat(), d.strftime("%d/%m/%Y")
    raise ValueError(f"Date d'expiration illisible (« {s} »)")

def _parse_ordonnance(val):
    s = _norm_import_hdr(val)
    if s in ("oui", "o", "1", "true", "yes", "y", "prescription"):
        return "prescription"
    if s in ("non", "n", "0", "false", "no", "free"):
        return "free"
    raise ValueError("Ordonnance obligatoire vide ou invalide (attendu : Oui/Non)")

def generate_import_template_xlsx(c, u):
    need_pharmacy(c, u, "receive")
    import xlsx_utils
    sample = [
        "PARA-500", "Paracétamol 500mg", "Comprimé", "Boîte de 16", "Médicament",
        "Non", 650, 1000, "Exonéré", "Laborex Cameroun", "LT-EX-01", dt.date(2027, 12, 31), 40, 5
    ]
    return xlsx_utils.write_xlsx_bytes(IMPORT_TEMPLATE_HEADERS, [sample])

def preview_stock_import(c, u, filename, raw_bytes):
    need_pharmacy(c, u, "receive")
    if len(raw_bytes) > 5 * 1024 * 1024:
        raise Conflict("Le fichier dépasse la taille maximale de 5 Mo.")
    import xlsx_utils
    fn_low = (filename or "").lower()
    if fn_low.endswith(".csv"):
        headers, data_rows = xlsx_utils.read_csv_bytes(raw_bytes)
    else:
        headers, data_rows = xlsx_utils.read_xlsx_bytes(raw_bytes)
    if not headers:
        raise Conflict("Fichier vide ou en-têtes introuvables.")

    col_map = {}
    unknown_cols = []
    for idx, h in enumerate(headers):
        norm = _norm_import_hdr(h)
        if norm in _IMPORT_HEADER_MAP:
            col_map[idx] = _IMPORT_HEADER_MAP[norm]
        elif h.strip():
            unknown_cols.append(h.strip())

    ph = u["pharmacy_id"]
    today_iso = dt.datetime.now(TZ).date().isoformat()
    with DB_LOCK:
        existing_drugs = c.execute(
            "SELECT id, ref, name, form, price FROM drugs WHERE pharmacy_id=?",
            (ph,)
        ).fetchall()
        existing_lots = c.execute(
            "SELECT drug_id, lot_no FROM lots WHERE pharmacy_id=?",
            (ph,)
        ).fetchall()

    by_ref = {}
    by_name_form = {}
    for d in existing_drugs:
        if (d["ref"] or "").strip():
            by_ref[(d["ref"] or "").strip().lower()] = dict(d)
        by_name_form[((d["name"] or "").strip().lower(), (d["form"] or "").strip().lower())] = dict(d)
    lot_set = {(l["drug_id"], (l["lot_no"] or "").strip().lower()) for l in existing_lots}

    preview_rows = []
    ready_cnt, warn_cnt, err_cnt = 0, 0, 0
    seen_in_file = set()

    for r_idx, raw_r in enumerate(data_rows, start=2):
        rec = {}
        for ci, field in col_map.items():
            rec[field] = raw_r[ci] if ci < len(raw_r) else ""

        errors = []
        warnings = []

        name = str(rec.get("name") or "").strip()
        if not name:
            errors.append("nom du produit vide")

        price = None
        try:
            price = _parse_fcfa_num(rec.get("price"))
            if price is None or price <= 0:
                errors.append("prix de vente vide ou ≤ 0")
        except Exception:
            errors.append(f"prix de vente invalide (« {rec.get('price')} »)")

        qty = None
        try:
            qty = _parse_fcfa_num(rec.get("qty"))
            if qty is None or qty < 0:
                errors.append("quantité en stock vide ou négative")
        except Exception:
            errors.append(f"quantité invalide (« {rec.get('qty')} »)")

        lot_no = str(rec.get("lot_no") or "").strip()
        if not lot_no:
            errors.append("N° de lot vide")

        exp_iso, exp_fr = "", ""
        try:
            exp_iso, exp_fr = _parse_import_expiry(rec.get("expiry"))
        except Exception as ex:
            errors.append(str(ex))

        rx_regime = "free"
        try:
            rx_regime = _parse_ordonnance(rec.get("prescription_regime"))
        except Exception as ex:
            errors.append(str(ex))

        purchase_price = 0
        try:
            pp = _parse_fcfa_num(rec.get("purchase_price"))
            if pp is not None:
                if pp < 0:
                    errors.append("prix d'achat négatif")
                else:
                    purchase_price = pp
        except Exception:
            errors.append(f"prix d'achat invalide (« {rec.get('purchase_price')} »)")

        min_stock = 5
        try:
            ms = _parse_fcfa_num(rec.get("min_stock"))
            if ms is not None and ms >= 0:
                min_stock = ms
        except Exception:
            pass

        ref = str(rec.get("ref") or "").strip()
        form = str(rec.get("form") or "").strip()
        pack = str(rec.get("pack") or "").strip()
        cat_raw = _norm_import_hdr(rec.get("category") or "")
        category = "Parapharmacie" if "para" in cat_raw else "Médicament"

        vat_raw = _norm_import_hdr(rec.get("vat_regime") or "")
        if "19" in vat_raw or "tax" in vat_raw:
            vat_regime = "taxable"
        elif "exo" in vat_raw or "0" in vat_raw:
            vat_regime = "exempt"
        else:
            vat_regime = "taxable" if category == "Parapharmacie" else "exempt"

        supplier = str(rec.get("supplier") or "").strip()

        raw_str_list = [str(x.strftime("%d/%m/%Y") if isinstance(x, dt.date) else ("" if x is None else x)) for x in raw_r]

        if errors:
            err_cnt += 1
            preview_rows.append({
                "row_num": r_idx, "status": "error",
                "reason": f"Ligne {r_idx} : " + " ; ".join(errors),
                "name": name or "-", "lot_no": lot_no or "-", "expiry_fr": exp_fr or str(rec.get("expiry") or "-"),
                "qty": qty if qty is not None else "-", "price": price if price is not None else "-",
                "raw_row": raw_str_list, "skip": True
            })
            continue

        matched_drug = by_ref.get(ref.lower()) if ref else None
        if not matched_drug:
            matched_drug = by_name_form.get((name.lower(), form.lower()))

        price_conflict = False
        old_price = None
        is_dup_lot = False
        if matched_drug:
            if int(matched_drug["price"] or 0) != int(price):
                price_conflict = True
                old_price = int(matched_drug["price"] or 0)
                warnings.append(f"Produit existant (prix actuel {old_price:,} ≠ {price:,} FCFA)".replace(",", " "))
            if (matched_drug["id"], lot_no.lower()) in lot_set:
                is_dup_lot = True
                warnings.append("Même produit + même lot déjà en stock (ignoré par défaut)")

        file_key = ((ref.lower() if ref else f"{name.lower()}|{form.lower()}"), lot_no.lower())
        if file_key in seen_in_file:
            is_dup_lot = True
            warnings.append("Doublon dans le fichier (ignoré par défaut)")
        seen_in_file.add(file_key)

        if exp_iso < today_iso:
            warnings.append("Lot déjà périmé (apparaîtra dans Péremptions)")

        status = "warning" if warnings else "ok"
        if status == "warning":
            warn_cnt += 1
        else:
            ready_cnt += 1

        preview_rows.append({
            "row_num": r_idx,
            "status": status,
            "reason": f"Ligne {r_idx} : " + (" ; ".join(warnings) if warnings else "OK"),
            "skip": is_dup_lot,
            "is_dup_lot": is_dup_lot,
            "price_conflict": price_conflict,
            "old_price": old_price,
            "new_price": price,
            "price_choice": "keep_old",
            "name": name, "ref": ref, "form": form, "pack": pack, "category": category,
            "prescription_regime": rx_regime, "vat_regime": vat_regime,
            "purchase_price": purchase_price, "price": price, "supplier": supplier,
            "lot_no": lot_no, "expiry_iso": exp_iso, "expiry_fr": exp_fr,
            "qty": qty, "min_stock": min_stock,
            "raw_row": raw_str_list
        })

    return {
        "filename": filename,
        "headers": headers,
        "unknown_columns": unknown_cols,
        "ready_count": ready_cnt,
        "warning_count": warn_cnt,
        "error_count": err_cnt,
        "valid_count": sum(1 for r in preview_rows if r["status"] != "error" and not r["skip"]),
        "rows": preview_rows
    }

def generate_import_errors_xlsx(c, u, headers, error_rows):
    need_pharmacy(c, u, "receive")
    import xlsx_utils
    out_headers = list(headers or IMPORT_TEMPLATE_HEADERS) + ["Erreur"]
    out_rows = []
    for er in (error_rows or []):
        raw_vals = list(er.get("raw_row") or [])
        while len(raw_vals) < len(out_headers) - 1:
            raw_vals.append("")
        out_rows.append(raw_vals[:len(out_headers) - 1] + [er.get("reason", "Erreur")])
    return xlsx_utils.write_xlsx_bytes(out_headers, out_rows)

def confirm_stock_import(c, u, filename, rows, global_price_mode="keep_old"):
    need_pharmacy(c, u, "receive")
    ph = u["pharmacy_id"]
    bid = u.get("branch_id")
    ts_now = now()
    drugs_created = 0
    lots_added = 0
    ignored_count = 0
    total_purchase_value = 0

    with DB_LOCK:
        existing_drugs = c.execute(
            "SELECT id, ref, name, form, price FROM drugs WHERE pharmacy_id=?",
            (ph,)
        ).fetchall()
        existing_lots = c.execute(
            "SELECT drug_id, lot_no FROM lots WHERE pharmacy_id=?",
            (ph,)
        ).fetchall()
        existing_sups = c.execute(
            "SELECT id, name FROM suppliers WHERE pharmacy_id=?",
            (ph,)
        ).fetchall()

        by_ref = {}
        by_name_form = {}
        for d in existing_drugs:
            if (d["ref"] or "").strip():
                by_ref[(d["ref"] or "").strip().lower()] = dict(d)
            by_name_form[((d["name"] or "").strip().lower(), (d["form"] or "").strip().lower())] = dict(d)
        lot_set = {(l["drug_id"], (l["lot_no"] or "").strip().lower()) for l in existing_lots}
        sup_map = {(s["name"] or "").strip().lower(): s["id"] for s in existing_sups}
        auto_seq = len(existing_drugs) + 1

        c.execute("BEGIN IMMEDIATE")
        try:
            for r in (rows or []):
                if r.get("status") == "error" or r.get("skip"):
                    if r.get("status") != "error":
                        ignored_count += 1
                    continue

                name = str(r.get("name") or "").strip()
                form = str(r.get("form") or "").strip()
                ref = str(r.get("ref") or "").strip()
                lot_no = str(r.get("lot_no") or "").strip()
                qty = int(r.get("qty") or 0)
                price = int(r.get("price") or 0)
                purchase_price = int(r.get("purchase_price") or 0)
                supplier = str(r.get("supplier") or "").strip()

                if supplier and supplier.lower() not in sup_map:
                    sid = c.execute("INSERT INTO suppliers(pharmacy_id, name) VALUES(?,?)", (ph, supplier)).lastrowid
                    sup_map[supplier.lower()] = sid

                matched = by_ref.get(ref.lower()) if ref else None
                if not matched:
                    matched = by_name_form.get((name.lower(), form.lower()))

                if matched:
                    did = matched["id"]
                    choice = r.get("price_choice") or global_price_mode
                    if choice == "use_new" and price > 0 and int(matched["price"] or 0) != price:
                        c.execute("UPDATE drugs SET price=?, approved_price=? WHERE id=? AND pharmacy_id=?", (price, price, did, ph))
                        matched["price"] = price
                else:
                    if not ref:
                        ref = f"IMP-{auto_seq:04d}"
                        auto_seq += 1
                    did = c.execute("""
                        INSERT INTO drugs(pharmacy_id, name, generic_name, dosage, form, pack, price, ref, barcode,
                                          category, min_stock, reorder_threshold, prescription_regime, vat_regime,
                                          purchase_price, approved_price, cold_chain, main_supplier, active)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,1)
                    """, (
                        ph, name, "", "", form, str(r.get("pack") or ""), price, ref, "",
                        r.get("category") or "Médicament", int(r.get("min_stock") if r.get("min_stock") is not None else 5),
                        max(10, int(r.get("min_stock") if r.get("min_stock") is not None else 5) * 2),
                        r.get("prescription_regime") or "free", r.get("vat_regime") or "exempt",
                        purchase_price, price, supplier
                    )).lastrowid
                    new_d = {"id": did, "ref": ref, "name": name, "form": form, "price": price}
                    by_ref[ref.lower()] = new_d
                    by_name_form[(name.lower(), form.lower())] = new_d
                    drugs_created += 1

                if (did, lot_no.lower()) in lot_set:
                    ignored_count += 1
                    continue

                exp_iso = str(r.get("expiry_iso") or "")
                exp_ym = exp_iso[:7]
                lid = c.execute("""
                    INSERT INTO lots(pharmacy_id, branch_id, drug_id, lot_no, expiry, expiry_date, qty, purchase_cost, status)
                    VALUES(?,?,?,?,?,?,?,?,'ok')
                """, (ph, bid, did, lot_no, exp_ym, exp_iso, qty, purchase_price)).lastrowid
                lot_set.add((did, lot_no.lower()))
                c.execute("""
                    INSERT INTO movements(pharmacy_id, branch_id, lot_id, type, qty, ref, user_id, ts)
                    VALUES(?,?,?,?,?,?,?,?)
                """, (ph, bid, lid, "in", qty, f"Import initial ({filename})", u["id"], ts_now))
                lots_added += 1
                total_purchase_value += qty * purchase_price

            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise

    audit_pharmacy(c, u, "stock_import", {
        "filename": filename, "drugs_created": drugs_created,
        "lots_added": lots_added, "ignored_count": ignored_count,
        "total_purchase_value": total_purchase_value
    })
    _PO_SUGG_CACHE.clear()
    return {
        "status": "ok",
        "drugs_created": drugs_created,
        "lots_added": lots_added,
        "ignored_count": ignored_count,
        "total_purchase_value": total_purchase_value
    }


