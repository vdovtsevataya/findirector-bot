"""Разбор решений, написанных текстом: «вложить 45, взять 70, дивиденды 5»."""
import re

LIMITS = {"capex": (0, 150), "take": (0, 200), "div": (0, 50)}

_NUM = r"\s*(?:на\s*)?(\d+(?:[.,]\d+)?)"
PATTERNS = [
    ("capex", r"(?:влож\w*|инвест\w*|оборудован\w*|мощност\w*|capex)" + _NUM),
    # «take» раньше «repay»: во фразе «погасить кредит 30» погашение должно победить
    ("take", r"(?:взя\w*|возьм\w*|займ\w*|заня\w*|кредит\w*\s*\+?)" + _NUM),
    ("repay", r"(?:погас\w*|верн\w*|отда\w*)(?:\s+(?:кредит|долг)\w*)?" + _NUM),
    ("div", r"(?:дивиденд\w*|дивы|выплат\w*)" + _NUM),
]
ZERO = [
    ("capex", r"(?:не\s+вкладыва\w*|без\s+вложен\w*)"),
    ("debt", r"(?:без\s+кредит\w*|кредит\w*\s+не\s+(?:бер|трога)\w*)"),
    ("div", r"(?:без\s+дивиденд\w*|не\s+плат\w*\s+дивиденд\w*)"),
]


def parse_decision(text, G):
    """Возвращает (изменения, ошибки). Изменения: {"capex": 45, "debt": -30, "div": 5}."""
    t = text.lower().replace("ё", "е")
    changes, errors = {}, []
    for key, pat in ZERO:
        if re.search(pat, t):
            changes[key] = 0
    for key, pat in PATTERNS:
        for m in re.finditer(pat, t):
            v = round(float(m.group(1).replace(",", ".")))
            if key == "repay":
                if v > G["debt"]:
                    errors.append(f"Нельзя погасить {v}: долг всего {round(G['debt'])} млн.")
                    continue
                changes["debt"] = -v
            elif key == "take":
                lo, hi = LIMITS["take"]
                if v > hi:
                    errors.append(f"Банк даёт не больше {hi} млн за квартал.")
                    continue
                changes["debt"] = v
            else:
                lo, hi = LIMITS[key]
                if v > hi:
                    errors.append(f"{'Вложения' if key == 'capex' else 'Дивиденды'}: не больше {hi} млн за квартал.")
                    continue
                if key == "div" and v > 0 and G["lev"] > 3.5:
                    errors.append("Дивиденды сейчас запрещены банком: долг/EBITDA выше 3,5.")
                    continue
                changes[key] = v
    return changes, errors


def validate(raw, G):
    """Проверяет числа, пришедшие от нейросети: {"capex","debt","div","ev"} (ev с 1). Возвращает (изменения, ошибки)."""
    changes, errors = {}, []
    if raw.get("capex") is not None:
        v = max(0, raw["capex"])
        if v > LIMITS["capex"][1]:
            errors.append(f"Вложения: не больше {LIMITS['capex'][1]} млн за квартал.")
        else:
            changes["capex"] = v
    if raw.get("debt") is not None:
        v = raw["debt"]
        if v > LIMITS["take"][1]:
            errors.append(f"Банк даёт не больше {LIMITS['take'][1]} млн за квартал.")
        elif -v > G["debt"]:
            errors.append(f"Нельзя погасить {-v}: долг всего {round(G['debt'])} млн.")
        else:
            changes["debt"] = v
    if raw.get("div") is not None:
        v = max(0, raw["div"])
        if v > LIMITS["div"][1]:
            errors.append(f"Дивиденды: не больше {LIMITS['div'][1]} млн за квартал.")
        elif v > 0 and G["lev"] > 3.5:
            errors.append("Дивиденды сейчас запрещены банком: долг/EBITDA выше 3,5.")
        else:
            changes["div"] = v
    ev = G["events"][G["q"]]
    if raw.get("ev") is not None and ev.get("choices") and 1 <= raw["ev"] <= len(ev["choices"]):
        changes["ev"] = raw["ev"] - 1
    return changes, errors
