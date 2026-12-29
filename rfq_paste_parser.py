"""TeklifMotoru v0.25.1 — sıfır-AI Excel / çoklu satır yapıştırma ayrıştırıcısı.

Excel/Google Sheets (sekme), noktalı virgül/virgül CSV ve serbest metin
(WhatsApp listesi) satırlarını RFQ kalemlerine dönüştürür. Yapay zekâ
kullanmaz, veritabanına yazmaz; tamamen deterministik ve deterministik
test edilebilir.
"""
from __future__ import annotations

import re
from typing import Any

MAX_ROWS_DEFAULT = 50

KNOWN_UNITS = (
    "adet", "kg", "gr", "g", "lt", "l", "koli", "paket", "çuval", "cuval",
    "metre", "m", "m2", "m3", "ton", "kutu", "rulo", "takım", "takim",
    "set", "palet", "teneke", "şişe", "sise", "bidon",
)
_UNIT_SET = set(KNOWN_UNITS)

# Başlık satırını tanımak için anahtar kelimeler.
_HEADER_WORDS = (
    "ürün", "urun", "malzeme", "kalem", "miktar", "adet", "birim",
    "açıklama", "aciklama", "fiyat", "ürün adı", "urun adi", "not",
)

# "1.000" → 1000, "12,5" → 12.5 kurallarını uygulayan sayı okuyucu.
_NUM = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:[.,]\d+)?"
_UNIT_PAT = "|".join(sorted((re.escape(u) for u in KNOWN_UNITS),
                            key=len, reverse=True))
_FREEFORM_QTY_UNIT = re.compile(
    r"(?P<qty>" + _NUM + r")\s*(?P<unit>" + _UNIT_PAT + r")\b",
    re.IGNORECASE,
)
_TRAILING_QTY = re.compile(
    r"^(?P<name>.+?)\s*(?:[-–—:]\s*)?(?<![\d.,])(?P<qty>" + _NUM + r")\s*(?P<unit>"
    + _UNIT_PAT + r")\b\s*$",
    re.IGNORECASE,
)


def _norm_space(value: Any) -> str:
    return " ".join(str(value if value is not None else "").replace("\u00a0", " ").split())


def _norm_number(raw: str) -> str:
    """Türkçe/İngilizce sayı yazımını tek biçime getirir."""
    s = str(raw).strip().replace(" ", "")
    if not s:
        return s
    # Hem nokta hem virgül varsa: son görülen ondalık ayırıcıdır.
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # 12,5 → ondalık; 1,000 gibi üçlü gruplar binlik kabul edilir.
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    return s


def _parse_qty(raw: Any) -> Any:
    s = _norm_number(str(raw))
    if not s:
        return None
    try:
        value = float(s)
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    if value <= 0:
        return None
    if abs(value - round(value)) < 1e-9:
        return int(round(value))
    return round(value, 6)


def _norm_unit(raw: Any) -> str | None:
    u = _norm_space(raw).lower().strip(".,;:")
    aliases = {"g": "gr", "l": "lt", "cuval": "çuval", "takim": "takım",
               "sise": "şişe", "m²": "m2", "m³": "m3"}
    u = aliases.get(u, u)
    return u if u in _UNIT_SET else None


def _is_header(parts: list[str]) -> bool:
    text = " ".join(parts).lower()
    if not text.strip():
        return False
    hits = [w for w in _HEADER_WORDS if w in text]
    # "Ürün Miktar Birim" gibi en az iki başlık kelimesi varsa başlıktır.
    if len(hits) >= 2:
        return True
    # Tek hücreli "Ürün Adı" / "Miktar" gibi başlıklar.
    only = _norm_space(text).strip()
    return only in _HEADER_WORDS


def _split_line(line: str) -> tuple[list[str], str]:
    """Dönen ikinci değer: 'tab', 'semi', 'comma' veya 'free'."""
    if "\t" in line:
        return [p.strip() for p in line.split("\t")], "tab"
    if ";" in line:
        return [p.strip() for p in line.split(";")], "semi"
    # Virgül: yalnızca en az iki alan ve ürün adı virgülle bozulmayacak
    # biçimdeyse CSV kabul et. "12,5" ondalık olduğu için bu ayrım dikkatli.
    if "," in line:
        # "12,5" gibi ondalık virgülleri CSV ayırıcısı sanma: virgülün
        # her iki yanı da rakamsa bu satır serbest metindir.
        comma_positions = [m.start() for m in re.finditer(",", line)]
        if comma_positions and all(
                0 < pos < len(line) - 1
                and line[pos - 1].isdigit() and line[pos + 1].isdigit()
                for pos in comma_positions):
            return [line.strip()], "free"
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and any(p for p in parts[1:]) and all(
                p != "" for p in parts[:2]):
            # "Domates, Salatalık" gibi tek ürün adı listesini yanlış
            # bölmemek için ikinci alanda sayı veya bilinen birim ara.
            second = parts[1].lower()
            if re.search(r"\d", second) or any(
                    re.search(r"\b" + re.escape(u) + r"\b", second)
                    for u in KNOWN_UNITS):
                return parts, "comma"
    return [line.strip()], "free"


def _extract_freeform(text: str) -> tuple[str, Any, str, bool]:
    """Serbest metinden ad, miktar, birim çıkarır."""
    s = _norm_space(text)
    # Sondaki "<sayı> <birim>" kalıbı (tire/iki nokta/boşluk sonrası).
    m = _TRAILING_QTY.match(s)
    if m:
        name = _norm_space(m.group("name")).strip(" -–—:,")
        qty = _parse_qty(m.group("qty"))
        unit = _norm_unit(m.group("unit"))
        if name and qty is not None and unit:
            return name, qty, unit, False
    # Cümle içinde geçen ilk "<sayı> <birim>" kalıbı.
    m2 = _FREEFORM_QTY_UNIT.search(s)
    if m2:
        name = _norm_space(s[:m2.start()]).strip(" -–—:,") or _norm_space(
            s[m2.end():]).strip(" -–—:,")
        qty = _parse_qty(m2.group("qty"))
        unit = _norm_unit(m2.group("unit"))
        if name and qty is not None and unit:
            return name, qty, unit, False
    # Sayı var ama birim yok / birim var ama sayı yok → inceleme gerekli.
    return s.strip(" -–—:,") or s, 1, "adet", True


def _parse_parts(parts: list[str], kind: str) -> dict:
    """Tek satırın hücrelerinden kalem üretir."""
    cleaned = [_norm_space(p) for p in parts]
    name = cleaned[0] if cleaned else ""
    qty = None
    unit = None
    needs_review = False
    if kind == "free":
        name, qty, unit, needs_review = _extract_freeform(cleaned[0] if cleaned else "")
        return {"product_name": name, "quantity": qty, "unit": unit,
                "needs_review": needs_review}
    # Sekme/CSV: ilk hücre ad, sonraki hücrelerde miktar/birim arayalım.
    rest = cleaned[1:]
    # "Ad \t Miktar Birim" veya "Ad \t Miktar \t Birim [\t Not]"
    for idx, cell in enumerate(rest):
        if not cell:
            continue
        # Hücre tek başına "500 adet" olabilir.
        m = re.fullmatch(r"(?P<qty>" + _NUM + r")\s*(?P<unit>"
                         + _UNIT_PAT + r")?", cell, re.IGNORECASE)
        # Hücre "500" ise miktar; birim sonraki hücrede olabilir.
        if m and m.group("qty"):
            qty = _parse_qty(m.group("qty"))
            unit = _norm_unit(m.group("unit")) if m.group("unit") else None
            if unit is None:
                # Sonraki hücre birim mi?
                for nxt in rest[idx + 1:]:
                    u = _norm_unit(nxt)
                    if u:
                        unit = u
                        break
            break
    if qty is None:
        needs_review = True
        qty = 1
    if unit is None:
        needs_review = True
        unit = "adet"
    # "adet" kelimesi ikinci hücrede tek başına birim olarak geçmişse yine
    # de miktar yoksa inceleme gerekli.
    if not name:
        name = "Ürün"
        needs_review = True
    return {"product_name": name, "quantity": qty, "unit": unit,
            "needs_review": needs_review}


def parse_rfq_paste(raw_text: str, max_rows: int = MAX_ROWS_DEFAULT) -> dict:
    """Yapıştırılan metni RFQ kalemlerine dönüştürür.

    Dönüş:
      {
        "items": [{"product_name": str, "quantity": number, "unit": str,
                   "needs_review": bool}, ...],
        "skipped_header": bool,
        "truncated_count": int,
        "row_count": int,
        "needs_review_count": int
      }
    """
    try:
        limit = int(max_rows)
    except (TypeError, ValueError):
        limit = MAX_ROWS_DEFAULT
    limit = max(1, min(limit, MAX_ROWS_DEFAULT))

    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = [ln for ln in text.split("\n") if ln.strip()]
    items: list[dict] = []
    skipped_header = False
    used_line_index = 0
    for line in raw_lines:
        parts, kind = _split_line(line.strip())
        if not parts or not any(p.strip() for p in parts):
            continue
        # Başlık yalnızca ilk anlamlı satırda atlanır.
        if used_line_index == 0 and _is_header(parts) and kind != "free":
            skipped_header = True
            used_line_index += 1
            continue
        if used_line_index == 0 and kind == "free" and _is_header(parts):
            skipped_header = True
            used_line_index += 1
            continue
        used_line_index += 1
        items.append(_parse_parts(parts, kind))

    truncated_count = max(0, len(items) - limit)
    items = items[:limit]
    return {
        "items": items,
        "skipped_header": skipped_header,
        "truncated_count": truncated_count,
        "row_count": len(items),
        "needs_review_count": sum(1 for i in items if i.get("needs_review")),
    }
