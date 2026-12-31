"""TeklifMotoru v0.26.0/0.26.1 — Manşet Kazanç Vitrini ve Akıllı Pazarlık Cümlesi kabul testleri.

Çalıştırma:
    .\\python312\\python.exe test_v026_0_savings_negotiation.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0260_savings_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    path = Path(str(DB_FILE) + suffix)
    if path.exists():
        path.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0260_savings_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0260_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "false"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:1600])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers=H(tok) if tok else {})


def get(path, tok=None):
    return c.get(path, headers=H(tok) if tok else {})


def register(email, company):
    r = post("/api/auth/register", {
        "email": email, "password": "V0260!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def add_supplier(tok, name, email):
    r = post("/api/suppliers", {
        "name": name, "email": email, "phone": "05550001234",
        "categories": "sebze_meyve"}, tok)
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


def create_rfq(tok, title):
    r = post("/api/rfqs", {
        "title": title,
        "description": "v0.26.0 testi",
        "category": "sebze_meyve",
        "deadline": iso(datetime.now(timezone.utc) + timedelta(days=10)),
        "items": [{"product_name": "Test Ürünü", "quantity": 1, "unit": "adet"}],
    }, tok)
    check("rfq " + title, r.status_code == 200, r.text[-400:])
    return r.json()


def submit_quote(tok, rfq, supplier_id, price, days, shipping_included=True):
    r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [supplier_id]}, tok)
    check("magic link " + rfq["title"], r.status_code == 200 and r.json().get("links"), r.text[-300:])
    token = r.json()["links"][0]["token"]
    item_id = rfq["items"][0]["id"]
    r = post(f"/api/public/magic/{token}/quote", {
        "delivery_days": 2,
        "payment_terms_days": days,
        "shipping_included": shipping_included,
        "notes": "test",
        "items": [{"rfq_item_id": item_id, "unit_price": price}],
    })
    check("quote " + rfq["title"], r.status_code == 200, r.text[-400:])
    return r.json()["quote_id"]


def award(tok, rfq, quote_id):
    r = post(f"/api/rfqs/{rfq['id']}/award", {"quote_id": quote_id}, tok)
    check("award " + rfq["title"], r.status_code == 200, r.text[-300:])


def set_award_time(rfq_id, when):
    db = main.SessionLocal()
    try:
        row = db.query(main.Award).filter(main.Award.rfq_id == rfq_id).first()
        row.awarded_at = when
        db.commit()
    finally:
        db.close()


def savings(tok, period="month", rate="4.00"):
    return get(f"/api/kobi/savings-summary?period={period}&monthly_cost_pct={rate}", tok)


def cash(tok, rfq_id, rate="4.00"):
    return get(f"/api/rfqs/{rfq_id}/cash-comparison?monthly_cost_pct={rate}", tok)


# ---------- Sürüm ve arayüz işaretleri ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
kobi = c.get("/kobi").text
for marker in [
    "tm-savings-hero", "tm-savings-title", "tm-savings-term", "tm-savings-vs",
    "tm-savings-periods", "tm-savings-copy", "tm-savings-share",
    "İlk alımınızı onaylayın, kazancınız burada biriksin",
    "Bu Ay", "Son 3 Ay", "Tümü", "Özeti Kopyala", "WhatsApp'ta Paylaş",
    "/kobi/savings-summary", "Pazarlık İpucu", "negotiation_hint",
    "tmv023-negotiation-hint", "tmv024-negotiation-hint", "Vade avantajı", "Alternatife göre net fark",
]:
    check("kobi marker " + marker, marker in kobi)
check("kazanç başlığı textContent ile yazılır", "title.textContent=" in kobi and "d.period_label" in kobi)
check("pazarlık ipucu textContent ile yazılır", 'band.appendChild(el("span"' in kobi)

# ---------- Yetki ve boş durum ----------
check("savings yetkisiz 401", savings(None).status_code == 401)

tok_a = register("v0260a@example.com", "Kazanç A")
tok_b = register("v0260b@example.com", "Kazanç B")
check("savings geçersiz dönem 422", savings(tok_a, period="week").status_code == 422)
check("savings geçersiz oran 422", savings(tok_a, rate="25").status_code == 422)
r = savings(tok_a)
check("boş savings 200", r.status_code == 200, r.text[-300:])
empty = r.json()
check("boş award_count 0", empty["award_count"] == 0 and empty["comparable_award_count"] == 0, empty)
check("boş kırılımlar sıfır", all(empty[k] == "0.00" for k in (
    "term_advantage_try", "vs_runner_up_try", "net_advantage_try", "headline_total_try")), empty)
check("boş dönem etiketi", empty["period_label"] == "bu ay", empty)
check("boş paylaşım 3 satır", len(empty["share_text"].splitlines()) == 3
      and "Henüz onaylanmış alım yok." in empty["share_text"], empty.get("share_text"))
check("boş paylaşım url", empty["whatsapp_share_url"].startswith("https://wa.me/?text="))
check("diğer KOBİ boş", savings(tok_b).json()["award_count"] == 0)

# ---------- C: 2 teklifli onayda pahalı seçim (negatif) ve peşin ipucu ----------
tok_c = register("v0260c@example.com", "Kazanç C")
sup_c1 = add_supplier(tok_c, "C Ucuz", "v0260c1@example.com")
sup_c2 = add_supplier(tok_c, "C Pahalı", "v0260c2@example.com")
rfq_c = create_rfq(tok_c, "Pahalı Seçim Testi")
q_c_cheap = submit_quote(tok_c, rfq_c, sup_c1, 100000, 0)
q_c_exp = submit_quote(tok_c, rfq_c, sup_c2, 110000, 0)

r = cash(tok_c, rfq_c["id"])
check("C cash 200", r.status_code == 200, r.text[-300:])
cash_c = r.json()
ranked_c = cash_c["ranked_quotes"]
check("C iki uygun teklif", cash_c["eligible_count"] == 2 and len(ranked_c) == 2, cash_c)
check("C sıra peşin birinci", ranked_c[0]["quote_id"] == q_c_cheap and ranked_c[0]["rank"] == 1, ranked_c)
hint_c1 = ranked_c[0]["negotiation_hint"]
check("C peşin hint1 tip", hint_c1 and hint_c1["type"] == "term_offer", hint_c1)
check("C peşin hint1 sayılar", hint_c1["target_60d_try"] == "105000.00"
      and hint_c1["target_60d_cash_try"] == "97078.40"
      and hint_c1["advantage_try"] == "2921.60", hint_c1)
check("C peşin hint1 metin", "105.000,00 TL" in hint_c1["text"]
      and "97.078,40 TL" in hint_c1["text"] and "2.921,60 TL avantaj" in hint_c1["text"], hint_c1)
hint_c2 = ranked_c[1]["negotiation_hint"]
check("C ikinci hint tip", hint_c2 and hint_c2["type"] == "discount_or_term", hint_c2)
check("C ikinci hint indirim", hint_c2["diff_try"] == "10000.00"
      and hint_c2["discount_pct"] == "9.1", hint_c2)
check("C ikinci hint metin", "%9,1 indirim" in hint_c2["text"] and "10.000,00 TL" in hint_c2["text"], hint_c2)
check("C ikinci hint rakipsiz", "C Ucuz" not in hint_c2["text"]
      and "100.000,00" not in hint_c2["text"] and "100000" not in hint_c2["text"], hint_c2)

check("sıfıra bölme koruması peşin", main._v0260_negotiation_hint(
    {"payment_terms_days": 0, "nominal_try": "0.00", "effective_cost_try": "0.00"},
    {"effective_cost_try": "0.00"}, 1, Decimal("4.00")) is None)
check("sıfıra bölme koruması ikinci", main._v0260_negotiation_hint(
    {"payment_terms_days": 0, "nominal_try": "0.00", "effective_cost_try": "0.00"},
    {"effective_cost_try": "0.00"}, 2, Decimal("4.00")) is None)

award(tok_c, rfq_c, q_c_exp)
r = savings(tok_c)
check("C savings 200", r.status_code == 200, r.text[-300:])
sum_c = r.json()
check("C pahalı seçim eksi kırılım", sum_c["term_advantage_try"] == "0.00"
      and sum_c["vs_runner_up_try"] == "-10000.00", sum_c)
check("C pahalı seçim net ve manşet", sum_c["net_advantage_try"] == "-10000.00"
      and sum_c["headline_total_try"] == "-10000.00", sum_c)
check("C award_count 1", sum_c["award_count"] == 1 and sum_c["comparable_award_count"] == 1, sum_c)
check("C negatif paylaşım", "Net fark: -10.000,00 TL" in sum_c["share_text"]
      and "Alternatife göre net fark: -10.000,00 TL" in sum_c["share_text"]
      and len(sum_c["share_text"].splitlines()) == 3, sum_c["share_text"])

# ---------- D: uçuk 3. teklif, vadeli kazanan ve ikinci sıra ipucu ----------
tok_d = register("v0260d@example.com", "Kazanç D")
sup_d1 = add_supplier(tok_d, "D Kazanan", "v0260d1@example.com")
sup_d2 = add_supplier(tok_d, "D Alternatif", "v0260d2@example.com")
sup_d3 = add_supplier(tok_d, "D Uçuk", "v0260d3@example.com")
sup_d4 = add_supplier(tok_d, "D Nakliye Hariç", "v0260d4@example.com")
rfq_d = create_rfq(tok_d, "Uçuk Teklif Testi")
q_d_win = submit_quote(tok_d, rfq_d, sup_d1, 106000, 60)
q_d_alt = submit_quote(tok_d, rfq_d, sup_d2, 108000, 0)
q_d_out = submit_quote(tok_d, rfq_d, sup_d3, 200000, 0)
q_d_ship = submit_quote(tok_d, rfq_d, sup_d4, 90000, 0, shipping_included=False)

r = cash(tok_d, rfq_d["id"])
check("D cash 200", r.status_code == 200, r.text[-300:])
cash_d = r.json()
rd = cash_d["ranked_quotes"]
check("D uygun havuz 3", cash_d["eligible_count"] == 3 and [x["quote_id"] for x in rd] == [q_d_win, q_d_alt, q_d_out], rd)
check("D nakliye hariç dışarıda", len(cash_d["excluded_quotes"]) == 1
      and cash_d["excluded_quotes"][0]["quote_id"] == q_d_ship
      and "shipping_excluded" in cash_d["excluded_quotes"][0]["exclusion_reasons"], cash_d["excluded_quotes"])
check("D dışarıdaki hint null", cash_d["excluded_quotes"][0]["negotiation_hint"] is None)

hint_d1 = rd[0]["negotiation_hint"]
check("D birinci vadeli hint", hint_d1 and hint_d1["type"] == "cash_offer", hint_d1)
check("D birinci hint sayılar", hint_d1["target_cash_try"] == "97000.00"
      and hint_d1["extra_saving_try"] == "1002.96", hint_d1)
check("D birinci hint metin", "97.000,00 TL" in hint_d1["text"]
      and "1.002,96 TL daha avantajlı" in hint_d1["text"], hint_d1)

hint_d2 = rd[1]["negotiation_hint"]
hint_d3 = rd[2]["negotiation_hint"]
check("D ikinci hint sayılar", hint_d2 and hint_d2["diff_try"] == "9997.04"
      and hint_d2["discount_pct"] == "9.3", hint_d2)
check("D üçüncü hint sayılar", hint_d3 and hint_d3["diff_try"] == "101997.04"
      and hint_d3["discount_pct"] == "51.0", hint_d3)
check("D ikinci/üçüncü hint rakipsiz", all(
    "D Kazanan" not in h["text"] and "98.002,96" not in h["text"] and "98002.96" not in h["text"]
    for h in (hint_d2, hint_d3)), (hint_d2, hint_d3))

award(tok_d, rfq_d, q_d_win)
r = savings(tok_d)
check("D savings 200", r.status_code == 200, r.text[-300:])
sum_d = r.json()
check("D vade avantajı", sum_d["term_advantage_try"] == "7997.04", sum_d)
check("D en yakın alternatif kullanıldı", sum_d["vs_runner_up_try"] == "9997.04"
      and sum_d["net_advantage_try"] == "9997.04", sum_d)
check("D uçuk teklif sonucu şişirmedi", sum_d["headline_total_try"] == "9997.04"
      and sum_d["headline_total_try"] != "109994.08", sum_d)
check("D paylaşım metni", "Net kazanç: 9.997,04 TL" in sum_d["share_text"]
      and "Vade avantajı: +7.997,04 TL" in sum_d["share_text"]
      and "Alternatife göre net fark: +9.997,04 TL" in sum_d["share_text"]
      and len(sum_d["share_text"].splitlines()) == 3, sum_d["share_text"])
check("D vade farkı nete ikinci kez eklenmedi", sum_d["term_advantage_try"] == "7997.04"
      and sum_d["net_advantage_try"] == sum_d["vs_runner_up_try"], sum_d)

# ---------- E: dönem filtreleri (bu ay / son 90 gün / tümü) ----------
tok_e = register("v0260e@example.com", "Kazanç E")
sup_e = add_supplier(tok_e, "E Tedarik", "v0260e1@example.com")
rfq_e1 = create_rfq(tok_e, "Dönem Bu Ay")
q_e1 = submit_quote(tok_e, rfq_e1, sup_e, 106000, 60)
rfq_e2 = create_rfq(tok_e, "Dönem Üç Ay")
q_e2 = submit_quote(tok_e, rfq_e2, sup_e, 100000, 0)
rfq_e3 = create_rfq(tok_e, "Dönem Tümü")
q_e3 = submit_quote(tok_e, rfq_e3, sup_e, 100000, 0)
award(tok_e, rfq_e1, q_e1)
award(tok_e, rfq_e2, q_e2)
award(tok_e, rfq_e3, q_e3)
now_utc = main.utcnow()
set_award_time(rfq_e1["id"], now_utc)
set_award_time(rfq_e2["id"], now_utc - timedelta(days=45))
set_award_time(rfq_e3["id"], now_utc - timedelta(days=200))

r_month = savings(tok_e, "month")
r_3m = savings(tok_e, "3m")
r_all = savings(tok_e, "all")
check("E dönem 200", all(x.status_code == 200 for x in (r_month, r_3m, r_all)),
      (r_month.status_code, r_3m.status_code, r_all.status_code))
m, q3, a = r_month.json(), r_3m.json(), r_all.json()
check("E bu ay 1 alım", m["award_count"] == 1 and m["period_label"] == "bu ay", m)
check("E son 3 ay 2 alım", q3["award_count"] == 2 and q3["period_label"] == "son 3 ayda", q3)
check("E tümü 3 alım", a["award_count"] == 3 and a["period_label"] == "toplamda", a)
check("E vade avantajı korunur", m["term_advantage_try"] == "7997.04"
      and q3["term_advantage_try"] == "7997.04" and a["term_advantage_try"] == "7997.04",
      (m, q3, a))
check("E dönem başlangıçları", m["period_start"] is not None and q3["period_start"] is not None
      and a["period_start"] is None, (m["period_start"], q3["period_start"], a["period_start"]))
check("E bu ay paylaşım", "1 alım onayladınız · Net kazanç: 7.997,04 TL" in m["share_text"], m["share_text"])

# ---------- F: net sıfır (şişirme yok) ----------
tok_f = register("v0260f@example.com", "Kazanç F")
sup_f = add_supplier(tok_f, "F Tedarik", "v0260f1@example.com")
rfq_f = create_rfq(tok_f, "Sıfır Net")
q_f = submit_quote(tok_f, rfq_f, sup_f, 100000, 0)
award(tok_f, rfq_f, q_f)
sum_f = savings(tok_f).json()
check("F net sıfır", sum_f["term_advantage_try"] == "0.00"
      and sum_f["vs_runner_up_try"] == "0.00" and sum_f["net_advantage_try"] == "0.00"
      and sum_f["headline_total_try"] == "0.00", sum_f)
check("F sıfır paylaşım", "Net fark: 0,00 TL" in sum_f["share_text"], sum_f["share_text"])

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
