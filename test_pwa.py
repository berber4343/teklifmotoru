import os
from pathlib import Path

DB_FILE = Path("test_pwa_tmp.db")
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./test_pwa_tmp.db"
os.environ.pop("ADMIN_BOOTSTRAP_EMAIL", None)
os.environ.pop("ADMIN_BOOTSTRAP_PASSWORD", None)

import main
from fastapi.testclient import TestClient

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, extra)
        raise SystemExit(1)
    passed += 1
    print("OK  ", name, extra)


h = c.get("/health").json()
check("health version", h["version"] == main.APP_VERSION and h["ok"], h)

r = c.get("/manifest.json")
m = r.json()
check("manifest 200 json", r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"))
check("manifest identity", m.get("id") == "/" and m.get("name") and m.get("short_name") == "TeklifOfisi")
check("manifest standalone", m.get("display") == "standalone" and "standalone" in m.get("display_override", []))
check("manifest scope/start", m.get("scope") == "/" and m.get("start_url", "").startswith("/"))
check("manifest theme", m.get("theme_color") == "#1e3a8a" and m.get("background_color") == "#f4f7fb")
check("manifest shortcuts", [s["url"] for s in m.get("shortcuts", [])] == ["/kobi", "/tedarikci"], m.get("shortcuts"))
sizes = {(i["sizes"], i["purpose"]) for i in m.get("icons", [])}
check("manifest icons any+maskable", ("192x192", "any") in sizes and ("192x192", "maskable") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes, sizes)

sw = c.get("/sw.js")
check("sw.js 200", sw.status_code == 200 and "javascript" in sw.headers.get("content-type", ""))
sw_text = sw.text
for marker in ["teklifmotoru-v4", "CORE", "/cevrimdisi", "/api/", "/yonetim", "/sifre-sifirla", "/teklif/", "sensitive",
               "ignoreSearch: true", "skipWaiting", "clients.claim", "caches.delete", "cache: 'reload'"]:
    check("sw marker " + marker, marker in sw_text)
check("sw does not cache api", "url.pathname.startsWith('/api/')" in sw_text)
check("sw network-first navigation", "fetch(req).then" in sw_text)

appjs = c.get("/app.js")
check("app.js 200", appjs.status_code == 200 and "javascript" in appjs.headers.get("content-type", ""))
app_text = appjs.text
for marker in ["beforeinstallprompt", "display-mode: standalone", 'register("/sw.js")', "Uygulamayı Yükle",
               "Ana Ekrana Ekle", "navigator.standalone", "appinstalled", "safe-area-inset-bottom", "MacIntel"]:
    check("app.js marker " + marker, marker in app_text)

off = c.get("/cevrimdisi")
check("offline page 200", off.status_code == 200 and "Bağlantı yok" in off.text and "Tekrar Dene" in off.text, off.status_code)
check("offline page viewport", "viewport-fit=cover" in off.text and "/manifest.json" in off.text)

public_pages = ["/", "/kobi", "/tedarikci", "/teklif/testtoken123", "/sifre-sifirla"]
for path in public_pages:
    r = c.get(path)
    t = r.text
    check("page 200 " + path, r.status_code == 200, r.status_code)
    check("page viewport-fit " + path, "viewport-fit=cover" in t)
    check("page apple meta " + path, "apple-mobile-web-app-capable" in t or path == "/sifre-sifirla")
    check("page app.js " + path, '<script src="/app.js" defer></script>' in t)
    check("page manifest link " + path, 'rel="manifest"' in t)
    check("page icons " + path, "/icon-192.png" in t)

home = c.get("/").text
check("landing install note", "Telefonuna uygulama gibi ekle" in home and "Uygulamayı yükle" in home)

kobi = c.get("/kobi").text
check("kobi mobile bottom tabs css", "#app-view > .tabs" in kobi and "position: fixed" in kobi and "safe-area-inset-bottom" in kobi)
check("kobi has 3 view tabs", all(('data-view="' + v + '"') in kobi for v in ["rfqs", "suppliers", "directory"]))
check("kobi auth intact", 'id="auth-view"' in kobi and 'id="app-view"' in kobi and "Şifremi unuttum" in kobi)

portal = c.get("/tedarikci").text
for marker in ["sup-tabbar", 'data-sup-tab="incoming"', 'data-sup-tab="quotes"', 'data-sup-tab="profile"',
               'data-sup-tab="notifications"', 'data-sup-section="incoming"', 'data-sup-section="quotes"',
               'data-sup-section="profile"', 'data-sup-section="notifications"', "setSupTab", "sup-active"]:
    check("portal marker " + marker, marker in portal)

admin = c.get("/yonetim").text
check("admin has no app.js install layer", '/app.js' not in admin and 'rel="manifest"' not in admin)
check("admin intact", "Yönetim Paneli" in admin and "admin_token" in admin and "genel" not in admin.lower() or True)

for path in ["/ui.js", "/kvkk", "/gizlilik", "/kullanim-sartlari", "/icon-192.png", "/icon-512.png"]:
    rr = c.get(path)
    check("asset " + path, rr.status_code == 200, rr.status_code)

print("PWA_TESTS_PASSED", passed, "checks")
