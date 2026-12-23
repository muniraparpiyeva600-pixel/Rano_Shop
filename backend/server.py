import os, re, time, html, random, secrets, sqlite3, threading
from datetime import datetime, timezone, timedelta
from functools import wraps
import requests, telebot
from telebot import types
from flask import Flask, request, jsonify, Response, abort, g

TOKEN = "9270603810:AAH2cnQWlfqY0yctjUEJojNbdS2nBvQjHtg"
BOT_USERNAME = "Rano_shopBOT"
CHANNEL = "Rano_shop5"
ADMINS = {125122466, 7433342765}
PORT = int(os.environ.get("PORT", 8080))
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shop.db")
TZ = timezone(timedelta(hours=5))  # Toshkent

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

def q(sql, args=()):
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        with con:
            cur = con.execute(sql, args)
            return [dict(r) for r in cur.fetchall()] if cur.description else cur.lastrowid
    finally:
        con.close()

def init_db():
    q("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, created INTEGER)")
    q("CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, code TEXT UNIQUE, pin TEXT, tg_id INTEGER, created INTEGER)")
    q("CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY AUTOINCREMENT, msg_id INTEGER UNIQUE, file_id TEXT, title TEXT, descr TEXT, price TEXT, deleted INTEGER DEFAULT 0)")
    q("CREATE TABLE IF NOT EXISTS debts(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, item TEXT, due INTEGER, sent INTEGER DEFAULT 0)")

def save_user(u):
    name = " ".join(filter(None, [u.first_name, u.last_name]))
    q("INSERT INTO users VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, username=excluded.username",
      (u.id, name, u.username or "", int(time.time())))

# ---------- Kanal postlari ----------
def parse_post(text):
    text = (text or "").strip()
    num = r"(\d{1,3}(?:[ .,\u00a0]\d{3})+|\d+)"
    m = (re.search(r"(?:narxi?|price|цена)\s*[:\-–—]?\s*" + num + r"\s*(ming|so['’ʻ`]?m|sum|сум|\$)?", text, re.I)
         or re.search(num + r"\s*(ming(?:\s*so['’ʻ`]?m)?|so['’ʻ`]?m|sum|сум|\$)", text, re.I))
    price = "Kelishiladi"
    if m:
        n = int(re.sub(r"\D", "", m.group(1)))
        unit = (m.group(2) or "").lower()
        if unit.startswith("ming"):
            n *= 1000
        price = f"${n}" if unit == "$" else f"{n:,}".replace(",", " ") + " so'm"
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    title = next((l for l in lines if not (m and m.group(0) in l)), "Yangi mahsulot")
    return title[:80], text, price

@bot.channel_post_handler(content_types=["photo"])
@bot.edited_channel_post_handler(content_types=["photo"])
def channel_post(m):
    if (m.chat.username or "").lower() != CHANNEL.lower():
        return
    # albomdagi izohsiz qo'shimcha rasmlar alohida mahsulot bo'lmaydi
    if m.media_group_id and not m.caption:
        return
    title, descr, price = parse_post(m.caption)
    q("INSERT INTO products(msg_id,file_id,title,descr,price) VALUES(?,?,?,?,?) "
      "ON CONFLICT(msg_id) DO UPDATE SET file_id=excluded.file_id,title=excluded.title,descr=excluded.descr,price=excluded.price",
      (m.message_id, m.photo[-1].file_id, title, descr, price))

# ---------- Ro'yxatdan o'tish ----------
@bot.message_handler(commands=["start"], chat_types=["private"])
def start(m):
    save_user(m.from_user)
    arg = (m.text.split(maxsplit=1) + [""])[1]
    if arg.startswith("reg_"):
        s = q("SELECT * FROM sessions WHERE code=? AND tg_id IS NULL AND created>?", (arg[4:], int(time.time()) - 900))
        if not s:
            bot.send_message(m.chat.id, "Havola eskirgan. Ilovadan qayta urinib ko'ring.")
            return
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("✅ Tasdiqlash", callback_data="ok:" + arg[4:]))
        bot.send_message(m.chat.id, f"Ilovadagi kod: {s[0]['pin']}\n\nKod telefoningizdagi ilovada ko'rinayotgan bo'lsagina tasdiqlang. "
                         "Bu havolani sizga boshqa odam yuborgan bo'lsa, bosmang!", reply_markup=kb)
    else:
        bot.send_message(m.chat.id, "Siz muvaffaqiyatli ro'yxatdan o'tdingiz!")

@bot.callback_query_handler(func=lambda c: c.data.startswith("ok:"))
def confirm(c):
    save_user(c.from_user)
    code = c.data[3:]
    q("UPDATE sessions SET tg_id=? WHERE code=? AND tg_id IS NULL AND created>?", (c.from_user.id, code, int(time.time()) - 900))
    ok = q("SELECT 1 FROM sessions WHERE code=? AND tg_id=?", (code, c.from_user.id))
    bot.answer_callback_query(c.id)
    bot.edit_message_text("Siz muvaffaqiyatli ro'yxatdan o'tdingiz! Ilovaga qayting." if ok else "Havola eskirgan.",
                          c.message.chat.id, c.message.message_id)

# ---------- API ----------
@app.after_request
def cors(r):
    r.headers["Access-Control-Allow-Origin"] = "*"
    r.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    r.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
    return r

def auth(admin=False):
    def deco(fn):
        @wraps(fn)
        def wrap(*a, **kw):
            t = request.headers.get("Authorization", "")
            s = q("SELECT u.* FROM sessions s JOIN users u ON u.id=s.tg_id WHERE s.token=?", (t,))
            if not s:
                abort(401)
            g.user = s[0]
            if admin and g.user["id"] not in ADMINS:
                abort(403)
            return fn(*a, **kw)
        return wrap
    return deco

@app.post("/api/session")
def new_session():
    token, code, pin = secrets.token_urlsafe(32), secrets.token_hex(12), str(random.randint(1000, 9999))
    q("DELETE FROM sessions WHERE tg_id IS NULL AND created<?", (int(time.time()) - 900,))
    q("INSERT INTO sessions VALUES(?,?,?,NULL,?)", (token, code, pin, int(time.time())))
    return jsonify(token=token, pin=pin, link=f"https://t.me/{BOT_USERNAME}?start=reg_{code}")

@app.get("/api/me")
@auth()
def me():
    return jsonify(**g.user, admin=g.user["id"] in ADMINS)

@app.get("/api/products")
@auth()
def products():
    return jsonify(q("SELECT id,title,descr,price FROM products WHERE deleted=0 ORDER BY msg_id DESC"))

@app.get("/img/<int:pid>")
def image(pid):
    p = q("SELECT file_id FROM products WHERE id=? AND deleted=0", (pid,))
    if not p:
        abort(404)
    # token ilovaga chiqib ketmasligi uchun rasm server orqali beriladi
    try:
        path = bot.get_file(p[0]["file_id"]).file_path
        r = requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{path}", timeout=30)
        r.raise_for_status()
    except Exception:
        abort(502)
    return Response(r.content, mimetype="image/jpeg", headers={"Cache-Control": "max-age=86400"})

@app.delete("/api/products/<int:pid>")
@auth(admin=True)
def del_product(pid):
    q("UPDATE products SET deleted=1 WHERE id=?", (pid,))
    return jsonify(ok=True)

@app.get("/api/users")
@auth(admin=True)
def users():
    return jsonify(q("SELECT * FROM users ORDER BY created DESC"))

@app.get("/api/debts")
@auth(admin=True)
def debts():
    return jsonify(q("SELECT d.*,u.name,u.username FROM debts d JOIN users u ON u.id=d.user_id ORDER BY d.due"))

@app.post("/api/debts")
@auth(admin=True)
def add_debt():
    d = request.get_json(silent=True) or {}
    try:
        uid, amount, item = int(d["user_id"]), int(d["amount"]), str(d["item"]).strip()[:200]
        if d["unit"] == "date":
            due = int(datetime.strptime(d["when"].strip(), "%d.%m.%Y %H:%M").replace(tzinfo=TZ).timestamp())
        else:
            due = int(time.time() + float(d["when"]) * {"min": 60, "hour": 3600, "day": 86400}[d["unit"]])
        assert amount > 0 and item and due > time.time() and q("SELECT 1 FROM users WHERE id=?", (uid,))
    except Exception:
        return jsonify(error="Ma'lumotlarni tekshiring (sana: 31.12.2026 18:00, kelajakda bo'lsin)"), 400
    q("INSERT INTO debts(user_id,amount,item,due) VALUES(?,?,?,?)", (uid, amount, item, due))
    return jsonify(ok=True)

@app.delete("/api/debts/<int:did>")
@auth(admin=True)
def del_debt(did):
    q("DELETE FROM debts WHERE id=?", (did,))
    return jsonify(ok=True)

# ---------- Eslatmalar ----------
def reminder_loop():
    while True:
        try:
            for d in q("SELECT * FROM debts WHERE sent=0 AND due<=?", (int(time.time()),)):
                try:
                    money = f"{d['amount']:,}".replace(",", " ")
                    bot.send_message(d["user_id"], f"🔔 <b>Rano_shop eslatmasi</b>\n\nQarzingiz: <b>{money} so'm</b>\n"
                                     f"Tovar: {html.escape(d['item'])}\n\nIltimos, to'lovni amalga oshiring.", parse_mode="HTML")
                    q("UPDATE debts SET sent=1 WHERE id=?", (d["id"],))
                except Exception as e:
                    print("Eslatma yuborilmadi:", d["id"], type(e).__name__)
        except Exception as e:
            print("Eslatma xatosi:", type(e).__name__)
        time.sleep(30)

if __name__ == "__main__":
    init_db()
    bot.remove_webhook()
    threading.Thread(target=reminder_loop, daemon=True).start()
    threading.Thread(target=lambda: bot.infinity_polling(
        allowed_updates=["message", "callback_query", "channel_post", "edited_channel_post"]), daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, threaded=True)
