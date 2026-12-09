import asyncio
import base64
import datetime
import hashlib
import hmac
import io
import json
import logging
import os
import random
import re
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    Image = None
    HAS_PIL = False

# ==============================================================================
# CONFIGURATION
# ==============================================================================
BOT_TOKEN = (
    os.getenv("BOT_TOKEN") or "99161486220:AAH29ubkv1u4jxxZqzs7SSarZine2y15vFs"
).strip()
ADMIN_ID = int((os.getenv("ADMIN_ID") or "1856777407").strip())

DEFAULT_DATA_DIR = "/data" if os.path.isdir("/data") else "./data"
DATA_DIR = (os.getenv("DATA_DIR") or DEFAULT_DATA_DIR).strip() or DEFAULT_DATA_DIR
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = (os.getenv("DB_PATH") or os.path.join(DATA_DIR, "golddrop_reg_bot.db")).strip()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PHOTO_PATH = (os.getenv("PHOTO_PATH") or os.path.join(BASE_DIR, "photo.jpg")).strip()

BASE_URL = "https://golddropgolddhamaka.com"
IP_API_KEY = (os.getenv("IP_API_KEY") or "W3uwTeHN4EN2hAd").strip()
MASTER_KEY = (os.getenv("MASTER_KEY") or "1435467957").strip()
REFERRAL_CODE = (os.getenv("REFERRAL_CODE") or "KKD2LS01261026").strip()

DEFAULT_TURNSTILE_SITEKEY = (
    os.getenv("TURNSTILE_SITEKEY") or "0x4AAAAAAGE1rl5Luu7yDEl0"
).strip()
XSOLVE_API_URL = (
    os.getenv("XSOLVE_API_URL") or "https://api.xsolve.me/task"
).strip()

INITIAL_APPROVED_IDS = {
    1856777407,
}

MENU_BUTTONS = {
    "🎁 Claim Reward",
    "🔑 Add Key",
    "👤 Set Name",
    "📊 My Stats",
    "👑 Admin Panel",
}

MAX_TRIES_PER_NUMBER = 3

PINCODES = ["500001", "509412", "501101", "505532"]
_pin_idx = 0

HEADERS_BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Origin": BASE_URL,
    "Referer": BASE_URL + "/",
    "sec-ch-ua": '"Not-A.Brand";v="99", "Brave";v="157", "Chromium";v="157"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-site": "same-origin",
    "sec-fetch-mode": "cors",
    "sec-fetch-dest": "empty",
    "accept-language": "en-US,en;q=0.8",
    "sec-gpc": "1",
}

CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
API_KEY_REGEX = re.compile(r"^[a-fA-F0-9]{32}$")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("golddrop_reg_bot")


async def safe_delete_message(msg: Optional[Message]) -> None:
    if not msg:
        return
    # Never delete main menu button presses (e.g., Claim Reward)
    if (msg.text or "").strip() in MENU_BUTTONS:
        return
    try:
        await msg.delete()
    except Exception:
        pass


def is_valid_api_key(key: str) -> bool:
    return bool(API_KEY_REGEX.match((key or "").strip()))


def compress_image_bytes(raw_bytes: bytes) -> bytes:
    if not HAS_PIL or Image is None:
        return raw_bytes
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = img.convert("RGB")
        img.thumbnail((800, 800))
        for quality in (70, 55, 42):
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) <= 55 * 1024 or quality == 42:
                return data
        return raw_bytes


def load_repo_photo_bytes() -> Optional[bytes]:
    candidates = [
        DEFAULT_PHOTO_PATH,
        os.path.join(os.getcwd(), "photo.jpg"),
        os.path.join(DATA_DIR, "photo.jpg"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            with open(path, "rb") as f:
                raw = f.read()
            if not raw:
                continue
            try:
                compressed = compress_image_bytes(raw)
                logger.info(
                    "Loaded photo.jpg (%d KB -> %.1f KB)",
                    len(raw) // 1024,
                    len(compressed) / 1024,
                )
                return compressed
            except Exception as e:
                logger.warning("Photo compression fallback: %s", e)
                return raw
    return None


REPO_PHOTO_BYTES: Optional[bytes] = load_repo_photo_bytes()

# ==============================================================================
# SQLITE DATABASE
# ==============================================================================
db_lock = asyncio.Lock()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                saved_name TEXT DEFAULT '',
                xsolve_key TEXT DEFAULT '',
                verified_count INTEGER NOT NULL DEFAULT 0,
                win_count INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS wins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                mobile TEXT NOT NULL,
                used_name TEXT,
                win_type TEXT,
                reward_code TEXT,
                raw_json TEXT,
                created_at INTEGER NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


async def seed_initial_approved_users() -> None:
    now = int(time.time())
    async with db_lock:
        conn = get_conn()
        try:
            for uid in INITIAL_APPROVED_IDS:
                conn.execute(
                    """
                    INSERT INTO users (user_id, username, first_name, status, created_at, updated_at)
                    VALUES (?, '', '', 'approved', ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        status = 'approved',
                        updated_at = excluded.updated_at
                    """,
                    (uid, now, now),
                )
            conn.commit()
        finally:
            conn.close()


def is_admin(user_id: int) -> bool:
    return ADMIN_ID != 0 and user_id == ADMIN_ID


async def upsert_user(user_id: int, username: Optional[str], first_name: Optional[str]) -> Dict[str, Any]:
    now = int(time.time())
    default_status = "approved" if is_admin(user_id) else "pending"
    async with db_lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                conn.execute(
                    """
                    INSERT INTO users (user_id, username, first_name, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, username or "", first_name or "", default_status, now, now),
                )
            else:
                new_status = "approved" if is_admin(user_id) else row["status"]
                conn.execute(
                    """
                    UPDATE users
                    SET username = ?, first_name = ?, status = ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (username or "", first_name or "", new_status, now, user_id),
                )
            conn.commit()
            updated = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return dict(updated)
        finally:
            conn.close()


async def approve_user_by_id(target_uid: int) -> None:
    now = int(time.time())
    async with db_lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (target_uid,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET status = 'approved', updated_at = ? WHERE user_id = ?",
                    (now, target_uid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO users (user_id, username, first_name, status, created_at, updated_at)
                    VALUES (?, '', '', 'approved', ?, ?)
                    """,
                    (target_uid, now, now),
                )
            conn.commit()
        finally:
            conn.close()


async def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    async with db_lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


async def set_user_status(user_id: int, status: str) -> None:
    async with db_lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE users SET status = ?, updated_at = ? WHERE user_id = ?",
                (status, int(time.time()), user_id),
            )
            conn.commit()
        finally:
            conn.close()


async def set_user_name(user_id: int, name: str) -> None:
    async with db_lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE users SET saved_name = ?, updated_at = ? WHERE user_id = ?",
                (name.strip(), int(time.time()), user_id),
            )
            conn.commit()
        finally:
            conn.close()


async def set_user_key(user_id: int, key: str) -> None:
    async with db_lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE users SET xsolve_key = ?, updated_at = ? WHERE user_id = ?",
                (key.strip(), int(time.time()), user_id),
            )
            conn.commit()
        finally:
            conn.close()


async def record_verification_result(
    user_id: int,
    mobile: str,
    used_name: str,
    won: bool,
    win_type: str = "",
    reward_code: str = "",
    raw_json: str = "",
) -> None:
    now = int(time.time())
    async with db_lock:
        conn = get_conn()
        try:
            if won:
                conn.execute(
                    """
                    UPDATE users
                    SET verified_count = verified_count + 1,
                        win_count = win_count + 1,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (now, user_id),
                )
                conn.execute(
                    """
                    INSERT INTO wins (user_id, mobile, used_name, win_type, reward_code, raw_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, mobile, used_name, win_type, reward_code, raw_json, now),
                )
            else:
                conn.execute(
                    """
                    UPDATE users
                    SET verified_count = verified_count + 1,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (now, user_id),
                )
            conn.commit()
        finally:
            conn.close()


async def get_all_users_summary() -> List[Dict[str, Any]]:
    async with db_lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT user_id, username, first_name, status, saved_name, verified_count, win_count, updated_at
                FROM users
                ORDER BY win_count DESC, verified_count DESC, created_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


async def get_all_wins() -> List[Dict[str, Any]]:
    async with db_lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT w.*, u.username, u.first_name
                FROM wins w
                LEFT JOIN users u ON u.user_id = w.user_id
                ORDER BY w.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ==============================================================================
# SOLVER & REGISTRATION FLOW
# ==============================================================================
def next_pincode() -> str:
    global _pin_idx
    val = PINCODES[_pin_idx % len(PINCODES)]
    _pin_idx += 1
    return val


def unique_gmail_from_name(name: str, used_emails: Optional[List[str]] = None) -> str:
    """
    Generate unique Gmail combinations purely from the user's name
    using Gmail dot-placement variations without appending numbers/extra words.
    """
    base = re.sub(r"[^a-z]", "", (name or "").lower())
    if not base:
        base = "player"

    variants: List[str] = [base]
    n = len(base)
    if n >= 2:
        # Generate clean single-dot and multi-dot placements inside the name
        for mask in range(1, min(1 << (n - 1), 64)):
            chars = [base[0]]
            for i in range(n - 1):
                if mask & (1 << i):
                    chars.append(".")
                chars.append(base[i + 1])
            variants.append("".join(chars))

    random.shuffle(variants)
    used_set = {e.lower() for e in (used_emails or [])}
    for v in variants:
        candidate = f"{v}@gmail.com"
        if candidate not in used_set:
            return candidate
    return f"{random.choice(variants)}@gmail.com"


def decode_response(raw: Any) -> Any:
    if hasattr(raw, "json"):
        try:
            raw = raw.json()
        except Exception:
            return {"raw_text": getattr(raw, "text", "")}
    if isinstance(raw, dict) and "resp" in raw:
        try:
            return json.loads(base64.b64decode(raw["resp"] + "==").decode("utf-8"))
        except Exception:
            pass
    return raw


def encode_payload(payload_dict: Dict[str, Any], data_key: str) -> Tuple[str, str]:
    t = str(int(time.time() * 1000))
    pl = {**payload_dict, "t": t}
    t_b64 = base64.b64encode(t.encode()).decode()
    json_b64 = base64.b64encode(json.dumps(pl, separators=(",", ":")).encode()).decode()
    hmac_key = data_key[4:18]
    hmac_hex = hmac.new(
        hmac_key.encode(), (t_b64 + "." + json_b64).encode(), hashlib.sha256
    ).hexdigest()
    f = base64.b64encode(hmac_hex.encode()).decode()
    p, rlen = random.randint(1, 6), random.randint(2, 8)
    rstr = "".join(random.choices(CHARSET, k=rlen))
    part2 = f"{rlen}{p}{f[:p]}{rstr}{f[p:]}"
    return f"{t_b64}.{json_b64}.{part2}", t


def _extract_token(data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return None
    for k in ("token", "solution", "result", "data", "cf_turnstile_response"):
        v = data.get(k)
        if isinstance(v, str) and len(v) > 20:
            return v
        if isinstance(v, dict):
            nested = _extract_token(v)
            if nested:
                return nested
    return None


def solve_turnstile_xsolve(
    api_key: str,
    sitekey: str = DEFAULT_TURNSTILE_SITEKEY,
    page_url: str = f"{BASE_URL}/register",
    timeout: int = 90,
) -> Tuple[Optional[str], str]:
    key = (api_key or "").strip()
    if not is_valid_api_key(key):
        return None, "Invalid 32-char hex API key."

    headers = {
        "X-Api-Key": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    payload = {
        "mode": "turnstile",
        "url": page_url,
        "sitekey": sitekey,
        "apiKey": key,
    }
    try:
        r = requests.post(XSOLVE_API_URL, json=payload, headers=headers, timeout=30)
        data = r.json() if r.content else {}
    except Exception as e:
        return None, f"XSolve connection error: {e}"

    tok = _extract_token(data)
    if tok:
        return tok, "OK"

    task_id = data.get("taskId") or data.get("task_id") or data.get("id")
    if task_id:
        deadline = time.time() + max(15, timeout)
        result_urls = [
            f"{XSOLVE_API_URL}/{task_id}",
            XSOLVE_API_URL.replace("/task", "/result"),
        ]
        while time.time() < deadline:
            time.sleep(2.0)
            for u in result_urls:
                try:
                    if u.endswith("/result"):
                        pr = requests.post(
                            u,
                            json={"taskId": task_id, "apiKey": key},
                            headers=headers,
                            timeout=15,
                        )
                    else:
                        pr = requests.get(u, headers=headers, timeout=15)
                    if pr.status_code == 200:
                        pdata = pr.json() if pr.content else {}
                        ptok = _extract_token(pdata)
                        if ptok:
                            return ptok, "OK"
                        if str(pdata.get("status", "")).lower() in ("failed", "error"):
                            return None, str(pdata.get("error") or pdata.get("message") or "XSolve failed")
                except Exception:
                    continue
        return None, "XSolve timeout"

    err = data.get("message") or data.get("error") or f"HTTP {r.status_code}"
    return None, f"XSolve error: {err}"


def is_limit_message(text: str) -> bool:
    low = (text or "").lower()
    return any(
        word in low
        for word in ("limit", "already", "maximum", "exceed", "used", "registered", "exists")
    )


def start_registration_sync(
    xsolve_key: str,
    name: str,
    mobile: str,
    used_emails: Optional[List[str]] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    if not REPO_PHOTO_BYTES:
        return {
            "ok": False,
            "limit_reached": False,
            "message": "photo.jpg missing",
        }

    def set_line(line_text: str) -> None:
        if on_status:
            on_status(line_text)

    sess = requests.Session()
    sess.cookies.set("gold-drop-id", MASTER_KEY, domain="golddropgolddhamaka.com")

    try:
        r1 = sess.get(
            f"https://pro.ip-api.com/json?key={IP_API_KEY}",
            headers={
                "User-Agent": HEADERS_BROWSER["User-Agent"],
                "Origin": BASE_URL,
                "Referer": BASE_URL + "/",
            },
            timeout=15,
        )
        r1.raise_for_status()
        ip_info = r1.json()

        r2 = sess.post(
            f"{BASE_URL}/api/users",
            json={"masterKey": MASTER_KEY, "ipInfo": ip_info},
            headers={**HEADERS_BROWSER, "Content-Type": "application/json"},
            timeout=15,
        )
        r2.raise_for_status()
        d2 = decode_response(r2.json())
        user_key = str(d2["userKey"])
        data_key = d2["dataKey"]

        r3 = sess.post(
            f"{BASE_URL}/api/users/get-start/{user_key}",
            headers={**HEADERS_BROWSER, "Content-Type": "application/json", "Content-Length": "0"},
            data=b"",
            timeout=15,
        )
        r3.raise_for_status()
        decode_response(r3.json())

        set_line("Solving captcha with XSolve...")
        captcha_token, cap_err = solve_turnstile_xsolve(
            api_key=xsolve_key,
            sitekey=DEFAULT_TURNSTILE_SITEKEY,
            page_url=f"{BASE_URL}/register",
        )
        if not captcha_token:
            return {
                "ok": False,
                "limit_reached": False,
                "message": f"Captcha failed: {cap_err}",
            }

        set_line("OTP sending...")
        email = unique_gmail_from_name(name, used_emails)
        pincode = next_pincode()

        payload_obj = {
            "name": name,
            "mobile": mobile,
            "email": email,
            "pincode": pincode,
            "code": REFERRAL_CODE,
            "terms_accepted": "1",
            "userKey": user_key,
            "turnstileToken": captcha_token,
            "cf-turnstile-response": captcha_token,
            "token": captcha_token,
        }
        encoded, _ = encode_payload(payload_obj, data_key)
        ts = str(int(time.time() * 1000))
        reg_url = f"{BASE_URL}/api/users/register/{user_key}?t={ts}"
        hdrs = {**HEADERS_BROWSER}
        hdrs.pop("Content-Type", None)

        r4 = sess.post(
            reg_url,
            files={
                "data": (None, encoded),
                "img": ("photo.jpg", REPO_PHOTO_BYTES, "image/jpeg"),
            },
            data={
                "cf-turnstile-response": captcha_token,
                "turnstileToken": captcha_token,
            },
            headers=hdrs,
            timeout=20,
        )
        d4 = decode_response(r4)
        status_code = d4.get("statusCode", r4.status_code) if isinstance(d4, dict) else r4.status_code
        msg = (
            d4.get("message") or d4.get("error") or d4.get("raw_text") or f"Status {r4.status_code}"
            if isinstance(d4, dict)
            else str(d4)
        )

        limit_hit = is_limit_message(str(msg))

        if status_code == 200:
            return {
                "ok": True,
                "limit_reached": False,
                "message": str(msg),
                "user_key": user_key,
                "data_key": data_key,
                "cookies": sess.cookies.get_dict(),
                "email": email,
                "pincode": pincode,
                "name": name,
                "mobile": mobile,
            }

        return {
            "ok": False,
            "limit_reached": limit_hit,
            "message": str(msg),
        }

    except requests.HTTPError as e:
        dec = decode_response(e.response) if e.response is not None else {}
        err_msg = dec.get("message") if isinstance(dec, dict) and dec.get("message") else str(e)
        return {
            "ok": False,
            "limit_reached": is_limit_message(str(err_msg)),
            "message": str(err_msg),
        }
    except Exception as e:
        return {"ok": False, "limit_reached": False, "message": str(e)}


def verify_otp_sync(
    user_key: str,
    data_key: str,
    cookies: Dict[str, str],
    otp: str,
) -> Dict[str, Any]:
    sess = requests.Session()
    for k, v in cookies.items():
        sess.cookies.set(k, v, domain="golddropgolddhamaka.com")

    try:
        encoded, _ = encode_payload({"otp": otp, "userKey": user_key}, data_key)
        ts = str(int(time.time() * 1000))
        r5 = sess.post(
            f"{BASE_URL}/api/users/verify-otp/{user_key}?t={ts}",
            json={"data": encoded},
            headers={**HEADERS_BROWSER, "Content-Type": "application/json"},
            timeout=20,
        )
        res = decode_response(r5)
        if not isinstance(res, dict):
            res = {"raw_text": str(res), "statusCode": r5.status_code}
        return res
    except requests.HTTPError as e:
        dec = decode_response(e.response) if e.response is not None else {}
        if isinstance(dec, dict):
            return dec
        return {"statusCode": 400, "message": str(e)}
    except Exception as e:
        return {"statusCode": 500, "message": str(e)}


# ==============================================================================
# KEYBOARDS & FSM STATES
# ==============================================================================
class BotStates(StatesGroup):
    waiting_name = State()
    waiting_key = State()
    waiting_mobile = State()
    waiting_otp = State()
    waiting_approve_id = State()


def get_main_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        [
            KeyboardButton(text="🎁 Claim Reward"),
            KeyboardButton(text="🔑 Add Key"),
        ],
        [
            KeyboardButton(text="👤 Set Name"),
            KeyboardButton(text="📊 My Stats"),
        ],
    ]
    if is_admin(user_id):
        rows.append([KeyboardButton(text="👑 Admin Panel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def get_admin_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Approve By ID", callback_data="adm:approve_id"),
                InlineKeyboardButton(text="👥 Users & Stats", callback_data="adm:users"),
            ],
            [
                InlineKeyboardButton(text="🏆 All Win Codes", callback_data="adm:wins"),
                InlineKeyboardButton(text="📥 Download (.txt)", callback_data="adm:export_wins"),
            ],
        ]
    )


def retry_number_inline_kb(mobile: str, next_attempt: int) -> Optional[InlineKeyboardMarkup]:
    if next_attempt > MAX_TRIES_PER_NUMBER:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🔄 Retry ({next_attempt}/{MAX_TRIES_PER_NUMBER})",
                    callback_data=f"retry_num:{mobile}:{next_attempt}",
                )
            ]
        ]
    )


def approval_inline_kb(target_user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Approve", callback_data=f"auth:approve:{target_user_id}"),
                InlineKeyboardButton(text="❌ Reject", callback_data=f"auth:reject:{target_user_id}"),
            ]
        ]
    )


def mask_key(k: str) -> str:
    if not k:
        return "❌ Not Set"
    if len(k) <= 8:
        return k[:2] + "****"
    return f"{k[:4]}...{k[-4:]}"


# ==============================================================================
# ROUTER & HANDLERS
# ==============================================================================
router = Router()


async def check_approved(message: Message) -> Optional[Dict[str, Any]]:
    uid = message.from_user.id
    user = await upsert_user(uid, message.from_user.username, message.from_user.first_name)
    if is_admin(uid):
        return user
    status = user.get("status", "pending")
    if status == "rejected":
        await message.answer("🚫 <b>Access Rejected!</b>")
        return None
    if status != "approved":
        await message.answer("⏳ <b>Approval Pending</b>")
        return None
    return user


async def show_admin_panel(message: Message) -> None:
    users = await get_all_users_summary()
    wins = await get_all_wins()
    total_verified = sum(u["verified_count"] for u in users)
    approved_cnt = sum(1 for u in users if u["status"] == "approved")
    pending_cnt = sum(1 for u in users if u["status"] == "pending")

    await message.answer(
        f"👑 <b>Admin Dashboard</b>\n\n"
        f"• Approved: <b>{approved_cnt}</b> | Pending: <b>{pending_cnt}</b>\n"
        f"• Verified Numbers: <b>{total_verified}</b>\n"
        f"• Total Wins: <b>{len(wins)}</b>",
        reply_markup=get_admin_inline_kb(),
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    for mid_key in ("prompt_msg_id", "otp_prompt_msg_id"):
        mid = data.get(mid_key)
        if mid:
            try:
                await bot.delete_message(message.chat.id, mid)
            except Exception:
                pass
    await state.clear()
    await safe_delete_message(message)
    await message.answer(
        "❌ <b>Process Cancelled</b>",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    uid = message.from_user.id
    uname = message.from_user.username or ""
    fname = message.from_user.first_name or "User"

    existing = await get_user(uid)
    user = await upsert_user(uid, uname, fname)

    if is_admin(uid):
        await message.answer(
            f"👑 <b>Welcome Admin ({fname})!</b>\n\n"
            f"• Name: <b>{user.get('saved_name') or 'Not Set'}</b>\n"
            f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>",
            reply_markup=get_main_keyboard(uid),
        )
        return

    status = user.get("status", "pending")
    if status == "approved":
        await message.answer(
            f"👋 <b>Welcome {fname}!</b>\n\n"
            f"• Name: <b>{user.get('saved_name') or 'Not Set'}</b>\n"
            f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>",
            reply_markup=get_main_keyboard(uid),
        )
        return

    if status == "rejected":
        await message.answer("🚫 <b>Access Denied!</b>")
        return

    await message.answer("⏳ <b>Access Request Sent!</b> Admin approval ka intezaar karein.")
    if ADMIN_ID != 0 and (not existing or existing.get("status") == "pending"):
        mention = f"@{uname}" if uname else fname
        try:
            await bot.send_message(
                ADMIN_ID,
                f"🔔 <b>New User Request</b>\n"
                f"• Name: <b>{fname}</b> ({mention})\n"
                f"• User ID: <code>{uid}</code>",
                reply_markup=approval_inline_kb(uid),
            )
        except Exception as e:
            logger.error("Failed to notify admin: %s", e)


@router.callback_query(F.data.startswith("auth:"))
async def cb_admin_auth(callback: CallbackQuery, bot: Bot) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("Only Admin can do this!", show_alert=True)
        return

    parts = callback.data.split(":")
    action = parts[1]
    target_uid = int(parts[2])

    if action == "approve":
        await approve_user_by_id(target_uid)
        await callback.message.edit_text(callback.message.text + "\n\n✅ <b>APPROVED</b>")
        await callback.answer("User Approved!")
        try:
            await bot.send_message(
                target_uid,
                "✅ <b>Aapka Access Approve Ho Gaya Hai!</b>",
                reply_markup=get_main_keyboard(target_uid),
            )
        except Exception:
            pass
    elif action == "reject":
        await set_user_status(target_uid, "rejected")
        await callback.message.edit_text(callback.message.text + "\n\n❌ <b>REJECTED</b>")
        await callback.answer("User Rejected!")


@router.message(F.text == "👤 Set Name")
async def btn_set_name(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await check_approved(message)
    if not user:
        return
    prompt = await message.answer(
        f"👤 <b>Apna Name Bhejein</b> (Current: <code>{user.get('saved_name') or 'None'}</code>)\n"
        "Cancel karne ke liye /cancel dabayein"
    )
    await state.set_state(BotStates.waiting_name)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)


@router.message(BotStates.waiting_name)
async def handle_save_name(message: Message, state: FSMContext, bot: Bot) -> None:
    txt = (message.text or "").strip()
    if txt in MENU_BUTTONS or txt.startswith("/"):
        await state.clear()
        return
    user = await check_approved(message)
    if not user:
        return
    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")

    if len(txt) < 2:
        await message.answer("⚠️ Sahi naam likhein (ya /cancel):")
        return

    await set_user_name(message.from_user.id, txt)
    await state.clear()
    await safe_delete_message(message)
    if p_chat and p_mid:
        try:
            await bot.delete_message(p_chat, p_mid)
        except Exception:
            pass

    await message.answer(
        f"✅ <b>Name Saved:</b> <code>{txt}</code>",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(F.text == "🔑 Add Key")
async def btn_add_key(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await check_approved(message)
    if not user:
        return
    prompt = await message.answer(
        f"🔑 <b>32-Char XSolve API Key Bhejein</b> (Current: <code>{mask_key(user.get('xsolve_key', ''))}</code>)\n"
        "Example: <code>ad3df09251b30eed5d95cf1033fff430</code>\n"
        "Cancel karne ke liye /cancel dabayein"
    )
    await state.set_state(BotStates.waiting_key)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)


@router.message(BotStates.waiting_key)
async def handle_save_key(message: Message, state: FSMContext, bot: Bot) -> None:
    api_key = (message.text or "").strip()
    if api_key in MENU_BUTTONS or api_key.startswith("/"):
        await state.clear()
        return
    user = await check_approved(message)
    if not user:
        return
    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")

    if not is_valid_api_key(api_key):
        await message.answer(
            "❌ <b>Invalid API Key Format!</b>\n"
            "Exact <b>32 hex characters</b> chahiye. Example: <code>ad3df09251b30eed5d95cf1033fff430</code>\n"
            "Cancel karne ke liye /cancel dabayein"
        )
        return

    await set_user_key(message.from_user.id, api_key)
    await state.clear()
    await safe_delete_message(message)
    if p_chat and p_mid:
        try:
            await bot.delete_message(p_chat, p_mid)
        except Exception:
            pass

    await message.answer(
        f"✅ <b>XSolve API Key Saved:</b> <code>{mask_key(api_key)}</code>",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(F.text == "📊 My Stats")
async def btn_my_stats(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await check_approved(message)
    if not user:
        return
    await message.answer(
        f"📊 <b>Aapke Stats</b>\n\n"
        f"• Name: <b>{user.get('saved_name') or 'Not Set'}</b>\n"
        f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>\n"
        f"• Verified: <b>{user.get('verified_count', 0)}</b>\n"
        f"• Wins: <b>{user.get('win_count', 0)}</b>",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


async def run_number_registration(
    bot: Bot,
    chat_id: int,
    user_id: int,
    xsolve_key: str,
    saved_name: str,
    mobile: str,
    state: FSMContext,
    attempt: int = 1,
) -> None:
    state_data = await state.get_data()
    used_emails_map: Dict[str, List[str]] = dict(state_data.get("used_emails_map") or {})
    used_for_num = list(used_emails_map.get(mobile, []))

    status_msg = await bot.send_message(
        chat_id,
        f"<code>{mobile}</code> ({attempt}/{MAX_TRIES_PER_NUMBER}) — Starting...\n/cancel",
    )

    loop = asyncio.get_running_loop()
    line_queue: asyncio.Queue[str] = asyncio.Queue()

    def on_status(line_text: str) -> None:
        loop.call_soon_threadsafe(line_queue.put_nowait, line_text)

    async def pump_single_line() -> None:
        while True:
            current_line = await line_queue.get()
            try:
                await status_msg.edit_text(
                    f"<code>{mobile}</code> ({attempt}/{MAX_TRIES_PER_NUMBER}) — {current_line}\n/cancel"
                )
            except Exception:
                pass

    reg_task = asyncio.create_task(
        asyncio.to_thread(
            start_registration_sync,
            xsolve_key,
            saved_name,
            mobile,
            used_for_num,
            on_status,
        )
    )
    pump_task = asyncio.create_task(pump_single_line())

    try:
        res = await reg_task
    finally:
        pump_task.cancel()
        await asyncio.gather(pump_task, return_exceptions=True)

    while not line_queue.empty():
        line_queue.get_nowait()

    if not res.get("ok"):
        err_msg = str(res.get("message") or "Failed")
        if res.get("limit_reached") or attempt >= MAX_TRIES_PER_NUMBER:
            # NEVER show retry when limit reached
            await status_msg.edit_text(
                f"🚫 <code>{mobile}</code> — <b>Limit reached</b>\n\n"
                "👉 Naya <b>10-digit mobile number</b> bhejein (ya /cancel):"
            )
            await state.set_state(BotStates.waiting_mobile)
            await state.update_data(prompt_chat_id=status_msg.chat.id, prompt_msg_id=status_msg.message_id)
            return

        # Show Retry for non-limit failure if tries remain
        next_try = attempt + 1
        await status_msg.edit_text(
            f"❌ <code>{mobile}</code> ({attempt}/{MAX_TRIES_PER_NUMBER}) — {err_msg}",
            reply_markup=retry_number_inline_kb(mobile, next_try),
        )
        next_prompt = await bot.send_message(
            chat_id,
            "👉 Naya <b>10-digit mobile number</b> bhejein (ya upar Retry /cancel karein):",
        )
        await state.set_state(BotStates.waiting_mobile)
        await state.update_data(prompt_chat_id=next_prompt.chat.id, prompt_msg_id=next_prompt.message_id)
        return

    used_for_num.append(res["email"])
    used_emails_map[mobile] = used_for_num

    await state.update_data(
        used_emails_map=used_emails_map,
        reg_session={
            "user_key": res["user_key"],
            "data_key": res["data_key"],
            "cookies": res["cookies"],
            "mobile": mobile,
            "name": saved_name,
            "email": res["email"],
            "pincode": res["pincode"],
            "attempt": attempt,
        },
        otp_prompt_msg_id=status_msg.message_id,
    )
    await state.set_state(BotStates.waiting_otp)

    await status_msg.edit_text(
        f"<code>{mobile}</code> ({attempt}/{MAX_TRIES_PER_NUMBER}) — <b>OTP sent</b>\n"
        f"• Gmail: <code>{res['email']}</code>\n\n"
        "📩 <b>6-digit OTP bhejein</b>\n/cancel"
    )


@router.message(F.text == "🎁 Claim Reward")
async def btn_claim_reward(message: Message, state: FSMContext) -> None:
    # Keep "🎁 Claim Reward" button message intact (do NOT delete it)
    await state.clear()
    user = await check_approved(message)
    if not user:
        return

    if not user.get("saved_name"):
        prompt = await message.answer("👤 Pehle apna <b>Name</b> bhejein (ya /cancel):")
        await state.set_state(BotStates.waiting_name)
        await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
        return

    if not is_valid_api_key(user.get("xsolve_key", "")):
        prompt = await message.answer(
            "🔑 Pehle apni <b>32-char XSolve API Key</b> bhejein:\n"
            "Example: <code>ad3df09251b30eed5d95cf1033fff430</code>\n/cancel"
        )
        await state.set_state(BotStates.waiting_key)
        await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
        return

    prompt = await message.answer("📱 <b>10-Digit Mobile Number Bhejein</b> (ya /cancel):")
    await state.set_state(BotStates.waiting_mobile)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)


@router.message(BotStates.waiting_mobile)
async def handle_mobile_input(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip()
    if text in MENU_BUTTONS or text.startswith("/"):
        await state.clear()
        return

    user = await check_approved(message)
    if not user:
        return

    mobile = re.sub(r"\D", "", text)
    if len(mobile) != 10:
        await message.answer("⚠️ Sahi <b>10-digit mobile number</b> bhejein (ya /cancel):")
        return

    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")

    await safe_delete_message(message)
    if p_chat and p_mid:
        try:
            await bot.delete_message(p_chat, p_mid)
        except Exception:
            pass

    await run_number_registration(
        bot=bot,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        xsolve_key=user["xsolve_key"],
        saved_name=user["saved_name"],
        mobile=mobile,
        state=state,
        attempt=1,
    )


@router.callback_query(F.data.startswith("retry_num:"))
async def cb_retry_number(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    parts = callback.data.split(":")
    mobile = re.sub(r"\D", "", parts[1]) if len(parts) > 1 else ""
    attempt = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 2

    if len(mobile) != 10:
        await callback.answer("Invalid number", show_alert=True)
        return

    if attempt > MAX_TRIES_PER_NUMBER:
        await callback.answer("Limit reached!", show_alert=True)
        try:
            await callback.message.edit_text(f"🚫 <code>{mobile}</code> — <b>Limit reached</b>")
        except Exception:
            pass
        return

    user = await upsert_user(
        callback.from_user.id, callback.from_user.username, callback.from_user.first_name
    )
    if not is_admin(callback.from_user.id) and user.get("status") != "approved":
        await callback.answer("Not approved", show_alert=True)
        return

    if not user.get("saved_name") or not is_valid_api_key(user.get("xsolve_key", "")):
        await callback.answer("Pehle Name aur 32-char API Key set karein", show_alert=True)
        return

    # Remove retry button from old message once clicked
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")
    if p_chat and p_mid:
        try:
            await bot.delete_message(p_chat, p_mid)
        except Exception:
            pass

    await callback.answer(f"Retrying ({attempt}/{MAX_TRIES_PER_NUMBER})...")
    await run_number_registration(
        bot=bot,
        chat_id=callback.message.chat.id,
        user_id=callback.from_user.id,
        xsolve_key=user["xsolve_key"],
        saved_name=user["saved_name"],
        mobile=mobile,
        state=state,
        attempt=attempt,
    )


@router.message(BotStates.waiting_otp)
async def handle_otp_input(message: Message, state: FSMContext, bot: Bot) -> None:
    raw_txt = (message.text or "").strip()
    if raw_txt in MENU_BUTTONS or raw_txt.startswith("/"):
        await state.clear()
        return

    user = await check_approved(message)
    if not user:
        return

    otp = re.sub(r"\D", "", raw_txt)
    if len(otp) != 6:
        await message.answer("⚠️ Sahi <b>6-digit OTP</b> bhejein (ya /cancel):")
        return

    data = await state.get_data()
    reg_session = data.get("reg_session")
    otp_prompt_mid = data.get("otp_prompt_msg_id")

    await safe_delete_message(message)
    if otp_prompt_mid:
        try:
            await bot.delete_message(message.chat.id, otp_prompt_mid)
        except Exception:
            pass

    if not reg_session:
        await state.clear()
        await message.answer("⚠️ Session expire ho gaya. <b>🎁 Claim Reward</b> se dubara try karein.")
        return

    cur_attempt = int(reg_session.get("attempt", 1))
    mobile = reg_session["mobile"]
    verify_msg = await message.answer(
        f"<code>{mobile}</code> ({cur_attempt}/{MAX_TRIES_PER_NUMBER}) — Verifying OTP..."
    )

    result = await asyncio.to_thread(
        verify_otp_sync,
        reg_session["user_key"],
        reg_session["data_key"],
        reg_session["cookies"],
        otp,
    )

    status_code = result.get("statusCode", 400)
    raw_str = json.dumps(result, ensure_ascii=False)
    msg_text = str(result.get("message") or result.get("error") or result.get("raw_text") or "")

    if status_code == 200:
        win_type = str(result.get("win_type") or result.get("winType") or "Standard")
        reward = str(
            result.get("reward")
            or result.get("reward_code")
            or result.get("code")
            or result.get("coupon")
            or ""
        ).strip()

        is_better_luck = (
            "better luck" in msg_text.lower()
            or "better luck" in reward.lower()
            or "better luck" in win_type.lower()
            or (not reward or reward.lower() in ("pending", "none", "null", "0"))
        )

        if not is_better_luck:
            # WON -> NEVER show retry button
            await record_verification_result(
                user_id=message.from_user.id,
                mobile=mobile,
                used_name=reg_session["name"],
                won=True,
                win_type=win_type,
                reward_code=reward,
                raw_json=raw_str,
            )
            await verify_msg.edit_text(
                f"🎉 <b>YOU WON!</b>\n"
                f"• Number: <code>{mobile}</code>\n"
                f"• Win Type: <b>{win_type}</b>\n"
                f"• Reward Code: <code>{reward}</code>"
            )
            next_prompt = await message.answer("👉 Agla <b>10-digit mobile number</b> bhejein (ya /cancel):")
            await state.set_state(BotStates.waiting_mobile)
            await state.update_data(prompt_chat_id=next_prompt.chat.id, prompt_msg_id=next_prompt.message_id)

            if ADMIN_ID != 0:
                uname = (
                    f"@{message.from_user.username}"
                    if message.from_user.username
                    else message.from_user.first_name
                )
                try:
                    await bot.send_message(
                        ADMIN_ID,
                        f"🏆 <b>NEW WIN!</b>\n"
                        f"• User: {uname} (<code>{message.from_user.id}</code>)\n"
                        f"• Number: <code>{mobile}</code>\n"
                        f"• Code: <code>{reward}</code>",
                    )
                except Exception:
                    pass
        else:
            # Better Luck Next Time -> Show Retry if cur_attempt < 3, else Limit Reached (NO Retry)
            await record_verification_result(
                user_id=message.from_user.id,
                mobile=mobile,
                used_name=reg_session["name"],
                won=False,
                raw_json=raw_str,
            )
            if cur_attempt < MAX_TRIES_PER_NUMBER:
                await verify_msg.edit_text(
                    f"😔 <b>Better Luck Next Time!</b> ({cur_attempt}/{MAX_TRIES_PER_NUMBER})\n"
                    f"• Number: <code>{mobile}</code>",
                    reply_markup=retry_number_inline_kb(mobile, cur_attempt + 1),
                )
            else:
                await verify_msg.edit_text(
                    f"🚫 <code>{mobile}</code> — <b>Limit reached</b> ({MAX_TRIES_PER_NUMBER}/{MAX_TRIES_PER_NUMBER})"
                )

            next_prompt = await message.answer("👉 Agla <b>10-digit mobile number</b> bhejein (ya /cancel):")
            await state.set_state(BotStates.waiting_mobile)
            await state.update_data(prompt_chat_id=next_prompt.chat.id, prompt_msg_id=next_prompt.message_id)
    else:
        # OTP failed -> if limit message then NO retry; otherwise allow re-entering OTP OR Retry button
        if is_limit_message(msg_text):
            await verify_msg.edit_text(f"🚫 <code>{mobile}</code> — <b>Limit reached</b>")
            next_prompt = await message.answer("👉 Naya <b>10-digit mobile number</b> bhejein (ya /cancel):")
            await state.set_state(BotStates.waiting_mobile)
            await state.update_data(prompt_chat_id=next_prompt.chat.id, prompt_msg_id=next_prompt.message_id)
            return

        retry_kb = retry_number_inline_kb(mobile, cur_attempt + 1)
        await state.set_state(BotStates.waiting_otp)
        await state.update_data(otp_prompt_msg_id=verify_msg.message_id)
        await verify_msg.edit_text(
            f"❌ <b>OTP Failed:</b> <code>{msg_text or 'Invalid OTP'}</code>\n"
            "📩 Sahi <b>6-digit OTP</b> dubara bhejein (ya /cancel):",
            reply_markup=retry_kb,
        )


@router.message(F.text == "👑 Admin Panel")
async def btn_admin_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not is_admin(message.from_user.id):
        return
    await show_admin_panel(message)


@router.message(BotStates.waiting_approve_id)
async def handle_admin_approve_id(message: Message, state: FSMContext, bot: Bot) -> None:
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    txt = (message.text or "").strip()
    if txt in MENU_BUTTONS or txt.startswith("/"):
        await state.clear()
        return

    digits = re.sub(r"\D", "", txt)
    if not digits:
        await message.answer("⚠️ Sahi numeric <b>User ID</b> bhejein (ya /cancel):")
        return

    target_uid = int(digits)
    await approve_user_by_id(target_uid)
    await state.clear()
    await safe_delete_message(message)

    await message.answer(
        f"✅ User ID <code>{target_uid}</code> <b>Approved</b> ho gaya hai!",
        reply_markup=get_main_keyboard(message.from_user.id),
    )
    try:
        await bot.send_message(
            target_uid,
            "✅ <b>Aapka Access Approve Ho Gaya Hai!</b>",
            reply_markup=get_main_keyboard(target_uid),
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_panel(callback: CallbackQuery, state: FSMContext) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    action = callback.data.split(":")[1]

    if action == "approve_id":
        await state.set_state(BotStates.waiting_approve_id)
        await callback.message.answer("➕ Jis user ko approve karna hai uski <b>User ID</b> bhejein (ya /cancel):")
        await callback.answer()

    elif action == "users":
        users = await get_all_users_summary()
        if not users:
            await callback.message.answer("Abhi koi user nahi hai.")
            await callback.answer()
            return

        lines = ["👥 <b>All Users Stats:</b>\n"]
        for u in users[:40]:
            uname = f"@{u['username']}" if u["username"] else (u["first_name"] or "User")
            st = "✅" if u["status"] == "approved" else ("⏳" if u["status"] == "pending" else "❌")
            lines.append(
                f"{st} {uname} (<code>{u['user_id']}</code>) | "
                f"Verified: <b>{u['verified_count']}</b> | Wins: <b>{u['win_count']}</b>"
            )
        await callback.message.answer("\n".join(lines), reply_markup=get_admin_inline_kb())
        await callback.answer()

    elif action == "wins":
        wins = await get_all_wins()
        if not wins:
            await callback.message.answer("Abhi tak koi win code nahi mila hai.")
            await callback.answer()
            return

        lines = [f"🏆 <b>All Won Codes (Total: {len(wins)})</b>\n"]
        for w in wins[:35]:
            uname = f"@{w['username']}" if w["username"] else (w["first_name"] or str(w["user_id"]))
            ts_str = datetime.datetime.fromtimestamp(w["created_at"]).strftime("%d-%m %H:%M")
            lines.append(
                f"• <code>{w['reward_code']}</code> ({w['win_type']}) — "
                f"📱 <code>{w['mobile']}</code> by {uname} [{ts_str}]"
            )
        await callback.message.answer("\n".join(lines), reply_markup=get_admin_inline_kb())
        await callback.answer()

    elif action == "export_wins":
        wins = await get_all_wins()
        if not wins:
            await callback.answer("No wins to export!", show_alert=True)
            return

        buf_lines = []
        for w in wins:
            uname = f"@{w['username']}" if w["username"] else str(w["user_id"])
            ts_str = datetime.datetime.fromtimestamp(w["created_at"]).strftime("%Y-%m-%d %H:%M:%S")
            buf_lines.append(
                f"{w['reward_code']} | {w['win_type']} | {w['mobile']} | {uname} ({w['user_id']}) | {ts_str}"
            )
        content = "\n".join(buf_lines).encode("utf-8")
        doc = BufferedInputFile(content, filename="golddrop_won_codes.txt")
        await callback.message.answer_document(doc, caption=f"🏆 Total Won Codes: <b>{len(wins)}</b>")
        await callback.answer("Exported!")


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing!")

    init_db()
    await seed_initial_approved_users()
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    logger.info(
        "GoldDrop Bot started | Admin: %s | Photo: %s",
        ADMIN_ID,
        "OK" if REPO_PHOTO_BYTES else "MISSING",
    )
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
