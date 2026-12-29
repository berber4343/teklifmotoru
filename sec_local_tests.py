import base64, hashlib, hmac, json, os, time
from datetime import timedelta
from pathlib import Path

DB_FILE = Path("sec_test_tmp.db")
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./sec_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalSecurityTest_Secret_NotDefault_123"
os.environ["ADMIN_BOOTSTRAP_EMAIL"] = "admin@example.com"
os.environ["ADMIN_BOOTSTRAP_PASSWORD"] = "Admin!LocalTest2026"
os.environ.pop("RESEND_API_KEY", None)

import main
from fastapi.testclient import TestClient

c = TestClient(main.app)
fails = []


def check(name, cond, extra=""):
    if cond:
        print("PASS", name, extra if extra else "")
    else:
        print("FAIL", name, str(extra)[:300])
        fails.append(name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def post(path, body=None, tok=None, headers=None):
    hdrs = dict(headers or {})
    if tok:
        hdrs["Authorization"] = "Bearer " + tok
    return c.post(path, json=body, headers=hdrs)


def get(path, tok=None, headers=None):
    hdrs = dict(headers or {})
    if tok:
        hdrs["Authorization"] = "Bearer " + tok
    return c.get(path, headers=hdrs)


# ---------- setup ----------
r = post("/api/auth/register", {"email": "smea@example.com", "password": "SmeA!Pass2026", "company_name": "A Gıda"})
a_tok, a_id = r.json()["token"], r.json()["sme"]["id"]
r = post("/api/auth/register", {"email": "smeb@example.com", "password": "SmeB!Pass2026", "company_name": "B Gıda"})
b_tok, b_id = r.json()["token"], r.json()["sme"]["id"]
r = post("/api/supplier/register", {"email": "supa@example.com", "password": "SupA!Pass2026", "company_name": "A Tedarik", "categories": ["sebze_meyve"]})
supa_tok = r.json()["token"]
r = post("/api/supplier/register", {"email": "supb@example.com", "password": "SupB!Pass2026", "company_name": "B Tedarik", "categories": ["sebze_meyve"]})
supb_tok = r.json()["token"]
r = post("/api/suppliers", {"name": "A Özel Tedarik", "email": "supa@example.com", "phone": "555", "categories": "sebze_meyve"}, a_tok)
sid_a = r.json()["id"]
r = post("/api/rfqs", {"title": "Gizli Talep A", "description": "gizli", "category": "sebze_meyve",
                       "items": [{"product_name": "Domates", "quantity": 10, "unit": "kg"}]}, a_tok)
rfq_a = r.json()["id"]
r = post(f"/api/rfqs/{rfq_a}/magic-links", {"supplier_ids": [sid_a]}, a_tok)
magic = r.json()["links"][0]["token"]
r = get(f"/api/public/magic/{magic}")
item_id = r.json()["rfq"]["items"][0]["id"]
r = post(f"/api/public/magic/{magic}/quote", {"delivery_days": 3, "payment_terms_days": 30, "shipping_included": True, "notes": "fiyat",
                                               "items": [{"rfq_item_id": item_id, "unit_price": 12.5}]})
quote_a = r.json()["quote_id"]
r = get(f"/api/rfqs/{rfq_a}/quotes", a_tok)
check("setup quote visible to owner", r.status_code == 200 and len(r.json()["quotes"]) == 1, r.status_code)

# ---------- IDOR: SME B vs SME A ----------
idor = [
    ("GET rfq", get(f"/api/rfqs/{rfq_a}", b_tok)),
    ("GET quotes", get(f"/api/rfqs/{rfq_a}/quotes", b_tok)),
    ("GET score", get(f"/api/rfqs/{rfq_a}/score", b_tok)),
    ("GET conversations", get(f"/api/rfqs/{rfq_a}/conversations", b_tok)),
    ("GET messages", get(f"/api/rfqs/{rfq_a}/messages?supplier_id={sid_a}", b_tok)),
    ("POST messages", post(f"/api/rfqs/{rfq_a}/messages?supplier_id={sid_a}", {"body": "x"}, b_tok)),
    ("POST magic-links", post(f"/api/rfqs/{rfq_a}/magic-links", {"supplier_ids": [sid_a]}, b_tok)),
    ("POST duplicate", post(f"/api/rfqs/{rfq_a}/duplicate", {}, b_tok)),
    ("POST award", post(f"/api/rfqs/{rfq_a}/award", {"quote_id": quote_a}, b_tok)),
    ("POST reject", post(f"/api/rfqs/{rfq_a}/quotes/{quote_a}/reject", {"reason": "x"}, b_tok)),
    ("POST rating", post(f"/api/rfqs/{rfq_a}/rating", {"score": 5, "comment": "x"}, b_tok)),
]
for name, resp in idor:
    check("IDOR blocked: " + name, resp.status_code in (403, 404, 409), (resp.status_code, resp.text[:100]))
# ensure A's data unchanged
r = get(f"/api/rfqs/{rfq_a}", a_tok)
check("owner data intact after IDOR attempts", r.status_code == 200 and r.json()["status"] == "open")

# ---------- role separation ----------
check("supplier token on SME api", get("/api/rfqs", supa_tok).status_code == 401, get("/api/rfqs", supa_tok).status_code)
check("SME token on supplier api", get("/api/supplier/panel", a_tok).status_code == 401, get("/api/supplier/panel", a_tok).status_code)
check("supplier B does not see A rfq in panel", "Gizli Talep A" not in get("/api/supplier/panel", supb_tok).text)
check("supplier A sees A rfq in panel", "Gizli Talep A" in get("/api/supplier/panel", supa_tok).text)

# ---------- JWT attacks ----------
def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def jwt(payload, secret, alg="HS256"):
    hb = b64u(json.dumps({"alg": alg, "typ": "JWT"}, separators=(",", ":")).encode())
    pb = b64u(json.dumps(payload, separators=(",", ":")).encode())
    if alg == "none":
        return hb + "." + pb + "."
    sig = b64u(hmac.new(secret.encode(), (hb + "." + pb).encode(), hashlib.sha256).digest())
    return hb + "." + pb + "." + sig

now = int(time.time())
check("default secret forgery SME", get("/api/rfqs", jwt({"sub": str(a_id), "role": "sme", "exp": now + 3600}, "dev-secret-change-me-in-prod")).status_code == 401)
check("default secret forgery admin", get("/api/admin/stats", jwt({"sub": "1", "role": "admin", "tv": 1, "exp": now + 3600}, "dev-secret-change-me-in-prod")).status_code == 401)
check("alg none rejected", get("/api/rfqs", jwt({"sub": str(a_id), "role": "sme", "exp": now + 3600}, "", "none")).status_code == 401)
check("expired token rejected", get("/api/rfqs", jwt({"sub": str(a_id), "role": "sme", "exp": now - 10}, main.SECRET_KEY)).status_code == 401)
tampered = a_tok[:-4] + ("AAAA" if not a_tok.endswith("AAAA") else "BBBB")
check("tampered signature rejected", get("/api/rfqs", tampered).status_code == 401)

# ---------- admin auth ----------
r = post("/api/admin/auth/login", {"email": "admin@example.com", "password": "Admin!LocalTest2026"})
admin_tok = r.json()["token"]
check("admin login", r.status_code == 200 and admin_tok)
check("SME token rejected by admin", get("/api/admin/stats", a_tok).status_code == 401)
check("supplier token rejected by admin", get("/api/admin/stats", supa_tok).status_code == 401)
check("old admin key endpoint removed", post("/api/admin/reset-password", {"email": "smea@example.com", "new_password": "Hack!Parola2026"}, headers={"X-Admin-Key": "x"}).status_code == 404)

# ---------- password reset invalidates sessions ----------
r = post(f"/api/admin/smes/{a_id}/reset-password", {}, admin_tok)
tmp_a = r.json().get("temporary_password")
check("admin reset SME", r.status_code == 200 and tmp_a)
check("SME old token invalid after password reset", get("/api/rfqs", a_tok).status_code == 401, get("/api/rfqs", a_tok).status_code)
r = post("/api/auth/login", {"email": "smea@example.com", "password": tmp_a})
check("SME new temp password works", r.status_code == 200)
a_tok2 = r.json()["token"]

r = post("/api/admin/supplier-accounts/reset-password", {"email": "supa@example.com"}, admin_tok)
tmp_s = r.json().get("temporary_password")
check("admin reset supplier", r.status_code == 200 and tmp_s)
check("supplier old token invalid after password reset", get("/api/supplier/panel", supa_tok).status_code == 401, get("/api/supplier/panel", supa_tok).status_code)
r = post("/api/supplier/login", {"email": "supa@example.com", "password": tmp_s})
check("supplier new temp password works", r.status_code == 200)
supa_tok2 = r.json()["token"]
check("fresh tokens work", get("/api/rfqs", a_tok2).status_code == 200 and get("/api/supplier/panel", supa_tok2).status_code == 200)
legacy_sme = jwt({"sub": str(b_id), "role": "sme", "exp": now + 3600}, main.SECRET_KEY)
legacy_sup = jwt({"sub": "supb@example.com", "role": "supplier", "exp": now + 3600}, main.SECRET_KEY)
check("pre-deploy SME token still valid before any reset/logout", get("/api/rfqs", legacy_sme).status_code == 200)
check("pre-deploy supplier token still valid before any reset/logout", get("/api/supplier/panel", legacy_sup).status_code == 200)

# ---------- password reset token hygiene ----------
r = post("/api/auth/register", {"email": "smec@example.com", "password": "SmeC!Pass2026", "company_name": "C Gıda"})
raw = "expired-reset-token-raw-value"
from main import SessionLocal, PasswordResetToken
db = SessionLocal()
db.add(PasswordResetToken(role="sme", email="smec@example.com", token_hash=main._reset_token_hash(raw),
                          expires_at=main.utcnow() - timedelta(minutes=5), used=False))
db.commit(); db.close()
r = post("/api/password-reset/confirm", {"token": raw, "new_password": "Yeni!Parola2026"})
check("expired reset token rejected", r.status_code in (400, 410), r.status_code)
raw2 = "valid-reset-token-raw-value"
db = SessionLocal()
db.add(PasswordResetToken(role="sme", email="smec@example.com", token_hash=main._reset_token_hash(raw2),
                          expires_at=main.utcnow() + timedelta(minutes=30), used=False))
db.commit(); db.close()
r1 = post("/api/password-reset/confirm", {"token": raw2, "new_password": "Yeni!Parola2026"})
r2 = post("/api/password-reset/confirm", {"token": raw2, "new_password": "Baska!Parola2026"})
check("reset token single use", r1.status_code == 200 and r2.status_code in (400, 410), (r1.status_code, r2.status_code))
raw3 = "weak-check-reset-token-raw"
db = SessionLocal()
db.add(PasswordResetToken(role="sme", email="smec@example.com", token_hash=main._reset_token_hash(raw3),
                          expires_at=main.utcnow() + timedelta(minutes=30), used=False))
db.commit(); db.close()
r = post("/api/password-reset/confirm", {"token": raw3, "new_password": "zayif"})
check("weak password rejected on reset", r.status_code == 400, r.status_code)

# ---------- logout revokes sessions ----------
r = post("/api/auth/register", {"email": "smed@example.com", "password": "SmeD!Pass2026", "company_name": "D Gıda"})
d_tok = r.json()["token"]
r = post("/api/auth/logout", {}, d_tok)
check("SME logout 200", r.status_code == 200, r.status_code)
check("SME token invalid after logout", get("/api/rfqs", d_tok).status_code == 401)
r = post("/api/supplier/login", {"email": "supa@example.com", "password": tmp_s})
supa_tok3 = r.json()["token"]
r = post("/api/supplier/logout", {}, supa_tok3)
check("supplier logout 200", r.status_code == 200, r.status_code)
check("supplier token invalid after logout", get("/api/supplier/panel", supa_tok3).status_code == 401)
r = post("/api/admin/logout", {}, admin_tok)
check("admin logout 200", r.status_code == 200, r.status_code)
check("admin token invalid after logout", get("/api/admin/stats", admin_tok).status_code == 401)

# ---------- enumeration ----------
r1 = post("/api/supplier/login", {"email": "yok-boyle-biri@example.com", "password": "Wrong!Pass2026"})
r2 = post("/api/supplier/login", {"email": "supa@example.com", "password": "Wrong!Pass2026"})
m1 = r1.json().get("detail") if r1.headers.get("content-type", "").startswith("application/json") else r1.text
m2 = r2.json().get("detail") if r2.headers.get("content-type", "").startswith("application/json") else r2.text
check("supplier login does not enumerate emails", r1.status_code == r2.status_code == 401 and m1 == m2, (r1.status_code, m1, r2.status_code, m2))
fa = post("/api/auth/forgot-password", {"email": "smea@example.com"})
fb = post("/api/auth/forgot-password", {"email": "yok-boyle-biri@example.com"})
check("forgot password response generic", fa.status_code == fb.status_code == 200 and fa.text == fb.text, (fa.text[:120], fb.text[:120]))

# ---------- login throttling ----------
codes_sme = []
for _ in range(9):
    codes_sme.append(post("/api/auth/login", {"email": "smeb@example.com", "password": "Wrong!Pass2026"}).status_code)
check("SME login throttled after 8 failures", codes_sme[:8] == [401] * 8 and codes_sme[8] == 429, codes_sme)
codes_sup = []
for _ in range(9):
    codes_sup.append(post("/api/supplier/login", {"email": "supb@example.com", "password": "Wrong!Pass2026"}).status_code)
check("supplier login throttled after 8 failures", codes_sup[:8] == [401] * 8 and codes_sup[8] == 429, codes_sup)
codes_admin = []
for _ in range(9):
    codes_admin.append(post("/api/admin/auth/login", {"email": "admin@example.com", "password": "Wrong!Pass2026"}).status_code)
check("admin login throttled after 8 failures", codes_admin[:8] == [401] * 8 and codes_admin[8] == 429, codes_admin)

# ---------- security headers / CORS / docs ----------
r = get("/")
hdrs = {k.lower(): v for k, v in r.headers.items()}
for header in ["x-content-type-options", "x-frame-options", "referrer-policy", "permissions-policy", "content-security-policy", "strict-transport-security"]:
    check("security header " + header, header in hdrs, hdrs.get(header, ""))
check("nosniff value", hdrs.get("x-content-type-options", "").lower() == "nosniff")
check("frame deny", "deny" in hdrs.get("x-frame-options", "").lower() or "frame-ancestors 'none'" in hdrs.get("content-security-policy", ""))
check("permissions-policy microphone self", "microphone=(self)" in hdrs.get("permissions-policy", ""), hdrs.get("permissions-policy", ""))
check("permissions-policy microphone not blocked", "microphone=()" not in hdrs.get("permissions-policy", ""), hdrs.get("permissions-policy", ""))
kh = {k.lower(): v for k, v in get("/kobi").headers.items()}
check("kobi permissions-policy microphone self", "microphone=(self)" in kh.get("permissions-policy", ""), kh.get("permissions-policy", ""))

r = get("/yonetim")
yh = {k.lower(): v for k, v in r.headers.items()}
check("admin page no-store", "no-store" in yh.get("cache-control", ""), yh.get("cache-control", ""))
r = get("/api/rfqs", headers={"Origin": "https://evil.example"})
check("API error no-store", "no-store" in {k.lower(): v for k, v in r.headers.items()}.get("cache-control", ""))
r = get("/health", headers={"Origin": "https://evil.example"})
acao = r.headers.get("access-control-allow-origin")
check("CORS does not allow evil origin (simple)", acao not in ("*", "https://evil.example"), acao)
r = c.options("/api/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,authorization"})
acao2 = r.headers.get("access-control-allow-origin")
check("CORS preflight does not allow evil origin", acao2 not in ("*", "https://evil.example"), (r.status_code, acao2))
check("CORS credentials disabled", r.headers.get("access-control-allow-credentials") != "true")

for path in ["/docs", "/redoc", "/openapi.json"]:
    rr = get(path)
    check("api docs disabled " + path, rr.status_code == 404, rr.status_code)

# Not: Host başlığı sunucu tarafında mutlak URL üretiminde kullanılmıyor (APP_BASE_URL sabit).
# Railway sağlık kontrolünü bozmamak için TrustedHostMiddleware eklenmedi.

check("security headers also on manifest/sw/app", all({k.lower() for k in get(p).headers}.issuperset({"x-content-type-options", "content-security-policy"}) for p in ["/manifest.json", "/sw.js", "/app.js"]))

print("SECURITY_LOCAL_TESTS_DONE FAILS=", len(fails))
for f in fails:
    print("FAILED:", f)
print("SEC_TEST_DB_CLEANUP_READY")
raise SystemExit(0 if not fails else 1)
