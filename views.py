"""Тексты и клавиатуры бота."""
import io

from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb

from engine import (NQ, EQ0, OPT, allowed, current_event, debt_cost_after_tax, debt_rate, equity, grade_of,
                    invest_return, q_label, step)
from fmt import lev_txt, nf, sg

START_TEXT = (
    "<b>📒 Финдиректор</b>\n"
    "Вы финансовый директор завода. 12 ходов, каждый — квартал (3 месяца), всего три года.\n\n"
    "<b>На старте, млн ₽</b>\n"
    "💰 Деньги — <b>120</b>\n"
    "🏭 Оборудование — <b>400</b>\n"
    "🏦 Кредит — <b>200</b> под 19%\n\n"
    "<b>Каждый ход вы решаете</b>\n"
    "• сколько вложить в оборудование\n"
    "• взять кредит или погасить\n"
    "• платить ли дивиденды\n\n"
    "🎯 Цель: вырастить компанию и не обанкротиться.\n"
    "В конце бот разберёт ваши решения.\n\n"
    "<i>Автор бота видит ход игры и сообщения боту, чтобы делать игру лучше.</i>"
)

RULES_TEXT = (
    "<b>Как считается</b>\n"
    "• Больше оборудования — больше выручки, но каждый следующий рубль даёт чуть меньше.\n"
    "• EBITDA (прибыль до процентов, налогов и износа) = выручка × 22% ± события.\n"
    "• Налог на прибыль 20%. Проценты по кредиту уменьшают налог.\n"
    "• Кредит стоит ставку ЦБ + 3 п.п. Деньги на счёте приносят ставку ЦБ − 4 п.п.\n"
    "• Долг/EBITDA выше 3,5 — банк поднимает ставку на 2 п.п. и запрещает дивиденды.\n"
    "• Деньги кончились — экстренный кредит. Второй раз — банкротство.\n"
    "• Счёт: (капитал + дивиденды) / 320.\n\n"
    "<b>Золотое правило</b>\n"
    "Чужие деньги дешевле своих: кредит обходится дешевле капитала, а проценты ещё и снижают налог. "
    "Поэтому гасить долг не главное. Главное — вкладывать туда, где отдача выше стоимости кредита. "
    "Подсказка 💡 на каждом ходу показывает это сравнение.\n\n"
    "<b>Свои слова</b>\n"
    "Можно не только жать кнопки, но и написать боту, например: "
    "<i>вложить 45</i>, <i>взять 70</i>, <i>погасить 30</i>, <i>дивиденды 5</i>. "
    "Если подключена нейросеть, можно писать как угодно и задавать вопросы, а в конце каждого года "
    "вопрос задаст совет директоров.\n"
    "Все цифры условные."
)

START_KB = Kb(inline_keyboard=[[Btn(text="▶️ Начать игру", callback_data="start")],
                               [Btn(text="📖 Правила и подсказки", callback_data="rules")]])


# Короткие подписи для кнопок: Telegram обрезает длинный текст
SHORT = {
    "fx_down": ["Хедж", "Без хеджа"], "season": ["Нарастить", "Обычный режим"],
    "slump": ["Лояльность", "Переждать"], "rival": ["Промокампания", "Не реагировать"],
    "audit": ["Оспорить", "Заплатить"], "supplier": ["2-й поставщик", "Принять цены"],
    "contract": ["Под контракт", "Стандартно"], "accident": ["Страховка", "За свой счёт"],
    "wages": ["Автоматизация", "Поднять оклады"], "sanctions": ["Логистика", "Адаптироваться"],
    "launch": ["Продвижение", "Без рекламы"], "limits": ["Реструктуризация", "Принять условия"],
}
NUM = ["1️⃣", "2️⃣", "3️⃣"]


def _short(ev, i):
    return SHORT.get(ev["id"], [c["t"] for c in ev["choices"]])[i]


def _tags(ev):
    def dur(n):
        return "навсегда" if n >= 99 else f"{n} кв."
    t = []
    if ev.get("rate"):
        t.append(f"Ставка ЦБ {sg(ev['rate'], 1)} п.п.")
    if ev.get("demand"):
        t.append(f"Спрос {sg(ev['demand'][0])}% · {dur(ev['demand'][1])}")
    if ev.get("margin"):
        t.append(f"Маржа {sg(ev['margin'][0])} п.п. · {dur(ev['margin'][1])}")
    if ev.get("spread"):
        t.append(f"Спред {sg(ev['spread'][0], 1)} п.п. · {dur(ev['spread'][1])}")
    if ev.get("hit"):
        t.append(f"Разовые расходы {ev['hit']} млн")
    return " | ".join(t)


def _debt_word(v):
    return "без изм." if v == 0 else (f"взять {nf(v)}" if v > 0 else f"погасить {nf(-v)}")


def hint(G):
    """Подсказка: отдача от вложений против стоимости кредита и денег на счёте."""
    roi = invest_return(G)
    dr = debt_rate(G)
    cash_y = G["rate"] - 4
    if roi > dr:
        verdict = "вкладывать выгоднее, чем держать деньги или гасить кредит"
    elif roi > cash_y:
        verdict = "вложения уже не окупают кредит: новый долг под рост невыгоден"
    else:
        verdict = "вложения почти не окупаются, рост лучше притормозить"
    return (f"💡 Оборудование приносит ≈<b>{nf(roi)}%</b> в год, кредит стоит <b>{nf(dr, 1)}%</b> "
            f"(после налога {nf(debt_cost_after_tax(G), 1)}%), деньги на счёте — {nf(cash_y, 1)}%. "
            f"Сейчас {verdict}.")


def play_text(G, D):
    ev = current_event(G)
    pre_s, _ = step(G, D)
    lev_icon = "🔴" if G["lev"] > 3.5 else "🟡" if G["lev"] > 2.5 else "🟢"
    tone = "🔴" if ev["tone"] == "neg" else "🟢"
    ni = "" if G["last_ni"] is None else f" · прибыль <b>{sg(G['last_ni'])}</b>"
    lines = [
        f"📅 <b>{q_label(G['q'])}</b> · ход {G['q'] + 1} из {NQ} · ставка ЦБ {nf(G['rate'], 1)}%",
        "",
        f"💰 Деньги <b>{nf(G['cash'])}</b> · 🏦 Долг <b>{nf(G['debt'])}</b> под {nf(debt_rate(G), 1)}%",
        f"📈 Выручка <b>{nf(G['last_rev'])}</b>{ni} · {lev_icon} Долг/EBITDA <b>{lev_txt(G['lev'])}</b>",
        "<i>млн ₽, за прошлый квартал</i>",
    ]
    if G["lev"] > 3.5:
        lines.append("⚠️ Долг/EBITDA выше 3,5: банк поднял ставку и запретил дивиденды.")
    if G["emerg"] > 0 and any(m["t"] == "spread" and m["v"] >= 2 for m in G["mods"]):
        lines.append("⚠️ Был кассовый разрыв. Ещё один — банкротство.")
    lines += ["", f"{tone} <b>{ev['title']}</b>", ev["text"], f"<i>{_tags(ev)}</i>"]
    if ev.get("choices"):
        lines.append("")
        for i, c in enumerate(ev["choices"]):
            mark = " ✅" if D["ev"] == i else ""
            lines.append(f"{NUM[i]} <b>{c['t']}</b>{mark} — {c['note'][0].lower() + c['note'][1:]}")
    lines += ["", hint(G), ""]
    lines.append(f"📝 Вложить <b>{nf(D['capex'])}</b> · кредит <b>{_debt_word(D['debt'])}</b> · "
                 f"дивиденды <b>{nf(D['div'])}</b>")
    if pre_s["emerg"] > G["emerg"]:
        lines.append("💸 <b>Денег не хватит: кассовый разрыв!</b>")
    else:
        lines.append(f"💰 Останется на счёте: <b>{nf(pre_s['cash'])} млн</b>")
    import llm
    lines.append("<i>Можно написать своими словами: «вложить 45, взять 70»"
                 + (" — или задать вопрос, например «что такое EBITDA?»" if llm.enabled() else "") + "</i>")
    return "\n".join(lines)


def play_kb(G, D):
    ev = current_event(G)
    rows = []
    if ev.get("choices"):
        row = []
        for i, c in enumerate(ev["choices"]):
            cost = f" −{c['cost']}" if c["cost"] else ""
            label = f"{NUM[i]} {_short(ev, i)}{cost}"
            row.append(Btn(text=("✅ " if D["ev"] == i else "") + label, callback_data=f"set:ev:{i}"))
        rows.append(row)

    def seg(key, title, fmt):
        rows.append([Btn(text=f"— {title} —", callback_data="noop")])
        row = []
        for v in OPT[key]:
            if not allowed(G, key, v):
                row.append(Btn(text="🚫", callback_data="noop"))
                continue
            label = fmt(v)
            row.append(Btn(text=f"• {label} •" if D[key] == v else label, callback_data=f"set:{key}:{v}"))
        rows.append(row)

    seg("capex", "Инвестиции в мощности, млн", lambda v: str(v) if v else "Нет")
    seg("debt", "Кредит, млн", lambda v: "Без изм." if v == 0 else (f"Взять {v}" if v > 0 else f"Погасить {-v}"))
    seg("div", "Дивиденды, млн", lambda v: str(v) if v else "Нет")
    rows.append([Btn(text="📕 Закрыть квартал", callback_data="close")])
    return Kb(inline_keyboard=rows)


def result_text(G, p, ql):
    net = p["int_inc"] - p["int_exp"]

    def r(label, val):
        return f"{label} — {val}"
    pl = [r("Выручка", nf(p["rev"], 1)), r("EBITDA", f"{nf(p['ebitda'], 1)} (маржа {nf(p['margin'] * 100, 1)}%)"),
          r("Износ оборудования", "−" + nf(p["da"], 1)), r("Проценты, нетто", sg(net, 1))]
    if p["oneoff"]:
        pl.append(r("Разовые расходы", "−" + nf(p["oneoff"], 1)))
    pl += [r("Налог 20%", "−" + nf(p["tax"], 1)), r("Чистая прибыль", sg(p["ni"], 1))]
    cf = [r("Прибыль + износ", sg(p["ni"] + p["da"], 1)),
          r("Вложения", ("−" + nf(p["capex"], 1)) if p["capex"] else "0"),
          r("Кредит", sg(p["d_debt"], 1) if p["d_debt"] else "0"),
          r("Дивиденды", ("−" + nf(p["div"], 1)) if p["div"] else "0")]
    if p["forced"]:
        cf.append(r("Экстренный кредит", "+" + nf(p["forced"], 1)))
    lev_icon = "🔴" if p["lev"] > 3.5 else "🟡" if p["lev"] > 2.5 else "🟢"
    out = [f"📊 <b>Итоги · {ql}</b>", "",
           f"{'✅' if p['ni'] >= 0 else '🔻'} Чистая прибыль <b>{sg(p['ni'], 1)}</b> млн",
           f"💰 Деньги {sg(p['d_cash'], 1)} → <b>{nf(G['cash'], 1)}</b> млн",
           f"{lev_icon} Долг/EBITDA <b>{lev_txt(p['lev'])}</b>", "",
           "<b>Подробнее</b> (нажмите, чтобы раскрыть)",
           "<blockquote expandable><b>Отчёт о прибылях, млн ₽</b>\n" + "\n".join(pl) +
           "\n\n<b>Движение денег, млн ₽</b>\n" + "\n".join(cf) + "</blockquote>"]
    if p["forced"]:
        out.append("🔴 Кассовый разрыв. Банк выдал экстренный кредит и поднял ставку на три квартала.")
    if G["over"]:
        out.append(f"💀 {G['over']}")
    return "\n".join(out)


def result_kb(G):
    last = G["q"] >= NQ or G["over"]
    return Kb(inline_keyboard=[[Btn(text="🏁 Итоги игры" if last else "➡️ Следующий квартал", callback_data="next")]])


def end_text(G):
    g = grade_of(G)
    total_ni = sum(h["ni"] for h in G["hist"])
    stamp = "💀" if g["bad"] else "🏆" if g["ratio"] >= 1.54 else "🎖"
    lines = [f"{stamp} <b>{g['name'].upper()}</b>",
             f"Сыграно {len(G['hist'])} из {NQ} кварталов\n",
             f"Капитал — <b>{nf(equity(G))}</b> млн (было {EQ0})\n"
             f"Дивиденды — <b>{nf(G['div'])}</b> млн за всё время\n"
             f"Чистая прибыль — <b>{sg(total_ni)}</b> млн суммарно\n"
             f"Долг — <b>{nf(G['debt'])}</b> млн (было 200)\n"]
    if g["bad"]:
        lines.append(G["over"])
    else:
        lines.append(f"Счёт: (капитал + дивиденды) / {EQ0} = <b>{nf(g['ratio'], 2)}×</b>")
    return "\n".join(lines)


def end_kb():
    return Kb(inline_keyboard=[[Btn(text="🔁 Сыграть ещё раз", callback_data="start")],
                               [Btn(text="📋 Разбор ещё раз", callback_data="report")]])


def share_text(G):
    g = grade_of(G)
    return (f"Финдиректор: {g['name']}. Капитал {nf(equity(G))} млн ₽ плюс дивиденды "
            f"{nf(G['div'])} млн ₽ за {len(G['hist'])} кв.")


def chart_png(G):
    """PNG-график капитала по кварталам."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    vals = [EQ0] + [h["eq"] for h in G["hist"]]
    xs = list(range(len(vals)))
    labels = ["старт"] + [f"{q % 4 + 1}кв\n{str(2027 + q // 4)[2:]}" for q in range(len(G["hist"]))]
    ink, accent, bad, mute = "#15231B", "#1E6B4A", "#B93A25", "#566659"
    fig, ax = plt.subplots(figsize=(8, 4), dpi=150)
    fig.patch.set_facecolor("#F7F9F2")
    ax.set_facecolor("#F7F9F2")
    ax.plot(xs, vals, color=accent, lw=2.5)
    ax.fill_between(xs, vals, min(vals) * 0.96, color=accent, alpha=0.12)
    for e in G["log"]:
        if e["pl"]["forced"] > 0:
            ax.scatter([e["q"] + 1], [vals[e["q"] + 1]], color=bad, zorder=3, s=40)
    ax.scatter([xs[-1]], [vals[-1]], color=accent, zorder=3, s=40)
    ax.annotate(nf(vals[-1]), (xs[-1], vals[-1]), textcoords="offset points", xytext=(0, 8),
                ha="right", color=ink, fontweight="bold")
    ax.axhline(EQ0, color=mute, lw=0.8, ls="--")
    ax.set_xticks(xs, labels, fontsize=7, color=mute)
    ax.tick_params(axis="y", colors=mute, labelsize=8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color("#C5D0C0")
    ax.set_title("Капитал по кварталам, млн ₽ (красные точки — кассовые разрывы)", color=ink, fontsize=10, loc="left")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()
