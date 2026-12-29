"""TeklifMotoru v0.25.1 — sıfır-PII ürün analitiği.

Altı izinli olay dışındaki hiçbir olay kabul edilmez. Meta alanları
olay bazında beyaz listeden geçirilir; e-posta, telefon, firma adı,
başlık, fiyat, not gibi olası kişisel veriler otomatik elenir.

Kullanım:
    from analytics_events import record_product_event
    record_product_event(db, "rfq_created", {"item_count": 3,
                                              "used_paste": True,
                                              "from_hesapla": False})
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("teklifmotoru.analytics")

ALLOWED_EVENTS = (
    "rfq_created",
    "invite_sent",
    "quote_first",
    "cash_view_opened",
    "awarded",
    "ai_draft_applied",
)
ALLOWED_EVENT_SET = frozenset(ALLOWED_EVENTS)

# Olay bazında izinli meta alanları ve türleri.
_META_RULES = {
    "rfq_created": {"item_count": "int", "used_paste": "bool", "from_hesapla": "bool"},
    "invite_sent": {"channel": "enum", "supplier_count": "int"},
    "quote_first": {"rfq_age_minutes": "int", "entry_channel": "enum"},
    "cash_view_opened": {"quote_count": "int"},
    "awarded": {"comparable_count": "int", "used_cash_view": "bool"},
    "ai_draft_applied": {"source": "enum", "item_count": "int"},
}

_ENUM_VALUES = {
    "invite_sent": {"channel": {"link", "whatsapp", "remind"}},
    "quote_first": {"entry_channel": {
        "magic_link", "sme_manual_phone", "sme_manual_whatsapp",
        "sme_manual_email", "sme_manual_pdf",
    }},
    "ai_draft_applied": {"source": {"paste_parser", "rfq_ai", "quote_ai"}},
}

# Açıkça PII sayılan anahtarlar: meta filtresi bunları her durumda atar.
PII_KEYS = frozenset({
    "email", "phone", "name", "title", "price", "notes", "note",
    "company", "company_name", "address", "body", "message", "token",
    "raw_text", "supplier_name", "buyer_name", "rfq_title",
})


def _clean_value(event_name: str, key: str, value: Any) -> tuple[bool, Any]:
    rule = _META_RULES[event_name][key]
    if rule == "bool":
        return (isinstance(value, bool), bool(value)) if isinstance(value, bool) else (False, None)
    if rule == "int":
        if isinstance(value, int) and not isinstance(value, bool):
            # Aşırı değerleri kırp; sayaçlar negatif olamaz.
            return True, max(0, min(int(value), 1_000_000_000))
        return False, None
    if rule == "enum":
        allowed = _ENUM_VALUES.get(event_name, {}).get(key, set())
        if isinstance(value, str) and value in allowed:
            return True, value
        return False, None
    return False, None


def filter_meta(event_name: str, meta: Optional[dict]) -> dict:
    """Yalnızca izinli, doğru türdeki meta alanlarını döndürür."""
    if event_name not in ALLOWED_EVENT_SET or not isinstance(meta, dict):
        return {}
    allowed = _META_RULES.get(event_name, {})
    clean: dict = {}
    for key, value in meta.items():
        if key in PII_KEYS or key not in allowed:
            continue
        ok, safe = _clean_value(event_name, key, value)
        if ok:
            clean[key] = safe
    return clean


def record_product_event(db, event_name: str, meta: Optional[dict] = None,
                         model: Any = None) -> bool:
    """Geçerli olayı JSON loglar ve product_event tablosuna yazar.

    Whitelist dışı olay adı sessizce reddedilir ve False döner.
    """
    if not isinstance(event_name, str) or event_name not in ALLOWED_EVENT_SET:
        return False
    clean = filter_meta(event_name, meta)
    try:
        payload = {
            "event": "product_event",
            "event_name": event_name,
            "meta": clean,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        logger.info(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    except Exception:
        pass
    try:
        if model is None:
            # Döngüsel içe aktarmayı önlemek için çağrı anında alınır.
            import main as _main
            model = _main.ProductEvent
        row = model(event_name=event_name,
                    meta_json=json.dumps(clean, ensure_ascii=False, sort_keys=True),
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(row)
        db.commit()
        return True
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.exception("product_event kaydedilemedi: %s", event_name)
        return False
