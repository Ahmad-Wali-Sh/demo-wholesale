#!/usr/bin/env python3
"""Six weeks of a pharmaceutical wholesaler, made through the API by its staff.

Run by /opt/ops/bin/app-deploy after a fresh database and before the
snapshot the hourly reset restores:

    python3 demo/activity.py http://127.0.0.1:<port>

The schema seeds only the chart, the cash boxes and the expense heads, so
the owner first sets up the masterfile - towns, areas, salesmen, bookers,
suppliers (some with an opening payable), products and pharmacies (some
with an opening receivable) - and opens the cash boxes. Then, day by day:
the owner buys stock from importers in afghanis, dollars and rupees (each
line a batch with its expiry), the manager takes the bookers' orders and
invoices them (credit, some cash), the accountant collects from pharmacies,
pays suppliers and books expenses, and now and then something comes back.
Every write goes through the API with the right person's login, so batches,
stock, ledgers, the cash book and the journal move exactly as in real use.

Documents carry their own dates, so the ledgers and the cash book land on
the day they happened. The journal is stamped with the day of the post, so
the last step moves each journal entry to its document's date in one
transaction.

Deterministic: a fixed seed, so a rerun on a fresh database makes the same
wholesaler.
"""
import datetime as dt
import json
import os
import random
import subprocess
import sys
import urllib.error
import urllib.request

import yaml

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:4101").rstrip("/") + "/api"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rng = random.Random(20260924)
today = dt.date.today()
DAYS = 45

sessions = {}
current = {"who": "admin"}
seeded = {r["username"]: r["password"] for r in yaml.safe_load(open(os.path.join(ROOT, "app.yaml")))["auth"]["seed"]}


def as_(who):
    """Act as `who` from here on, signing in the first time."""
    current["who"] = who
    if who not in sessions:
        sessions[who] = {}
        call("POST", "/auth/login", {"username": who, "password": seeded[who]})


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    session = sessions.setdefault(current["who"], {})
    if session:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in session.items())
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            for c in r.headers.get_all("Set-Cookie") or []:
                k, v = c.split(";", 1)[0].split("=", 1)
                session[k.strip()] = v
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{current['who']}: {method} {path} -> {e.code}: {e.read().decode()[:400]}\n{json.dumps(body)[:400]}")


def rows(path):
    return call("GET", f"{path}?per_page=500")["data"]


def day(offset):
    return (today - dt.timedelta(days=offset)).isoformat()


def workday(offset):
    """Friday is the weekend: nothing is bought or sold."""
    return (today - dt.timedelta(days=offset)).weekday() != 4


def create(path, body):
    return call("POST", path, body)


def move(path, rid, to):
    return call("POST", f"{path}/{rid}/transition", {"to": to})


# ---- the masterfile: set up by the owner ----------------------------------------
as_("admin")
cash = {c["account_code"]: c["id"] for c in rows("/cash_accounts")}
MAIN, USDBOX, PKRBOX, BANK = cash["1000"], cash["1010"], cash["1020"], cash["1030"]
heads = {h["name"]: h["id"] for h in rows("/expense_heads")}

categories = {n: create("/product_categories", {"name": n})["id"] for n in
              ["Tablets", "Capsules", "Syrups and Suspensions", "Injections", "Infusions and IV Fluids",
               "Ointments and Creams", "Drops", "Surgical and Disposables"]}
forms = {a: create("/dosage_forms", {"name": n, "abbreviation": a})["id"] for n, a in
         [("Tablet", "TAB"), ("Capsule", "CAP"), ("Syrup", "SYP"), ("Injection", "INJ"),
          ("Infusion", "IV"), ("Ointment", "OINT"), ("Drops", "DRP"), ("Sachet", "SACH")]}
towns = {n: create("/towns", {"name": n, "province": p})["id"] for n, p in
         [("Kabul", "Kabul"), ("Herat", "Herat"), ("Mazar-e-Sharif", "Balkh"), ("Jalalabad", "Nangarhar")]}
areas = {n: create("/areas", {"name": n})["id"] for n in
         ["Shahr-e-Naw", "Karte Char", "Kota-e-Sangi", "Guzargah", "Chowk", "Old City"]}
bricks = {c: create("/bricks", {"name": n, "code": c})["id"] for n, c in
          [("Shahr-e-Naw Main", "SN-1"), ("Karte Char A", "KC-A"), ("Guzargah Road", "GZ-1")]}

salesmen = [create("/salesmen", {"name": n, "phone": ph, "commission_rate": 1.5, "target_amount": 1500000,
                                 "joined_on": day(400), "town_id": towns[t]})["id"] for n, ph, t in
            [("Farhad Rahimi", "0700111201", "Kabul"), ("Nasratullah Amiri", "0700111202", "Kabul"),
             ("Jawid Sultani", "0700111203", "Herat")]]
bookers = [create("/bookers", {"name": n, "phone": ph, "commission_rate": 1, "joined_on": day(300),
                               "town_id": towns[t]})["id"] for n, ph, t in
           [("Hamid Karimi", "0700111301", "Kabul"), ("Sayed Omid", "0700111302", "Kabul"),
            ("Rahim Noori", "0700111303", "Herat")]]

# (name, currency, credit days, opening payable in AFN)
SUPPLIERS = [
    ("Silk Road Pharma Imports", "USD", 45, 380000),
    ("Indus Pharma Traders", "PKR", 30, 0),
    ("Kabul Medical Supplies", "AFN", 15, 125000),
    ("Aryana Surgical", "AFN", 30, 0),
]
suppliers = {}
for name, cur, cd, ob in SUPPLIERS:
    s = create("/suppliers", {"name": name, "contact_person": "Sales desk", "phone": f"079{rng.randint(1000000, 9999999)}",
                              "country": {"USD": "India", "PKR": "Pakistan"}.get(cur, "Afghanistan"),
                              "default_currency": cur, "credit_days": cd, "opening_balance": ob})
    suppliers[name] = {"id": s["id"], "cur": cur}

# (name, generic, strength, pack, per carton, cost AFN, trade, retail, category, form, supplier, min stock)
PRODUCTS = [
    ("Amoxicillin 500mg Cap", "Amoxicillin", "500mg", "10x10", 100, 5.2, 6.4, 7.5, "Capsules", "CAP", "Silk Road Pharma Imports", 400),
    ("Co-Amoxiclav 625mg Tab", "Co-amoxiclav", "625mg", "2x7", 60, 26.0, 31.0, 36.0, "Tablets", "TAB", "Silk Road Pharma Imports", 200),
    ("Ceftriaxone 1g Inj", "Ceftriaxone", "1g", "1 vial", 50, 58.0, 70.0, 80.0, "Injections", "INJ", "Silk Road Pharma Imports", 100),
    ("Metformin 500mg Tab", "Metformin", "500mg", "5x10", 100, 2.1, 2.7, 3.2, "Tablets", "TAB", "Silk Road Pharma Imports", 500),
    ("Losartan 50mg Tab", "Losartan", "50mg", "3x10", 90, 3.4, 4.3, 5.0, "Tablets", "TAB", "Silk Road Pharma Imports", 300),
    ("Paracetamol 500mg Tab", "Paracetamol", "500mg", "20x10", 200, 0.9, 1.2, 1.5, "Tablets", "TAB", "Indus Pharma Traders", 1000),
    ("Ibuprofen 400mg Tab", "Ibuprofen", "400mg", "10x10", 100, 1.6, 2.1, 2.5, "Tablets", "TAB", "Indus Pharma Traders", 600),
    ("Paracetamol Syrup 120ml", "Paracetamol", "120mg/5ml", "1 bottle", 40, 48.0, 58.0, 68.0, "Syrups and Suspensions", "SYP", "Indus Pharma Traders", 80),
    ("Metronidazole 400mg Tab", "Metronidazole", "400mg", "20x10", 200, 1.1, 1.45, 1.8, "Tablets", "TAB", "Indus Pharma Traders", 600),
    ("Salbutamol Inhaler", "Salbutamol", "100mcg", "1 inhaler", 24, 145.0, 172.0, 195.0, "Drops", "DRP", "Indus Pharma Traders", 40),
    ("ORS Sachet", "Oral rehydration salts", "20.5g", "1x50", 50, 7.0, 9.0, 11.0, "Syrups and Suspensions", "SACH", "Kabul Medical Supplies", 300),
    ("Normal Saline 500ml", "Sodium chloride 0.9%", "500ml", "1 bag", 20, 38.0, 46.0, 55.0, "Infusions and IV Fluids", "IV", "Kabul Medical Supplies", 120),
    ("Ringer Lactate 500ml", "Compound sodium lactate", "500ml", "1 bag", 20, 42.0, 51.0, 60.0, "Infusions and IV Fluids", "IV", "Kabul Medical Supplies", 100),
    ("Betamethasone Cream 20g", "Betamethasone", "0.1%", "1 tube", 50, 55.0, 66.0, 78.0, "Ointments and Creams", "OINT", "Kabul Medical Supplies", 60),
    ("Syringe 5ml", "Disposable syringe", "5ml", "1x100", 100, 3.0, 3.8, 4.5, "Surgical and Disposables", "INJ", "Aryana Surgical", 1000),
    ("Cannula 20G", "IV cannula", "20G", "1x50", 50, 18.0, 23.0, 28.0, "Surgical and Disposables", "INJ", "Aryana Surgical", 200),
    ("Gauze Roll 10cm", "Cotton gauze", "10cm", "1x12", 12, 45.0, 55.0, 65.0, "Surgical and Disposables", "IV", "Aryana Surgical", 60),
    ("Surgical Gloves 7.5", "Latex gloves", "7.5", "1x50 pairs", 50, 16.0, 20.0, 24.0, "Surgical and Disposables", "INJ", "Aryana Surgical", 300),
]
products = {}
for i, (name, gen, strength, pack, upc, cost, trade, retail, cat, form, sup, mn) in enumerate(PRODUCTS):
    p = create("/products", {"name": name, "generic_name": gen, "strength": strength, "pack_size": pack,
                             "units_per_carton": upc, "cost_price": cost, "trade_price": trade, "retail_price": retail,
                             "min_stock": mn, "barcode": f"89012345{i:05d}", "rack_no": f"R{i // 6 + 1}-{i % 6 + 1}",
                             "category_id": categories[cat], "dosage_form_id": forms[form],
                             "supplier_id": suppliers[sup]["id"]})
    products[name] = {"id": p["id"], "upc": upc, "cost": cost, "trade": trade, "supplier": sup}
stock = {n: 0 for n in products}

# (name, shop, type, town, area, credit limit, credit days, opening receivable)
CUSTOMERS = [
    ("Haji Nasir", "Nasir Pharmacy", "pharmacy", "Kabul", "Shahr-e-Naw", 250000, 30, 64000),
    ("Dr. Wahida", "Shifa-e-Naw Pharmacy", "pharmacy", "Kabul", "Karte Char", 200000, 30, 0),
    ("Khalid Ahmadi", "Ahmadi Medical Store", "pharmacy", "Kabul", "Kota-e-Sangi", 150000, 21, 38500),
    ("Ibn Sina Clinic", "Ibn Sina Clinic Pharmacy", "clinic", "Kabul", "Shahr-e-Naw", 300000, 45, 0),
    ("Mustafa Hospital", "Mustafa Hospital Store", "hospital", "Kabul", "Karte Char", 600000, 60, 142000),
    ("Zahir Noorzai", "Noorzai Pharmacy", "pharmacy", "Kabul", "Kota-e-Sangi", 120000, 30, 0),
    ("Rahmat Medicos", "Rahmat Medicos", "sub_distributor", "Jalalabad", "Chowk", 400000, 30, 85000),
    ("Bashir Pharmacy", "Bashir Pharmacy", "pharmacy", "Herat", "Guzargah", 150000, 30, 0),
    ("Herat Care Clinic", "Herat Care Clinic", "clinic", "Herat", "Old City", 250000, 45, 27000),
    ("Balkh Medical Store", "Balkh Medical Store", "pharmacy", "Mazar-e-Sharif", "Old City", 180000, 30, 0),
    ("Dr. Fazel", "Fazel Pharmacy", "doctor", "Kabul", "Shahr-e-Naw", 80000, 15, 0),
    ("Sultani Pharmacy", "Sultani Pharmacy", "pharmacy", "Herat", "Guzargah", 150000, 30, 12000),
]
customers = []
for i, (name, shop, kind, town, area, limit, cd, ob) in enumerate(CUSTOMERS):
    herat = town == "Herat"
    c = create("/customers", {"name": name, "shop_name": shop, "customer_type": kind, "phone": f"078{rng.randint(1000000, 9999999)}",
                              "license_no": f"MOPH-{4100 + i}", "credit_limit": limit, "credit_days": cd, "opening_balance": ob,
                              "town_id": towns[town], "area_id": areas[area],
                              "brick_id": list(bricks.values())[i % 3] if town in ("Kabul", "Herat") else None,
                              "salesman_id": salesmen[2] if herat else salesmen[i % 2],
                              "booker_id": bookers[2] if herat else bookers[i % 2]})
    customers.append({"id": c["id"], "name": name, "cd": cd, "salesman": c["salesman_id"], "booker": c["booker_id"]})
balance = {c["id"]: ob for c, (_, _, _, _, _, _, _, ob) in zip(customers, CUSTOMERS)}
payable = {s: ob for s, _, _, ob in SUPPLIERS}

loans = [create("/loan_accounts", {"name": n, "party_kind": k, "phone": ph})["id"] for n, k, ph in
         [("Farhad Rahimi (advance)", "staff", "0700111201"), ("Haji Qadir", "relative", "0799445566")]]

# ---- the cash boxes are opened -----------------------------------------------------
opening_cash = {MAIN: 650000, USDBOX: 423000, PKRBOX: 48000, BANK: 1250000}
code_of = {MAIN: "1000", USDBOX: "1010", PKRBOX: "1020", BANK: "1030"}
for box, amount in opening_cash.items():
    create("/cash_book", {"entry_date": day(DAYS), "doc_type": "opening", "doc_no": "OPEN",
                          "description": "Balance brought in when the books were opened",
                          "cash_account_id": box, "cash_in": amount, "cash_out": 0})
call("POST", "/accounting/entries", {
    "date": day(DAYS), "memo": "Opening cash and bank",
    "lines": [{"account": code_of[b], "debit": a} for b, a in opening_cash.items()]
             + [{"account": "3000", "credit": sum(opening_cash.values())}]})

RATES = {"AFN": 1, "USD": 70.5, "PKR": 0.25}


def buy(offset, supplier, lines, post=True):
    """The owner receives a supplier's bill."""
    as_("admin")
    sup = suppliers[supplier]
    rate = RATES[sup["cur"]]
    body_lines = []
    for name, cartons, bonus in lines:
        p = products[name]
        units = cartons * p["upc"]
        cost = round(p["cost"] * rng.uniform(0.96, 1.03) / rate, 4 if rate != 1 else 2)
        line = {"product_id": p["id"], "cartons": cartons, "loose_units": 0, "units": units, "bonus_units": bonus,
                "cost_price": cost, "discount_percent": rng.choice([0, 0, 2, 3]), "trade_price": p["trade"]}
        # Batch number and expiry are for the record: written down on some
        # lines, left empty on others.
        if rng.random() < 0.6:
            line |= {"batch_no": f"{name[:3].upper()}{rng.randint(1000, 9999)}",
                     "expiry_date": (today + dt.timedelta(days=rng.choice([95, 240, 420, 600, 730]))).isoformat()}
        body_lines.append(line)
        stock[name] += units + bonus
    doc = create("/purchases", {"supplier_id": sup["id"], "purchase_date": day(offset), "bill_no": f"INV-{rng.randint(10000, 99999)}",
                                "due_date": day(offset - 30), "currency": sup["cur"], "exchange_rate": rate,
                                "freight": 0 if rate != 1 else rng.choice([0, 1500, 2500]), "purchase_lines": body_lines})
    if post:
        doc = move("/purchases", doc["id"], "posted")
        payable[supplier] += doc["net_total_base"]
    return doc


def sell(offset, cust, n_lines, cash_sale=False, post=True, deliver=True, order=None):
    """The manager invoices a pharmacy from stock, earliest expiry first."""
    as_("manager")
    chosen = rng.sample(list(products), n_lines)
    body_lines = []
    for name in chosen:
        p = products[name]
        units = min(rng.choice([2, 3, 5, 10]) * max(p["upc"] // 10, 1), stock[name] - 20)
        if units < 5:
            continue
        bonus = units // 10 if rng.random() < 0.3 else 0
        if units + bonus > stock[name]:
            bonus = 0
        stock[name] -= units + bonus
        body_lines.append({"product_id": p["id"], "units": units, "bonus_units": bonus,
                           "trade_price": p["trade"], "discount_percent": rng.choice([0, 0, 0, 2, 5])})
    if not body_lines:
        return None
    doc = create("/sale_invoices", {"customer_id": cust["id"], "invoice_date": day(offset),
                                    "due_date": day(offset - cust["cd"]), "salesman_id": cust["salesman"],
                                    "booker_id": cust["booker"], "payment_type": "cash" if cash_sale else "credit",
                                    "currency": "AFN", "exchange_rate": 1, "sale_order_id": order,
                                    "sale_invoice_lines": body_lines})
    if post:
        doc = move("/sale_invoices", doc["id"], "posted")
        balance[cust["id"]] += doc["net_total_base"]
        if deliver and offset > 1:
            doc = move("/sale_invoices", doc["id"], "delivered")
    return doc


def collect(offset, lines, salesman=None):
    """The accountant writes one receipt voucher for the day's collections."""
    as_("accounts")
    body_lines = []
    for cust, amount, box, mode in lines:
        amount = round(amount, -1)
        if amount <= 0:
            continue
        balance[cust["id"]] -= amount
        body_lines.append({"customer_id": cust["id"], "cash_account_id": box, "payment_mode": mode, "amount": amount,
                           "cheque_status": "pending" if mode == "cheque" else "not_applicable",
                           "cheque_no": f"{rng.randint(100000, 999999)}" if mode == "cheque" else None,
                           "cheque_date": day(offset) if mode == "cheque" else None})
    if body_lines:
        create("/customer_vouchers", {"entry_date": day(offset), "direction": "receipt", "salesman_id": salesman,
                                      "currency": "AFN", "exchange_rate": 1, "description": "Collections",
                                      "customer_voucher_lines": body_lines})


def pay_supplier(offset, supplier, amount_base, box):
    as_("admin")
    sup = suppliers[supplier]
    cur = sup["cur"] if box in (USDBOX, PKRBOX) else "AFN"
    rate = RATES[cur]
    amount = round(amount_base / rate, 2)
    payable[supplier] -= amount * rate
    create("/supplier_vouchers", {"entry_date": day(offset), "direction": "payment", "currency": cur, "exchange_rate": rate,
                                  "description": f"Payment to {supplier}",
                                  "supplier_voucher_lines": [{"supplier_id": sup["id"], "cash_account_id": box,
                                                              "payment_mode": "cash" if box != BANK else "bank_transfer",
                                                              "amount": amount}]})


def expense(offset, description, lines):
    as_("accounts")
    create("/expenses", {"expense_date": day(offset), "description": description, "currency": "AFN", "exchange_rate": 1,
                         "expense_lines": [{"expense_head_id": heads[h], "cash_account_id": box, "amount": a}
                                           for h, box, a in lines]})


# ---- six weeks, day by day ---------------------------------------------------------
PURCHASES = {
    44: ("Silk Road Pharma Imports", [("Amoxicillin 500mg Cap", 40, 200), ("Co-Amoxiclav 625mg Tab", 30, 0), ("Ceftriaxone 1g Inj", 20, 50),
                                      ("Metformin 500mg Tab", 30, 0), ("Losartan 50mg Tab", 25, 0)]),
    43: ("Indus Pharma Traders", [("Paracetamol 500mg Tab", 40, 400), ("Ibuprofen 400mg Tab", 30, 0), ("Paracetamol Syrup 120ml", 30, 40),
                                  ("Metronidazole 400mg Tab", 25, 0), ("Salbutamol Inhaler", 15, 0)]),
    42: ("Kabul Medical Supplies", [("ORS Sachet", 30, 0), ("Normal Saline 500ml", 40, 20), ("Ringer Lactate 500ml", 30, 0),
                                    ("Betamethasone Cream 20g", 12, 0)]),
    41: ("Aryana Surgical", [("Syringe 5ml", 40, 0), ("Cannula 20G", 20, 0), ("Gauze Roll 10cm", 25, 0), ("Surgical Gloves 7.5", 30, 0)]),
    30: ("Indus Pharma Traders", [("Paracetamol 500mg Tab", 30, 300), ("Ibuprofen 400mg Tab", 20, 0), ("Metronidazole 400mg Tab", 20, 200)]),
    27: ("Kabul Medical Supplies", [("Normal Saline 500ml", 40, 0), ("Ringer Lactate 500ml", 25, 0), ("ORS Sachet", 20, 50)]),
    22: ("Silk Road Pharma Imports", [("Amoxicillin 500mg Cap", 30, 0), ("Co-Amoxiclav 625mg Tab", 20, 60), ("Metformin 500mg Tab", 25, 0)]),
    15: ("Aryana Surgical", [("Syringe 5ml", 30, 100), ("Surgical Gloves 7.5", 20, 0), ("Cannula 20G", 15, 0)]),
    8: ("Indus Pharma Traders", [("Paracetamol Syrup 120ml", 25, 0), ("Salbutamol Inhaler", 10, 0), ("Paracetamol 500mg Tab", 25, 0)]),
    3: ("Kabul Medical Supplies", [("Normal Saline 500ml", 30, 0), ("Betamethasone Cream 20g", 10, 0)]),
}
DRAFT_PURCHASE = (0, "Silk Road Pharma Imports", [("Ceftriaxone 1g Inj", 15, 0), ("Losartan 50mg Tab", 20, 0)])

invoices, orders_made, returns_made = 0, 0, 0
for offset in range(DAYS - 1, -1, -1):
    if offset in PURCHASES:
        buy(offset, *PURCHASES[offset])
    if not workday(offset) or offset > 40:
        continue
    # The day's invoices: two to four, mostly on credit.
    for _ in range(rng.randint(2, 4)):
        cust = rng.choice(customers)
        cash_sale = rng.random() < 0.18
        post = offset > 0 or rng.random() < 0.5
        doc = sell(offset, cust, rng.randint(2, 5), cash_sale=cash_sale, post=post)
        if doc:
            invoices += 1
            if cash_sale and post:
                collect(offset, [(cust, doc["net_total_base"], MAIN, "cash")])
    # Collections, every other day.
    if offset % 2 == 0 and offset > 0:
        due = [c for c in customers if balance[c["id"]] > 20000]
        picks = rng.sample(due, min(len(due), rng.randint(2, 4)))
        collect(offset, [(c, balance[c["id"]] * rng.uniform(0.25, 0.6),
                          rng.choice([MAIN, MAIN, MAIN, BANK]),
                          rng.choice(["cash", "cash", "cash", "bank_transfer", "cheque"])) for c in picks],
                salesman=rng.choice(salesmen))
    # Suppliers are paid on Saturdays.
    if (today - dt.timedelta(days=offset)).weekday() == 5:
        for name, _, _, _ in SUPPLIERS:
            if payable[name] > 50000 and rng.random() < 0.6:
                box = USDBOX if suppliers[name]["cur"] == "USD" and rng.random() < 0.5 else rng.choice([MAIN, BANK])
                pay_supplier(offset, name, payable[name] * rng.uniform(0.3, 0.5), box)
        expense(offset, "Weekly transport and delivery", [("Transport and Freight", MAIN, rng.choice([6500, 7200, 8100])),
                                                          ("Miscellaneous", MAIN, rng.choice([900, 1200, 1500]))])

# Orders the bookers brought in over the last few days.
as_("manager")
for offset, status in [(3, "invoiced"), (2, "confirmed"), (1, "confirmed"), (0, "draft"), (0, "draft")]:
    cust = rng.choice(customers)
    lines = [{"product_id": products[n]["id"], "units": rng.choice([50, 100, 200]), "trade_price": products[n]["trade"],
              "discount_percent": rng.choice([0, 2])} for n in rng.sample(list(products), 3)]
    o = create("/sale_orders", {"customer_id": cust["id"], "order_date": day(offset), "required_by": day(offset - 2),
                                "salesman_id": cust["salesman"], "booker_id": cust["booker"], "sale_order_lines": lines})
    orders_made += 1
    if status != "draft":
        move("/sale_orders", o["id"], "confirmed")
    if status == "invoiced":
        move("/sale_orders", o["id"], "invoiced")

# Monthly costs, a staff advance, a loan from family, and a damaged carton.
expense(38, "Warehouse rent", [("Rent", BANK, 85000)])
expense(24, "Salaries", [("Salaries and Wages", MAIN, 142000)])
expense(19, "Electricity and generator", [("Utilities", MAIN, 11800), ("Repairs", MAIN, 4500)])
expense(9, "Pharmacy association fee", [("Government Fees", MAIN, 6000)])
as_("admin")
create("/loan_transactions", {"entry_date": day(20), "loan_account_id": loans[0], "direction": "given", "currency": "AFN",
                              "exchange_rate": 1, "amount": 25000, "cash_account_id": MAIN, "description": "Salary advance"})
create("/loan_transactions", {"entry_date": day(6), "loan_account_id": loans[0], "direction": "received", "currency": "AFN",
                              "exchange_rate": 1, "amount": 10000, "cash_account_id": MAIN, "description": "First instalment"})
create("/loan_transactions", {"entry_date": day(26), "loan_account_id": loans[1], "direction": "received", "currency": "USD",
                              "exchange_rate": 70.5, "amount": 3000, "cash_account_id": USDBOX, "description": "Short-term loan"})

# Something comes back: a sale return from a pharmacy, a return to a supplier.
as_("manager")
posted = [i for i in rows("/sale_invoices") if i["status"] == "delivered"]
inv = rng.choice(posted)
lines = call("GET", f"/sale_invoices/{inv['id']}")["sale_invoice_lines"][:1]
if lines:
    l = lines[0]
    r = create("/sale_returns", {"customer_id": inv["customer_id"], "sale_invoice_id": inv["id"], "return_date": day(5),
                                 "salesman_id": inv["salesman_id"], "currency": "AFN", "exchange_rate": 1, "reason": "damage",
                                 "sale_return_lines": [{"product_id": l["product_id"], "batch_id": l["batch_id"],
                                                        "units": max(l["units"] // 5, 1), "trade_price": l["trade_price"],
                                                        "line_reason": "Crushed cartons"}]})
    move("/sale_returns", r["id"], "posted")
    returns_made += 1
as_("admin")
r = create("/purchase_returns", {"supplier_id": suppliers["Kabul Medical Supplies"]["id"], "return_date": day(12),
                                 "currency": "AFN", "exchange_rate": 1, "reason": "short_supply",
                                 "purchase_return_lines": [{"product_id": products["Ringer Lactate 500ml"]["id"], "units": 20,
                                                            "cost_price": products["Ringer Lactate 500ml"]["cost"],
                                                            "line_reason": "Leaking bags"}]})
move("/purchase_returns", r["id"], "posted")
batch = next(b for b in rows("/batches") if b["product_id"] == products["Gauze Roll 10cm"]["id"] and b["quantity"] > 30)
adj = create("/stock_adjustments", {"adjustment_date": day(11), "reason": "damage", "note": "Water damage in rack R3",
                                    "stock_adjustment_lines": [{"product_id": products["Gauze Roll 10cm"]["id"], "batch_id": batch["id"],
                                                                "direction": "decrease", "units": 12,
                                                                "cost_price": products["Gauze Roll 10cm"]["cost"]}]})
move("/stock_adjustments", adj["id"], "posted")
# One invoice cancelled by the manager after a phone call, and today's delivery still being checked in.
as_("manager")
victim = rng.choice([i for i in rows("/sale_invoices") if i["status"] == "posted"])
move("/sale_invoices", victim["id"], "cancelled")
buy(DRAFT_PURCHASE[0], DRAFT_PURCHASE[1], DRAFT_PURCHASE[2], post=False)

# ---- the journal onto the documents' own dates ---------------------------------------
DATES = {
    "purchases": ("purchases", "purchase_date"),
    "purchase_returns": ("purchase_returns", "return_date"),
    "sale_invoices": ("sale_invoices", "invoice_date"),
    "sale_returns": ("sale_returns", "return_date"),
    "stock_adjustments": ("stock_adjustments", "adjustment_date"),
    "loan_transactions": ("loan_transactions", "entry_date"),
    "profit_adjustments": ("profit_adjustments", "entry_date"),
}
LINES = {
    "customer_voucher_lines": ("customer_vouchers", "customer_voucher_id", "entry_date"),
    "supplier_voucher_lines": ("supplier_vouchers", "supplier_voucher_id", "entry_date"),
    "expense_lines": ("expenses", "expense_id", "expense_date"),
    "purchase_lines": ("purchases", "purchase_id", "purchase_date"),
    "purchase_return_lines": ("purchase_returns", "purchase_return_id", "return_date"),
    "sale_invoice_lines": ("sale_invoices", "sale_invoice_id", "invoice_date"),
    "sale_return_lines": ("sale_returns", "sale_return_id", "return_date"),
    "stock_adjustment_lines": ("stock_adjustments", "stock_adjustment_id", "adjustment_date"),
}
sql = ["BEGIN;"]
for src, (table, col) in DATES.items():
    sql.append(f"UPDATE journal_entries e SET entry_date = d.{col} FROM {table} d "
               f"WHERE e.source_table = '{src}' AND e.source_id = d.id AND e.reverses_id IS NULL;")
for src, (table, fk, col) in LINES.items():
    sql.append(f"UPDATE journal_entries e SET entry_date = d.{col} FROM {src} l JOIN {table} d ON d.id = l.{fk} "
               f"WHERE e.source_table = '{src}' AND e.source_id = l.id;")
for src in ("customers", "suppliers", "loan_accounts"):
    sql.append(f"UPDATE journal_entries SET entry_date = '{day(DAYS)}' WHERE source_table = '{src}';")
# Openings the masterfile wrote into the ledgers land on the day the books were opened.
sql.append(f"UPDATE customer_ledger SET entry_date = '{day(DAYS)}' WHERE doc_type = 'opening';")
sql.append(f"UPDATE supplier_ledger SET entry_date = '{day(DAYS)}' WHERE doc_type = 'opening';")
sql.append(f"UPDATE loan_ledger SET entry_date = '{day(DAYS)}' WHERE doc_type = 'opening';")
sql.append("COMMIT;")
env_file = os.path.join(ROOT, ".env")
url = next(l.split("=", 1)[1].strip() for l in open(env_file) if l.startswith("DATABASE_URL="))
subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--dbname", url], input="\n".join(sql), text=True,
               check=True, stdout=subprocess.DEVNULL)

print(f"demo activity: {len(products)} products, {len(customers)} customers, {invoices} invoices, "
      f"{orders_made} orders, {returns_made + 1} returns over {DAYS} days")
