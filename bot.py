#!/usr/bin/env python3
"""AMBAR Customer Bot — opens mini app, receives orders, ban check"""
import os, json, time, asyncio, logging
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

from db import upsert_user, save_order as db_save_order

load_dotenv()
BOT_TOKEN          = os.getenv("BOT_TOKEN", "")
OPERATOR_BOT_TOKEN = os.getenv("OPERATOR_BOT_TOKEN", "")
OPERATOR_IDS       = [int(x.strip()) for x in os.getenv("OPERATOR_IDS","").split(",") if x.strip().isdigit()]
WEBAPP_URL         = os.getenv("WEBAPP_URL", "")
ORDERS_FILE        = os.getenv("ORDERS_FILE", "orders.json")
BANS_FILE          = "bans.json"
ADDRESSES_FILE     = "addresses.json"
CATALOG_FILE       = "catalog.json"
STOCK_FILE         = "stock.json"
SUPPORT_BOT_USERNAME = "ambar_support_bot"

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

# ── Saved addresses ───────────────────────────────────────────────────────────
def save_user_address(uid, addr_entry):
    all_addr = load_json(ADDRESSES_FILE)
    uid_str  = str(uid)
    lst      = all_addr.get(uid_str, [])
    exists   = [a for a in lst if a.get("address","").strip().lower() == addr_entry.get("address","").strip().lower()]
    if not exists:
        lst.insert(0, addr_entry)
        lst = lst[:5]
    all_addr[uid_str] = lst
    save_json(ADDRESSES_FILE, all_addr)

# ── Stock helpers ─────────────────────────────────────────────────────────────
def load_stock():
    stock = load_json(STOCK_FILE)
    if not stock:
        try:
            catalog = json.loads(Path(CATALOG_FILE).read_text())
            stock = {p["id"]: p.get("stockQty", 0) for p in catalog}
            save_json(STOCK_FILE, stock)
        except: pass
    return stock

def deduct_stock(items):
    stock = load_stock()
    for item in items:
        if stock.get(item["id"], 0) < item["qty"]:
            return False
    for item in items:
        stock[item["id"]] = max(0, stock.get(item["id"], 0) - item["qty"])
    save_json(STOCK_FILE, stock)
    try:
        catalog = json.loads(Path(CATALOG_FILE).read_text())
        for p in catalog:
            qty = stock.get(p["id"], 0)
            p["stockQty"] = qty
            p["stock"] = qty > 0
        Path(CATALOG_FILE).write_text(json.dumps(catalog, ensure_ascii=False, indent=2))
    except: pass
    return True

# ── Keyboards ─────────────────────────────────────────────────────────────────
def kb_open(lang="ru"):
    catalog_label = "🍾 Оформить заказ" if lang == "ru" else "🍾 Place Order"
    support_label = "🆘 Поддержка" if lang == "ru" else "🆘 Support"
    row = [KeyboardButton(catalog_label, web_app=WebAppInfo(url=WEBAPP_URL))]
    if SUPPORT_BOT_USERNAME:
        row.append(KeyboardButton(support_label))
    return ReplyKeyboardMarkup([row], resize_keyboard=True)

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
    upsert_user(update.effective_user, lang=lang)
    text = (
        f"👋 Привет, {name}!\n\n"
        f"Добро пожаловать в *AMBAR* — премиальная доставка spirits прямо к вашей двери.\n\n"
        f"✨ *Почему выбирают нас:*\n"
        f"⚡️ Быстрая доставка — привезём в кратчайшие сроки\n"
        f"🥃 Тщательно подобранный ассортимент — только проверенные бренды и редкие позиции\n"
        f"💎 Честные цены — premium качество без лишних наценок\n\n"
        f"Нажмите кнопку ниже, чтобы оформить заказ 👇"
        if lang == "ru" else
        f"👋 Hey, {name}!\n\n"
        f"Welcome to *AMBAR* — premium spirits delivery, right to your door.\n\n"
        f"✨ *Why choose us:*\n"
        f"⚡️ Fast delivery — we'll be there in no time\n"
        f"🥃 Curated selection — trusted brands and rare finds\n"
        f"💎 Fair pricing — premium quality, no unnecessary markups\n\n"
        f"Tap the button below to place your order 👇"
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
    save_addr = data.get("save_address", False)
    comment   = data.get("comment", "")

    item_lines = "\n".join(f"  • {i['name']} ×{i['qty']} = {i.get('line_total', i['price']*i['qty'])} AED" for i in items)

    # Save address if requested
    if save_addr and address and address != "—":
        save_user_address(uid, {
            "label":       data.get("address_label", address),
            "address":     address,
            "lat":         loc.get("lat", 0),
            "lon":         loc.get("lon", 0),
            "office_id":   office_id,
            "office_name": office_nm,
        })

    save_order(oid, {
        "order_id": oid, "customer_id": uid,
        "customer_name": u.full_name, "username": u.username or "—",
        "phone": phone, "address": address, "location": loc,
        "items": items, "item_lines": item_lines,
        "tip": tip, "total": total, "lang": lang,
        "office_id": office_id, "office_name": office_nm,
        "comment": comment,
        "status": "pending", "timestamp": datetime.now().isoformat(),
    })

    db_save_order({
        "order_id": oid, "customer_id": uid,
        "customer_name": u.full_name, "username": u.username or "—",
        "phone": phone, "address": address, "location": loc,
        "items": items, "tip": tip, "total": total, "lang": lang,
        "office_id": office_id, "office_name": office_nm,
        "comment": comment, "status": "pending",
    })

    if lang == "ru":
        item_lines_str = "\n".join(f"  • {i['name']} ×{i['qty']} = {i.get('line_total', i['price']*i['qty'])} AED" for i in items)
        confirm = (
            f"✅ *Заказ #{oid} оформлен!*\n\n"
            f"🏠 {address}\n"
            f"📞 {phone}\n\n"
            f"🛒 *Позиции:*\n{item_lines_str}\n\n"
            f"🎁 Чаевые: {tip} AED\n"
            f"💰 *Итого: {total} AED*\n\n"
            f"⏳ Оператор позвонит вам для подтверждения."
        )
    else:
        item_lines_str = "\n".join(f"  • {i['name']} ×{i['qty']} = {i.get('line_total', i['price']*i['qty'])} AED" for i in items)
        confirm = (
            f"✅ *Order #{oid} placed!*\n\n"
            f"🏠 {address}\n"
            f"📞 {phone}\n\n"
            f"🛒 *Items:*\n{item_lines_str}\n\n"
            f"🎁 Tip: {tip} AED\n"
            f"💰 *Total: {total} AED*\n\n"
            f"⏳ Our operator will call you to confirm."
        )
    await update.effective_message.reply_text(confirm, parse_mode="Markdown", reply_markup=kb_open(lang))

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
        + (f"\n\n💬 *Комментарий:* {comment}" if comment else "")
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

    from telegram import Bot as TGBot
    op_bot = TGBot(token=OPERATOR_BOT_TOKEN)
    async with op_bot:
        for op_id in OPERATOR_IDS:
            try:
                await op_bot.send_message(op_id, op_text, parse_mode="Markdown", reply_markup=op_kb)
                log.info(f"Notified operator {op_id} for order {oid}")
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
    text = update.message.text or ""
    if SUPPORT_BOT_USERNAME and text in ("🆘 Поддержка", "🆘 Support"):
        lang = ctx.user_data.get("lang", "ru")
        label = "🆘 Открыть поддержку" if lang == "ru" else "🆘 Open Support"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(label, url=f"https://t.me/{SUPPORT_BOT_USERNAME}")]])
        msg = "💬 Напишите нам в поддержку:" if lang == "ru" else "💬 Contact our support:"
        await update.message.reply_text(msg, reply_markup=kb)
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