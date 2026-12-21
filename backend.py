import base64
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from PIL import Image, ImageOps
from pydantic import BaseModel

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

# ---------------- Logging & Configuration ----------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wasteloop.backend")

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "wasteloop.db"

_raw_db_url = os.getenv("DATABASE_URL", "").strip()
if _raw_db_url.startswith("postgres://"):
    _raw_db_url = "postgresql://" + _raw_db_url[len("postgres://"):]
DATABASE_URL = _raw_db_url
IS_POSTGRES = bool(DATABASE_URL)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()
GEMINI_FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite").split(",")
    if m.strip()
]

SESSION_TTL_DAYS = max(1, int(os.getenv("SESSION_TTL_DAYS", "30")))
SESSION_TTL_MS = SESSION_TTL_DAYS * 86_400 * 1000
TEMP_SCAN_TTL_MS = 24 * 3600 * 1000
MAX_IMAGE_BYTES = 10 * 1024 * 1024

_raw_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "http://127.0.0.1:5000,http://localhost:5000",
).strip()
ALLOWED_ORIGINS = [o.strip() for o in _raw_origins.split(",") if o.strip()]

CATS = [
    {
        "n": "Plastic",
        "c": "#2563eb",
        "i": "🧴",
        "co2": 1.7,
        "action": "Recycle",
        "reason": "Clean PET (#1) and HDPE (#2) plastics have strong recycling demand and resale value.",
        "steps": [
            "Empty and rinse out food or liquid residue.",
            "Remove caps and crush bottles to save storage volume.",
            "Keep dry and separate by resin code (#1 PET, #2 HDPE) before selling or recycling.",
        ],
        "reuse": "Cut sturdy bottles into self-watering planters, desk organizers, or drip-irrigation feeders.",
        "t": "Rinse, crush and keep caps separate. Clean HDPE and PET sell best when dry.",
    },
    {
        "n": "Paper & Cardboard",
        "c": "#b45309",
        "i": "📦",
        "co2": 1.1,
        "action": "Recycle",
        "reason": "Dry, uncontaminated cardboard and paper fibers can be repulped 5–7 times.",
        "steps": [
            "Remove plastic packing tape, staples, and glossy film labels.",
            "Flatten boxes completely to reduce bulk volume.",
            "Store in a dry area—wet or oil-soaked paper should be composted instead.",
        ],
        "reuse": "Use corrugated sheets as drawer dividers, shipping padding, or garden mulch weed barriers.",
        "t": "Keep dry and flattened. Remove tape and glossy laminates where possible.",
    },
    {
        "n": "Metal",
        "c": "#475569",
        "i": "🔩",
        "co2": 6.0,
        "action": "Sell",
        "reason": "Metals can be recycled infinitely with massive energy savings and high scrap value.",
        "steps": [
            "Use a magnet to separate ferrous (steel/iron) from non-ferrous (aluminium/copper/brass).",
            "Rinse food cans and remove paper wrappers.",
            "Bundle clean scrap metal and list it on the WasteLoop marketplace.",
        ],
        "reuse": "Clean tin cans work well as tool holders, herb pots, or workshop hardware bins.",
        "t": "Separate magnetic (ferrous) from non-magnetic. Aluminium and copper fetch higher prices.",
    },
    {
        "n": "Glass",
        "c": "#0d9488",
        "i": "🫙",
        "co2": 0.35,
        "action": "Reuse",
        "reason": "Intact glass jars and bottles are infinitely reusable and 100% recyclable without quality loss.",
        "steps": [
            "Wash jars thoroughly and remove metal lids or plastic rings.",
            "Sort intact glass by colour (clear, green, brown) for recycling.",
            "Wrap any broken glass carefully in thick newspaper and label clearly before disposal.",
        ],
        "reuse": "Sterilize jars for pantry dry-goods storage, pickles, overnight oats, or candle holders.",
        "t": "Sort by colour and remove lids and labels. Bag broken glass separately for safety.",
    },
    {
        "n": "E-Waste",
        "c": "#7c3aed",
        "i": "🔌",
        "co2": 8.5,
        "action": "Dispose Safely",
        "reason": "Electronics contain hazardous heavy metals and lithium batteries alongside recoverable precious metals.",
        "steps": [
            "Back up and factory-reset / wipe all personal data from storage devices.",
            "Tape battery terminals and store lithium cells separately—never crush or puncture them.",
            "Hand over to an authorized e-waste recycler or certified bulk buyer.",
        ],
        "reuse": "Working older phones or laptops can be wiped and donated to students or repurposed as smart monitors.",
        "t": "Wipe personal data first and keep batteries apart. Never open lithium cells.",
    },
    {
        "n": "Organic",
        "c": "#15803d",
        "i": "🍂",
        "co2": 0.6,
        "action": "Compost",
        "reason": "Composting diverts food and garden waste from landfills where it would otherwise emit methane.",
        "steps": [
            "Remove all stickers, rubber bands, plastic bags, and metal twist ties.",
            "Mix wet kitchen greens with dry carbon browns (dried leaves, shredded plain cardboard).",
            "Turn the compost pile weekly or send bulk organic waste to a biogas/composting facility.",
        ],
        "reuse": "Turn vegetable peels into nutrient-rich garden compost or citrus peels into natural bio-enzyme cleaner.",
        "t": "Suitable for composting or biogas. Keep free of plastic contamination.",
    },
    {
        "n": "Textile",
        "c": "#db2777",
        "i": "👕",
        "co2": 3.6,
        "action": "Donate",
        "reason": "Extending clothing life through donation or reuse saves far more water and CO₂ than recycling fibers.",
        "steps": [
            "Wash and dry garments completely so they do not develop mold.",
            "Separate wearable items for donation from torn/stained fabrics for fiber recycling.",
            "Sort by fabric type (cotton, denim, polyester) and bale dry for bulk textile recyclers.",
        ],
        "reuse": "Cut worn cotton T-shirts into washable cleaning rags, tote bags, or braided rugs.",
        "t": "Sort by fibre type and bale dry for reuse or fibre recovery.",
    },
    {
        "n": "Other",
        "c": "#334155",
        "i": "♻️",
        "co2": 0.8,
        "action": "Dispose Safely",
        "reason": "Mixed or unidentified waste requires inspection to avoid contaminating recyclable streams.",
        "steps": [
            "Check packaging for recycling symbols or hazardous material warnings.",
            "Separate any clearly recyclable parts (cardboard sleeve, metal cap, plastic tray).",
            "Dispose of non-recyclable or hazardous remnants through municipal waste channels.",
        ],
        "reuse": "Inspect whether individual components can be salvaged for repair or DIY projects.",
        "t": "Describe the material clearly so buyers can assess it before purchase.",
    },
]
CAT_MAP = {c["n"]: c for c in CATS}
CAT_NAMES = [c["n"] for c in CATS]
VALID_ACTIONS = ["Recycle", "Reuse", "Compost", "Sell", "Donate", "Dispose Safely"]


# ---------------- Unified Database Layer (PostgreSQL + SQLite) ----------------
class DB:
    def __init__(self, autocommit: bool = False):
        self.is_pg = IS_POSTGRES
        if self.is_pg:
            if psycopg is None:
                raise RuntimeError(
                    "DATABASE_URL is set, but psycopg is not installed. Run: pip install 'psycopg[binary]'"
                )
            self.conn = psycopg.connect(
                DATABASE_URL,
                row_factory=dict_row,
                connect_timeout=10,
                autocommit=autocommit,
            )
        else:
            self.conn = sqlite3.connect(
                DB_PATH,
                timeout=15.0,
                isolation_level=None if autocommit else "",
                check_same_thread=False,
            )
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON;")

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.is_pg else query

    def execute(self, query: str, params: tuple = ()) -> None:
        cur = self.conn.execute(self._sql(query), params)
        cur.close()

    def executemany(self, query: str, seq) -> None:
        cur = self.conn.cursor()
        try:
            cur.executemany(self._sql(query), seq)
        finally:
            cur.close()

    def fetchone(self, query: str, params: tuple = ()) -> Optional[dict]:
        cur = self.conn.execute(self._sql(query), params)
        try:
            row = cur.fetchone()
            return dict(row) if row is not None else None
        finally:
            cur.close()

    def fetchall(self, query: str, params: tuple = ()) -> list[dict]:
        cur = self.conn.execute(self._sql(query), params)
        try:
            rows = cur.fetchall()
            return [dict(r) for r in rows]
        finally:
            cur.close()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "DB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()


def init_db() -> None:
    pk_auto = "BIGSERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'buyer')),
            pass_hash TEXT NOT NULL,
            created BIGINT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            created BIGINT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS listings (
            id TEXT PRIMARY KEY,
            seller_id TEXT NOT NULL,
            seller_name TEXT NOT NULL,
            cat TEXT NOT NULL,
            item TEXT NOT NULL,
            qty DOUBLE PRECISION NOT NULL,
            price DOUBLE PRECISION NOT NULL,
            img TEXT NOT NULL,
            created BIGINT NOT NULL,
            FOREIGN KEY(seller_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS carts (
            user_id TEXT NOT NULL,
            listing_id TEXT NOT NULL,
            qty DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (user_id, listing_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(listing_id) REFERENCES listings(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            buyer_id TEXT NOT NULL,
            total DOUBLE PRECISION NOT NULL,
            address TEXT NOT NULL,
            method TEXT NOT NULL,
            payment_id TEXT NOT NULL,
            date BIGINT NOT NULL,
            FOREIGN KEY(buyer_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS order_items (
            id {pk_auto},
            order_id TEXT NOT NULL,
            listing_id TEXT NOT NULL,
            item TEXT NOT NULL,
            cat TEXT NOT NULL,
            seller_id TEXT NOT NULL,
            seller_name TEXT NOT NULL,
            qty DOUBLE PRECISION NOT NULL,
            price DOUBLE PRECISION NOT NULL,
            amount DOUBLE PRECISION NOT NULL,
            FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS temp_scans (
            id TEXT PRIMARY KEY,
            img TEXT NOT NULL,
            cat TEXT NOT NULL,
            item TEXT NOT NULL,
            confidence DOUBLE PRECISION NOT NULL,
            manual INTEGER NOT NULL,
            note TEXT NOT NULL,
            action TEXT NOT NULL DEFAULT 'Recycle',
            reason TEXT NOT NULL DEFAULT '',
            steps_json TEXT NOT NULL DEFAULT '[]',
            reuse_idea TEXT NOT NULL DEFAULT '',
            created BIGINT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id {pk_auto},
            owner_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            created BIGINT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS impact_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            user_name TEXT NOT NULL,
            cat TEXT NOT NULL,
            item TEXT NOT NULL,
            action TEXT NOT NULL,
            qty DOUBLE PRECISION NOT NULL,
            co2_saved DOUBLE PRECISION NOT NULL,
            created BIGINT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_listings_seller ON listings(seller_id)",
        "CREATE INDEX IF NOT EXISTS idx_listings_active ON listings(qty, created DESC)",
        "CREATE INDEX IF NOT EXISTS idx_orders_buyer ON orders(buyer_id, date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id)",
        "CREATE INDEX IF NOT EXISTS idx_order_items_seller ON order_items(seller_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_owner ON chat_messages(owner_id, id)",
        "CREATE INDEX IF NOT EXISTS idx_temp_scans_created ON temp_scans(created)",
    ]

    with DB() as db:
        if not IS_POSTGRES:
            db.execute("PRAGMA journal_mode = WAL;")
        for stmt in ddl_statements:
            db.execute(stmt)

        if not IS_POSTGRES:
            for col_sql in [
                "ALTER TABLE temp_scans ADD COLUMN action TEXT NOT NULL DEFAULT 'Recycle'",
                "ALTER TABLE temp_scans ADD COLUMN reason TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE temp_scans ADD COLUMN steps_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE temp_scans ADD COLUMN reuse_idea TEXT NOT NULL DEFAULT ''",
            ]:
                try:
                    db.execute(col_sql)
                except sqlite3.OperationalError:
                    pass
        db.commit()
    logger.info("Database initialized (%s)", "PostgreSQL" if IS_POSTGRES else f"SQLite: {DB_PATH}")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="WasteLoop Backend API", version="2.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials="*" not in ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- Helpers ----------------
def cat_of(name: str) -> dict:
    return CAT_MAP.get(name, CATS[-1])


def round2(n: float) -> float:
    return round(float(n), 2)


def now_ms() -> int:
    return int(time.time() * 1000)


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    candidate = hash_password(password, salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


def shrink_image(raw_bytes: bytes) -> str:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((640, 640))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def default_disposal_for(cat_name: str) -> dict:
    c = cat_of(cat_name)
    return {
        "action": c["action"],
        "reason": c["reason"],
        "steps": c["steps"],
        "reuse": c["reuse"],
    }


# ---------------- Gemini AI (Auto-Retry + Model Failover) ----------------
def call_gemini(
    contents: list,
    system_instruction: Optional[str] = None,
    timeout: int = 35,
    json_mode: bool = False,
) -> Optional[str]:
    if not GEMINI_API_KEY:
        return None

    payload: dict = {"contents": contents}
    if system_instruction:
        payload["system_instruction"] = {"parts": [{"text": system_instruction}]}
    if json_mode:
        payload["generationConfig"] = {"responseMimeType": "application/json"}

    models_to_try = list(dict.fromkeys([GEMINI_MODEL, *GEMINI_FALLBACK_MODELS]))
    encoded = json.dumps(payload).encode("utf-8")
    last_err: Optional[Exception] = None

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=encoded,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": GEMINI_API_KEY,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                candidates = data.get("candidates") or []
                if not candidates:
                    logger.warning("Gemini (%s) returned no candidates: %s", model_name, str(data)[:300])
                    return None
                parts = candidates[0].get("content", {}).get("parts") or []
                text_parts = [
                    p["text"]
                    for p in parts
                    if isinstance(p.get("text"), str) and not p.get("thought")
                ]
                return "".join(text_parts).strip() or None
            except urllib.error.HTTPError as err:
                body = err.read().decode("utf-8", errors="replace")[:400]
                logger.warning(
                    "Gemini HTTP %s on %s (attempt %d): %s",
                    err.code,
                    model_name,
                    attempt + 1,
                    body,
                )
                last_err = err
                if err.code in (429, 503):
                    if attempt == 0:
                        time.sleep(1.2)
                        continue
                    break  # Fail over to the next model
                if err.code == 404:
                    break  # Model not available; try next model
                raise
            except (urllib.error.URLError, TimeoutError) as err:
                logger.warning(
                    "Gemini network/timeout on %s (attempt %d): %s",
                    model_name,
                    attempt + 1,
                    err,
                )
                last_err = err
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                break

    if last_err:
        raise last_err
    return None


def identify_waste(data_url: str) -> dict:
    fallback_disp = default_disposal_for("Other")
    if not GEMINI_API_KEY:
        return {
            "category": "Other",
            "item": "",
            "confidence": 0.0,
            "manual": 1,
            "note": "AI identification is not configured (set GEMINI_API_KEY). Choose a section below to update Smart Disposal guidance.",
            "action": fallback_disp["action"],
            "reason": fallback_disp["reason"],
            "steps": fallback_disp["steps"],
            "reuse": fallback_disp["reuse"],
        }

    b64_data = data_url.split(",", 1)[1] if "," in data_url else data_url
    prompt = (
        f"You are an AI Waste Classifier and Smart Disposal Assistant for a recycling marketplace. "
        f"Analyze the photo and choose exactly one category from: {', '.join(CAT_NAMES)}. "
        f"Also choose the single best recommended_action from: {', '.join(VALID_ACTIONS)}. "
        f"Reply with valid JSON only, no markdown fences:\n"
        f'{{"category":"<category>","item":"<short item name>","confidence":<0 to 1>,'
        f'"recommended_action":"<one of {", ".join(VALID_ACTIONS)}>",'
        f'"action_reason":"<1 clear sentence explaining why>",'
        f'"disposal_steps":["<step 1>","<step 2>","<step 3>"],'
        f'"reuse_idea":"<1 practical reuse/upcycling idea>"}}'
    )
    try:
        text = call_gemini(
            [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}},
                    ],
                }
            ],
            timeout=35,
            json_mode=True,
        )
        if not text:
            raise ValueError("Empty response from Gemini")
        cleaned = text.replace("```json", "").replace("```", "").strip()
        parsed = json.loads(cleaned)

        cat = parsed.get("category") if parsed.get("category") in CAT_MAP else "Other"
        defaults = default_disposal_for(cat)
        action = parsed.get("recommended_action")
        if action not in VALID_ACTIONS:
            action = defaults["action"]
        steps = parsed.get("disposal_steps")
        if not isinstance(steps, list) or not steps:
            steps = defaults["steps"]
        steps = [str(s).strip() for s in steps[:4] if str(s).strip()] or defaults["steps"]

        return {
            "category": cat,
            "item": str(parsed.get("item") or "")[:60],
            "confidence": max(0.0, min(1.0, float(parsed.get("confidence") or 0.0))),
            "manual": 0,
            "note": "",
            "action": action,
            "reason": str(parsed.get("action_reason") or defaults["reason"])[:260],
            "steps": steps,
            "reuse": str(parsed.get("reuse_idea") or defaults["reuse"])[:240],
        }
    except Exception:
        logger.exception("Waste photo identification failed")
        return {
            "category": "Other",
            "item": "",
            "confidence": 0.0,
            "manual": 1,
            "note": "The AI could not identify this photo right now. Choose the section below.",
            "action": fallback_disp["action"],
            "reason": fallback_disp["reason"],
            "steps": fallback_disp["steps"],
            "reuse": fallback_disp["reuse"],
        }


def answer_open_chat(history: list[dict], question: str) -> str:
    if not GEMINI_API_KEY:
        return "AI chat is not configured yet. Add GEMINI_API_KEY to .env to enable open-ended answers."

    system_prompt = (
        "You are WasteLoop's helpful, open-ended AI Assistant. "
        "You can answer any question on any topic clearly, accurately, and directly — "
        "including general knowledge, coding, academics, daily advice, writing, and waste or sustainability. "
        "Keep formatting clean and easy to read in plain text."
    )
    contents = []
    for m in history[-16:]:
        role = "user" if m["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    contents.append({"role": "user", "parts": [{"text": question}]})

    try:
        reply = call_gemini(contents, system_instruction=system_prompt, timeout=45)
        return (reply or "").strip() or "I couldn't generate a response for that. Please try rephrasing or asking again."
    except Exception:
        logger.exception("Chatbot Gemini call failed")
        return "The AI service is temporarily experiencing high demand. Please send your message again in a few seconds."


_impact_insight_cache: dict = {"key": None, "text": ""}


def generate_impact_insight(stats: dict) -> str:
    if stats["total_kg"] <= 0:
        return (
            "No diverted waste has been recorded yet. Complete a marketplace trade or log a recycled, reused, "
            "or composted item below to start tracking your real-world CO₂ savings."
        )

    cache_key = (stats["total_kg"], stats["total_co2"], stats["top_cat"], stats["total_actions"])
    if _impact_insight_cache["key"] == cache_key and _impact_insight_cache["text"]:
        return _impact_insight_cache["text"]

    fallback = (
        f"Together, WasteLoop has diverted {stats['total_kg']} kg of waste from landfills, avoiding an estimated "
        f"{stats['total_co2']} kg of CO₂ emissions — roughly equivalent to {stats['trees']} mature trees absorbing carbon "
        f"for a year or skipping {stats['car_km']} km of petrol-car driving. "
        f"Your biggest impact category so far is {stats['top_cat']}. Prioritize high-impact streams like Metals, E-Waste, and Textiles next to multiply CO₂ savings."
    )
    if not GEMINI_API_KEY:
        return fallback

    prompt = (
        f"Write a concise, motivating 3-sentence environmental impact summary for WasteLoop based on these real numbers:\n"
        f"- Total waste diverted: {stats['total_kg']} kg\n"
        f"- Estimated CO2 avoided: {stats['total_co2']} kg CO2e\n"
        f"- Top material category: {stats['top_cat']}\n"
        f"- Marketplace trades: {stats['trade_kg']} kg, Direct eco-actions: {stats['direct_kg']} kg\n"
        f"Give one concrete suggestion for what material stream to prioritize next. Plain text only."
    )
    try:
        reply = call_gemini([{"role": "user", "parts": [{"text": prompt}]}], timeout=25)
        result = (reply or "").strip() or fallback
        if reply:
            _impact_insight_cache["key"] = cache_key
            _impact_insight_cache["text"] = result
        return result
    except Exception:
        logger.exception("Impact insight Gemini call failed")
        return fallback


# ---------------- Auth Dependencies ----------------
def extract_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def get_optional_user(authorization: Optional[str] = Header(default=None)) -> Optional[dict]:
    token = extract_token(authorization)
    if not token:
        return None
    cutoff = now_ms() - SESSION_TTL_MS
    with DB() as db:
        row = db.fetchone(
            """
            SELECT u.id, u.name, u.email, u.role, s.created AS session_created
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        )
        if not row:
            return None
        if row["session_created"] < cutoff:
            db.execute("DELETE FROM sessions WHERE token = ?", (token,))
            db.commit()
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "role": row["role"],
        }


def require_user(user: Optional[dict] = Depends(get_optional_user)) -> dict:
    if not user:
        raise HTTPException(status_code=401, detail="Please log in to continue.")
    return user


def require_role(role: str):
    def _check(user: dict = Depends(require_user)) -> dict:
        if user["role"] != role:
            label = "suppliers" if role == "user" else "buyers"
            raise HTTPException(status_code=403, detail=f"That action is only for {label}.")
        return user
    return _check


# ---------------- Domain Queries ----------------
def format_scan_row(row: dict) -> dict:
    d = dict(row)
    defaults = default_disposal_for(d["cat"])
    try:
        steps = json.loads(d.get("steps_json") or "[]")
    except Exception:
        steps = []
    d["action"] = d.get("action") if d.get("action") in VALID_ACTIONS else defaults["action"]
    d["reason"] = d.get("reason") or defaults["reason"]
    d["steps"] = steps or defaults["steps"]
    d["reuse_idea"] = d.get("reuse_idea") or defaults["reuse"]
    return d


def compute_impact(user_id: Optional[str] = None, db: Optional[DB] = None) -> dict:
    owns_db = db is None
    conn = db if db is not None else DB()
    try:
        trade_rows = conn.fetchall(
            """
            SELECT oi.cat, oi.qty, oi.seller_id, o.buyer_id
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            """
        )
        direct_rows = conn.fetchall(
            "SELECT id, user_id, user_name, cat, item, action, qty, co2_saved, created FROM impact_logs ORDER BY created DESC"
        )
    finally:
        if owns_db:
            conn.close()

    by_cat = {c["n"]: {"cat": c["n"], "qty": 0.0, "co2": 0.0, "entries": 0} for c in CATS}
    trade_kg = trade_co2 = direct_kg = direct_co2 = my_kg = my_co2 = 0.0

    for r in trade_rows:
        c = cat_of(r["cat"])
        q = float(r["qty"])
        co2 = round2(q * c["co2"])
        trade_kg = round2(trade_kg + q)
        trade_co2 = round2(trade_co2 + co2)
        by_cat[c["n"]]["qty"] = round2(by_cat[c["n"]]["qty"] + q)
        by_cat[c["n"]]["co2"] = round2(by_cat[c["n"]]["co2"] + co2)
        by_cat[c["n"]]["entries"] += 1
        if user_id and (r["buyer_id"] == user_id or r["seller_id"] == user_id):
            my_kg = round2(my_kg + q)
            my_co2 = round2(my_co2 + co2)

    recent_logs = []
    for r in direct_rows:
        c = cat_of(r["cat"])
        q = float(r["qty"])
        co2 = round2(float(r["co2_saved"]))
        direct_kg = round2(direct_kg + q)
        direct_co2 = round2(direct_co2 + co2)
        by_cat[c["n"]]["qty"] = round2(by_cat[c["n"]]["qty"] + q)
        by_cat[c["n"]]["co2"] = round2(by_cat[c["n"]]["co2"] + co2)
        by_cat[c["n"]]["entries"] += 1
        if user_id and r["user_id"] == user_id:
            my_kg = round2(my_kg + q)
            my_co2 = round2(my_co2 + co2)
        if len(recent_logs) < 15:
            recent_logs.append(r)

    total_kg = round2(trade_kg + direct_kg)
    total_co2 = round2(trade_co2 + direct_co2)
    breakdown = sorted([v for v in by_cat.values() if v["qty"] > 0], key=lambda x: x["co2"], reverse=True)
    max_co2 = max([b["co2"] for b in breakdown], default=1.0)
    top_cat = breakdown[0]["cat"] if breakdown else "None yet"

    return {
        "total_kg": total_kg,
        "total_co2": total_co2,
        "trade_kg": trade_kg,
        "direct_kg": direct_kg,
        "total_actions": len(trade_rows) + len(direct_rows),
        "my_kg": my_kg,
        "my_co2": my_co2,
        "trees": round2(total_co2 / 21.0),
        "car_km": round2(total_co2 / 0.19),
        "phone_charges": int(round(total_co2 / 0.008)),
        "breakdown": breakdown,
        "max_co2": max_co2,
        "top_cat": top_cat,
        "recent_logs": recent_logs,
    }


# ---------------- Request Schemas ----------------
class SignupIn(BaseModel):
    name: str
    email: str
    password: str
    role: str


class LoginIn(BaseModel):
    email: str
    password: str


class ScanUploadIn(BaseModel):
    img_b64: str


class ScanUpdateIn(BaseModel):
    cat: str
    item: str
    refresh_advice: bool = False


class ListingCreateIn(BaseModel):
    scan_id: str
    cat: str
    item: str
    qty: float
    price: float


class CartAddIn(BaseModel):
    listing_id: str
    qty: float


class CartActionIn(BaseModel):
    listing_id: str
    action: str  # 'inc' | 'dec' | 'remove'


class CheckoutIn(BaseModel):
    address: str
    method: str


class ChatMessageIn(BaseModel):
    message: str
    guest_id: Optional[str] = None


class ImpactLogIn(BaseModel):
    cat: str
    item: str
    action: str
    qty: float


# ---------------- Health & Home ----------------
@app.api_route("/", methods=["GET", "HEAD"])
def root():
    return {
        "service": "WasteLoop Backend API",
        "status": "running",
        "ai_enabled": bool(GEMINI_API_KEY),
        "model": GEMINI_MODEL if GEMINI_API_KEY else None,
        "fallback_models": GEMINI_FALLBACK_MODELS if GEMINI_API_KEY else [],
        "db": "postgres" if IS_POSTGRES else "sqlite",
        "docs": "/docs",
        "health": "/health",
    }


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    try:
        with DB() as db:
            db.fetchone("SELECT 1 AS ok")
        return {"status": "ok", "db": "postgres" if IS_POSTGRES else "sqlite"}
    except Exception:
        logger.exception("Health check failed")
        raise HTTPException(status_code=503, detail="Database unavailable")


@app.get("/api/home")
def get_home():
    with DB() as db:
        rows = db.fetchall("SELECT cat FROM listings WHERE qty > 0")
        orders_row = db.fetchone("SELECT COUNT(*) AS c FROM orders")
        orders_count = orders_row["c"] if orders_row else 0
        impact = compute_impact(db=db)

    cat_counts = {c["n"]: 0 for c in CATS}
    for r in rows:
        if r["cat"] in cat_counts:
            cat_counts[r["cat"]] += 1

    return {
        "live_count": len(rows),
        "orders_count": orders_count,
        "cat_counts": cat_counts,
        "impact": impact,
    }


# ---------------- Auth Endpoints ----------------
@app.post("/api/auth/signup")
def signup(body: SignupIn):
    name = body.name.strip()[:80]
    email = body.email.strip().lower()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Enter your full name.")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(body.password) < 6 or len(body.password) > 128:
        raise HTTPException(status_code=400, detail="Password must be between 6 and 128 characters.")
    role = body.role if body.role in ("user", "buyer") else "user"

    uid = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    now = now_ms()

    with DB() as db:
        if db.fetchone("SELECT 1 AS ok FROM users WHERE email = ?", (email,)):
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        try:
            db.execute(
                "INSERT INTO users (id, name, email, role, pass_hash, created) VALUES (?, ?, ?, ?, ?, ?)",
                (uid, name, email, role, hash_password(body.password), now),
            )
            db.execute("INSERT INTO sessions (token, user_id, created) VALUES (?, ?, ?)", (token, uid, now))
            db.commit()
        except Exception as exc:
            db.rollback()
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                raise HTTPException(status_code=409, detail="An account with this email already exists.")
            raise

    return {"token": token, "user": {"id": uid, "name": name, "email": email, "role": role}}


@app.post("/api/auth/login")
def login(body: LoginIn):
    email = body.email.strip().lower()
    if len(body.password) < 6 or len(body.password) > 128:
        raise HTTPException(status_code=400, detail="Password must be between 6 and 128 characters.")

    with DB() as db:
        row = db.fetchone("SELECT * FROM users WHERE email = ?", (email,))
        if not row or not verify_password(body.password, row["pass_hash"]):
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        token = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO sessions (token, user_id, created) VALUES (?, ?, ?)",
            (token, row["id"], now_ms()),
        )
        db.commit()
        user = {"id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"]}

    return {"token": token, "user": user}


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(require_user)):
    cart_count = 0
    if user["role"] == "buyer":
        with DB() as db:
            row = db.fetchone(
                "SELECT COUNT(*) AS c FROM carts c JOIN listings l ON l.id = c.listing_id WHERE c.user_id = ?",
                (user["id"],),
            )
            cart_count = row["c"] if row else 0
    return {"user": user, "cart_count": cart_count}


@app.post("/api/auth/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    token = extract_token(authorization)
    if token:
        with DB() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (token,))
            db.commit()
    return {"ok": True}


# ---------------- Scan & Smart Disposal Assistant ----------------
@app.post("/api/scan")
def create_scan(body: ScanUploadIn):
    if len(body.img_b64) > 15_000_000:
        raise HTTPException(status_code=413, detail="Image is too large (max 10 MB).")
    try:
        raw_bytes = base64.b64decode(body.img_b64, validate=True)
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image is too large (max 10 MB).")
        data_url = shrink_image(raw_bytes)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read this image. Please upload a valid PNG/JPG photo.")

    res = identify_waste(data_url)
    sid = str(uuid.uuid4())
    now = now_ms()

    with DB() as db:
        db.execute("DELETE FROM temp_scans WHERE created < ?", (now - TEMP_SCAN_TTL_MS,))
        db.execute(
            """
            INSERT INTO temp_scans (id, img, cat, item, confidence, manual, note, action, reason, steps_json, reuse_idea, created)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                data_url,
                res["category"],
                res["item"],
                res["confidence"],
                res["manual"],
                res["note"],
                res["action"],
                res["reason"],
                json.dumps(res["steps"]),
                res["reuse"],
                now,
            ),
        )
        db.commit()
        row = db.fetchone("SELECT * FROM temp_scans WHERE id = ?", (sid,))
        return {"scan": format_scan_row(row)}


@app.get("/api/scan/{scan_id}")
def get_scan(scan_id: str):
    with DB() as db:
        row = db.fetchone("SELECT * FROM temp_scans WHERE id = ?", (scan_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Scan not found.")
        return {"scan": format_scan_row(row)}


@app.put("/api/scan/{scan_id}")
def update_scan(scan_id: str, body: ScanUpdateIn):
    cat = body.cat if body.cat in CAT_MAP else "Other"
    item = body.item.strip()[:60]
    with DB() as db:
        row = db.fetchone("SELECT id FROM temp_scans WHERE id = ?", (scan_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Scan not found.")
        if body.refresh_advice:
            disp = default_disposal_for(cat)
            db.execute(
                "UPDATE temp_scans SET cat = ?, item = ?, action = ?, reason = ?, steps_json = ?, reuse_idea = ? WHERE id = ?",
                (cat, item, disp["action"], disp["reason"], json.dumps(disp["steps"]), disp["reuse"], scan_id),
            )
        else:
            db.execute("UPDATE temp_scans SET cat = ?, item = ? WHERE id = ?", (cat, item, scan_id))
        db.commit()
        updated = db.fetchone("SELECT * FROM temp_scans WHERE id = ?", (scan_id,))
        return {"scan": format_scan_row(updated)}


# ---------------- Open-Ended AI Assistant ----------------
def resolve_chat_owner(user: Optional[dict], guest_id: Optional[str]) -> str:
    if user:
        return "u_" + user["id"]
    if guest_id:
        return "g_" + guest_id[:64]
    return "g_default"


@app.get("/api/chat")
def get_chat(guest_id: Optional[str] = None, user: Optional[dict] = Depends(get_optional_user)):
    owner = resolve_chat_owner(user, guest_id)
    with DB() as db:
        rows = db.fetchall(
            "SELECT role, content, created FROM chat_messages WHERE owner_id = ? ORDER BY id ASC",
            (owner,),
        )
    return {"messages": rows, "ai_enabled": bool(GEMINI_API_KEY)}


@app.post("/api/chat")
def send_chat(body: ChatMessageIn, user: Optional[dict] = Depends(get_optional_user)):
    question = body.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Enter a question first.")
    if len(question) > 4000:
        raise HTTPException(status_code=400, detail="Message is too long (max 4000 characters).")

    owner = resolve_chat_owner(user, body.guest_id)
    with DB() as db:
        recent = db.fetchall(
            "SELECT role, content FROM chat_messages WHERE owner_id = ? ORDER BY id DESC LIMIT 16",
            (owner,),
        )
        history = list(reversed(recent))
        now = now_ms()
        reply = answer_open_chat(history, question)
        db.execute(
            "INSERT INTO chat_messages (owner_id, role, content, created) VALUES (?, 'user', ?, ?)",
            (owner, question, now),
        )
        db.execute(
            "INSERT INTO chat_messages (owner_id, role, content, created) VALUES (?, 'assistant', ?, ?)",
            (owner, reply, now + 1),
        )
        db.commit()
    return {"reply": reply}


@app.delete("/api/chat")
def clear_chat(guest_id: Optional[str] = None, user: Optional[dict] = Depends(get_optional_user)):
    owner = resolve_chat_owner(user, guest_id)
    with DB() as db:
        db.execute("DELETE FROM chat_messages WHERE owner_id = ?", (owner,))
        db.commit()
    return {"ok": True}


# ---------------- AI Environmental Impact Tracker ----------------
@app.get("/api/impact")
def get_impact(user: Optional[dict] = Depends(get_optional_user)):
    stats = compute_impact(user["id"] if user else None)
    return {"stats": stats, "ai_insight": generate_impact_insight(stats)}


@app.post("/api/impact/log")
def log_impact(body: ImpactLogIn, user: Optional[dict] = Depends(get_optional_user)):
    cat = body.cat if body.cat in CAT_MAP else "Other"
    item = (body.item.strip() or cat)[:60]
    disp_action = body.action if body.action in VALID_ACTIONS else "Recycle"
    qty = round2(body.qty)
    if qty <= 0 or qty > 100_000:
        raise HTTPException(status_code=400, detail="Enter a valid weight between 0.1 and 100,000 kg.")
    co2 = round2(qty * cat_of(cat)["co2"])

    with DB() as db:
        db.execute(
            "INSERT INTO impact_logs (id, user_id, user_name, cat, item, action, qty, co2_saved, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                user["id"] if user else None,
                user["name"] if user else "Guest Eco-User",
                cat,
                item,
                disp_action,
                qty,
                co2,
                now_ms(),
            ),
        )
        db.commit()
    return {"qty": qty, "action": disp_action, "co2_saved": co2}


# ---------------- Marketplace Listings ----------------
@app.get("/api/listings")
def get_listings(
    cat: str = "All",
    q: str = "",
    seller_id: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    clauses = []
    params: list = []

    if seller_id:
        clauses.append("seller_id = ?")
        params.append(seller_id)
    else:
        clauses.append("qty > 0")
        if cat != "All":
            clauses.append("cat = ?")
            params.append(cat)

    q_lower = q.strip().lower()
    if q_lower:
        clauses.append("LOWER(item || ' ' || seller_name) LIKE ?")
        params.append(f"%{q_lower}%")

    where_sql = " AND ".join(clauses)
    params.extend([limit, offset])

    with DB() as db:
        lots = db.fetchall(
            f"SELECT * FROM listings WHERE {where_sql} ORDER BY created DESC LIMIT ? OFFSET ?",
            tuple(params),
        )
    return {"listings": lots}


@app.get("/api/listings/{lot_id}/image")
def get_listing_image(lot_id: str):
    with DB() as db:
        row = db.fetchone("SELECT img FROM listings WHERE id = ?", (lot_id,))
    if not row or not row["img"]:
        raise HTTPException(status_code=404, detail="Image not found.")
    data_url = row["img"]
    b64_part = data_url.split(",", 1)[1] if "," in data_url else data_url
    try:
        raw = base64.b64decode(b64_part)
    except Exception:
        raise HTTPException(status_code=500, detail="Stored image is invalid.")
    return Response(
        content=raw,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/api/listings")
def create_listing(body: ListingCreateIn, user: dict = Depends(require_role("user"))):
    item = body.item.strip()[:80]
    if not item:
        raise HTTPException(status_code=400, detail="Enter a material name.")
    if body.qty < 0.5 or body.qty > 100_000:
        raise HTTPException(status_code=400, detail="Enter a quantity between 0.5 and 100,000 kg.")
    if body.price < 0 or body.price > 1_000_000:
        raise HTTPException(status_code=400, detail="Enter a valid price per kg.")

    with DB() as db:
        sc = db.fetchone("SELECT img FROM temp_scans WHERE id = ?", (body.scan_id,))
        if not sc:
            raise HTTPException(status_code=400, detail="Add a photo first (upload or scan).")
        lot_id = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO listings (id, seller_id, seller_name, cat, item, qty, price, img, created)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lot_id,
                user["id"],
                user["name"],
                body.cat if body.cat in CAT_MAP else "Other",
                item,
                round2(body.qty),
                round2(body.price),
                sc["img"],
                now_ms(),
            ),
        )
        db.commit()
    return {"id": lot_id}


@app.delete("/api/listings/{lot_id}")
def delete_listing(lot_id: str, user: dict = Depends(require_role("user"))):
    with DB() as db:
        row = db.fetchone("SELECT seller_id FROM listings WHERE id = ?", (lot_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Lot not found.")
        if row["seller_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="You can only remove your own lots.")
        db.execute("DELETE FROM listings WHERE id = ?", (lot_id,))
        db.commit()
    return {"ok": True}


# ---------------- Cart & Atomic Checkout ----------------
@app.get("/api/cart")
def get_cart(user: dict = Depends(require_role("buyer"))):
    with DB() as db:
        rows = db.fetchall(
            """
            SELECT c.listing_id, c.qty AS cart_qty, l.item, l.cat, l.seller_id,
                   l.seller_name, l.qty AS avail_qty, l.price
            FROM carts c
            JOIN listings l ON l.id = c.listing_id
            WHERE c.user_id = ?
            """,
            (user["id"],),
        )

    lines = []
    for r in rows:
        r["amount"] = round2(r["cart_qty"] * r["price"])
        lines.append(r)
    subtotal = round2(sum(x["amount"] for x in lines))
    return {"lines": lines, "subtotal": subtotal}


@app.post("/api/cart/add")
def add_to_cart(body: CartAddIn, user: dict = Depends(require_role("buyer"))):
    qty = round2(body.qty)
    with DB() as db:
        lot = db.fetchone("SELECT item, qty FROM listings WHERE id = ?", (body.listing_id,))
        if not lot or lot["qty"] <= 0:
            raise HTTPException(status_code=404, detail="This lot is no longer available.")
        min_qty = round2(min(0.5, float(lot["qty"])))
        if qty < min_qty or qty > lot["qty"]:
            raise HTTPException(status_code=400, detail=f"Choose between {min_qty} and {lot['qty']} kg.")
        ex = db.fetchone(
            "SELECT qty FROM carts WHERE user_id = ? AND listing_id = ?",
            (user["id"], body.listing_id),
        )
        total = round2((ex["qty"] if ex else 0.0) + qty)
        if total > lot["qty"]:
            raise HTTPException(
                status_code=400,
                detail=f"Only {lot['qty']} kg available. Your cart already has {ex['qty']} kg.",
            )
        db.execute(
            """
            INSERT INTO carts (user_id, listing_id, qty) VALUES (?, ?, ?)
            ON CONFLICT(user_id, listing_id) DO UPDATE SET qty = excluded.qty
            """,
            (user["id"], body.listing_id, total),
        )
        db.commit()
    return {"item": lot["item"], "qty": qty}


@app.put("/api/cart/item")
def update_cart_item(body: CartActionIn, user: dict = Depends(require_role("buyer"))):
    with DB() as db:
        if body.action == "remove":
            db.execute("DELETE FROM carts WHERE user_id = ? AND listing_id = ?", (user["id"], body.listing_id))
            db.commit()
            return {"ok": True}

        row = db.fetchone(
            """
            SELECT c.qty AS cqty, l.qty AS lqty, l.item
            FROM carts c
            JOIN listings l ON l.id = c.listing_id
            WHERE c.user_id = ? AND c.listing_id = ?
            """,
            (user["id"], body.listing_id),
        )
        if not row:
            return {"ok": True}

        delta = 0.5 if body.action == "inc" else -0.5
        new_qty = round2(row["cqty"] + delta)
        if new_qty <= 0:
            db.execute("DELETE FROM carts WHERE user_id = ? AND listing_id = ?", (user["id"], body.listing_id))
            db.commit()
            return {"ok": True}
        if new_qty > row["lqty"]:
            raise HTTPException(status_code=400, detail=f"Only {row['lqty']} kg of {row['item']} available.")

        db.execute(
            "UPDATE carts SET qty = ? WHERE user_id = ? AND listing_id = ?",
            (new_qty, user["id"], body.listing_id),
        )
        db.commit()
    return {"ok": True}


@app.post("/api/checkout")
def checkout(body: CheckoutIn, user: dict = Depends(require_role("buyer"))):
    address = body.address.strip()[:300]
    if len(address) < 10:
        raise HTTPException(status_code=400, detail="Enter a complete delivery address (at least 10 characters).")
    method = body.method if body.method in ("UPI", "Card", "Net banking") else "UPI"

    db = DB(autocommit=not IS_POSTGRES)

    def _rollback():
        if IS_POSTGRES:
            db.rollback()
        else:
            db.execute("ROLLBACK")

    def _commit():
        if IS_POSTGRES:
            db.commit()
        else:
            db.execute("COMMIT")

    try:
        if IS_POSTGRES:
            rows = db.fetchall(
                """
                SELECT c.listing_id, c.qty AS cart_qty, l.item, l.cat, l.seller_id,
                       l.seller_name, l.qty AS avail_qty, l.price
                FROM carts c
                JOIN listings l ON l.id = c.listing_id
                WHERE c.user_id = ?
                FOR UPDATE OF l
                """,
                (user["id"],),
            )
        else:
            db.execute("BEGIN IMMEDIATE")
            rows = db.fetchall(
                """
                SELECT c.listing_id, c.qty AS cart_qty, l.item, l.cat, l.seller_id,
                       l.seller_name, l.qty AS avail_qty, l.price
                FROM carts c
                JOIN listings l ON l.id = c.listing_id
                WHERE c.user_id = ?
                """,
                (user["id"],),
            )

        if not rows:
            _rollback()
            raise HTTPException(status_code=400, detail="Your cart is empty.")

        for r in rows:
            if r["cart_qty"] > r["avail_qty"]:
                _rollback()
                raise HTTPException(
                    status_code=400,
                    detail=f"Only {r['avail_qty']} kg of {r['item']} is left. Update your cart.",
                )

        now = now_ms()
        order_id = f"WL{now}-{secrets.token_hex(2).upper()}"
        payment_id = "demo_" + secrets.token_hex(4)

        total = 0.0
        order_items = []
        for r in rows:
            amt = round2(r["cart_qty"] * r["price"])
            total = round2(total + amt)
            db.execute(
                "UPDATE listings SET qty = ? WHERE id = ?",
                (round2(r["avail_qty"] - r["cart_qty"]), r["listing_id"]),
            )
            order_items.append(
                (
                    order_id,
                    r["listing_id"],
                    r["item"],
                    r["cat"],
                    r["seller_id"],
                    r["seller_name"],
                    r["cart_qty"],
                    r["price"],
                    amt,
                )
            )

        db.execute(
            "INSERT INTO orders (id, buyer_id, total, address, method, payment_id, date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (order_id, user["id"], total, address, method, payment_id, now),
        )
        db.executemany(
            """
            INSERT INTO order_items (order_id, listing_id, item, cat, seller_id, seller_name, qty, price, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            order_items,
        )
        db.execute("DELETE FROM carts WHERE user_id = ?", (user["id"],))
        _commit()
        return {"order_id": order_id, "payment_id": payment_id, "total": total}
    except HTTPException:
        raise
    except Exception:
        logger.exception("Checkout transaction failed")
        try:
            _rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail="Checkout failed due to a server error. Please retry.")
    finally:
        db.close()


# ---------------- Orders & Seller Sales ----------------
@app.get("/api/orders")
def get_orders(user: dict = Depends(require_role("buyer"))):
    with DB() as db:
        my_orders = db.fetchall(
            "SELECT * FROM orders WHERE buyer_id = ? ORDER BY date DESC",
            (user["id"],),
        )
        items_by_order: dict[str, list[dict]] = {}
        if my_orders:
            item_rows = db.fetchall(
                """
                SELECT oi.*
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE o.buyer_id = ?
                ORDER BY oi.id ASC
                """,
                (user["id"],),
            )
            for item in item_rows:
                items_by_order.setdefault(item["order_id"], []).append(item)
        for o in my_orders:
            o["items"] = items_by_order.get(o["id"], [])

    spent = round2(sum(o["total"] for o in my_orders))
    return {"orders": my_orders, "spent": spent}


@app.get("/api/sales")
def get_sales(user: dict = Depends(require_role("user"))):
    with DB() as db:
        sales = db.fetchall(
            """
            SELECT oi.item, oi.qty, oi.amount, o.date
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE oi.seller_id = ?
            ORDER BY o.date DESC
            """,
            (user["id"],),
        )

    return {
        "sales": sales,
        "kg_sold": round2(sum(s["qty"] for s in sales)),
        "revenue": round2(sum(s["amount"] for s in sales)),
    }
