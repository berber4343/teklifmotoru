"""TeklifMotoru v0.23.0-R1+ testleri.

Çalıştırma (Windows, kök dizin):
    .\\python312\\python.exe test_v023_r1_plus.py

Bu dosya mevcut proje geleneğine uygun olarak bağımsız bir Python test
script'idir (pytest gerektirmez). Testler geçici bir SQLite veritabanı kullanır.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v023_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v023_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV023_Secret_NotDefault_123"
os.environ.pop("ADMIN_BOOTSTRAP_EMAIL", None)
os.environ.pop("ADMIN_BOOTSTRAP_PASSWORD", None)
os.environ.pop("RESEND_API_KEY", None)
os.environ.pop("VAPID_PUBLIC_KEY", None)
os.environ.pop("VAPID_PRIVATE_KEY_B64", None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from effective_cost import calculate_effective_cost, to_decimal  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:900])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def raises_value_error(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers={"Authorization": "Bearer " + tok} if tok else {})


def get(path, tok=None):
    return c.get(path, headers={"Authorization": "Bearer " + tok} if tok else {})


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def register_sme(email, company_name):
    r = post("/api/auth/register", {"email": email, "password": "Sme23!Pass2026", "company_name": company_name})
    check("register " + email, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def add_supplier(tok, name, phone):
    r = post("/api/suppliers", {
        "name": name,
        "email": name.lower().replace(" ", "") + "@example.com",
        "phone": phone,
        "categories": "sebze_meyve",
    }, tok)
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


def create_rfq(tok, title, items):
    deadline = iso(datetime.now(timezone.utc) + timedelta(days=10))
    r = post("/api/rfqs", {
        "title": title,
        "description": "v0.23.0-R1+ testi",
        "category": "sebze_meyve",
        "deadline": deadline,
        "items": items,
    }, tok)
    check("rfq " + title, r.status_code == 200, r.text[-500:])
    return r.json()


def submit_quote(tok, rfq, supplier_id, unit_prices, days=0, shipping_included=True, duplicate=False):
    """unit_prices: [(rfq_item_id, unit_price), ...]; duplicate=True ise ilk satırı iki kez gönderir."""
    r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [supplier_id]}, tok)
    check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-400:])
    token = r.json()["links"][0]["token"]
    items = [{"rfq_item_id": iid, "unit_price": price} for iid, price in unit_prices]
    if duplicate:
        items = [items[0], items[0]]
    r = post(f"/api/public/magic/{token}/quote", {
        "delivery_days": 2,
        "payment_terms_days": days,
        "shipping_included": shipping_included,
        "notes": "test",
        "items": items,
    })
    check("submit quote", r.status_code == 200, r.text[-500:])
    return r.json()["quote_id"]


def set_quote_valid_until(quote_id, value):
    db = main.SessionLocal()
    try:
        q = db.query(main.Quote).filter(main.Quote.id == quote_id).first()
        q.valid_until = value
        db.commit()
    finally:
        db.close()


# ---------- 1. Çekirdek ----------
check("health version", c.get("/health").json()["version"] == main.APP_VERSION == "0.23.0")
check("core 100k/0", calculate_effective_cost(100000, 0)["effective_cost_try"] == "100000.00")
check("core 106k/60", calculate_effective_cost(106000, 60)["effective_cost_try"] == "98002.96")
check("core 130k/90", calculate_effective_cost(130000, 90)["effective_cost_try"] == "115569.53")
check("core 106k/90", calculate_effective_cost(106000, 90)["effective_cost_try"] == "94233.61")
check("core cash advantage 60", calculate_effective_cost(106000, 60)["cash_advantage_try"] == "7997.04")
for days in (0, 30, 60, 90, 365):
    check(f"core days {days}", calculate_effective_cost(100000, days)["effective_cost_try"] is not None)
for rate in ("1.00", "10.00"):
    check(f"core rate {rate}", calculate_effective_cost(100000, 30, rate)["effective_cost_try"] is not None)
check("core Decimal(str(float))", calculate_effective_cost(0.1 * 3, 0)["nominal_try"] == "0.30")
check("core NaN rejected", raises_value_error(lambda: calculate_effective_cost(float("nan"), 0)))
check("core inf rejected", raises_value_error(lambda: calculate_effective_cost(float("inf"), 0)))
check("core negative rejected", raises_value_error(lambda: calculate_effective_cost(-1, 0)))
check("core days 400 rejected", raises_value_error(lambda: calculate_effective_cost(100000, 400)))
check("core rate 25 rejected", raises_value_error(lambda: calculate_effective_cost(100000, 30, "25")))
check("core bool days rejected", raises_value_error(lambda: calculate_effective_cost(100000, True)))

# ---------- 2. Public API ----------
body = {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "Teklif A", "price_try": "100000", "payment_terms_days": 0, "shipping_included": True, "shipping_amount_try": "0"},
    "offer_b": {"label": "Teklif B", "price_try": "106000", "payment_terms_days": 60, "shipping_included": True, "shipping_amount_try": "0"},
}
r = post("/api/public/effective-cost-calc", body)
check("public calc 200", r.status_code == 200, r.text[:500])
d = r.json()
check("public B wins", d["winner"] == "B" and d["effective_diff_try"] == "1997.04" and d["nominal_diff_try"] == "-6000.00")
check("public summary", "1.997,04" in d["summary_text"] and "6.000,00" in d["summary_text"])
check("public no-store", "no-store" in r.headers.get("cache-control", ""))
r = post("/api/public/effective-cost-calc", {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "A", "price_try": "100000", "payment_terms_days": 0, "shipping_included": True},
    "offer_b": {"label": "B", "price_try": "100000", "payment_terms_days": 0, "shipping_included": True},
})
check("public EQUAL", r.status_code == 200 and r.json()["winner"] == "EQUAL" and "eşit" in r.json()["summary_text"])
r = post("/api/public/effective-cost-calc", {
    "monthly_cost_pct": "4.00",
    "offer_a": {"label": "A", "price_try": "1000", "payment_terms_days": 0, "shipping_included": False, "shipping_amount_try": "100"},
    "offer_b": {"label": "B", "price_try": "1100", "payment_terms_days": 0, "shipping_included": True},
})
check("public shipping added", r.status_code == 200 and r.json()["offer_a"]["nominal_try"] == "1100.00" and r.json()["winner"] == "EQUAL")
for bad in [
    {"monthly_cost_pct": "4.00", "offer_a": {"price_try": "100", "payment_terms_days": 400, "shipping_included": True}, "offer_b": {"price_try": "100", "payment_terms_days": 0, "shipping_included": True}},
    {"monthly_cost_pct": "25", "offer_a": {"price_try": "100", "payment_terms_days": 0, "shipping_included": True}, "offer_b": {"price_try": "100", "payment_terms_days": 0, "shipping_included": True}},
    {"monthly_cost_pct": "4.00", "offer_a": {"price_try": "-1", "payment_terms_days": 0, "shipping_included": True}, "offer_b": {"price_try": "100", "payment_terms_days": 0, "shipping_included": True}},
    {"monthly_cost_pct": "4.00", "offer_a": {"label": "x" * 61, "price_try": "100", "payment_terms_days": 0, "shipping_included": True}, "offer_b": {"price_try": "100", "payment_terms_days": 0, "shipping_included": True}},
]:
    rr = post("/api/public/effective-cost-calc", bad)
    check("public invalid 422", rr.status_code == 422, rr.text[:200])
page = c.get("/hesapla")
check("hesapla 200", page.status_code == 200)
check("hesapla noindex yok", "noindex" not in page.text.lower())
check("hesapla kobi CTA", "/kobi" in page.text and "Tüm Tedarikçilerinden Teklif Topla" in page.text)
db = main.SessionLocal()
try:
    before = {m.__tablename__: db.query(m).count() for m in [main.Sme, main.Supplier, main.Rfq, main.RfqItem, main.Quote, main.QuoteItem, main.Award]}
finally:
    db.close()
post("/api/public/effective-cost-calc", body)
db = main.SessionLocal()
try:
    after = {m.__tablename__: db.query(m).count() for m in [main.Sme, main.Supplier, main.Rfq, main.RfqItem, main.Quote, main.QuoteItem, main.Award]}
finally:
    db.close()
check("public API DB yazmaz", before == after)

# ---------- Test verisi ----------
sme1 = register_sme("sme23a@example.com", "SME 23 A")
sme2 = register_sme("sme23b@example.com", "SME 23 B")
sup = {}
for i in range(1, 11):
    sup[i] = add_supplier(sme1, f"TestTedarik{i}", f"0555000{i:04d}")

rfq1 = create_rfq(sme1, "Nakit Siralamasi", [{"product_name": "Domates", "quantity": 1, "unit": "kg"}])
it1 = rfq1["items"][0]["id"]
q_ok1 = submit_quote(sme1, rfq1, sup[1], [(it1, 100000)], days=30, shipping_included=True)
q_ok2 = submit_quote(sme1, rfq1, sup[2], [(it1, 106000)], days=60, shipping_included=True)
q_rej = submit_quote(sme1, rfq1, sup[3], [(it1, 90000)], days=0, shipping_included=True)
r = post(f"/api/rfqs/{rfq1['id']}/quotes/{q_rej}/reject", {"reason": "revizyon"}, sme1)
check("reject quote", r.status_code == 200, r.text[-300:])
q_exp = submit_quote(sme1, rfq1, sup[4], [(it1, 95000)], days=0, shipping_included=True)
set_quote_valid_until(q_exp, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=2))
q_ship = submit_quote(sme1, rfq1, sup[5], [(it1, 70000)], days=0, shipping_included=False)
q_terms = submit_quote(sme1, rfq1, sup[6], [(it1, 80000)], days=-5, shipping_included=True)
q_price = submit_quote(sme1, rfq1, sup[7], [(it1, 0)], days=0, shipping_included=True)

r = get(f"/api/rfqs/{rfq1['id']}/cash-comparison?monthly_cost_pct=4.00", sme1)
check("cash 200", r.status_code == 200, r.text[:500])
cash1 = r.json()
check("cash 2 uygun", cash1["eligible_count"] == 2, cash1)
check("cash sirasi", [x["quote_id"] for x in cash1["ranked_quotes"]] == [q_ok1, q_ok2])
check("cash sadece nakliye dahil", all(x["shipping_included"] for x in cash1["ranked_quotes"]))
exc = {x["quote_id"]: x for x in cash1["excluded_quotes"]}
check("rejected excluded", "rejected" in exc[q_rej]["exclusion_reasons"], exc.get(q_rej))
check("expired excluded", "expired" in exc[q_exp]["exclusion_reasons"], exc.get(q_exp))
check("shipping excluded", "shipping_excluded" in exc[q_ship]["exclusion_reasons"], exc.get(q_ship))
check("invalid terms excluded", "invalid_terms" in exc[q_terms]["exclusion_reasons"], exc.get(q_terms))
check("invalid value excluded", "invalid_value" in exc[q_price]["exclusion_reasons"], exc.get(q_price))
check("other SME cash 404", get(f"/api/rfqs/{rfq1['id']}/cash-comparison", sme2).status_code == 404)
check("rate invalid 422", get(f"/api/rfqs/{rfq1['id']}/cash-comparison?monthly_cost_pct=25", sme1).status_code == 422)
check("loss no award 400", get(f"/api/rfqs/{rfq1['id']}/quotes/{q_ok1}/loss-feedback", sme1).status_code == 400)

rfq2 = create_rfq(sme1, "Tamlik ve Mukerrer", [
    {"product_name": "Un", "quantity": 2, "unit": "kg"},
    {"product_name": "Seker", "quantity": 3, "unit": "kg"},
])
i2a, i2b = rfq2["items"][0]["id"], rfq2["items"][1]["id"]
q_inc = submit_quote(sme1, rfq2, sup[8], [(i2a, 10)], days=0)
q_dup = submit_quote(sme1, rfq2, sup[9], [(i2a, 10)], days=0, duplicate=True)
q_full = submit_quote(sme1, rfq2, sup[10], [(i2a, 10), (i2b, 20)], days=0)
r = get(f"/api/rfqs/{rfq2['id']}/cash-comparison?monthly_cost_pct=4.00", sme1)
check("rfq2 cash 200", r.status_code == 200, r.text[:400])
c2 = r.json()
check("rfq2 tek uygun", c2["eligible_count"] == 1 and c2["ranked_quotes"][0]["quote_id"] == q_full, c2)
e2 = {x["quote_id"]: x for x in c2["excluded_quotes"]}
check("incomplete excluded", "incomplete" in e2[q_inc]["exclusion_reasons"] and e2[q_inc]["missing_item_ids"] == [i2b], e2.get(q_inc))
check("duplicate excluded", "duplicate_item" in e2[q_dup]["exclusion_reasons"], e2.get(q_dup))
check("loss feedback winner degil pre-award 400", get(f"/api/rfqs/{rfq2['id']}/quotes/{q_inc}/loss-feedback", sme1).status_code == 400)

# ---------- Patron Özeti ----------
rfq3 = create_rfq(sme1, "Patron OzETI", [{"product_name": "Kahve", "quantity": 1, "unit": "kg"}])
i3 = rfq3["items"][0]["id"]
q_130 = submit_quote(sme1, rfq3, sup[1], [(i3, 130000)], days=90)
q_106 = submit_quote(sme1, rfq3, sup[2], [(i3, 106000)], days=90)
r = get(f"/api/rfqs/{rfq3['id']}/patron-summary?monthly_cost_pct=4.00", sme1)
check("patron pre 200", r.status_code == 200, r.text[:400])
pre = r.json()
check("patron pre award", pre["mode"] == "pre_award" and pre["comparable"] is False and pre["evaluated_quote_count"] == 2, pre)
check("patron pre savings null", pre["nominal_savings_vs_highest_try"] is None and pre["cash_savings_vs_highest_try"] is None)
check("patron pre secilen yok", "Seçilen:" not in (pre["summary_text"] or "") and "Kazanan henüz seçilmedi" in (pre["summary_text"] or ""))
check("patron pre award name", pre["awarded_quote"] is None)
r = post(f"/api/rfqs/{rfq3['id']}/award", {"quote_id": q_106}, sme1)
check("award 106k", r.status_code == 200, r.text[-300:])
r = get(f"/api/rfqs/{rfq3['id']}/patron-summary?monthly_cost_pct=4.00", sme1)
check("patron post 200", r.status_code == 200, r.text[:400])
postsum = r.json()
check("patron post mode", postsum["mode"] == "post_award" and postsum["comparable"] is True, postsum)
check("patron nominal savings", postsum["nominal_savings_vs_highest_try"] == "24000.00", postsum)
check("patron cash savings", postsum["cash_savings_vs_highest_try"] == "21335.92", postsum)
check("patron selected differs false", postsum["selected_differs_from_cheapest"] is False, postsum)
check("patron summary secilen", "Seçilen:" in postsum["summary_text"] and "24.000,00" in postsum["summary_text"] and "21.335,92" in postsum["summary_text"], postsum["summary_text"])
check("patron summary rate/tarih", "%4,00" in postsum["summary_text"] and "Tarih:" in postsum["summary_text"])
check("patron best cash 106", postsum["best_cash_quote"]["quote_id"] == q_106)
check("patron other SME 404", get(f"/api/rfqs/{rfq3['id']}/patron-summary", sme2).status_code == 404)

# 106k/90 kazananına karşı 130k/90 kaybedeni: fiyat yüksek, %10 üzeri; gizlilik kontrolü
r = get(f"/api/rfqs/{rfq3['id']}/quotes/{q_130}/loss-feedback?monthly_cost_pct=4.00", sme1)
check("loss price_high 200", r.status_code == 200, r.text[:400])
lf = r.json()
check("loss price_high code", lf["reason_code"] == "price_high" and lf["pct_delta_band"] == "%10 üzeri", lf)
check("loss price_high message", "yaklaşık %10 üzeri yüksek" in lf["message_text"], lf["message_text"])
raw_lf = r.text
check("loss winner adi gizli", "TestTedarik2" not in raw_lf, raw_lf[:600])
check("loss winner tutari gizli", "106000" not in raw_lf and "94233.61" not in raw_lf, raw_lf[:600])
check("loss winner kendi 400", get(f"/api/rfqs/{rfq3['id']}/quotes/{q_106}/loss-feedback", sme1).status_code == 400)
check("loss other SME 404", get(f"/api/rfqs/{rfq3['id']}/quotes/{q_130}/loss-feedback", sme2).status_code == 404)

# ---------- Kayıp geri bildirimi: vade dezavantajı ----------
rfq4 = create_rfq(sme1, "Vade Dezavantaji", [{"product_name": "Cay", "quantity": 1, "unit": "kg"}])
i4 = rfq4["items"][0]["id"]
q4_win = submit_quote(sme1, rfq4, sup[1], [(i4, 100000)], days=60)
q4_lose = submit_quote(sme1, rfq4, sup[2], [(i4, 98000)], days=0)
check("rfq4 award", post(f"/api/rfqs/{rfq4['id']}/award", {"quote_id": q4_win}, sme1).status_code == 200)
r = get(f"/api/rfqs/{rfq4['id']}/quotes/{q4_lose}/loss-feedback?monthly_cost_pct=4.00", sme1)
check("loss term 200", r.status_code == 200, r.text[:400])
lf4 = r.json()
check("loss term code", lf4["reason_code"] == "term_disadvantage" and lf4["pct_delta_band"] is None, lf4)
check("loss term message", "vade koşulları" in lf4["message_text"] and "TestTedarik1" not in r.text, lf4["message_text"])

# ---------- Kayıp geri bildirimi: üçüncü durum ----------
rfq5 = create_rfq(sme1, "Teslimat Tercihi", [{"product_name": "Sut", "quantity": 1, "unit": "lt"}])
i5 = rfq5["items"][0]["id"]
q5_win = submit_quote(sme1, rfq5, sup[1], [(i5, 100000)], days=0)
q5_lose = submit_quote(sme1, rfq5, sup[2], [(i5, 90000)], days=0)
check("rfq5 award", post(f"/api/rfqs/{rfq5['id']}/award", {"quote_id": q5_win}, sme1).status_code == 200)
r = get(f"/api/rfqs/{rfq5['id']}/quotes/{q5_lose}/loss-feedback?monthly_cost_pct=4.00", sme1)
check("loss neutral 200", r.status_code == 200, r.text[:400])
lf5 = r.json()
check("loss neutral code", lf5["reason_code"] == "neutral_other" and lf5["pct_delta_band"] is None, lf5)
check("loss neutral message", "teslimat ve diğer değerlendirme" in lf5["message_text"], lf5["message_text"])

# ---------- Kayıp geri bildirimi: reddedilen teklif ----------
rfq6 = create_rfq(sme1, "Reddedilen Geri Bildirim", [{"product_name": "Ekmek", "quantity": 1, "unit": "adet"}])
i6 = rfq6["items"][0]["id"]
q6_win = submit_quote(sme1, rfq6, sup[1], [(i6, 100000)], days=0)
q6_lose = submit_quote(sme1, rfq6, sup[2], [(i6, 90000)], days=0)
check("rfq6 reject", post(f"/api/rfqs/{rfq6['id']}/quotes/{q6_lose}/reject", {"reason": "test"}, sme1).status_code == 200)
check("rfq6 award", post(f"/api/rfqs/{rfq6['id']}/award", {"quote_id": q6_win}, sme1).status_code == 200)
check("loss rejected 400", get(f"/api/rfqs/{rfq6['id']}/quotes/{q6_lose}/loss-feedback", sme1).status_code == 400)

# ---------- Patron Özeti: eksik teklif kazanan ----------
rfq7 = create_rfq(sme1, "Eksik Kazanan", [
    {"product_name": "Yag", "quantity": 1, "unit": "lt"},
    {"product_name": "Tuz", "quantity": 1, "unit": "kg"},
])
i7a, i7b = rfq7["items"][0]["id"], rfq7["items"][1]["id"]
q7_inc = submit_quote(sme1, rfq7, sup[1], [(i7a, 10)], days=0)
q7_full = submit_quote(sme1, rfq7, sup[2], [(i7a, 100), (i7b, 100)], days=0)
check("rfq7 eksik award", post(f"/api/rfqs/{rfq7['id']}/award", {"quote_id": q7_inc}, sme1).status_code == 200)
r = get(f"/api/rfqs/{rfq7['id']}/patron-summary?monthly_cost_pct=4.00", sme1)
check("rfq7 patron 200", r.status_code == 200, r.text[:400])
p7 = r.json()
check("rfq7 comparable false", p7["comparable"] is False and p7["nominal_savings_vs_highest_try"] is None and p7["cash_savings_vs_highest_try"] is None, p7)
check("rfq7 warning", p7["warning_text"] and "Kazanan teklif" in p7["warning_text"], p7)
check("rfq7 eligible count", p7["evaluated_quote_count"] == 1, p7)
check("rfq7 awarded quote", p7["awarded_quote"] and p7["awarded_quote"]["quote_id"] == q7_inc, p7)
r = get(f"/api/rfqs/{rfq7['id']}/quotes/{q7_full}/loss-feedback?monthly_cost_pct=4.00", sme1)
check("rfq7 neutral ineligible", r.status_code == 200 and r.json()["reason_code"] == "neutral_other", r.text[:300])

# ---------- Telefon normalizasyonu ----------
check("phone 05", main._v023_whatsapp_phone("05551234567") == "905551234567")
check("phone 5", main._v023_whatsapp_phone("5551234567") == "905551234567")
check("phone 905", main._v023_whatsapp_phone("905551234567") == "905551234567")
check("phone invalid", main._v023_whatsapp_phone("12345") is None)
check("phone empty", main._v023_whatsapp_phone("") is None)
check("loss whatsapp url", lf5["whatsapp_share_url"] and lf5["whatsapp_share_url"].startswith("https://wa.me/905550000002"), lf5)

# ---------- Eksik test verisi temizliği ----------
print(f"\nALL {passed} CHECKS PASSED")
try:
    main.engine.dispose()
except Exception:
    pass
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        try:
            p.unlink()
        except PermissionError:
            pass
