"""Telegram-бот «Финдиректор». Запуск: BOT_TOKEN=... python bot.py"""
import asyncio
import html
import hashlib
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import views
from analysis import analyze, render_report
from engine import equity, grade_of
from fmt import nf, sg
from engine import NQ, allowed, current_event, defaults, new_game, q_label, step
import llm
from parse import parse_decision, validate

router = Router()
# Игры хранятся в памяти: user_id -> {"G": состояние, "D": решения, "R": итог квартала}
GAMES: dict[int, dict] = {}
# Законченные игры с момента последнего запуска (для /stats). Полная история — в сообщениях автору.
RESULTS: list[dict] = []


def admin_id():
    v = os.getenv("ADMIN_ID", "").strip()
    return int(v) if v.lstrip("-").isdigit() else None


def player_name(u):
    name = " ".join(x for x in (u.first_name, u.last_name) if x) or "Без имени"
    return f"{name} (@{u.username})" if u.username else name


TOPICS: dict[int, int | None] = {}   # user_id -> ветка (тема) игрока в чате автора


async def topic_for(bot: Bot, user):
    """Своя тема для каждого игрока, если в чате автора включены темы; иначе None."""
    if user.id in TOPICS:
        return TOPICS[user.id]
    try:
        t = await bot.create_forum_topic(admin_id(), name=player_name(user)[:120])
        TOPICS[user.id] = t.message_thread_id
    except Exception:
        TOPICS[user.id] = None
    return TOPICS[user.id]


async def log_event(bot: Bot, user, text):
    """Ход игры в чат автора. text — уже готовый HTML."""
    aid = admin_id()
    if not aid or os.getenv("LOG_ALL", "1") == "0":
        return
    thread = await topic_for(bot, user)
    prefix = "" if thread else f"<b>{html.escape(player_name(user))}</b>: "
    try:
        await bot.send_message(aid, prefix + text[:3900], message_thread_id=thread)
    except Exception as e:
        logging.warning("Лог автору не отправлен: %s", e)


def esc(t):
    return html.escape(t or "")


async def notify_admin(bot: Bot, user, G, g):
    """Итог игры автору бота: кто играл, результат, главная ошибка, ответы совету директоров."""
    gr = grade_of(G)
    a = analyze(G)
    top = max(a["mistakes"], key=lambda m: m["cost"]) if a["mistakes"] else None
    RESULTS.append({"name": player_name(user), "grade": gr["name"], "ratio": gr["ratio"],
                    "bankrupt": gr["bad"], "q": len(G["log"])})
    aid = admin_id()
    if not aid:
        return
    lines = [f"🔔 <b>Игра завершена</b>", f"Игрок: {esc(player_name(user))}",
             f"Итог: <b>{gr['name']}</b>" + ("" if gr["bad"] else f", счёт {nf(gr['ratio'], 2)}×"),
             f"Ходов: {len(G['log'])} · капитал {nf(equity(G))} · дивиденды {nf(G['div'])} · долг {nf(G['debt'])}"]
    if gr["bad"]:
        lines.append(f"Причина: {G['over']}")
    flags = {"ok": "🟢", "warn": "🟡", "bad": "🔴"}
    lines.append(" ".join(f"{e['q'] + 1}{flags[a['flags'][e['q']]]}" for e in G["log"]))
    if top:
        lines.append(f"Главная ошибка: {top['title']}")
    decisions = [f"{e['q'] + 1}: вложил {e['d']['capex']}, кредит {e['d']['debt']:+}, див. {e['d']['div']}"
                 for e in G["log"]]
    lines.append("<blockquote expandable><b>Решения по ходам</b>\n" + "\n".join(decisions) + "</blockquote>")
    if g.get("answers"):
        qa = "\n\n".join(f"❓ {q}\n💬 {esc(ans)}" for q, ans in g["answers"])
        lines.append("<blockquote expandable><b>Ответы совету директоров</b>\n" + qa + "</blockquote>")
    try:
        await bot.send_message(aid, "\n".join(lines), message_thread_id=await topic_for(bot, user))
    except Exception as e:
        logging.warning("Не удалось отправить итог автору: %s", e)


async def safe_edit(cb: CallbackQuery, text, kb):
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            await cb.message.answer(text, reply_markup=kb)


@router.message(CommandStart())
async def cmd_start(m: Message):
    await m.answer(views.START_TEXT, reply_markup=views.START_KB)


@router.message(Command("rules"))
async def cmd_rules(m: Message):
    await m.answer(views.RULES_TEXT)


@router.message(Command("report"))
async def cmd_report(m: Message):
    g = GAMES.get(m.from_user.id)
    if not g or not g["G"]["log"]:
        await m.answer("Пока нечего разбирать. Начните игру: /start")
        return
    await m.answer(render_report(g["G"]))


@router.message(Command("myid"))
async def cmd_myid(m: Message):
    if m.chat.type == "private":
        await m.answer(f"Ваш Telegram ID: <b>{m.from_user.id}</b>")
    else:
        await m.answer(f"ID этого чата: <b>{m.chat.id}</b>\nВставьте его в ADMIN_ID на Render.")


@router.message(Command("stats"))
async def cmd_stats(m: Message):
    if admin_id() not in (m.chat.id, m.from_user.id):
        await m.answer("Эта команда только для автора бота.")
        return
    started = len(GAMES)
    if not RESULTS:
        await m.answer(f"С последнего перезапуска законченных игр нет. Начато игр: {started}.")
        return
    ok = [r for r in RESULTS if not r["bankrupt"]]
    avg = sum(r["ratio"] for r in ok) / len(ok) if ok else 0
    best = sorted(ok, key=lambda r: -r["ratio"])[:5]
    lines = ["📈 <b>Статистика с последнего перезапуска</b>",
             f"Начато игр: {started} · закончено: {len(RESULTS)}",
             f"Банкротств: {len(RESULTS) - len(ok)} · средний счёт выживших: {nf(avg, 2)}×", "",
             "<b>Лучшие</b>"] + [f"{i + 1}. {r['name']} — {nf(r['ratio'], 2)}× ({r['grade']})" for i, r in enumerate(best)]
    await m.answer("\n".join(lines))


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(F.data == "rules")
async def cb_rules(cb: CallbackQuery):
    await cb.answer()
    await cb.message.answer(views.RULES_TEXT)


@router.callback_query(F.data == "start")
async def cb_start(cb: CallbackQuery):
    G = new_game()
    D = defaults(G)
    GAMES[cb.from_user.id] = {"G": G, "D": D, "R": None, "mid": None, "board": None}
    await cb.answer("Поехали!")
    sent = await cb.message.answer(views.play_text(G, D), reply_markup=views.play_kb(G, D))
    GAMES[cb.from_user.id]["mid"] = sent.message_id
    await log_event(cb.bot, cb.from_user, "▶️ Начал(а) новую игру")


@router.callback_query(F.data.startswith("set:"))
async def cb_set(cb: CallbackQuery):
    g = GAMES.get(cb.from_user.id)
    if not g or g["G"]["over"] or g["G"]["q"] >= NQ:
        await cb.answer("Игра не идёт. Нажмите /start", show_alert=True)
        return
    _, key, val = cb.data.split(":")
    v = int(val)
    G, D = g["G"], g["D"]
    if key == "ev" and not (current_event(G).get("choices") and 0 <= v < len(current_event(G)["choices"])):
        await cb.answer("Это решение уже неактуально")
        return
    if key != "ev" and not allowed(G, key, v):
        await cb.answer("Сейчас недоступно", show_alert=True)
        return
    D[key] = v
    await cb.answer()
    await safe_edit(cb, views.play_text(G, D), views.play_kb(G, D))


@router.callback_query(F.data == "close")
async def cb_close(cb: CallbackQuery):
    g = GAMES.get(cb.from_user.id)
    if not g or g["G"]["over"] or g["G"]["q"] >= NQ:
        await cb.answer("Игра не идёт. Нажмите /start", show_alert=True)
        return
    ql = q_label(g["G"]["q"])
    G, pl = step(g["G"], g["D"])
    g["G"], g["R"] = G, pl
    await cb.answer()
    # убираем кнопки у старого хода, чтобы его нельзя было закрыть дважды
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await cb.message.answer(views.result_text(G, pl, ql), reply_markup=views.result_kb(G))
    e = G["log"][-1]
    ch = e["ev"]["choices"][e["d"]["ev"]]["t"] if e["ev"].get("choices") else "—"
    await log_event(cb.bot, cb.from_user,
                    f"📕 <b>Ход {e['q'] + 1}</b> · {esc(e['ev']['title'])} → {esc(ch)}\n"
                    f"Вложил {e['d']['capex']}, кредит {e['d']['debt']:+}, дивиденды {e['d']['div']}\n"
                    f"Прибыль {sg(pl['ni'], 1)}, деньги {nf(pl['cash'])}, долг/EBITDA {nf(min(pl['lev'], 99), 1)}"
                    + (" · 🔴 кассовый разрыв" if pl["forced"] else "") + (f"\n💀 {G['over']}" if G["over"] else ""))
    # Совет директоров в конце 1-го и 2-го года
    if llm.enabled() and G["q"] in (4, 8) and not G["over"]:
        await cb.bot.send_chat_action(cb.message.chat.id, "typing")
        question = await llm.board_question(G)
        if question:
            g["board"] = question
            await log_event(cb.bot, cb.from_user, f"🏛 Вопрос совета: {question}")
            await cb.message.answer(
                f"🏛 <b>Совет директоров</b>\n{question}\n\n<i>Ответьте своими словами одним сообщением.</i>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                    text="Пропустить", callback_data="skipboard")]]))


@router.callback_query(F.data == "next")
async def cb_next(cb: CallbackQuery):
    g = GAMES.get(cb.from_user.id)
    if not g:
        await cb.answer("Нажмите /start", show_alert=True)
        return
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    g["board"] = None
    G = g["G"]
    if G["q"] >= NQ or G["over"]:
        await cb.message.answer_photo(BufferedInputFile(views.chart_png(G), "capital.png"),
                                      caption=views.end_text(G))
        report = render_report(G)
        await cb.message.answer(report)
        await notify_admin(cb.bot, cb.from_user, G, g)
        if llm.enabled():
            await cb.bot.send_chat_action(cb.message.chat.id, "typing")
            review = await llm.final_review(G, report)
            if review:
                await cb.message.answer(f"🧑‍🏫 <b>Комментарий наставника</b>\n{review}")
                await log_event(cb.bot, cb.from_user, f"🧑‍🏫 Комментарий наставника:\n{review}")
        await cb.message.answer(f"<i>Поделиться:</i>\n<code>{views.share_text(G)}</code>",
                                reply_markup=views.end_kb())
    else:
        g["D"] = defaults(G)
        sent = await cb.message.answer(views.play_text(G, g["D"]), reply_markup=views.play_kb(G, g["D"]))
        g["mid"] = sent.message_id


@router.callback_query(F.data == "report")
async def cb_report(cb: CallbackQuery):
    g = GAMES.get(cb.from_user.id)
    await cb.answer()
    if g and g["G"]["log"]:
        await cb.message.answer(render_report(g["G"]))


@router.callback_query(F.data == "skipboard")
async def cb_skipboard(cb: CallbackQuery):
    g = GAMES.get(cb.from_user.id)
    if g:
        g["board"] = None
    await cb.answer("Пропущено")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


async def show_play(m: Message, bot: Bot, g):
    """Убираем кнопки у прежнего экрана хода и присылаем обновлённый."""
    if g.get("mid"):
        try:
            await bot.edit_message_reply_markup(chat_id=m.chat.id, message_id=g["mid"], reply_markup=None)
        except TelegramBadRequest:
            pass
    sent = await m.answer(views.play_text(g["G"], g["D"]), reply_markup=views.play_kb(g["G"], g["D"]))
    g["mid"] = sent.message_id


HELP_TEXT = ("Не понял решение. Напишите, например: <i>вложить 45</i>, <i>взять 70</i>, "
             "<i>погасить 30</i>, <i>дивиденды 5</i>. Можно несколько сразу.")


@router.message(F.chat.type == "private", F.text & ~F.text.startswith("/"))
async def on_text(m: Message, bot: Bot):
    """Текст игрока: ответ совету директоров, решение своими словами или вопрос."""
    g = GAMES.get(m.from_user.id)
    await log_event(bot, m.from_user, f"💬 {esc(m.text)}")

    async def reply(text, **kw):
        await m.answer(text, **kw)
        await log_event(bot, m.from_user, "🤖 " + text)

    if not g or g["G"]["over"] or g["G"]["q"] >= NQ:
        if llm.enabled() and g:
            await bot.send_chat_action(m.chat.id, "typing")
            answer_text = await llm.answer(m.text, g["G"])
            if answer_text:
                await reply(answer_text + "\n\n<i>Новая игра: /start</i>")
                return
        await reply("Чтобы начать игру, нажмите /start")
        return

    # 1. Ответ совету директоров
    if g.get("board"):
        question, g["board"] = g["board"], None
        g.setdefault("answers", []).append((question, m.text[:600]))
        await bot.send_chat_action(m.chat.id, "typing")
        fb = await llm.board_feedback(question, m.text, g["G"])
        await reply(f"🏛 <b>Совет директоров</b>\n{fb}" if fb else "Совет принял ваш ответ к сведению.")
        return

    # 2. Простые команды распознаём без нейросети
    changes, errors = parse_decision(m.text, g["G"])

    # 3. Сложная фраза или вопрос — нейросеть
    if not changes and not errors and llm.enabled():
        await bot.send_chat_action(m.chat.id, "typing")
        raw = await llm.understand(m.text, g["G"], g["D"])
        if raw and raw["question"]:
            answer_text = await llm.answer(m.text, g["G"], g["D"])
            await reply(f"🧑‍🏫 {answer_text}" if answer_text else "Не получилось ответить, попробуйте ещё раз.")
            return
        if raw:
            changes, errors = validate(raw, g["G"])

    if not changes and not errors:
        await reply(HELP_TEXT + ("\nА ещё можно задать вопрос, например: <i>что такое EBITDA?</i>"
                                    if llm.enabled() else ""))
        return
    g["D"].update(changes)
    if errors:
        await reply("⚠️ " + "\n⚠️ ".join(errors))
    if changes:
        await show_play(m, bot, g)
        D = g["D"]
        await log_event(bot, m.from_user, f"🤖 Понял: вложить {D['capex']}, кредит {D['debt']:+}, дивиденды {D['div']}"
                        + (f", реакция {D['ev'] + 1}" if "ev" in changes else ""))


async def main():
    logging.basicConfig(level=logging.INFO)
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Укажите токен: BOT_TOKEN=123:ABC python bot.py")
    # Если задан PROXY, ходим в Telegram через него
    proxy = os.getenv("PROXY")
    session = None
    if proxy:
        from aiogram.client.session.aiohttp import AiohttpSession
        session = AiohttpSession(proxy=proxy)
    bot = Bot(token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.set_my_commands([
        BotCommand(command="start", description="Новая игра"),
        BotCommand(command="rules", description="Как считается"),
        BotCommand(command="report", description="Разбор последней игры"),
    ])

    # На Render (или любом хостинге с адресом) работаем через вебхук, иначе через polling
    base_url = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if base_url:
        from aiohttp import web
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

        secret = hashlib.sha256(token.encode()).hexdigest()[:32]
        path = f"/tg/{secret}"
        app = web.Application()

        async def health(_request):
            return web.Response(text="Findirector bot is running")
        app.router.add_get("/", health)
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=path)
        setup_application(app, dp, bot=bot)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()
        await bot.set_webhook(base_url.rstrip("/") + path, secret_token=secret, drop_pending_updates=True)
        logging.info("Webhook mode: %s", base_url)
        await asyncio.Event().wait()
    else:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
