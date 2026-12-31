"""TeklifMotoru v0.26.2 — Parçalı Çek ve Çoklu Vade Hesabı kabul testleri.

Çalıştırma:
    .\\python312\\python.exe test_v026_2_installment_terms.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0262_installment_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0262_installment_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0262_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "true"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from effective_cost import (calculate_effective_cost,  # noqa: E402
                            calculate_effective_cost_for_payment,
                            normalize_payment_schedule)
from ai_extractor import MockExtractorProvider  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:1800])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def post(path, body=None, tok=None, **kwargs):
    return c.post(path, headers=H(tok) if tok else None, **kwargs) if (
        body is None and not kwargs) else c.post(
        path, json=body if kwargs.get("data") is None else None,
        headers=H(tok) if tok else None, **kwargs)


def get(path, tok=None):
    return c.get(path, headers=H(tok) if tok else {})


def raises_value_error(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


def register_sme(email, company):
    r = c.post("/api/auth/register", json={
        "email": email, "password": "V0262!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def add_supplier(tok, name, email):
    r = c.post("/api/suppliers", json={
        "name": name, "email": email, "phone": "05550001234",
        "categories": "ambalaj"}, headers=H(tok))
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


def create_rfq(tok, title):
    r = c.post("/api/rfqs", json={
        "title": title, "category": "ambalaj",
        "deadline": iso(datetime.now(timezone.utc) + timedelta(days=10)),
        "items": [{"product_name": "Domates", "quantity": 1, "unit": "kg"}]},
        headers=H(tok))
    check("rfq " + title, r.status_code == 200, r.text[-400:])
    return r.json()


def magic_link(tok, rfq_id, supplier_id):
    r = c.post(f"/api/rfqs/{rfq_id}/magic-links",
               json={"supplier_ids": [supplier_id]}, headers=H(tok))
    check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
    return r.json()["links"][0]["token"]


def post_quote(token, rfq, price, payment_type, days=None, schedule=None,
               expect=200):
    body = {"delivery_days": 2, "payment_type": payment_type,
            "shipping_included": True, "notes": "v0.26.2 testi",
            "items": [{"rfq_item_id": rfq["items"][0]["id"], "unit_price": price}]}
    if days is not None:
        body["payment_terms_days"] = days
    if schedule is not None:
        body["payment_schedule"] = schedule
    r = c.post(f"/api/public/magic/{token}/quote", json=body)
    check("quote " + payment_type + " status " + str(expect),
          r.status_code == expect, r.text[-600:])
    return r


def manual_quote(tok, rfq, supplier_id, price, payment_type=None, days=None,
                 schedule=None, expect=200):
    body = {"supplier_id": supplier_id, "entry_channel": "sme_manual_phone",
            "shipping_included": True, "shipping_cost": "0", "delivery_days": 2,
            "items": [{"rfq_item_id": rfq["items"][0]["id"], "unit_price": price}]}
    if payment_type is not None:
        body["payment_type"] = payment_type
    if days is not None:
        body["payment_term_days"] = days
    if schedule is not None:
        body["payment_schedule"] = schedule
    r = c.post(f"/api/rfqs/{rfq['id']}/quotes/manual", json=body, headers=H(tok))
    check("manual quote " + str(payment_type) + " status " + str(expect),
          r.status_code == expect, r.text[-600:])
    return r


def cash(tok, rfq_id, rate="4.00"):
    return get(f"/api/rfqs/{rfq_id}/cash-comparison?monthly_cost_pct={rate}", tok)


# ---------- Sürüm, şema ve arayüz işaretleri ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
check("quote payment_type column", "payment_type" in {x.name for x in main.Quote.__table__.columns})
check("quote payment_schedule_json column", "payment_schedule_json" in {x.name for x in main.Quote.__table__.columns})
kobi = c.get("/kobi").text
for marker in ["tm-manual-paytype", "tm-manual-schedule", "tm-manual-schedule-wrap",
               "TMPayment", "Parçalı ödeme planı", "payment_schedule"]:
    check("kobi marker " + marker, marker in kobi)
hesapla = c.get("/hesapla").text
for marker in ["a-paytype", "a-schedule", "b-paytype", "b-schedule",
               "TMPayment", "Parçalı plan", "payment_schedule"]:
    check("hesapla marker " + marker, marker in hesapla)
supplier_html = main.SUPPLIER_HTML
for marker in ["payment_type", "payment_schedule_text", "payment_schedule_wrap",
               "Parçalı Ödeme Planı", "TMPayment", "TM026ApplyPaymentDraft"]:
    check("tedarikci marker " + marker, marker in supplier_html)

# ---------- Motor: referans değerler ----------
check("tek vade 106k/60", calculate_effective_cost(106000, 60, "4.00")["effective_cost_try"] == "98002.96")
check("tek vade 106k/90", calculate_effective_cost(106000, 90, "4.00")["effective_cost_try"] == "94233.61")
single = calculate_effective_cost("106000", 60, "4.00")
check("motor tek vade sarmalayıcı", calculate_effective_cost_for_payment(
    "106000", 60, "4.00")["effective_cost_try"] == "98002.96", single)
sched_days = [{"days": 30}, {"days": 60}, {"days": 90}]
norm_days = normalize_payment_schedule("106000", sched_days)
check("gün-only eşit bölme", norm_days["equal_split"] is True and norm_days["schedule"] == [
    {"days": 30, "amount_try": "35333.33"},
    {"days": 60, "amount_try": "35333.33"},
    {"days": 90, "amount_try": "35333.34"}], norm_days)
inst = calculate_effective_cost_for_payment("106000", None, "4.00", "installment", sched_days)
check("parçalı 30/60/90 referans", inst["effective_cost_try"] == "98053.22" and
      inst["payment_schedule_equal_split"] is True and inst["payment_terms_days"] == 90, inst)
down = calculate_effective_cost_for_payment("106000", None, "4.00", "installment", [
    {"days": 0, "amount_try": "40000.00"}, {"days": 60, "amount_try": "66000.00"}])
check("peşinat 0 + 60 referans", down["effective_cost_try"] == "101020.71", down)
check("peşin tipi", calculate_effective_cost_for_payment(
    "100000", None, "4.00", "cash")["effective_cost_try"] == "100000.00")
check("toplamı tutmayan plan reddi", raises_value_error(lambda: normalize_payment_schedule(
    "106000", [{"days": 30, "amount_try": "30000"}, {"days": 60, "amount_try": "70000"}])))
check("tek satır parçalı reddi", raises_value_error(lambda: calculate_effective_cost_for_payment(
    "106000", None, "4.00", "installment", [{"days": 30, "amount_try": "106000"}])))
check("yüzde planı", normalize_payment_schedule("106000", [
    {"days": 30, "percent": "33.33"}, {"days": 60, "percent": "33.33"},
    {"days": 90, "percent": "33.34"}])["equal_split"] is False)
check("geçersiz ödeme tipi", raises_value_error(lambda: calculate_effective_cost_for_payment(
    "106000", 30, "4.00", "bogus")))

# ---------- Mock AI: parçalı ifadeyi tek vadeye indirgemez ----------
provider = MockExtractorProvider()
items_for_ai = [{"id": 1, "product_name": "Domates", "quantity": "1", "unit": "kg"}]
draft = provider.extract_quote_draft("Domates 42 TL, 3 çek 30 60 90 gün", None, None, items_for_ai)
check("mock AI 3 parçalı taslak", draft["payment_type"] == "installment"
      and isinstance(draft["payment_schedule"], list) and len(draft["payment_schedule"]) == 3
      and [x["days"] for x in draft["payment_schedule"]] == [30, 60, 90], draft)
check("mock AI tek vade yapmadı", not (draft["payment_type"] == "single_term"
      and draft["payment_schedule"] is None), draft)

# ---------- Kurulum ----------
tok_a = register_sme("installmenta@example.com", "Parçalı A")
s1 = add_supplier(tok_a, "Parçalı Tedarik 1", "inst1@example.com")
s2 = add_supplier(tok_a, "Parçalı Tedarik 2", "inst2@example.com")
s3 = add_supplier(tok_a, "Parçalı Tedarik 3", "inst3@example.com")
s4 = add_supplier(tok_a, "Parçalı Tedarik 4", "inst4@example.com")

rfq1 = create_rfq(tok_a, "Parçalı Teklif")
ml1 = magic_link(tok_a, rfq1["id"], s1)
rfq2 = create_rfq(tok_a, "Manuel Parçalı")
rfq3 = create_rfq(tok_a, "Eski Tek Vade")
rfq4 = create_rfq(tok_a, "Peşin Teklif")
ml4 = magic_link(tok_a, rfq4["id"], s4)

# AI endpoint'i: 3 çek 30 60 90 gün -> 3 satır
r = c.post(f"/api/public/magic/{ml1}/ai-draft-quote",
           data={"raw_text": "Domates 42 TL, 3 çek 30 60 90 gün"})
check("AI endpoint 200", r.status_code == 200, r.text[-600:])
ai = r.json()
check("AI endpoint parçalı 3 satır", ai.get("payment_type") == "installment"
      and len(ai.get("payment_schedule") or []) == 3
      and [x["days"] for x in ai["payment_schedule"]] == [30, 60, 90], ai)

# ---------- Magic link: parçalı quote ----------
r = post_quote(ml1, rfq1, 106000, "installment", schedule=sched_days)
check("parçalı quote kaydı", r.status_code == 200, r.text[-300:])
q1_id = r.json()["quote_id"]
db = main.SessionLocal()
try:
    q1 = db.query(main.Quote).filter(main.Quote.id == q1_id).first()
    sched_db = json.loads(q1.payment_schedule_json)
    check("DB payment_type installment", q1.payment_type == "installment", q1.payment_type)
    check("DB schedule eşit bölünmüş", sched_db == [
        {"days": 30, "amount_try": "35333.33"},
        {"days": 60, "amount_try": "35333.33"},
        {"days": 90, "amount_try": "35333.34"}], sched_db)
    check("DB payment_terms_days en uzun gün", q1.payment_terms_days == 90, q1.payment_terms_days)
finally:
    db.close()

public = get(f"/api/public/magic/{ml1}")
check("public magic existing schedule", public.status_code == 200
      and public.json()["existing_quote"]["payment_type"] == "installment"
      and len(public.json()["existing_quote"]["payment_schedule"]) == 3, public.text[-400:])

r = get(f"/api/rfqs/{rfq1['id']}/quotes", tok_a)
check("quotes API parçalı alanlar", r.status_code == 200
      and r.json()["quotes"][0]["payment_type"] == "installment"
      and len(r.json()["quotes"][0]["payment_schedule"]) == 3, r.text[-400:])

r = cash(tok_a, rfq1["id"])
check("cash 200", r.status_code == 200, r.text[-300:])
cq = r.json()["ranked_quotes"][0]
check("cash parçalı referans", cq["effective_cost_try"] == "98053.22"
      and cq["payment_type"] == "installment" and cq["payment_schedule_equal_split"] is True
      and cq["payment_terms_days"] == 90, cq)

# ---------- Doğrulama 422'leri ----------
post_quote(ml1, rfq1, 106000, "installment", schedule=[
    {"days": 30, "amount_try": "30000"}, {"days": 60, "amount_try": "70000"}], expect=422)
post_quote(ml1, rfq1, 106000, "bogus", days=30, expect=422)
post_quote(ml1, rfq1, 106000, "installment", schedule=[{"days": 30, "amount_try": "106000"}], expect=422)
post_quote(ml1, rfq1, 106000, "installment", schedule=[
    {"days": 30, "amount_try": "50000"}, {"days": 400, "amount_try": "56000"}], expect=422)

# ---------- Manuel teklif: parçalı ----------
r = manual_quote(tok_a, rfq2, s2, 106000, "installment", schedule=[
    {"days": 0, "amount_try": "40000"}, {"days": 60, "amount_try": "66000"}])
q2_id = r.json()["quote_id"]
db = main.SessionLocal()
try:
    q2 = db.query(main.Quote).filter(main.Quote.id == q2_id).first()
    check("manuel DB parçalı", q2.payment_type == "installment" and q2.payment_terms_days == 60
          and json.loads(q2.payment_schedule_json)[0]["days"] == 0, q2.payment_schedule_json)
finally:
    db.close()
cq2 = cash(tok_a, rfq2["id"]).json()["ranked_quotes"][0]
check("manuel parçalı referans", cq2["effective_cost_try"] == "101020.71"
      and cq2["payment_type"] == "installment", cq2)

# ---------- Manuel teklif: eski tek vade istemcisi ----------
r = manual_quote(tok_a, rfq3, s3, 106000, None, days=60)
q3_id = r.json()["quote_id"]
db = main.SessionLocal()
try:
    q3 = db.query(main.Quote).filter(main.Quote.id == q3_id).first()
    check("eski istemci single_term", q3.payment_type == "single_term"
          and q3.payment_schedule_json is None and q3.payment_terms_days == 60,
          (q3.payment_type, q3.payment_schedule_json))
finally:
    db.close()
cq3 = cash(tok_a, rfq3["id"]).json()["ranked_quotes"][0]
check("eski tek vade bozulmadı", cq3["effective_cost_try"] == "98002.96"
      and cq3["payment_type"] == "single_term", cq3)

# ---------- Peşin tipi ----------
r = post_quote(ml4, rfq4, 100000, "cash")
cq4 = cash(tok_a, rfq4["id"]).json()["ranked_quotes"][0]
check("peşin quote 0 gün", cq4["effective_cost_try"] == "100000.00"
      and cq4["payment_terms_days"] == 0 and cq4["payment_type"] == "cash", cq4)

# ---------- /hesapla API ----------
body_base = {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "Peşin", "price_try": "100000", "payment_type": "cash",
                "shipping_included": True},
    "offer_b": {"label": "Parçalı", "price_try": "106000", "payment_type": "installment",
                "payment_schedule": sched_days, "shipping_included": True},
}
r = c.post("/api/public/effective-cost-calc", json=body_base)
check("hesapla parçalı 200", r.status_code == 200, r.text[-400:])
calc = r.json()
check("hesapla parçalı değer", calc["offer_b"]["effective_cost_try"] == "98053.22"
      and calc["offer_b"]["payment_type"] == "installment"
      and calc["offer_b"]["payment_schedule_equal_split"] is True
      and len(calc["offer_b"]["payment_schedule"]) == 3, calc.get("offer_b"))
check("hesapla parçalı bugünkü nakitte avantajlı", calc["winner"] == "B"
      and calc["winner_advantage_try"] == "1946.78", calc)
body_down = {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "Peşinatlı", "price_try": "106000", "payment_type": "installment",
                "payment_schedule": [{"days": 0, "amount_try": "40000"},
                                     {"days": 60, "amount_try": "66000"}],
                "shipping_included": True},
    "offer_b": {"label": "Tek vade", "price_try": "106000", "payment_type": "single_term",
                "payment_terms_days": 60, "shipping_included": True},
}
r = c.post("/api/public/effective-cost-calc", json=body_down)
check("hesapla peşinat referans", r.status_code == 200
      and r.json()["offer_a"]["effective_cost_try"] == "101020.71", r.text[-400:])
bad_body = {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "Hatalı", "price_try": "106000", "payment_type": "installment",
                "payment_schedule": [{"days": 30, "amount_try": "30000"},
                                     {"days": 60, "amount_try": "70000"}],
                "shipping_included": True},
    "offer_b": {"label": "Tek vade", "price_try": "106000", "payment_type": "single_term",
                "payment_terms_days": 60, "shipping_included": True},
}
r = c.post("/api/public/effective-cost-calc", json=bad_body)
check("hesapla toplamı tutmayan 422", r.status_code == 422, r.text[-300:])

# ---------- Eski DB satırı: payment_type NULL / schedule NULL ----------
db = main.SessionLocal()
try:
    q1 = db.query(main.Quote).filter(main.Quote.id == q1_id).first()
    q1.payment_type = None
    q1.payment_schedule_json = None
    q1.payment_terms_days = 60
    db.commit()
finally:
    db.close()
cq_legacy = cash(tok_a, rfq1["id"]).json()["ranked_quotes"][0]
check("eski NULL satır tek vade gibi", cq_legacy["effective_cost_try"] == "98002.96"
      and cq_legacy["payment_type"] == "single_term", cq_legacy)

print(f"\nALL {passed} CHECKS PASSED")
try:
    main.engine.dispose()
except Exception:
    pass
for suffix in ("", "-wal", "-shm"):
    pth = Path(str(DB_FILE) + suffix)
    if pth.exists():
        try:
            pth.unlink()
        except PermissionError:
            pass
