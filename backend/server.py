import os
import sqlite3
import secrets
import random
import time
import urllib.request
import json
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import Flask, request, jsonify, Response, abort, g

# ==========================================
# SOZLAMALAR (Rano Shop)
# ==========================================
BOT_TOKEN = "9270603810:AAH2cnQWlfqY0yctjUEJojNbdS2nBvQjHtg"
BOT_USERNAME = "Rano_shopBOT"
CHANNEL_USERNAME = "Rano_shop5"
ADMIN_IDS = {125122466, 7433342765}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "rano_shop.db")
IMG_DIR = os.path.join(BASE_DIR, "images")
os.makedirs(IMG_DIR, exist_ok=True)

TASHKENT_TZ = timezone(timedelta(hours=5))

app = Flask(__name__)

# ==========================================
# TELEGRAMGA XABAR YUBORISH FUNKSIYASI
# ==========================================
def tg_send(chat_id, text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception:
        pass

# ==========================================
# CORS (APK ilovadan ulanish uchun)
# ==========================================
@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
    return response

@app.route("/api/<path:_>", methods=["OPTIONS"])
def options_handler(_):
    return ("", 204)

# ==========================================
# MA'LUMOTLAR BAZASI (SQLite)
# ==========================================
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    db = sqlite3.connect(DB_PATH)
    c = db.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT,
            username TEXT,
            created_at INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            pin TEXT,
            user_id INTEGER,
            created_at INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            price TEXT,
            descr TEXT,
            img_path TEXT,
            created_at INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount INTEGER,
            item TEXT,
            due INTEGER,
            sent INTEGER DEFAULT 0,
            created_at INTEGER
        )
    """)
    db.commit()
    db.close()

init_db()

# ==========================================
# AVTORIZATSIYA
# ==========================================
def get_current_user():
    token = request.headers.get("Authorization", "").strip()
    if not token:
        return None
    db = get_db()
    row = db.execute("""
        SELECT u.id, u.name, u.username
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ?
    """, (token,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "name": row["name"] or "Foydalanuvchi",
        "username": row["username"] or "",
        "admin": row["id"] in ADMIN_IDS
    }

def auth_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = get_current_user()
        if not u:
            return jsonify({"error": "Avtorizatsiyadan o'ting"}), 401
        g.user = u
        return f(*args, **kwargs)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = get_current_user()
        if not u:
            return jsonify({"error": "Avtorizatsiyadan o'ting"}), 401
        if not u["admin"]:
            return jsonify({"error": "Faqat admin uchun"}), 403
        g.user = u
        return f(*args, **kwargs)
    return wrapper

# ==========================================
# ASOSIY SAHIFA (API tekshiruvi)
# ==========================================
@app.route("/")
def index():
    return jsonify({"status": "ok", "app": "Rano Shop API"})

# ==========================================
# TELEGRAM WEBHOOK (/webhook)
# ==========================================
@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return jsonify({"ok": True})

    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    chat_id = chat.get("id")
    uid = user.get("id")
    text = (msg.get("text") or "").strip()

    if not chat_id or not uid or not text.startswith("/start"):
        return jsonify({"ok": True})

    first_name = user.get("first_name") or ""
    last_name = user.get("last_name") or ""
    full_name = f"{first_name} {last_name}".strip() or "Mijoz"
    username = user.get("username") or ""

    parts = text.split(maxsplit=1)
    token = parts[1].strip() if len(parts) > 1 else ""

    db = get_db()
    db.execute("""
        INSERT INTO users (id, name, username, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name, username=excluded.username
    """, (uid, full_name, username, int(time.time())))

    if token:
        row = db.execute("SELECT user_id FROM sessions WHERE token = ?", (token,)).fetchone()
        if not row:
            db.commit()
            tg_send(chat_id, "Kod eskirgan yoki noto'g'ri. Iltimos, Rano Shop ilovasiga qaytib qaytadan urinib ko'ring.")
            return jsonify({"ok": True})

        if row["user_id"] == uid:
            db.commit()
            tg_send(chat_id, "Siz allaqachon ro'yxatdan o'tgansiz! Ilovaga qaytishingiz mumkin.")
            return jsonify({"ok": True})

        db.execute("UPDATE sessions SET user_id = ? WHERE token = ?", (uid, token))
        db.commit()
        tg_send(chat_id, "Siz muvaffaqiyatli ro'yxatdan o'tdingiz! Rano Shop ilovasiga qaytishingiz mumkin.")
    else:
        db.commit()
        tg_send(chat_id, "Kirish uchun Rano Shop ilovasidagi «Telegram orqali ro'yxatdan o'tish» tugmasini bosing.")

    return jsonify({"ok": True})

# ==========================================
# SESSIYA VA PROFIL
# ==========================================
@app.route("/api/session", methods=["POST"])
def create_session():
    token = secrets.token_urlsafe(24)
    pin = str(random.randint(1000, 9999))
    now = int(time.time())
    db = get_db()
    db.execute(
        "INSERT INTO sessions (token, pin, user_id, created_at) VALUES (?, ?, NULL, ?)",
        (token, pin, now)
    )
    db.commit()
    link = f"https://t.me/{BOT_USERNAME}?start={token}"
    return jsonify({"token": token, "pin": pin, "link": link})

@app.route("/api/me", methods=["GET"])
@auth_required
def api_me():
    return jsonify(g.user)

# ==========================================
# MAHSULOTLAR
# ==========================================
@app.route("/api/products", methods=["GET"])
@auth_required
def list_products():
    db = get_db()
    rows = db.execute("SELECT id, title, price, descr FROM products ORDER BY id DESC").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/products/<int:pid>", methods=["DELETE"])
@admin_required
def delete_product(pid):
    db = get_db()
    row = db.execute("SELECT img_path FROM products WHERE id = ?", (pid,)).fetchone()
    if row and row["img_path"] and os.path.exists(row["img_path"]):
        try:
            os.remove(row["img_path"])
        except OSError:
            pass
    db.execute("DELETE FROM products WHERE id = ?", (pid,))
    db.commit()
    return jsonify({"ok": True})

@app.route("/img/<int:pid>", methods=["GET"])
def product_image(pid):
    db = get_db()
    row = db.execute("SELECT img_path FROM products WHERE id = ?", (pid,)).fetchone()
    if not row or not row["img_path"] or not os.path.exists(row["img_path"]):
        abort(404)
    with open(row["img_path"], "rb") as f:
        data = f.read()
    return Response(data, mimetype="image/jpeg")

# ==========================================
# ADMIN: FOYDALANUVCHILAR
# ==========================================
@app.route("/api/users", methods=["GET"])
@admin_required
def list_users():
    db = get_db()
    rows = db.execute("SELECT id, name, username FROM users ORDER BY created_at DESC").fetchall()
    return jsonify([dict(r) for r in rows])

# ==========================================
# ADMIN: QARZLAR
# ==========================================
def parse_due(unit, when_str):
    now = datetime.now(TASHKENT_TZ)
    when_str = str(when_str or "").strip()
    if unit == "date":
        dt = datetime.strptime(when_str, "%d.%m.%Y %H:%M").replace(tzinfo=TASHKENT_TZ)
        return int(dt.timestamp())
    n = int(when_str or "1")
    if unit == "min":
        return int((now + timedelta(minutes=n)).timestamp())
    if unit == "hour":
        return int((now + timedelta(hours=n)).timestamp())
    return int((now + timedelta(days=n)).timestamp())

@app.route("/api/debts", methods=["GET"])
@admin_required
def list_debts():
    db = get_db()
    rows = db.execute("""
        SELECT d.id, d.user_id, d.amount, d.item, d.due, d.sent,
               u.name, u.username
        FROM debts d
        LEFT JOIN users u ON u.id = d.user_id
        ORDER BY d.due ASC
    """).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/debts", methods=["POST"])
@admin_required
def add_debt():
    data = request.get_json(silent=True) or {}
    try:
        user_id = int(data.get("user_id"))
        amount = int(data.get("amount"))
        item = str(data.get("item") or "").strip()
        unit = str(data.get("unit") or "day")
        due = parse_due(unit, data.get("when"))
    except Exception:
        return jsonify({"error": "Ma'lumotlar noto'g'ri kiritilgan"}), 400

    db = get_db()
    db.execute(
        "INSERT INTO debts (user_id, amount, item, due, sent, created_at) VALUES (?, ?, ?, ?, 0, ?)",
        (user_id, amount, item, due, int(time.time()))
    )
    db.commit()
    return jsonify({"ok": True})

@app.route("/api/debts/<int:did>", methods=["DELETE"])
@admin_required
def delete_debt(did):
    db = get_db()
    db.execute("DELETE FROM debts WHERE id = ?", (did,))
    db.commit()
    return jsonify({"ok": True})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)

