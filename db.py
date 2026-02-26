#!/usr/bin/env python3
"""
AMBAR — MongoDB User Database
All user data is stored here. One document per user, upserted on every event.
"""
import os, logging
from datetime import datetime
from dotenv import load_dotenv
from typing import Optional, List
from pymongo import MongoClient, DESCENDING
from pymongo.collection import Collection

load_dotenv()
log = logging.getLogger(__name__)

MONGO_URI = os.getenv("MONGO_URI", "")
_client   = None
_db       = None

def get_db():
    global _client, _db
    if _db is None:
        if not MONGO_URI:
            log.warning("MONGO_URI not set — DB disabled")
            return None
        _client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        _db     = _client["ambar"]
    return _db

def users_col() -> Optional[Collection]:
    db = get_db()
    return db["users"] if db is not None else None

def orders_col() -> Optional[Collection]:
    db = get_db()
    return db["orders"] if db is not None else None

# ─────────────────────────────────────────────────────────────────────────────
# User upsert — called on /start. Creates user if new, updates last_seen if not.
# ─────────────────────────────────────────────────────────────────────────────
def upsert_user(tg_user, lang: str = "ru"):
    col = users_col()
    if col is None:
        return

    now = datetime.utcnow()
    uid = tg_user.id

    col.update_one(
        {"telegram_id": uid},
        {
            "$setOnInsert": {
                "telegram_id":  uid,
                "first_seen":   now,
                "orders_total": 0,
                "orders_done":  0,
                "orders_declined": 0,
                "total_spent":  0.0,
                "phones":       [],
                "addresses":    [],
                "support_tickets": 0,
                "is_banned":    False,
                "ban_reason":   None,
                "ban_at":       None,
                "notes":        "",
            },
            "$set": {
                "first_name":  tg_user.first_name or "",
                "last_name":   tg_user.last_name  or "",
                "username":    tg_user.username   or "",
                "full_name":   tg_user.full_name  or "",
                "lang":        lang,
                "last_seen":   now,
            }
        },
        upsert=True
    )

# ─────────────────────────────────────────────────────────────────────────────
# Save full order to orders collection + update user stats
# ─────────────────────────────────────────────────────────────────────────────
def save_order(order_data: dict):
    """
    Called when a new order arrives from the WebApp.
    Saves full order document and updates the user profile.
    """
    ocol = orders_col()
    ucol = users_col()
    if ocol is None:
        return

    now = datetime.utcnow()
    oid = order_data.get("order_id")
    uid = order_data.get("customer_id")

    # Save to orders collection
    ocol.update_one(
        {"order_id": oid},
        {"$set": {**order_data, "created_at": now}},
        upsert=True
    )

    if ucol is None:
        return

    # Build $addToSet for phone and address (no duplicates)
    phone   = order_data.get("phone", "")
    address = order_data.get("address", "")
    loc     = order_data.get("location", {})
    items   = order_data.get("items", [])
    total   = order_data.get("total", 0)
    tip     = order_data.get("tip", 0)

    addr_entry = {
        "address":    address,
        "lat":        loc.get("lat"),
        "lon":        loc.get("lon"),
        "office_id":  order_data.get("office_id", ""),
        "office_name":order_data.get("office_name", ""),
    }

    update = {
        "$inc": {"orders_total": 1},
        "$set": {"last_order_at": now, "last_seen": now},
        "$addToSet": {},
    }

    if phone and phone != "—":
        update["$addToSet"]["phones"] = phone
    if address and address != "—":
        update["$addToSet"]["addresses"] = addr_entry

    # Clean up empty $addToSet
    if not update["$addToSet"]:
        del update["$addToSet"]

    ucol.update_one({"telegram_id": uid}, update)

    log.info(f"DB: order {oid} saved, user {uid} updated")

# ─────────────────────────────────────────────────────────────────────────────
# Update order status (accept / decline / deliver)
# ─────────────────────────────────────────────────────────────────────────────
def update_order_status(order_id: str, status: str, operator_id: int = None):
    """
    Called by operator_bot when order status changes.
    Also updates user counters accordingly.
    """
    ocol = orders_col()
    ucol = users_col()
    now  = datetime.utcnow()

    if ocol:
        update_fields = {"status": status, "updated_at": now}
        if operator_id:
            update_fields["handled_by"] = operator_id
        ocol.update_one({"order_id": order_id}, {"$set": update_fields})

    if ucol is None:
        return

    # Find customer_id from order
    if ocol:
        order = ocol.find_one({"order_id": order_id})
        if not order:
            return
        uid   = order.get("customer_id")
        total = order.get("total", 0)

        if status == "delivered":
            ucol.update_one(
                {"telegram_id": uid},
                {"$inc": {"orders_done": 1, "total_spent": total}, "$set": {"last_seen": now}}
            )
        elif status == "declined":
            ucol.update_one(
                {"telegram_id": uid},
                {"$inc": {"orders_declined": 1}, "$set": {"last_seen": now}}
            )

    log.info(f"DB: order {order_id} → {status}")

# ─────────────────────────────────────────────────────────────────────────────
# Ban / unban
# ─────────────────────────────────────────────────────────────────────────────
def ban_user_db(uid: int, reason: str, banned_by: int):
    col = users_col()
    if col is None:
        return
    col.update_one(
        {"telegram_id": uid},
        {"$set": {"is_banned": True, "ban_reason": reason, "ban_at": datetime.utcnow(), "banned_by": banned_by}},
        upsert=True
    )

def unban_user_db(uid: int):
    col = users_col()
    if col is None:
        return
    col.update_one(
        {"telegram_id": uid},
        {"$set": {"is_banned": False, "ban_reason": None, "ban_at": None}}
    )

# ─────────────────────────────────────────────────────────────────────────────
# Support ticket counter
# ─────────────────────────────────────────────────────────────────────────────
def increment_support_ticket(uid: int):
    col = users_col()
    if col is None:
        return
    col.update_one(
        {"telegram_id": uid},
        {"$inc": {"support_tickets": 1}, "$set": {"last_seen": datetime.utcnow()}},
        upsert=True
    )

# ─────────────────────────────────────────────────────────────────────────────
# Lookup helpers (optional use)
# ─────────────────────────────────────────────────────────────────────────────
def get_user(uid: int) -> Optional[dict]:
    col = users_col()
    if col is None:
        return None
    return col.find_one({"telegram_id": uid}, {"_id": 0})

def get_all_users(limit: int = 100) -> list:
    col = users_col()
    if col is None:
        return []
    return list(col.find({}, {"_id": 0}).sort("last_seen", DESCENDING).limit(limit))