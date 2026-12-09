import asyncio
import base64
import datetime
import hashlib
import hmac
import io
import itertools
import json
import logging
import os
import random
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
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
from PIL import Image

# ==============================================================================
# CONFIGURATION
# ==============================================================================
BOT_TOKEN = (
    os.getenv("BOT_TOKEN") or "9161486220:AAH29ubkv1u4jxxZqzs7SSarZine2y15vFs"
).strip()
ADMIN_ID = int((os.getenv("ADMIN_ID") or "1856777407").strip())

DEFAULT_DATA_DIR = "/data" if os.path.isdir("/data") else "./data"
DATA_DIR = (os.getenv("DATA_DIR") or DEFAULT_DATA_DIR).strip() or DEFAULT_DATA_DIR
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = (os.getenv("DB_PATH") or os.path.join(DATA_DIR, "golddrop_reg_bot.db")).strip()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PHOTO_PATH = (os.getenv("PHOTO_PATH") or os.path.join(BASE_DIR, "photo.jpg")).strip()
CUSTOM_PROXY_FILE = (os.getenv("PROXY_FILE") or "").strip()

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

DEFAULT_ROTATING_PROXY = (
    "http://res-in:pgw-4f8f01ae12a8367a146ae1ac0b284d4602ff4d6a716aaefa@gw.proxyrise.com:443"
)
PROXY_LIST_RAW = (os.getenv("PROXY_LIST") or "").strip()
PROXY_URL_RAW = (os.getenv("PROXY_URL") or "").strip()


def _parse_single_proxy(raw: str) -> str:
    s = raw.strip()
    if not s or s.startswith("#"):
        return ""
    if "://" in s:
        return s
    parts = s.split(":")
    if len(parts) == 4:
        host, port, user, pwd = [p.strip() for p in parts]
        if host and port and user and pwd:
            return f"http://{user}:{pwd}@{host}:{port}"
    return f"http://{s}"


def _load_proxy_file_lines() -> List[str]:
    candidates = [
        CUSTOM_PROXY_FILE,
        os.path.join(BASE_DIR, "proxies.txt"),
        os.path.join(os.getcwd(), "proxies.txt"),
        os.path.join(DATA_DIR, "proxies.txt"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
                if lines:
                    return lines
            except Exception:
                continue
    return []


def _build_proxy_pool() -> List[str]:
    raw_items: List[str] = []
    if PROXY_LIST_RAW:
        raw_items.extend(re.split(r"[\n,]+", PROXY_LIST_RAW))
    if PROXY_URL_RAW:
        raw_items.append(PROXY_URL_RAW)
    raw_items.extend(_load_proxy_file_lines())

    pool: List[str] = []
    for item in raw_items:
        parsed = _parse_single_proxy(item)
        if parsed and parsed not in pool:
            pool.append(parsed)

    if not pool:
        pool.append(DEFAULT_ROTATING_PROXY)
    return pool


PROXY_POOL: List[str] = _build_proxy_pool()
_proxy_iter = itertools.cycle(PROXY_POOL) if PROXY_POOL else None
_proxy_lock = threading.Lock()


def pick_next_proxy() -> Optional[str]:
    if not _proxy_iter:
        return None
    with _proxy_lock:
        return next(_proxy_iter)


def proxy_dict_for(proxy_url: Optional[str]) -> Optional[Dict[str, str]]:
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}


def mask_proxy(proxy_url: Optional[str]) -> str:
    if not proxy_url:
        return "Direct (Railway IP)"
    return re.sub(r"://([^:@]+):([^@]+)@", r"://***:***@", proxy_url)


PINCODES = ["500001", "509412", "501101", "505532"]
_pincode_iter = itertools.cycle(PINCODES)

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
    try:
        await msg.delete()
    except Exception:
        pass


def is_valid_api_key(key: str) -> bool:
    return bool(API_KEY_REGEX.match((key or "").strip()))


def compress_image_bytes(raw_bytes: bytes) -> bytes:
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
    return str(next(_pincode_iter))


def random_email(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._]", "", name.lower().replace(" ", random.choice([".", "_", ""])))
    if not cleaned:
        cleaned = "player"
    suffix = random.choice([str(random.randint(1, 9999)), str(random.randint(10, 99)), ""])
    return f"{cleaned}{suffix}@gmail.com"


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


def start_registration_sync(
    xsolve_key: str,
    name: str,
    mobile: str,
    on_step: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    if not REPO_PHOTO_BYTES:
        return {
            "ok": False,
            "limit_reached": False,
            "message": "Server par photo.jpg missing hai! GitHub repo mein photo.jpg add karein.",
        }

    proxy_url = pick_next_proxy()
    proxies = proxy_dict_for(proxy_url)

    def notify(step_text: str) -> None:
        if on_step:
            on_step(step_text)

    notify(f"IP & Session ready ({mask_proxy(proxy_url)})")

    sess = requests.Session()
    if proxies:
        sess.proxies.update(proxies)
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
        detected_ip = str(ip_info.get("query") or "")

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

        notify("Solving captcha with XSolve...")
        captcha_token, cap_err = solve_turnstile_xsolve(
            api_key=xsolve_key,
            sitekey=DEFAULT_TURNSTILE_SITEKEY,
            page_url=f"{BASE_URL}/register",
        )
        if not captcha_token:
            return {
                "ok": False,
                "limit_reached": False,
                "message": f"Captcha Solve Failed: {cap_err}",
            }

        notify("Submitting registration & sending OTP...")
        email = random_email(name)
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

        msg_lower = str(msg).lower()
        limit_hit = any(
            word in msg_lower
            for word in ("limit", "already", "maximum", "exceed", "used", "registered", "exists")
        )

        if status_code == 200:
            notify("OTP Sent!")
            return {
                "ok": True,
                "limit_reached": False,
                "message": str(msg),
                "user_key": user_key,
                "data_key": data_key,
                "cookies": sess.cookies.get_dict(),
                "proxy_url": proxy_url,
                "detected_ip": detected_ip,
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
        limit_hit = any(
            word in str(err_msg).lower()
            for word in ("limit", "already", "maximum", "exceed", "used", "registered", "exists")
        )
        return {"ok": False, "limit_reached": limit_hit, "message": str(err_msg)}
    except Exception as e:
        return {"ok": False, "limit_reached": False, "message": f"Error: {e}"}


def verify_otp_sync(
    user_key: str,
    data_key: str,
    cookies: Dict[str, str],
    otp: str,
    proxy_url: Optional[str] = None,
) -> Dict[str, Any]:
    sess = requests.Session()
    proxies = proxy_dict_for(proxy_url)
    if proxies:
        sess.proxies.update(proxies)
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
                InlineKeyboardButton(text="👥 Users & Stats", callback_data="adm:users"),
                InlineKeyboardButton(text="🏆 All Win Codes", callback_data="adm:wins"),
            ],
            [
                InlineKeyboardButton(text="📥 Download Wins (.txt)", callback_data="adm:export_wins"),
            ],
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
        await message.answer("🚫 <b>Access Rejected!</b>\nAdmin ne aapki request reject kar di hai.")
        return None
    if status != "approved":
        await message.answer(
            "⏳ <b>Approval Pending</b>\nAapki request Admin ko bhej di gayi hai. Approve hone ke baad hi aap bot use kar payenge."
        )
        return None
    return user


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    uid = message.from_user.id
    uname = message.from_user.username or ""
    fname = message.from_user.first_name or "User"

    existing = await get_user(uid)
    user = await upsert_user(uid, uname, fname)

    proxy_summary = f"Residential Rotating IN ({len(PROXY_POOL)} pool)" if PROXY_POOL else "Direct"

    if is_admin(uid):
        await message.answer(
            f"👑 <b>Welcome Admin ({fname})!</b>\n\n"
            f"• Saved Name: <b>{user.get('saved_name') or 'Not Set'}</b>\n"
            f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>\n"
            f"• Proxy Mode: <b>{proxy_summary}</b>\n"
            f"• Photo (<code>photo.jpg</code>): {'✅ Ready' if REPO_PHOTO_BYTES else '❌ Missing'}\n\n"
            "Neeche ke buttons se Claim Reward, Add Key ya Admin Panel kholein:",
            reply_markup=get_main_keyboard(uid),
        )
        return

    status = user.get("status", "pending")
    if status == "approved":
        await message.answer(
            f"👋 <b>Welcome {fname}!</b>\n\n"
            f"• Saved Name: <b>{user.get('saved_name') or 'Not Set (👤 Set Name dabayein)'}</b>\n"
            f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>\n\n"
            "Start karne ke liye pehle <b>👤 Set Name</b> aur <b>🔑 Add Key</b> set karein, phir <b>🎁 Claim Reward</b> dabayein.",
            reply_markup=get_main_keyboard(uid),
        )
        return

    if status == "rejected":
        await message.answer("🚫 <b>Access Denied!</b> Admin ne aapka access reject kar diya hai.")
        return

    await message.answer(
        "⏳ <b>Access Request Sent!</b>\nAdmin approval ka intezaar karein. Approve hote hi aapko notification mil jayega."
    )
    if ADMIN_ID != 0 and (not existing or existing.get("status") == "pending"):
        mention = f"@{uname}" if uname else fname
        try:
            await bot.send_message(
                ADMIN_ID,
                f"🔔 <b>New User Approval Request</b>\n\n"
                f"• Name: <b>{fname}</b>\n"
                f"• Username: {mention}\n"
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
        await set_user_status(target_uid, "approved")
        await callback.message.edit_text(callback.message.text + "\n\n✅ <b>APPROVED by Admin</b>")
        await callback.answer("User Approved!")
        try:
            await bot.send_message(
                target_uid,
                "✅ <b>Aapka Access Approve Ho Gaya Hai!</b>\n\n"
                "Ab aap neeche ke buttons se apna <b>Name</b> aur <b>XSolve API Key</b> set karke <b>🎁 Claim Reward</b> chala sakte hain.",
                reply_markup=get_main_keyboard(target_uid),
            )
        except Exception:
            pass
    elif action == "reject":
        await set_user_status(target_uid, "rejected")
        await callback.message.edit_text(callback.message.text + "\n\n❌ <b>REJECTED by Admin</b>")
        await callback.answer("User Rejected!")
        try:
            await bot.send_message(
                target_uid,
                "❌ <b>Aapki Access Request Reject Kar Di Gayi Hai.</b>",
            )
        except Exception:
            pass


@router.message(F.text == "👤 Set Name")
async def btn_set_name(message: Message, state: FSMContext) -> None:
    user = await check_approved(message)
    if not user:
        return
    prompt = await message.answer(
        f"👤 <b>Apna Name Bhejein</b> (Current: <code>{user.get('saved_name') or 'None'}</code>)\n"
        "Naam bhejte hi yeh save ho jayega:"
    )
    await state.set_state(BotStates.waiting_name)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
    await safe_delete_message(message)


@router.message(BotStates.waiting_name)
async def handle_save_name(message: Message, state: FSMContext, bot: Bot) -> None:
    user = await check_approved(message)
    if not user:
        return
    name = (message.text or "").strip()
    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")

    if len(name) < 2 or name.startswith("/"):
        await message.answer("⚠️ Sahi naam likhein (kam se kam 2 letters):")
        return

    await set_user_name(message.from_user.id, name)
    await state.clear()
    await safe_delete_message(message)
    if p_chat and p_mid:
        try:
            await bot.delete_message(p_chat, p_mid)
        except Exception:
            pass

    await message.answer(
        f"✅ <b>Name Saved:</b> <code>{name}</code>\n"
        "Ab <b>🎁 Claim Reward</b> dabakar number daalein.",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(F.text == "🔑 Add Key")
async def btn_add_key(message: Message, state: FSMContext) -> None:
    user = await check_approved(message)
    if not user:
        return
    prompt = await message.answer(
        f"🔑 <b>Apni 32-Character XSolve API Key Bhejein</b> (Current: <code>{mask_key(user.get('xsolve_key', ''))}</code>)\n"
        "Example: <code>ad3df09251b30eed5d95cf1033fff430</code>"
    )
    await state.set_state(BotStates.waiting_key)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
    await safe_delete_message(message)


@router.message(BotStates.waiting_key)
async def handle_save_key(message: Message, state: FSMContext, bot: Bot) -> None:
    user = await check_approved(message)
    if not user:
        return
    api_key = (message.text or "").strip()
    data = await state.get_data()
    p_chat = data.get("prompt_chat_id")
    p_mid = data.get("prompt_msg_id")

    if not is_valid_api_key(api_key):
        await message.answer(
            "❌ <b>Invalid API Key Format!</b>\n"
            "Key exact <b>32 hex characters</b> (a-f, 0-9) ki honi chahiye.\n"
            "Example: <code>ad3df09251b30eed5d95cf1033fff430</code>"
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
        f"✅ <b>XSolve API Key Saved:</b> <code>{mask_key(api_key)}</code>\n"
        "Ab <b>🎁 Claim Reward</b> dabakar number daalein.",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(F.text == "📊 My Stats")
async def btn_my_stats(message: Message) -> None:
    user = await check_approved(message)
    if not user:
        return
    await message.answer(
        f"📊 <b>Aapke Stats</b>\n\n"
        f"• Saved Name: <b>{user.get('saved_name') or 'Not Set'}</b>\n"
        f"• XSolve Key: <code>{mask_key(user.get('xsolve_key', ''))}</code>\n"
        f"• Numbers Verified: <b>{user.get('verified_count', 0)}</b>\n"
        f"• Total Wins: <b>{user.get('win_count', 0)}</b>",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(F.text == "🎁 Claim Reward")
async def btn_claim_reward(message: Message, state: FSMContext) -> None:
    user = await check_approved(message)
    if not user:
        return

    if not user.get("saved_name"):
        prompt = await message.answer("👤 Pehle apna <b>Name</b> set karein:\nApna Full Name bhejein:")
        await state.set_state(BotStates.waiting_name)
        await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
        await safe_delete_message(message)
        return

    if not is_valid_api_key(user.get("xsolve_key", "")):
        prompt = await message.answer(
            "🔑 Pehle apni valid <b>32-character XSolve API Key</b> add karein:\n"
            "Example: <code>ad3df09251b30eed5d95cf1033fff430</code>"
        )
        await state.set_state(BotStates.waiting_key)
        await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
        await safe_delete_message(message)
        return

    prompt = await message.answer(
        f"📱 <b>10-Digit Mobile Number Bhejein</b>\n"
        f"• Name: <b>{user['saved_name']}</b>\n"
        f"• XSolve Key: <code>{mask_key(user['xsolve_key'])}</code>"
    )
    await state.set_state(BotStates.waiting_mobile)
    await state.update_data(prompt_chat_id=prompt.chat.id, prompt_msg_id=prompt.message_id)
    await safe_delete_message(message)


@router.message(BotStates.waiting_mobile)
async def handle_mobile_input(message: Message, state: FSMContext, bot: Bot) -> None:
    user = await check_approved(message)
    if not user:
        return

    text = (message.text or "").strip()
    if text in ("🎁 Claim Reward", "🔑 Add Key", "👤 Set Name", "📊 My Stats", "👑 Admin Panel"):
        await state.clear()
        return

    mobile = re.sub(r"\D", "", text)
    if len(mobile) != 10:
        await message.answer("⚠️ Invalid number! Sahi <b>10-digit mobile number</b> bhejein:")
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

    status_msg = await message.answer(
        f"⏳ <b>Live Status — <code>{mobile}</code></b>\n"
        "• IP & Session ready..."
    )

    loop = asyncio.get_running_loop()
    step_queue: asyncio.Queue[str] = asyncio.Queue()

    def on_step(step_line: str) -> None:
        loop.call_soon_threadsafe(step_queue.put_nowait, step_line)

    completed_steps: List[str] = []

    async def pump_steps() -> None:
        while True:
            line = await step_queue.get()
            if not completed_steps or completed_steps[-1] != line:
                completed_steps.append(line)
            body = "\n".join(f"• {s}" for s in completed_steps)
            try:
                await status_msg.edit_text(
                    f"⏳ <b>Live Status — <code>{mobile}</code></b>\n{body}"
                )
            except Exception:
                pass

    reg_task = asyncio.create_task(
        asyncio.to_thread(
            start_registration_sync,
            user["xsolve_key"],
            user["saved_name"],
            mobile,
            on_step,
        )
    )
    pump_task = asyncio.create_task(pump_steps())

    try:
        res = await reg_task
    finally:
        pump_task.cancel()
        await asyncio.gather(pump_task, return_exceptions=True)

    while not step_queue.empty():
        extra = step_queue.get_nowait()
        if not completed_steps or completed_steps[-1] != extra:
            completed_steps.append(extra)

    if not res.get("ok"):
        err_msg = res.get("message", "Registration failed")
        await state.set_state(BotStates.waiting_mobile)
        prefix = "🚫 <b>Number Limit Reached!</b>" if res.get("limit_reached") else "❌ <b>Registration Failed</b>"
        steps_block = "\n".join(f"• {s}" for s in completed_steps)
        await status_msg.edit_text(
            f"{prefix}\n"
            f"• Number: <code>{mobile}</code>\n"
            f"{steps_block}\n"
            f"• Reason: <code>{err_msg}</code>\n\n"
            "👉 <b>Naya 10-digit mobile number bhejein:</b>"
        )
        return

    await state.update_data(
        reg_session={
            "user_key": res["user_key"],
            "data_key": res["data_key"],
            "cookies": res["cookies"],
            "proxy_url": res.get("proxy_url"),
            "mobile": mobile,
            "name": user["saved_name"],
            "email": res["email"],
            "pincode": res["pincode"],
        },
        otp_prompt_msg_id=status_msg.message_id,
    )
    await state.set_state(BotStates.waiting_otp)

    ip_line = f"\n• IP: <code>{res['detected_ip']}</code>" if res.get("detected_ip") else ""
    await status_msg.edit_text(
        f"✅ <b>OTP Sent!</b>\n"
        f"• Number: <code>{mobile}</code>\n"
        f"• Name: <b>{user['saved_name']}</b>\n"
        f"• Pincode: <code>{res['pincode']}</code>{ip_line}\n"
        f"• OTP Validity: <b>2 min</b>\n\n"
        "📩 <b>SMS par aaya OTP dalein (next minute ke pehle 10s mein fire hoga):</b>"
    )


async def wait_next_minute_first_10s_with_timer(wait_msg: Message, otp: str) -> None:
    now = datetime.datetime.now()
    next_minute = now.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
    target_sec = random.uniform(0.4, 8.5)
    target_time = next_minute + datetime.timedelta(seconds=target_sec)
    target_str = target_time.strftime("%H:%M:%S")

    while True:
        current = datetime.datetime.now()
        remaining = (target_time - current).total_seconds()
        if remaining <= 0:
            break
        rem_int = max(1, int(round(remaining)))
        try:
            await wait_msg.edit_text(
                f"⏱️ <b>OTP Timer Armed (2m valid)</b>\n"
                f"• OTP: <code>{otp}</code>\n"
                f"• Target Window: <b>Next minute first 10s</b> (<code>{target_str}</code>)\n"
                f"• <b>Firing in {rem_int}s...</b>"
            )
        except Exception:
            pass
        sleep_chunk = min(2.0, remaining)
        await asyncio.sleep(max(0.05, sleep_chunk))

    try:
        await wait_msg.edit_text(
            f"🚀 <b>Firing OTP Now ({target_str})...</b>"
        )
    except Exception:
        pass


@router.message(BotStates.waiting_otp)
async def handle_otp_input(message: Message, state: FSMContext, bot: Bot) -> None:
    user = await check_approved(message)
    if not user:
        return

    otp = re.sub(r"\D", "", (message.text or "").strip())
    if len(otp) < 4 or len(otp) > 8:
        await message.answer("⚠️ Sahi <b>OTP</b> digits bhejein:")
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

    wait_msg = await message.answer(f"⏱️ <b>OTP Timer Set</b> for <code>{otp}</code>...")
    await wait_next_minute_first_10s_with_timer(wait_msg, otp)

    result = await asyncio.to_thread(
        verify_otp_sync,
        reg_session["user_key"],
        reg_session["data_key"],
        reg_session["cookies"],
        otp,
        reg_session.get("proxy_url"),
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
            await record_verification_result(
                user_id=message.from_user.id,
                mobile=reg_session["mobile"],
                used_name=reg_session["name"],
                won=True,
                win_type=win_type,
                reward_code=reward,
                raw_json=raw_str,
            )
            next_prompt = await message.answer(
                f"🎉 <b>CONGRATULATIONS — YOU WON!</b> 🎉\n\n"
                f"• Number: <code>{reg_session['mobile']}</code>\n"
                f"• Win Type: <b>{win_type}</b>\n"
                f"• Reward Code: <code>{reward}</code>\n\n"
                "👉 Agla <b>10-digit mobile number</b> bhejein:"
            )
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
                        f"🏆 <b>NEW WIN ALERT!</b>\n\n"
                        f"• User: {uname} (<code>{message.from_user.id}</code>)\n"
                        f"• Number: <code>{reg_session['mobile']}</code>\n"
                        f"• Win Type: <b>{win_type}</b>\n"
                        f"• Reward Code: <code>{reward}</code>",
                    )
                except Exception:
                    pass
        else:
            await record_verification_result(
                user_id=message.from_user.id,
                mobile=reg_session["mobile"],
                used_name=reg_session["name"],
                won=False,
                raw_json=raw_str,
            )
            next_prompt = await message.answer(
                f"😔 <b>Better Luck Next Time!</b>\n\n"
                f"• Number: <code>{reg_session['mobile']}</code> (Verified ✅)\n"
                f"• Response: <code>{msg_text or 'No Reward Won'}</code>\n\n"
                "👉 Agla <b>10-digit mobile number</b> bhejein:"
            )
            await state.set_state(BotStates.waiting_mobile)
            await state.update_data(prompt_chat_id=next_prompt.chat.id, prompt_msg_id=next_prompt.message_id)
    else:
        await state.set_state(BotStates.waiting_otp)
        await wait_msg.edit_text(
            f"❌ <b>OTP Verification Failed</b>\n"
            f"• Reason: <code>{msg_text or 'Invalid OTP'}</code>\n\n"
            "📩 Sahi <b>OTP</b> dubara dalein:"
        )


@router.message(F.text == "👑 Admin Panel")
async def btn_admin_panel(message: Message) -> None:
    if not is_admin(message.from_user.id):
        return
    users = await get_all_users_summary()
    wins = await get_all_wins()
    total_verified = sum(u["verified_count"] for u in users)
    approved_cnt = sum(1 for u in users if u["status"] == "approved")
    pending_cnt = sum(1 for u in users if u["status"] == "pending")

    await message.answer(
        f"👑 <b>Admin Dashboard</b>\n\n"
        f"• Approved Users: <b>{approved_cnt}</b> | Pending: <b>{pending_cnt}</b>\n"
        f"• Total Verified Numbers: <b>{total_verified}</b>\n"
        f"• Total Wins / Codes: <b>{len(wins)}</b>\n"
        f"• Proxies Loaded: <b>{len(PROXY_POOL)}</b>\n\n"
        "Neeche se Users ki detail ya saare Win Codes dekhein:",
        reply_markup=get_admin_inline_kb(),
    )


@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_panel(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("Unauthorized", show_alert=True)
        return

    action = callback.data.split(":")[1]

    if action == "users":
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
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    logger.info(
        "GoldDrop Bot started | Admin: %s | Proxies: %d | Photo: %s",
        ADMIN_ID,
        len(PROXY_POOL),
        "OK" if REPO_PHOTO_BYTES else "MISSING",
    )
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
