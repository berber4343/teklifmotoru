import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("ux_test_tmp.db")
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./ux_test_tmp.db"
os.environ.pop("ADMIN_BOOTSTRAP_EMAIL", None)
os.environ.pop("ADMIN_BOOTSTRAP_PASSWORD", None)
os.environ.pop("RESEND_API_KEY", None)

import main
from fastapi.testclient import TestClient

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:300])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


h = c.get("/health").json()
check("version current", h["version"] == main.APP_VERSION and h["ok"], h)

kobi = c.get("/kobi").text
for marker in ['id="rfq-list-card"', "rfq-detail-close", "← Listeye dön", "Detay →",
               "openRfq(r.id).catch", "detail.scrollIntoView", "closeRfqDetail", "detail-back",
               "scroll-margin-top: 14px", "Talebin detayını aç", "const openedId = id;",
               "setTimeout(() => {"]:
    check("kobi ux marker " + marker, marker in kobi)
check("kobi has no old plain Detay button call", 'onclick:()=>openRfq(r.id)},"Detay"' not in kobi)

# new brand mark images everywhere
for path in ["/", "/kobi", "/tedarikci", "/teklif/testtoken", "/sifre-sifirla", "/yonetim", "/cevrimdisi"]:
    html = c.get(path).text
    check("brand logo img " + path, '<img class="brand-mark" src="/icon-192.png"' in html or '<img class="logo" src="/icon-192.png"' in html or "tm-brand-icon" in html)
    check("no text brand mark " + path, '<span class="brand-mark">' not in html and '<div class="logo">' not in html)
    check("favicon link " + path, 'rel="icon"' in html)

for path in ["/", "/kobi", "/tedarikci", "/teklif/testtoken", "/sifre-sifirla", "/kvkk", "/gizlilik", "/kullanim-sartlari", "/cevrimdisi"]:
    check("favicon tag " + path, '<link rel="icon" type="image/png" href="/icon-192.png"/>' in c.get(path).text)

check("admin icon tag", '<link rel="icon" href="/icon-192.png"/>' in c.get("/yonetim").text)
check("admin login logo img", '<img class="logo" src="/icon-192.png"' in c.get("/yonetim").text)

# icons actually updated
r192 = c.get("/icon-192.png")
r512 = c.get("/icon-512.png")
check("icon 192 bytes", r192.status_code == 200 and r192.content == Path("teklifmotoru-logo-192.png").read_bytes(), len(r192.content))
check("icon 512 bytes", r512.status_code == 200 and r512.content == Path("teklifmotoru-logo-512.png").read_bytes(), len(r512.content))
check("icon content type", r192.headers.get("content-type", "").startswith("image/png"))

# PWA cache version + install dismiss
sw = c.get("/sw.js").text
check("sw v4", "teklifmotoru-v4" in sw)
app = c.get("/app.js").text
for marker in ["tm-install-wrap", "tm-install-x", "tm_install_hidden_until", "14 * 86400000", "tm-install-wrap"]:
    check("install dismiss marker " + marker, marker in app)
check("install css moved to wrap", ".tm-install-wrap{position:fixed" in app)
check("install button not fixed itself", ".tm-install-btn{position:fixed" not in app)

# focus styles
check("ui.js focus-visible", ":where(a,button,input,select,textarea,[tabindex]):focus-visible" in main.UI_JS)
check("landing focus-visible", "a:focus-visible, input:focus-visible" in main.LANDING_HTML)

# manifest icon references unchanged and valid
m = c.get("/manifest.json").json()
icons = {i["src"] for i in m.get("icons", [])}
check("manifest icons", "/icon-192.png" in icons and "/icon-512.png" in icons)
check("manifest shortcuts", [s["url"] for s in m.get("shortcuts", [])] == ["/kobi", "/tedarikci"])

print("UX_TESTS_PASSED", passed, "checks")
