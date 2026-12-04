import os
import json
import sqlite3
import hashlib
import secrets
from datetime import datetime
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

DB_PATH = os.path.join(os.path.dirname(__file__), "gending_users.db")
router = APIRouter(prefix="/api/auth", tags=["auth"])


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            is_premium INTEGER DEFAULT 0,
            premium_until TEXT DEFAULT '',
            favorites_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)
    conn.commit()
    conn.close()


init_db()


def hash_password(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return dk.hex()


def get_user_by_token(authorization: str | None):
    if not authorization:
        return None
    token = authorization.replace("Bearer ", "").strip()
    if not token:
        return None
    conn = get_db()
    row = conn.execute("""
        SELECT u.* FROM users u
        JOIN sessions s ON s.user_id = u.id
        WHERE s.token = ?
    """, (token,)).fetchone()
    conn.close()
    return row


class RegisterReq(BaseModel):
    username: str
    email: str
    password: str


class LoginReq(BaseModel):
    identity: str
    password: str


class UpgradeReq(BaseModel):
    voucher: str = ""
    plan: str = "lifetime"


class SyncFavReq(BaseModel):
    favorites: list


@router.post("/register")
def register(req: RegisterReq):
    username = req.username.strip()
    email = req.email.strip().lower()
    if len(username) < 3 or len(req.password) < 4 or "@" not in email:
        raise HTTPException(status_code=400, detail="Nama minimal 3 huruf, email valid, dan sandi minimal 4 karakter.")
    salt = secrets.token_hex(16)
    pw_hash = hash_password(req.password, salt)
    now = datetime.utcnow().isoformat()
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO users (username, email, password_hash, salt, is_premium, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (username, email, pw_hash, salt, now),
        )
        user_id = cur.lastrowid
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user_id, now))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise HTTPException(status_code=409, detail="Username atau email sudah terdaftar.")
    conn.close()
    return {
        "token": token,
        "user": {"id": user_id, "username": username, "email": email, "is_premium": False, "favorites": []},
    }


@router.post("/login")
def login(req: LoginReq):
    ident = req.identity.strip()
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM users WHERE LOWER(username) = LOWER(?) OR LOWER(email) = LOWER(?)",
        (ident, ident),
    ).fetchone()
    if not row or hash_password(req.password, row["salt"]) != row["password_hash"]:
        conn.close()
        raise HTTPException(status_code=401, detail="Username/email atau kata sandi salah.")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], datetime.utcnow().isoformat()))
    conn.commit()
    favs = json.loads(row["favorites_json"] or "[]")
    user_data = {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "is_premium": bool(row["is_premium"]),
        "premium_until": row["premium_until"],
        "favorites": favs,
    }
    conn.close()
    return {"token": token, "user": user_data}


@router.get("/me")
def me(authorization: str | None = Header(default=None)):
    row = get_user_by_token(authorization)
    if not row:
        raise HTTPException(status_code=401, detail="Sesi tidak valid atau telah berakhir.")
    return {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "is_premium": bool(row["is_premium"]),
        "premium_until": row["premium_until"],
        "favorites": json.loads(row["favorites_json"] or "[]"),
    }


@router.post("/upgrade")
def upgrade(req: UpgradeReq, authorization: str | None = Header(default=None)):
    row = get_user_by_token(authorization)
    if not row:
        raise HTTPException(status_code=401, detail="Silakan login terlebih dahulu.")
    code = req.voucher.strip().upper()
    if code and code not in ("GENDINGPRO", "VIPGENDING", "PRO2026"):
        raise HTTPException(status_code=400, detail="Kode voucher tidak valid. Gunakan: GENDINGPRO")
    until = "Selamanya (Lifetime PRO)" if req.plan == "lifetime" or code else "30 Hari Aktif"
    conn = get_db()
    conn.execute("UPDATE users SET is_premium = 1, premium_until = ? WHERE id = ?", (until, row["id"]))
    conn.commit()
    conn.close()
    return {"ok": True, "is_premium": True, "premium_until": until}


@router.post("/sync-favorites")
def sync_favorites(req: SyncFavReq, authorization: str | None = Header(default=None)):
    row = get_user_by_token(authorization)
    if not row:
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn = get_db()
    conn.execute("UPDATE users SET favorites_json = ? WHERE id = ?", (json.dumps(req.favorites[:200]), row["id"]))
    conn.commit()
    conn.close()
    return {"ok": True, "count": len(req.favorites)}


@router.post("/logout")
def logout(authorization: str | None = Header(default=None)):
    if authorization:
        token = authorization.replace("Bearer ", "").strip()
        conn = get_db()
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
    return {"ok": True}
