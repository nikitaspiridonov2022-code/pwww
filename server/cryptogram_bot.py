#!/usr/bin/env python3
"""Cryptogram backend + Telegram registration bot.

The Telegram bot uses the official Telegram Bot API and only exposes the
Cryptogram registration action. The HTTP API stores accounts/chats/messages
server-side and exposes a WebSocket for live chat updates.
"""
import os, json, secrets, string, sqlite3, threading, time, asyncio
from datetime import datetime, timezone
from typing import Optional
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Header, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CRYPTOGRAM_DB", os.path.join(BASE, "cryptogram.db"))
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "CryptogramRegisterBot").lstrip("@")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))
CREATOR_TELEGRAM_ID = os.environ.get("CREATOR_TELEGRAM_ID", "").strip()

app = FastAPI(title="Cryptogram API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])

db_lock = threading.Lock()
ws_clients = set()


def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db():
    with db_lock, db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS users (
          id TEXT PRIMARY KEY,
          phone TEXT UNIQUE NOT NULL,
          username TEXT UNIQUE,
          name TEXT NOT NULL,
          about TEXT DEFAULT '',
          avatar TEXT DEFAULT '',
          stars INTEGER DEFAULT 500,
          premium INTEGER DEFAULT 0,
          is_creator INTEGER DEFAULT 0,
          nft_username TEXT DEFAULT '',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
          session TEXT PRIMARY KEY,
          telegram_user_id TEXT NOT NULL,
          phone TEXT UNIQUE NOT NULL,
          code TEXT NOT NULL,
          created_at REAL NOT NULL,
          used INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS chats (
          id TEXT PRIMARY KEY,
          type TEXT NOT NULL,
          name TEXT NOT NULL,
          username TEXT DEFAULT '',
          about TEXT DEFAULT '',
          owner_id TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chat_members (
          chat_id TEXT NOT NULL,
          user_id TEXT NOT NULL,
          PRIMARY KEY(chat_id,user_id)
        );
        CREATE TABLE IF NOT EXISTS messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          chat_id TEXT NOT NULL,
          sender_id TEXT NOT NULL,
          text TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id,id);
        CREATE TABLE IF NOT EXISTS reserved_numbers (
          phone TEXT PRIMARY KEY
        );
        ''')


def now():
    return datetime.now(timezone.utc).isoformat()


def token_for(user_id):
    return secrets.token_urlsafe(32)


def make_phone():
    prefixes = ["+7", "+1", "+377"]
    while True:
        p = secrets.choice(prefixes)
        digits = ''.join(secrets.choice(string.digits) for _ in range(10))
        phone = f"{p} {digits[:3]} {digits[3:6]} {digits[6:]}"
        with db_lock, db() as con:
            exists = con.execute("SELECT 1 FROM reserved_numbers WHERE phone=?", (phone,)).fetchone()
            if not exists:
                con.execute("INSERT INTO reserved_numbers(phone) VALUES(?)", (phone,))
                return phone


def create_registration(telegram_user_id):
    phone = make_phone()
    session = secrets.token_urlsafe(18)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with db_lock, db() as con:
        con.execute("INSERT INTO sessions(session,telegram_user_id,phone,code,created_at) VALUES(?,?,?,?,?)",
                    (session, str(telegram_user_id), phone, code, time.time()))
    return session, phone, code


def telegram(method, payload=None):
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    raw = json.dumps(payload or {}).encode()
    req = Request(url, data=raw, headers={"Content-Type":"application/json"}, method="POST")
    with urlopen(req, timeout=55) as r:
        return json.loads(r.read().decode())


def send_registration(chat_id):
    session, phone, code = create_registration(chat_id)
    telegram("sendMessage", {
      "chat_id": chat_id,
      "text": ("🔐 <b>Cryptogram</b>\n\n"
                f"📱 Номер: <code>{phone}</code>\n\n"
                f"🔢 Код: <code>{code}</code>\n\n"
                f"🆔 Сессия: <code>{session}</code>\n\n"
                "Введите эти данные в Cryptogram. Код действует 15 минут."),
      "parse_mode":"HTML"
    })


def user_from_token(auth: Optional[str]):
    if not auth or not auth.startswith("Bearer "):
        raise HTTPException(401, "Требуется авторизация")
    token = auth[7:].strip()
    with db_lock, db() as con:
        # tokens are stored in a separate lightweight table created lazily
        con.execute("CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY,user_id TEXT NOT NULL,created_at REAL NOT NULL)")
        row = con.execute("SELECT user_id FROM auth_tokens WHERE token=?", (token,)).fetchone()
        if not row: raise HTTPException(401, "Недействительная сессия")
        user = con.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
    if not user: raise HTTPException(401, "Пользователь не найден")
    return user


def user_json(row):
    return {"id":row["id"],"phone":row["phone"],"username":row["username"],"name":row["name"],
            "about":row["about"],"avatar":row["avatar"],"stars":row["stars"],"premium":bool(row["premium"]),
            "isCreator":bool(row["is_creator"]),"nftUsername":row["nft_username"] or ""}


class VerifyIn(BaseModel):
    phone: str
    code: str
    session: str

class ProfileIn(BaseModel):
    name: str
    username: str
    about: str = ""
    avatar: str = ""
    phone: str = ""

class MessageIn(BaseModel):
    text: str

class ChatIn(BaseModel):
    type: str
    name: str
    username: str = ""
    about: str = ""


@app.on_event("startup")
def startup():
    init_db()

@app.get("/health")
def health():
    return {"ok":True,"service":"cryptogram","bot":bool(TOKEN)}

@app.post("/api/register/verify")
def verify(payload: VerifyIn):
    with db_lock, db() as con:
        row = con.execute("SELECT * FROM sessions WHERE session=?", (payload.session,)).fetchone()
        if not row or row["used"] or time.time()-row["created_at"] > 900:
            raise HTTPException(400, "Сессия не найдена или истекла.")
        if row["phone"] != payload.phone or row["code"] != payload.code:
            raise HTTPException(400, "Неверный номер или код.")
        user_id = "u_" + secrets.token_urlsafe(12)
        creator = bool(CREATOR_TELEGRAM_ID and str(row["telegram_user_id"]) == CREATOR_TELEGRAM_ID)
        username = "creator" if creator else "user" + secrets.token_hex(4)
        con.execute("INSERT INTO users(id,phone,username,name,stars,premium,is_creator,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (user_id,row["phone"],username,"Ваше имя" if creator else "Новый пользователь",500,int(creator),int(creator),now()))
        tok = token_for(user_id)
        con.execute("CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY,user_id TEXT NOT NULL,created_at REAL NOT NULL)")
        con.execute("INSERT INTO auth_tokens(token,user_id,created_at) VALUES(?,?,?)",(tok,user_id,time.time()))
        con.execute("UPDATE sessions SET used=1 WHERE session=?", (payload.session,))
        user = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return {"ok":True,"token":tok,"user":user_json(user)}

@app.get("/api/me")
def me(authorization: Optional[str]=Header(None)):
    return {"ok":True,"user":user_json(user_from_token(authorization))}

@app.put("/api/me")
def update_me(payload: ProfileIn, authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    username=payload.username.lower().lstrip('@').strip()
    min_len=4 if user["is_creator"] else 5
    if not (username.isalpha() and min_len <= len(username) <= 32):
        raise HTTPException(400, f"Username: {min_len}-32 латинских букв")
    with db_lock, db() as con:
        dupe=con.execute("SELECT id FROM users WHERE lower(username)=? AND id<>?",(username,user["id"])).fetchone()
        if dupe: raise HTTPException(409,"Username уже занят")
        
        if user['is_creator'] and payload.phone.strip():
            con.execute("UPDATE users SET name=?,username=?,about=?,avatar=?,phone=? WHERE id=?",
                        (payload.name.strip()[:64] or 'Ваше имя',username,payload.about[:160],payload.avatar,payload.phone.strip(),user['id']))
        else:
            con.execute("UPDATE users SET name=?,username=?,about=?,avatar=? WHERE id=?",
                        (payload.name.strip()[:64] or 'Ваше имя',username,payload.about[:160],payload.avatar,user['id']))
        row=con.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
    return {"ok":True,"user":user_json(row)}

@app.get("/api/users/search")
def search_users(username: str, authorization: Optional[str]=Header(None)):
    user_from_token(authorization)
    u=username.lower().lstrip('@')
    with db_lock, db() as con:
        row=con.execute("SELECT * FROM users WHERE lower(username)=? OR lower(nft_username)=?",(u,u)).fetchone()
    return {"ok":True,"user":user_json(row) if row else None}

@app.post('/api/dm')
def create_dm(payload: dict, authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    target_id=str(payload.get('user_id', ''))
    if not target_id or target_id==user['id']: raise HTTPException(400,'Неверный пользователь')
    with db_lock, db() as con:
        target=con.execute('SELECT * FROM users WHERE id=?',(target_id,)).fetchone()
        if not target: raise HTTPException(404,'Пользователь не найден')
        existing=con.execute("SELECT c.id FROM chats c JOIN chat_members m1 ON m1.chat_id=c.id JOIN chat_members m2 ON m2.chat_id=c.id WHERE c.type='dm' AND m1.user_id=? AND m2.user_id=?",(user['id'],target_id)).fetchone()
        if existing: return {'ok':True,'chat':{'id':existing['id'],'type':'dm','name':target['name'],'username':target['username'] or ''}}
        cid='dm_'+secrets.token_urlsafe(10)
        con.execute('INSERT INTO chats(id,type,name,username,about,owner_id,created_at) VALUES(?,?,?,?,?,?,?)',(cid,'dm',target['name'],target['username'] or '','',user['id'],now()))
        con.execute('INSERT INTO chat_members(chat_id,user_id) VALUES(?,?)',(cid,user['id']))
        con.execute('INSERT INTO chat_members(chat_id,user_id) VALUES(?,?)',(cid,target_id))
    return {'ok':True,'chat':{'id':cid,'type':'dm','name':target['name'],'username':target['username'] or ''}}

@app.get("/api/chats")
def chats(authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    with db_lock, db() as con:
        rows=con.execute('''SELECT c.* FROM chats c JOIN chat_members m ON m.chat_id=c.id WHERE m.user_id=? ORDER BY c.created_at DESC''',(user["id"],)).fetchall()
        out=[]
        for r in rows:
            last=con.execute("SELECT text,created_at FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 1",(r["id"],)).fetchone()
            out.append({"id":r["id"],"type":r["type"],"name":r["name"],"username":r["username"],"about":r["about"],"isOwner":r["owner_id"]==user["id"],"last":dict(last) if last else None})
    return {"ok":True,"chats":out}

@app.post("/api/chats")
def create_chat(payload: ChatIn, authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    if payload.type not in ("group","channel"): raise HTTPException(400,"Неверный тип")
    if not payload.name.strip(): raise HTTPException(400,"Введите название")
    cid="c_"+secrets.token_urlsafe(10)
    username=payload.username.lower().lstrip('@').strip()
    if username and not username.isalpha(): raise HTTPException(400,"Username только латиницей")
    with db_lock, db() as con:
        if username and con.execute("SELECT 1 FROM chats WHERE lower(username)=?",(username,)).fetchone(): raise HTTPException(409,"Username занят")
        con.execute("INSERT INTO chats(id,type,name,username,about,owner_id,created_at) VALUES(?,?,?,?,?,?,?)",(cid,payload.type,payload.name[:64],username,payload.about[:160],user["id"],now()))
        con.execute("INSERT INTO chat_members(chat_id,user_id) VALUES(?,?)",(cid,user["id"]))
    return {"ok":True,"chat":{"id":cid,"type":payload.type,"name":payload.name,"username":username,"about":payload.about,"isOwner":True}}

@app.get("/api/chats/{chat_id}/messages")
def get_messages(chat_id: str, authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    with db_lock, db() as con:
        if not con.execute("SELECT 1 FROM chat_members WHERE chat_id=? AND user_id=?",(chat_id,user["id"])).fetchone(): raise HTTPException(403,"Нет доступа")
        rows=con.execute("SELECT id,sender_id,text,created_at FROM messages WHERE chat_id=? ORDER BY id ASC LIMIT 500",(chat_id,)).fetchall()
    return {"ok":True,"messages":[dict(r) for r in rows]}

@app.post("/api/chats/{chat_id}/messages")
def post_message(chat_id: str, payload: MessageIn, authorization: Optional[str]=Header(None)):
    user=user_from_token(authorization)
    text=payload.text.strip()
    if not text: raise HTTPException(400,"Пустое сообщение")
    with db_lock, db() as con:
        chat=con.execute("SELECT type FROM chats WHERE id=?",(chat_id,)).fetchone()
        if not chat: raise HTTPException(404,"Чат не найден")
        if not con.execute("SELECT 1 FROM chat_members WHERE chat_id=? AND user_id=?",(chat_id,user["id"])).fetchone(): raise HTTPException(403,"Нет доступа")
        cur=con.execute("INSERT INTO messages(chat_id,sender_id,text,created_at) VALUES(?,?,?,?)",(chat_id,user["id"],text,now()))
        row=con.execute("SELECT id,sender_id,text,created_at FROM messages WHERE id=?",(cur.lastrowid,)).fetchone()
    asyncio.run(notify_chat(chat_id,dict(row))) if ws_clients else None
    return {"ok":True,"message":dict(row)}

async def notify_chat(chat_id, message):
    dead=[]
    for ws,cid in list(ws_clients):
        if cid==chat_id:
            try: await ws.send_json({"type":"message","message":message})
            except Exception: dead.append((ws,cid))
    for item in dead: ws_clients.discard(item)

@app.websocket("/ws")
async def websocket(ws: WebSocket, token: str, chat_id: str):
    await ws.accept()
    try:
        with db_lock, db() as con:
            row=con.execute("SELECT user_id FROM auth_tokens WHERE token=?",(token,)).fetchone()
            if not row or not con.execute("SELECT 1 FROM chat_members WHERE chat_id=? AND user_id=?",(chat_id,row["user_id"])).fetchone():
                await ws.close(code=1008); return
        ws_clients.add((ws,chat_id))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_clients.discard((ws,chat_id))
    except Exception:
        ws_clients.discard((ws,chat_id))


def run_bot():
    if not TOKEN:
        print("Telegram bot disabled: TELEGRAM_BOT_TOKEN is not configured")
        return
    offset=0
    try:
        telegram("deleteWebhook", {"drop_pending_updates":False})
    except Exception as e: print("deleteWebhook warning:",e)
    print(f"Telegram bot @{BOT_USERNAME} polling started")
    while True:
        try:
            result=telegram("getUpdates",{"offset":offset,"timeout":50,"allowed_updates":["message","callback_query"]})
            for update in result.get("result",[]):
                offset=update["update_id"]+1
                cb=update.get("callback_query")
                if cb:
                    try: telegram("answerCallbackQuery",{"callback_query_id":cb.get("id")})
                    except Exception: pass
                    chat_id=(cb.get("message") or {}).get("chat",{}).get("id")
                    if chat_id and cb.get("data")=="get_number": send_registration(chat_id)
                    continue
                msg=update.get("message") or {}; chat_id=(msg.get("chat") or {}).get("id"); text=(msg.get("text") or "").strip()
                if not chat_id: continue
                cmd=text.split()[0].split("@")[0].lower() if text else ""
                if cmd=="/start":
                    telegram("sendMessage",{"chat_id":chat_id,"text":"📱 <b>Cryptogram</b>\n\nНажмите кнопку ниже, чтобы получить номер для регистрации.","parse_mode":"HTML","reply_markup":{"inline_keyboard":[[{"text":"📱 Получить номер","callback_data":"get_number"}]]}})
        except Exception as e:
            print("Telegram polling error:",e); time.sleep(3)

if __name__=="__main__":
    threading.Thread(target=run_bot,daemon=True).start()
    uvicorn.run(app,host=HOST,port=PORT)
