#!/usr/bin/env python3
"""AMBAR Customer Bot — opens mini app, receives orders, ban check"""
import os, json, time, asyncio, logging
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

load_dotenv()
BOT_TOKEN          = os.getenv("BOT_TOKEN", "")
OPERATOR_BOT_TOKEN = os.getenv("OPERATOR_BOT_TOKEN", "")
OPERATOR_IDS       = [int(x.strip()) for x in os.getenv("OPERATOR_IDS","").split(",") if x.strip().isdigit()]
WEBAPP_URL         = os.getenv("WEBAPP_URL", "")
ORDERS_FILE        = os.getenv("ORDERS_FILE", "orders.json")
BANS_FILE          = "bans.json"

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)

# ── File helpers ──────────────────────────────────────────────────────────────
def load_json(f):
    try: return json.loads(Path(f).read_text())
    except: return {}

def save_json(f, d):
    Path(f).write_text(json.dumps(d, ensure_ascii=False, indent=2))

def is_banned(uid):
    return str(uid) in load_json(BANS_FILE)

def load_orders(): return load_json(ORDERS_FILE)
def save_order(oid, data):
    o = load_orders(); o[oid] = data; save_json(ORDERS_FILE, o)
def update_order(oid, **kw):
    o = load_orders()
    if oid in o: o[oid].update(kw); save_json(ORDERS_FILE, o)

# ── Keyboards ─────────────────────────────────────────────────────────────────
def kb_open(lang="ru"):
    label = "🍾 Открыть AMBAR" if lang == "ru" else "🍾 Open AMBAR"
    return ReplyKeyboardMarkup([[KeyboardButton(label, web_app=WebAppInfo(url=WEBAPP_URL))]], resize_keyboard=True)

def kb_review(cid, lang):
    return InlineKeyboardMarkup([[InlineKeyboardButton(str(i), callback_data=f"rev_{i}_{cid}_{lang}") for i in range(1, 6)]])

# ── Handlers ──────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_banned(uid):
        await update.message.reply_text("🚫 *Ваш аккаунт заблокирован.*\n\nОбратитесь в поддержку.", parse_mode="Markdown")
        return
    lang = ctx.user_data.get("lang", "ru")
    name = update.effective_user.first_name
    text = (
        f"👋 Добро пожаловать в *AMBAR*, {name}!\n\n🍾 Премиальная доставка напитков.\n\nНажмите кнопку ниже чтобы открыть каталог."
        if lang == "ru" else
        f"👋 Welcome to *AMBAR*, {name}!\n\n🍾 Premium spirits delivery.\n\nTap the button below to open the catalog."
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=kb_open(lang))

async def handle_webapp(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_banned(uid):
        await update.effective_message.reply_text("🚫 Ваш аккаунт заблокирован.")
        return

    raw = update.effective_message.web_app_data
    if not raw: return
    try: data = json.loads(raw.data)
    except Exception as e: log.error(f"WebApp parse: {e}"); return

    lang = data.get("lang", "ru")
    ctx.user_data["lang"] = lang
    u = update.effective_user

    if data.get("action") != "order": return

    oid       = data.get("order_id", f"AMB{int(time.time())%100000:05d}")
    items     = data.get("items", [])
    phone     = data.get("phone", "—")
    address   = data.get("address", "—")
    tip       = data.get("tip", 0)
    total     = data.get("total", 0)
    loc       = data.get("location", {})
    office_id = data.get("office_id", "office_central")
    office_nm = data.get("office_name", "Ambar")

    item_lines = "\n".join(f"  • {i['name']} ×{i['qty']} = {i.get('line_total', i['price']*i['qty'])} AED" for i in items)

    save_order(oid, {
        "order_id": oid, "customer_id": uid,
        "customer_name": u.full_name, "username": u.username or "—",
        "phone": phone, "address": address, "location": loc,
        "items": items, "item_lines": item_lines,
        "tip": tip, "total": total, "lang": lang,
        "office_id": office_id, "office_name": office_nm,
        "status": "pending", "timestamp": datetime.now().isoformat(),
    })

    # Confirm to customer
    confirm = (
        f"✅ *Заказ #{oid} оформлен!*\n\n🏠 {address}\n📞 {phone}\n\n⏳ Оператор позвонит вам для подтверждения."
        if lang == "ru" else
        f"✅ *Order #{oid} placed!*\n\n🏠 {address}\n📞 {phone}\n\n⏳ Our operator will call you to confirm."
    )
    await update.effective_message.reply_text(confirm, parse_mode="Markdown", reply_markup=kb_open(lang))

    # Build operator message
    loc_str = f"\n📍 {loc.get('lat','?'):.5f}, {loc.get('lon','?'):.5f}" if loc.get("lat") else ""
    op_text = (
        f"🆕 *НОВЫЙ ЗАКАЗ #{oid}*\n\n"
        f"🏢 Офис: *{office_nm}*\n\n"
        f"👤 *{u.full_name}*\n"
        f"📞 `{phone}`\n"
        f"🔗 @{u.username or '—'} | ID: `{uid}`\n"
        f"🏠 Адрес: {address}{loc_str}\n\n"
        f"🛒 *Позиции:*\n{item_lines}\n\n"
        f"🎁 Чаевые: {tip} AED\n"
        f"💰 *Итого: {total} AED*"
    )
    op_kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Принять",   callback_data=f"acc_{oid}_{uid}"),
            InlineKeyboardButton("❌ Отклонить", callback_data=f"dec_{oid}_{uid}"),
        ],
        [
            InlineKeyboardButton("✏️ Редактировать", callback_data=f"edit_{oid}"),
            InlineKeyboardButton("📍 Геолокация",    callback_data=f"loc_{oid}"),
        ],
        [InlineKeyboardButton("🚫 Забанить клиента", callback_data=f"ban_{oid}_{uid}")],
    ])

    # Find operators for this office
    from config_offices import OFFICE_OPERATORS
    operators = OFFICE_OPERATORS.get(office_id, OPERATOR_IDS)
    if not operators:
        operators = OPERATOR_IDS

    for op_id in operators:
        try:
            op_app = Application.builder().token(OPERATOR_BOT_TOKEN).build()
            async with op_app:
                await op_app.bot.send_message(op_id, op_text, parse_mode="Markdown", reply_markup=op_kb)
        except Exception as e:
            log.error(f"Operator notify {op_id}: {e}")

async def cb_review(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    parts = q.data.split("_")
    score, lang = parts[1], (parts[3] if len(parts) > 3 else "ru")
    msg = f"🙏 Спасибо за оценку {score}/5!" if lang == "ru" else f"🙏 Thank you for rating {score}/5!"
    try: await q.delete_message()
    except: pass
    await ctx.bot.send_message(q.from_user.id, msg, reply_markup=kb_open(lang))

async def fallback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if is_banned(update.effective_user.id):
        await update.message.reply_text("🚫 Ваш аккаунт заблокирован.")
        return
    await cmd_start(update, ctx)

def main():
    if not BOT_TOKEN: print("❌ BOT_TOKEN missing"); return
    if not WEBAPP_URL: print("❌ WEBAPP_URL missing"); return
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, handle_webapp))
    app.add_handler(CallbackQueryHandler(cb_review, pattern=r"^rev_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, fallback))
    log.info("🍾 AMBAR Customer Bot started!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
