"""Финальный разбор игры: что пошло не так и на каком этапе."""
from engine import NQ, EQ0, equity, grade_of, q_label
from fmt import nf, sg

TAX = 0.8          # оценки даём «чистыми», после налога 20%
CASH_BUFFER = 60   # разумная подушка денег, млн ₽


def stage(q):
    return f"Ход {q + 1} · {q_label(q)}"


def event_values(e):
    """Оценка чистого эффекта каждого варианта реакции на событие, млн ₽."""
    ev, pre, q = e["ev"], e["pre"], e["q"]
    rem = NQ - q
    base = 0.0
    if ev.get("hit"):
        base += ev["hit"]
    if ev.get("demand"):
        p, dur = ev["demand"]
        base += abs(pre["rev"] * 0.22 * p / 100 * min(dur, rem))
    if ev.get("margin"):
        p, dur = ev["margin"]
        base += abs(pre["rev"] * p / 100 * min(dur, rem))
    if ev.get("spread"):
        p, dur = ev["spread"]
        base += abs((pre["debt"] + e["d"]["debt"]) * p / 400 * min(dur, rem))
    pos = ev["tone"] == "pos"
    return [((base * c["mult"]) if pos else -(base * c["mult"])) * TAX - c["cost"] * TAX
            for c in ev["choices"]]


def analyze(s):
    log = s["log"]
    g = grade_of(s)
    mistakes, goods = [], []
    flags = {e["q"]: "ok" for e in log}

    def add(q, title, detail, cost, sev="warn"):
        mistakes.append({"q": q, "title": title, "detail": detail, "cost": cost})
        if sev == "bad" or flags.get(q) != "bad":
            flags[q] = sev

    good_choices = 0
    lev_crossed = False
    for e in log:
        q, d, pre, pl, ev = e["q"], e["d"], e["pre"], e["pl"], e["ev"]
        rem = NQ - q

        # 1. Реакция на событие
        if ev.get("choices"):
            vals = event_values(e)
            best = max(range(len(vals)), key=lambda i: vals[i])
            diff = vals[best] - vals[d["ev"]]
            chosen, better = ev["choices"][d["ev"]], ev["choices"][best]
            if diff >= 1.5:
                add(q, f"Реакция на событие «{ev['title']}»",
                    f"Выбрали «{chosen['t']}», а «{better['t']}» сэкономило бы ≈{nf(diff, 1)} млн.", diff)
            elif best == d["ev"] and better["cost"] > 0:
                good_choices += 1

        # 2. Кассовый разрыв
        if pl["forced"] > 0:
            spent = []
            if d["capex"]:
                spent.append(f"инвестиции {nf(d['capex'])}")
            if d["div"]:
                spent.append(f"дивиденды {nf(d['div'])}")
            if d["debt"] < 0:
                spent.append(f"погашение долга {nf(-d['debt'])}")
            if pl["oneoff"]:
                spent.append(f"разовые расходы {nf(pl['oneoff'], 1)}")
            cost = pl["debt"] * 2 / 400 * min(3, rem) * TAX + pl["forced"] * 0.1
            add(q, "Кассовый разрыв",
                f"На счёте было {nf(pre['cash'])} млн, операционный поток {sg(pl['ni'] + pl['da'], 1)} млн, "
                f"а ушло: {', '.join(spent) or 'покрытие убытка'}. Банк дал экстренный кредит "
                f"{nf(pl['forced'], 1)} млн и поднял спред на 2 п.п. на три квартала. "
                f"Прогноз денег внизу экрана предупреждал о разрыве.", cost, "bad")

        # 3. Дивиденды в рискованный момент
        if d["div"] > 0 and (pl["lev"] > 2.5 or pl["cash"] < 20 or pl["forced"] > 0):
            why = ("долг/EBITDA вырос до " + nf(pl["lev"], 1) + "×") if pl["lev"] > 2.5 \
                else f"на счёте осталось {nf(pl['cash'])} млн"
            add(q, "Дивиденды не вовремя",
                f"Выплатили {nf(d['div'])} млн, хотя {why}. Сначала подушка и нагрузка, потом выплаты.",
                d["div"] * 0.25)

        # 4. Долговая нагрузка перешла порог банка
        if pl["lev"] > 3.5 and not lev_crossed:
            lev_crossed = True
            penalty_q = sum(1 for x in log if x["q"] > q and x["pre"]["lev"] > 3.5)
            cost = pl["debt"] * 2 / 400 * max(penalty_q, 1) * TAX
            reason = []
            if d["debt"] > 0:
                reason.append(f"взяли кредит {nf(d['debt'])} млн")
            if pl["ebitda"] < pre["rev"] * 0.2:
                reason.append("EBITDA просела")
            add(q, "Долг/EBITDA выше 3,5",
                f"Нагрузка дошла до {nf(pl['lev'], 1)}×" + (f" ({', '.join(reason)})" if reason else "") +
                f". Банк поднял спред на 2 п.п. и запретил дивиденды; под штрафом прошло "
                f"{penalty_q} кв.", cost, "bad")

        # 5. Кредит взяли, но в дело не пустили
        if d["debt"] > 0 and pre["cash"] > 40 and d["capex"] < d["debt"]:
            idle = d["debt"] - d["capex"]
            cash_y = pl["rate"] - 4
            cost = idle * (pre["debt_rate"] - cash_y) / 400 * rem * TAX
            if cost >= 1:
                add(q, "Кредит не пустили в дело",
                    f"Взяли {nf(d['debt'])} млн под {nf(pre['debt_rate'], 1)}%, а вложили {nf(d['capex'])}. "
                    f"Чужие деньги выгодны, только когда работают: на счёте они приносили лишь {nf(cash_y, 1)}%.",
                    cost)

        # 6. Росли в долг, когда вложения уже не окупали кредит
        if d["debt"] > 0 and d["capex"] >= 30 and d["capex"] >= d["debt"] * 0.6 and pre["roi"] < pre["debt_rate"]:
            gap = pre["debt_rate"] - pre["roi"]
            cost = min(d["debt"], d["capex"]) * gap / 400 * rem * TAX
            add(q, "Вложения не окупали кредит",
                f"Заняли {nf(d['debt'])} млн под {nf(pre['debt_rate'], 1)}% и вложили {nf(d['capex'])}, "
                f"а оборудование давало уже только ≈{nf(pre['roi'])}% в год. Проект стоило не финансировать в долг.",
                cost)

        # 7. Погасили дешёвый долг, хотя вложения окупались
        if d["debt"] < 0 and pre["roi"] > pre["debt_rate"] + 1 and pre["lev"] < 2.5:
            gap = pre["roi"] - pre["debt_rate"]
            cost = -d["debt"] * gap / 400 * rem * TAX
            if cost >= 1:
                add(q, "Погасили выгодный кредит",
                    f"Вернули {nf(-d['debt'])} млн, хотя оборудование приносило ≈{nf(pre['roi'])}% в год, "
                    f"а кредит стоил {nf(pre['debt_rate'], 1)}% (после налога {nf(pre['debt_rate'] * 0.8, 1)}%). "
                    f"Чужие деньги дешевле своих: эти деньги лучше было вложить.", cost)

    # 8. Деньги лежали без дела (суммарно)
    lost, idle_qs, roi_seen = 0.0, [], []
    for e in log:
        pl, pre = e["pl"], e["pre"]
        excess = max(0.0, pl["cash"] - CASH_BUFFER)
        cash_y = pl["rate"] - 4
        if excess > 40 and pre["roi"] > cash_y:
            idle_qs.append(e["q"])
            roi_seen.append(pre["roi"])
            # ×0.5: отдача падает по мере роста вложений, поэтому считаем осторожно
            lost += excess * (pre["roi"] - cash_y) / 400 * TAX * 0.5
    if lost >= 4 and idle_qs:
        span = f"Ходы {idle_qs[0] + 1}–{idle_qs[-1] + 1}" if len(idle_qs) > 1 else f"Ход {idle_qs[0] + 1}"
        mistakes.append({"q": idle_qs[0], "span": span, "title": "Деньги лежали без дела",
                         "detail": f"В {len(idle_qs)} кв. на счёте было больше {CASH_BUFFER} млн. Там они приносили "
                                   f"ставку ЦБ − 4%, а оборудование давало ≈{nf(sum(roi_seen) / len(roi_seen))}% в год. "
                                   f"Упущено около {nf(lost, 1)} млн.",
                         "cost": lost})
        for q in idle_qs:
            flags[q] = flags[q] if flags[q] == "bad" else "warn"

    # 9. Недоинвестирование
    under = [e["q"] for e in log if e["d"]["capex"] < e["pl"]["da"]]
    if len(under) >= max(5, len(log) // 2):
        rev0, rev1 = 144.0, s["last_rev"]
        cost = max(0.0, (400 - s["B"]) / 400 * 144 * 0.22 * 4 * TAX)
        mistakes.append({"q": under[0], "span": f"{len(under)} из {len(log)} ходов",
                         "title": "Оборудование изнашивалось",
                         "detail": f"Вложения были меньше износа (~6 млн в квартал). Оборудование "
                                   f"{nf(400)} → {nf(s['B'])} млн, выручка {nf(rev0)} → {nf(rev1)} млн в квартал.",
                         "cost": cost})

    # Что получилось
    max_lev = max([e["pl"]["lev"] for e in log] + [0])
    if not any(e["pl"]["forced"] for e in log):
        goods.append("Ни одного кассового разрыва")
    if max_lev <= 2.5 and log:
        goods.append(f"Долговая нагрузка под контролем: максимум {nf(max_lev, 1)}×")
    if good_choices:
        goods.append(f"Верно защитились или усилились на событиях: {good_choices} раз")
    if not g["bad"] and equity(s) > EQ0:
        goods.append(f"Капитал вырос: {EQ0} → {nf(equity(s))} млн")
    if any(e["d"]["debt"] > 0 and e["d"]["capex"] >= e["d"]["debt"] * 0.6 and e["pre"]["roi"] > e["pre"]["debt_rate"]
           and e["pl"]["lev"] <= 3 for e in log):
        goods.append("Брали кредит под рост, когда вложения его окупали")
    if s["div"] > 0 and not g["bad"]:
        goods.append(f"Выплатили акционерам {nf(s['div'])} млн")

    return {"grade": g, "mistakes": mistakes, "goods": goods, "flags": flags}


def render_report(s):
    a = analyze(s)
    g, log = a["grade"], s["log"]
    out = ["📋 <b>Разбор игры</b>", ""]
    if g["bad"]:
        out.append(f"💀 <b>Банкротство</b> на ходу {len(log)}. {s['over']}")
    else:
        out.append(f"🏆 <b>{g['name']}</b> · счёт {nf(g['ratio'], 2)}×")

    icons = {"ok": "🟢", "warn": "🟡", "bad": "🔴"}
    line = " ".join(f"{e['q'] + 1}{icons[a['flags'][e['q']]]}" for e in log)
    out += ["", "<b>Ходы</b>", line, "<i>🟢 хорошо · 🟡 спорно · 🔴 ошибка</i>"]

    ms = sorted(a["mistakes"], key=lambda m: m["q"])
    if ms:
        top = max(ms, key=lambda m: m["cost"])
        if g["bad"]:
            crit = [m for m in ms if m["title"] in ("Кассовый разрыв", "Долг/EBITDA выше 3,5")]
            if crit:
                out += ["", f"⛔ <b>Точка невозврата:</b> ход {crit[0]['q'] + 1}, {crit[0]['title'].lower()}."]
        out += ["", f"⭐ <b>Главная ошибка:</b> {top['title'][0].lower() + top['title'][1:]} ({(top.get('span') or 'ход ' + str(top['q'] + 1)).lower()}"
                    + (f", ≈ −{nf(top['cost'], 1)} млн" if top["cost"] >= 0.5 else "") + ")",
                top["detail"]]
        rest = [m for m in ms if m is not top][:7]
        if rest:
            items = []
            for m in rest:
                where = m.get("span") or f"Ход {m['q'] + 1}"
                cost = f", ≈ −{nf(m['cost'], 1)} млн" if m["cost"] >= 0.5 else ""
                items.append(f"<b>{where}: {m['title'][0].lower() + m['title'][1:]}</b>{cost}\n{m['detail']}")
            out += ["", f"<b>Другие замечания: {len(rest)}</b> (нажмите, чтобы раскрыть)",
                    "<blockquote expandable>" + "\n\n".join(items) + "</blockquote>"]
    else:
        out += ["", "✨ <b>Ошибок не найдено.</b> Чистая игра."]

    if a["goods"]:
        out += ["", "<b>Что получилось</b>"] + [f"✅ {x}" for x in a["goods"]]

    tips = []
    titles = {m["title"] for m in ms}
    if "Кассовый разрыв" in titles:
        tips.append("Держите на счёте подушку 40–60 млн и смотрите строку «Останется на счёте».")
    if "Долг/EBITDA выше 3,5" in titles:
        tips.append("Долг/EBITDA выше 2,5 — сигнал притормозить с новыми кредитами.")
    if titles & {"Деньги лежали без дела", "Погасили выгодный кредит", "Кредит не пустили в дело"}:
        tips.append("Чужие деньги дешевле своих. Пускайте деньги туда, где отдача выше ставки (смотрите 💡), "
                    "а гасите долг, когда вкладывать уже невыгодно.")
    if "Вложения не окупали кредит" in titles:
        tips.append("Перед кредитом под рост сравните отдачу вложений со ставкой: если она ниже, проект не стоит финансировать.")
    if "Оборудование изнашивалось" in titles:
        tips.append("Вкладывайте хотя бы на уровне износа, иначе выручка тает.")
    if any(t.startswith("Реакция") for t in titles):
        tips.append("На событиях сравнивайте цену решения с ущербом за все кварталы его действия.")
    if "Дивиденды не вовремя" in titles:
        tips.append("Дивиденды платите из излишка, а не из подушки.")
    if tips:
        out += ["", "<b>В следующий раз</b>"] + [f"• {t}" for t in tips[:3]]
    return "\n".join(out)
