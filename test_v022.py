import io
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v022_test_tmp.db")
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v022_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV022_Secret_NotDefault_123"
os.environ.pop("ADMIN_BOOTSTRAP_EMAIL", None)
os.environ.pop("ADMIN_BOOTSTRAP_PASSWORD", None)
os.environ.pop("RESEND_API_KEY", None)
os.environ.pop("VAPID_PUBLIC_KEY", None)
os.environ.pop("VAPID_PRIVATE_KEY_B64", None)

import main
from fastapi.testclient import TestClient

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:600])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers={"Authorization": "Bearer " + tok} if tok else {})


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


check("version current", c.get("/health").json()["version"] == main.APP_VERSION)
check("quote validity column", "valid_until" in [col.name for col in main.Quote.__table__.columns])
check("rfq reminder columns", all(col in [x.name for x in main.Rfq.__table__.columns] for col in ["reminder_48h_sent_at", "reminder_6h_sent_at"]))
check("openpyxl available", main.openpyxl is not None)
check("sqlite reminders worker off", c.get("/health").json().get("reminders_enabled") is False)

# accounts
r = post("/api/auth/register", {"email": "sme22@example.com", "password": "Sme22!Pass2026", "company_name": "SME 22 Gıda"})
check("register sme", r.status_code == 200, r.text[-300:])
sme = r.json()["token"]

r = post("/api/suppliers", {"name": "Mevcut Tedarik", "email": "existing22@example.com", "phone": "05550000000", "categories": "sebze_meyve"}, sme)
check("seed supplier", r.status_code == 200, r.text[-300:])

r = post("/api/rfqs", {"title": "Toplu Davet Testi", "description": "CSV/XLSX import", "category": "sebze_meyve", "items": [{"product_name": "Domates", "quantity": 100, "unit": "kg"}]}, sme)
check("create import rfq", r.status_code == 200, r.text[-300:])
rfq_id = r.json()["id"]

# CSV import: semicolon separated, Turkish headers, one existing, one invalid, one duplicate, one category label
csv_text = (
    "Firma Adı;E-posta;Telefon;Şehir;Kategori\r\n"
    "Yeni Tedarik AŞ;yeni22a@example.com;05551112233;İstanbul;\r\n"
    "Mevcut Tedarik;existing22@example.com;05554445566;Ankara;\r\n"
    "Geçersiz Firma;not-an-email;;;\r\n"
    "Yeni Tekrar;yeni22a@example.com;05551112233;İstanbul;\r\n"
    "Kategori Firması;yeni22b@example.com;05557778899;İzmir;Temizlik & Hijyen\r\n"
).encode("utf-8")
r = c.post(f"/api/rfqs/{rfq_id}/suppliers/import",
           headers=H(sme),
           files={"file": ("tedarikciler.csv", csv_text, "text/csv")})
check("bulk csv import status", r.status_code == 200, r.text[-700:])
data = r.json()
check("bulk csv imported/updated/skipped", data.get("imported") == 2 and data.get("updated") == 1 and data.get("skipped") == 2, data)
check("bulk csv errors reported", len(data.get("errors", [])) == 2, data.get("errors"))
check("bulk csv links created", len(data.get("links", [])) == 3, data.get("links"))
check("bulk csv link shape", data["links"][0].get("token") and data["links"][0].get("url", "").startswith("/teklif/"), data["links"][0])
check("bulk import html markers", "Toplu Tedarikçi Yükle" in main.INDEX_HTML and "Excel/CSV Yükle" in main.INDEX_HTML and "tedarikci@example.com" in main.INDEX_HTML)
check("bulk import template headers in html", "Firma Adı" in main.INDEX_HTML and "E-posta" in main.INDEX_HTML)

# verify categories + supplier rows
with main.SessionLocal() as db:
    sups = {s.email: s for s in db.query(main.Supplier).filter(main.Supplier.sme_id == 1).all()}
    check("import created two suppliers", "yeni22a@example.com" in sups and "yeni22b@example.com" in sups)
    check("default category added", "sebze_meyve" in main.parse_categories(sups["yeni22a@example.com"].categories))
    check("label category parsed", "temizlik" in main.parse_categories(sups["yeni22b@example.com"].categories) and "sebze_meyve" in main.parse_categories(sups["yeni22b@example.com"].categories))
    check("existing supplier reused", sups["existing22@example.com"].phone == "05554445566" and sups["existing22@example.com"].city == "Ankara")

# bad file / missing headers
r = c.post(f"/api/rfqs/{rfq_id}/suppliers/import", headers=H(sme),
           files={"file": ("bad.txt", b"abc", "text/plain")})
check("csv/import extension rejected", r.status_code == 400, r.status_code)
r = c.post(f"/api/rfqs/{rfq_id}/suppliers/import", headers=H(sme),
           files={"file": ("bad.csv", b"Sadece Ad\nFoo\n", "text/csv")})
check("csv/import missing columns rejected", r.status_code == 400, r.status_code)

# XLSX import
from openpyxl import Workbook
wb = Workbook()
ws = wb.active
ws.append(["Firma Adı", "E-posta", "Telefon", "Şehir", "Kategori"])
ws.append(["Excel Tedarik Ltd", "excel22@example.com", "05559990011", "Bursa", "Ambalaj"])
buf = io.BytesIO()
wb.save(buf)
r = c.post(f"/api/rfqs/{rfq_id}/suppliers/import", headers=H(sme),
           files={"file": ("tedarikciler.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
check("bulk xlsx import status", r.status_code == 200, r.text[-700:])
xdata = r.json()
check("bulk xlsx imported", xdata.get("imported") == 1 and len(xdata.get("links", [])) == 1, xdata)

# export? not needed. Cross-tenant isolation for import
r = post("/api/auth/register", {"email": "sme22other@example.com", "password": "Sme22Other!Pass2026", "company_name": "Diğer SME"})
check("register other sme", r.status_code == 200, r.status_code)
other_tok = r.json()["token"]
r = c.post(f"/api/rfqs/{rfq_id}/suppliers/import", headers=H(other_tok),
           files={"file": ("x.csv", csv_text, "text/csv")})
check("import cross-tenant denied", r.status_code == 404, r.status_code)

# public quote validity: future accepted, past rejected
link = data["links"][0]["token"]
r = c.get(f"/api/public/magic/{link}")
check("public magic for imported supplier", r.status_code == 200, r.status_code)
item_ids = [i["id"] for i in r.json()["rfq"]["items"]]
future = iso(datetime.now(timezone.utc) + timedelta(days=10))
r = post(f"/api/public/magic/{link}/quote", {"delivery_days": 5, "payment_terms_days": 30,
                                             "shipping_included": True, "notes": "Geçerlilik testi",
                                             "valid_until": future,
                                             "items": [{"rfq_item_id": item_ids[0], "unit_price": 25}]})
check("submit quote with valid_until", r.status_code == 200, r.text[-500:])
quote_id = r.json()["quote_id"]
qbody = {"delivery_days": 5, "payment_terms_days": 30, "shipping_included": True, "notes": "Geçmiş",
         "valid_until": iso(datetime.now(timezone.utc) - timedelta(days=1)),
         "items": [{"rfq_item_id": item_ids[0], "unit_price": 25}]}
r = post(f"/api/public/magic/{link}/quote", qbody)
check("submit quote rejects past valid_until", r.status_code == 400, r.text[-200:])
r = c.get(f"/api/rfqs/{rfq_id}/quotes", headers=H(sme))
check("buyer quote list has validity", r.status_code == 200 and any(q.get("valid_until") for q in r.json()["quotes"]), r.text[-400:])
r = c.get(f"/api/rfqs/{rfq_id}/score", headers=H(sme))
check("score has validity", r.status_code == 200 and any(s.get("valid_until") for s in r.json()["scores"]), r.text[-400:])
r = c.get(f"/api/public/magic/{link}")
check("public magic returns existing validity", r.status_code == 200 and r.json().get("existing_quote", {}).get("valid_until"), r.text[-400:])
check("validity UI markers", "Teklif Geçerlilik Tarihi" in main.SUPPLIER_HTML and 'id="valid_until"' in main.SUPPLIER_HTML and "Teklif geçerliliği" in main.INDEX_HTML and "Geçerliliği doldu" in main.INDEX_HTML)

# reminder: 48h stage, no quote
r = post("/api/suppliers", {"name": "Hatırlatma Tedarik", "email": "remind22@example.com", "categories": "sebze_meyve"}, sme)
check("add reminder supplier", r.status_code == 200, r.status_code)
rem_sid = r.json()["id"]
r = post("/api/rfqs", {"title": "48 Saat Hatırlatma", "category": "sebze_meyve",
                       "deadline": iso(datetime.now(timezone.utc) + timedelta(hours=30)),
                       "items": [{"product_name": "Kalem", "quantity": 1, "unit": "adet"}]}, sme)
check("create 48h rfq", r.status_code == 200, r.status_code)
rem_rfq = r.json()["id"]
r = post(f"/api/rfqs/{rem_rfq}/magic-links", {"supplier_ids": [rem_sid]}, sme)
check("create 48h link", r.status_code == 200, r.status_code)
with main.SessionLocal() as db:
    before = db.query(main.Notification).filter(main.Notification.audience == "supplier",
                                                main.Notification.user_key == "remind22@example.com",
                                                main.Notification.title.like("Teklif hatırlatması:%")).count()
res = main.run_reminder_cycle()
check("48h reminder cycle ran", res.get("reminders_48h", 0) >= 1, res)
with main.SessionLocal() as db:
    after = db.query(main.Notification).filter(main.Notification.audience == "supplier",
                                               main.Notification.user_key == "remind22@example.com",
                                               main.Notification.title.like("Teklif hatırlatması:%")).count()
    rr = db.query(main.Rfq).filter(main.Rfq.id == rem_rfq).first()
    check("48h notification sent once", after == before + 1, (before, after))
    check("48h reminder marked", bool(rr.reminder_48h_sent_at), rr.reminder_48h_sent_at)
res2 = main.run_reminder_cycle()
with main.SessionLocal() as db:
    after2 = db.query(main.Notification).filter(main.Notification.audience == "supplier",
                                                main.Notification.user_key == "remind22@example.com",
                                                main.Notification.title.like("Teklif hatırlatması:%")).count()
check("48h reminder idempotent", after2 == after, (after, after2))

# reminder: 6h stage
r = post("/api/suppliers", {"name": "Son Saat Tedarik", "email": "remind6_22@example.com", "categories": "ambalaj"}, sme)
check("add 6h supplier", r.status_code == 200, r.status_code)
rem6_sid = r.json()["id"]
r = post("/api/rfqs", {"title": "6 Saat Hatırlatma", "category": "ambalaj",
                       "deadline": iso(datetime.now(timezone.utc) + timedelta(hours=4)),
                       "items": [{"product_name": "Koli", "quantity": 1, "unit": "adet"}]}, sme)
check("create 6h rfq", r.status_code == 200, r.status_code)
rem6_rfq = r.json()["id"]
r = post(f"/api/rfqs/{rem6_rfq}/magic-links", {"supplier_ids": [rem6_sid]}, sme)
check("create 6h link", r.status_code == 200, r.status_code)
res3 = main.run_reminder_cycle()
check("6h reminder cycle ran", res3.get("reminders_6h", 0) >= 1, res3)
with main.SessionLocal() as db:
    r6 = db.query(main.Rfq).filter(main.Rfq.id == rem6_rfq).first()
    check("6h reminder marked", bool(r6.reminder_6h_sent_at), r6.reminder_6h_sent_at)
    n6 = db.query(main.Notification).filter(main.Notification.audience == "supplier",
                                            main.Notification.user_key == "remind6_22@example.com",
                                            main.Notification.title.like("Teklif hatırlatması:%")).count()
    check("6h notification sent", n6 == 1, n6)

# skip suppliers who already submitted a quote
r = post("/api/suppliers", {"name": "Teklifli Tedarik", "email": "quoted22@example.com", "categories": "sebze_meyve"}, sme)
check("add quoted supplier", r.status_code == 200, r.status_code)
q_sid = r.json()["id"]
r = post("/api/rfqs", {"title": "Teklifli Hatırlatma", "category": "sebze_meyve",
                       "deadline": iso(datetime.now(timezone.utc) + timedelta(hours=30)),
                       "items": [{"product_name": "Kalem", "quantity": 1, "unit": "adet"}]}, sme)
check("create quoted reminder rfq", r.status_code == 200, r.status_code)
q_rfq = r.json()["id"]
r = post(f"/api/rfqs/{q_rfq}/magic-links", {"supplier_ids": [q_sid]}, sme)
check("create quoted reminder link", r.status_code == 200, r.status_code)
qlink = r.json()["links"][0]["token"]
r = c.get(f"/api/public/magic/{qlink}")
qitem = r.json()["rfq"]["items"][0]["id"]
r = post(f"/api/public/magic/{qlink}/quote", {"delivery_days": 2, "payment_terms_days": 0,
                                              "valid_until": iso(datetime.now(timezone.utc) + timedelta(days=5)),
                                              "items": [{"rfq_item_id": qitem, "unit_price": 10}]})
check("submit quote for reminder skip", r.status_code == 200, r.text[-300:])
res4 = main.run_reminder_cycle()
with main.SessionLocal() as db:
    nq = db.query(main.Notification).filter(main.Notification.audience == "supplier",
                                            main.Notification.user_key == "quoted22@example.com",
                                            main.Notification.title.like("Teklif hatırlatması:%")).count()
    check("quoted supplier not reminded", nq == 0, nq)

# email send path uses Resend helper when key is set
sent = []
old_key = main.RESEND_API_KEY
old_send = main.send_email
main.RESEND_API_KEY = "local-test-key"
main.send_email = lambda to, subject, text: (sent.append((to, subject, text)) or True)
r = post("/api/suppliers", {"name": "E-posta Tedarik", "email": "email22@example.com", "categories": "sebze_meyve"}, sme)
check("add email supplier", r.status_code == 200, r.status_code)
e_sid = r.json()["id"]
r = post("/api/rfqs", {"title": "E-posta Hatırlatma", "category": "sebze_meyve",
                       "deadline": iso(datetime.now(timezone.utc) + timedelta(hours=30)),
                       "items": [{"product_name": "Kalem", "quantity": 1, "unit": "adet"}]}, sme)
check("create email reminder rfq", r.status_code == 200, r.status_code)
e_rfq = r.json()["id"]
r = post(f"/api/rfqs/{e_rfq}/magic-links", {"supplier_ids": [e_sid]}, sme)
check("create email reminder link", r.status_code == 200, r.status_code)
res5 = main.run_reminder_cycle()
main.RESEND_API_KEY = old_key
main.send_email = old_send
check("reminder email helper called", res5.get("emails", 0) >= 1 and any(to == "email22@example.com" and "hatırlatması" in subject.lower() for to, subject, text in sent), (res5, sent[-2:]))

Path("test_v022_extra_marker.tmp").write_text("ok", encoding="utf-8")
print("V022_TESTS_PASSED", passed, "checks")
