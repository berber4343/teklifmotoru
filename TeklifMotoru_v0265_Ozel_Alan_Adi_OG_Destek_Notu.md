# TeklifMotoru v0.26.5 — Özel Alan Adı, WhatsApp OG Önizleme ve Destek Yolu Doğrulama Notu

**Tarih:** 31 Aralık 2026  
**Paket:** Paket 6 (`P0-11`)  
**Sürüm:** `v0.26.5` (`APP_VERSION = "0.26.5"`)  
**Veritabanı:** **0 migration** (mevcut şema, tablolar ve eski kayıtlar değiştirilmedi)

## 1. Kapsam ve Yapılan Değişiklikler

### 1.1 Tek Adres Kaynağı (`APP_BASE_URL`)
- `APP_BASE_URL` artık sabit bir Railway adresine düşmüyor; yalnızca ortam değişkeninden okunuyor.
- Ortam değişkeni tanımlı değilse isteğin kendi host'undan **güvenli fallback** üretiliyor:
  - yalnızca `http`/`https` şeması kabul ediliyor,
  - host CRLF, kullanıcı bilgisi, yol enjeksiyonu ve geçersiz karakterlere karşı doğrulanıyor,
  - istek boyunca `ContextVar` ile izole ediliyor; eşzamanlı istekler birbirinin host'unu ezmiyor.
- Ortam değişkeninin bulunmadığı arka plan bağlamında son güvenli taban adres kullanılıyor.
- Mutlak URL üretimi tek `_base_url()` / `absolute_url()` yolundan geçiyor.
- Etkilenen URL üretimleri:
  - magic link oluşturma ve hızlı davet `magic_url` alanı,
  - magic link hatırlatma mesajı,
  - şifre sıfırlama bağlantıları,
  - `/hesapla` ve `/kobi` paylaşım metinleri/WhatsApp paylaşım URL'leri.
- Bazı istemci kodları magic linki `location.origin + l.url` ile kuruyordu; artık sunucunun `APP_BASE_URL` üzerinden ürettiği `magic_url` kullanılıyor. Geriye uyumluluk için `url` alanı göreli kalmaya devam ediyor.
- Magic link token doğrulaması host'a bağlı olmadığı için eski token'lar yeni alan adında da çalışıyor; kabul testinde aynı token farklı taban adreslerde doğrulandı.

### 1.2 Tedarikçi Magic Link Open Graph Kartı
- `/teklif/{token}` HTML `<head>` çıktısına sunucu tarafında şu etiketler ekleniyor:
  - `og:title`: `"[Firma adı] sizden fiyat istiyor — TeklifMotoru"`
  - `og:description`: `"Üye olmadan 1 dakikada fiyat verin. Kapalı zarf garantisi."`
  - `og:image`: `APP_BASE_URL + "/og-teklifmotoru.png"` (tam URL)
- OG etiketleri yalnızca bu üç alanı içeriyor; `og:url` veya token eklenmedi.
- Firma adı HTML kaçışından geçiriliyor; ürün adı, fiyat, telefon, e-posta ve token OG etiketlerine/head'e yazılmıyor.
- Temiz statik marka görseli olarak mevcut `og-teklifmotoru.png` (1200×630) kullanıldı ve `/og-teklifmotoru.png` üzerinden yayınlandı.
- Geçersiz/eski token durumunda gizli veri içermeyen güvenli genel başlık kullanılıyor.

### 1.3 E-posta Kapalıyken Destek Yolu (`SUPPORT_CONTACT`)
- `SUPPORT_CONTACT` ortam değişkeni eklendi.
- `email_enabled=false` iken hem KOBİ hem tedarikçi "Şifremi unuttum" ekranında:
  - e-posta giriş alanları ve gönder butonu gizleniyor,
  - `SUPPORT_CONTACT` değeri güvenli biçimde ekranda gösteriliyor.
- `SUPPORT_CONTACT` boşsa güvenli varsayılan açıklama gösteriliyor:
  - `"Otomatik e-posta şu an kapalı. Şifre sıfırlama için TeklifMotoru yöneticinizle iletişime geçin."`
- KOBİ ve tedarikçi `forgot-password` API yanıtlarına `support_contact` ve `support_message` alanları eklendi. Mevcut `ok` ve `email_enabled` alanları korundu; kullanıcı enumerasyonu davranışı değişmedi.

### 1.4 Sürüm
- `APP_VERSION` `0.26.5` yapıldı.
- AI sağlayıcı User-Agent sürümü `TeklifMotoru/0.26.5` olarak güncellendi.
- Önceki paketlere ait testlerdeki sabit `0.26.4` sürüm kontrolleri, sürüm yükseltmesiyle uyumlu olacak şekilde `0.26.5` yapıldı. Testlerin işlevsel kontrollerine dokunulmadı.

## 2. Ortam Değişkenleri

| Değişken | Zorunlu mu? | Davranış |
| --- | --- | --- |
| `APP_BASE_URL` | Üretimde önerilir | Tanımlıysa tüm mutlak magic link/paylaşım URL'leri bundan üretilir. Tanımsızsa isteğin host'u güvenli fallback olarak kullanılır. |
| `SUPPORT_CONTACT` | Opsiyonel | `email_enabled=false` iken şifremi unuttum ekranında gösterilen destek bilgisi. Boşsa güvenli varsayılan açıklama gösterilir. |

## 3. Kurucu İçin İnsan Adımı (Kod Dışı)

Özel alan adının canlıya alınması için:
1. Alan adı satın alınmalı (ör. `teklifmotoru.com`).
2. Railway'de Custom Domain olarak eklenmeli ve DNS kayıtları yönlendirilmeli.
3. Railway ortam değişkenlerine `APP_BASE_URL=https://teklifmotoru.com` girilmeli.
4. İsteğe bağlı olarak `SUPPORT_CONTACT` (ör. WhatsApp destek hattı veya destek e-postası) tanımlanmalı.
5. Deploy sonrası eski bir magic link token'ının yeni alan adında açıldığı ve WhatsApp önizlemesinin geldiği kontrol edilmeli.

## 4. Testler ve Sonuçlar

Çalıştırma ortamı: `.\python312\python.exe`  
Yeni kabul testi: `test_v026_5_domain_og.py`

### 4.1 Yeni Kabul Testi (`test_v026_5_domain_og.py`)
**48 kontrol — 0 hata**
- `APP_VERSION == "0.26.5"` ve `/health`.
- `APP_BASE_URL="https://teklifmotoru.com"` iken magic link ve hızlı davet `magic_url` değerlerinin bu adresi kullanması.
- Magic link `<head>` içinde `og:title`, `og:description`, `og:image` değerlerinin doğruluğu.
- OG etiketlerinde ve head'de ürün adı, talep başlığı, telefon, e-posta, token ve temsili fiyat bulunmaması.
- OG görselinin `image/png` olarak yayınlanması ve geçerli PNG imzası.
- `email_enabled=false` iken KOBİ ve tedarikçi şifremi unuttum ekranlarında `SUPPORT_CONTACT` gösterilmesi ve form alanlarının gizlenmesi.
- `SUPPORT_CONTACT` boşken güvenli varsayılan açıklamanın gösterilmesi.
- `APP_BASE_URL` tanımsızken istek host'una fallback yapılması.
- Eski token'ın yeni taban adreste de çalışması ve OG başlığının korunması.

### 4.2 Regresyon ve Güvenlik Testleri
Aşağıdaki testlerin tamamı ayrı süreçlerde çalıştırıldı ve **0 hata** ile tamamlandı.

| Test | Sonuç |
| --- | --- |
| `test_v018.py` | 69 kontrol — geçti |
| `test_v019.py` | 54 kontrol — geçti |
| `test_v020.py` | 35 kontrol — geçti |
| `test_v021.py` | 54 kontrol — geçti |
| `test_v022.py` | 54 kontrol — geçti |
| `test_v023_r1_plus.py` | 157 kontrol — geçti |
| `test_v024_1_final.py` | 160 kontrol — geçti |
| `test_v024_ui.py` | 54 kontrol — geçti |
| `test_v025_ai.py` | 54 kontrol — geçti |
| `test_v025_3_audio.py` | 94 kontrol — geçti |
| `test_v025_5_quick_invite.py` | 73 kontrol — geçti |
| `test_v026_0_savings_negotiation.py` | 121 kontrol — geçti |
| `test_v026_1_directory_privacy.py` | 71 kontrol — geçti |
| `test_v026_2_installment_terms.py` | 75 kontrol — geçti |
| `test_v026_3_supplier_form.py` | 103 kontrol — geçti |
| `test_v026_4_ux_transparency.py` | 93 kontrol — geçti |
| `test_admin.py` | 65 kontrol — geçti |
| `test_pwa.py` | 89 kontrol — geçti |
| `test_ux.py` | 61 kontrol — geçti |
| `sec_local_tests.py` | `SECURITY_LOCAL_TESTS_DONE FAILS= 0` |
| `test_e2e.py` | `ALL_E2E_TESTS_PASSED` |

**Toplam:** Yeni kabul testi dahil sayılan 1.584 kontrol + güvenlik testi + e2e testi; **0 hata**.

## 5. Kapsam Dışı Bırakılanlar

Paket 6 kapsamı dışında hiçbir ürün maddesi kodlanmadı. Veritabanı migration'ı yapılmadı. e-Fatura, escrow, ödeme ekranı, native uygulama, kapalı zarf revize turu ve diğer kesin kapsam dışı maddelere dokunulmadı.
