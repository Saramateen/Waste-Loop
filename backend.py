import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image
from pydantic import BaseModel

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ---------------- Configuration ----------------
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "wasteloop.db"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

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
        "c": "#64748b",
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
        "c": "#475569",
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

app = FastAPI(title="WasteLoop Backend API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- Helpers ----------------
def cat_of(name: str) -> dict:
    return CAT_MAP.get(name, CATS[-1])


def round2(n: float) -> float:
    return round(float(n), 2)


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
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    img.thumbnail((640, 640))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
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


# ---------------- Gemini AI + Smart Fallbacks ----------------
def call_gemini(contents: list, system_instruction: Optional[str] = None, timeout: int = 30) -> Optional[str]:
    if not GEMINI_API_KEY:
        return None
    payload: dict = {"contents": contents}
    if system_instruction:
        payload["system_instruction"] = {"parts": [{"text": system_instruction}]}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["candidates"][0]["content"]["parts"][0]["text"]


def identify_waste(data_url: str) -> dict:
    fallback_disp = default_disposal_for("Other")
    if not GEMINI_API_KEY:
        return {
            "category": "Other",
            "item": "",
            "confidence": 0.0,
            "manual": 1,
            "note": "AI identification is not configured (set GEMINI_API_KEY in .env). Choose a section below to update Smart Disposal guidance.",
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
            ]
        )
        parsed = json.loads(text.replace("```json", "").replace("```", "").strip())
        cat = parsed.get("category") if parsed.get("category") in CAT_MAP else "Other"
        defaults = default_disposal_for(cat)
        action = parsed.get("recommended_action")
        if action not in VALID_ACTIONS:
            action = defaults["action"]
        steps = parsed.get("disposal_steps")
        if not isinstance(steps, list) or not steps:
            steps = defaults["steps"]
        steps = [str(s).strip() for s in steps[:4] if str(s).strip()]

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
        return {
            "category": "Other",
            "item": "",
            "confidence": 0.0,
            "manual": 1,
            "note": "The AI could not identify this photo. Choose the section below.",
            "action": fallback_disp["action"],
            "reason": fallback_disp["reason"],
            "steps": fallback_disp["steps"],
            "reuse": fallback_disp["reuse"],
        }


def fallback_chat_reply(question: str) -> str:
    q = question.lower()
    if any(w in q for w in ("battery", "batteries", "lithium", "cell", "phone", "laptop", "charger", "e-waste", "electronic")):
        return (
            "Recommended Action: Dispose Safely (Authorized E-Waste Recycling)\n\n"
            "• Never throw batteries or electronics into regular household trash—damaged lithium cells can spark fires and leak toxic metals.\n"
            "• Tape the positive (+) and negative (−) terminals of used batteries with clear or electrical tape.\n"
            "• Store them in a cool, dry non-metal container until drop-off.\n"
            "• Drop them at a certified e-waste collection center or list bulk electronics under WasteLoop's E-Waste section."
        )
    if any(w in q for w in ("bottle", "bottles", "jar", "jars")):
        return (
            "Recommended Action: Reuse or Recycle\n\n"
            "Creative ways to reuse bottles:\n"
            "1. Self-watering planters: Cut a plastic bottle in half, invert the top into the base with a cotton wick, and fill with soil.\n"
            "2. Desk & cable organizers: Trim and smooth edges with tape to store pens, chargers, or screws.\n"
            "3. Glass bottles & jars: Sanitize with hot soapy water and reuse for pantry grains, spices, or infused water.\n\n"
            "If recycling/selling: Rinse clean, dry thoroughly, remove caps, and crush PET bottles to save space."
        )
    if any(w in q for w in ("plastic", "pet", "hdpe", "pvc", "polythene", "wrapper", "packet")):
        return (
            "Recommended Action: Check Resin Code & Recycle\n\n"
            "• #1 (PET – water/soda bottles) & #2 (HDPE – shampoo/detergent jugs): Widely recyclable with high resale demand.\n"
            "• #5 (PP – food tubs, bottle caps): Often recyclable; keep clean and separate.\n"
            "• #3 (PVC), #6 (Thermocol), #7 (Multi-layer chip packets): Rarely accepted in standard recycling—reduce use or send to specialized collection.\n"
            "• Always rinse, dry, and remove food residue before recycling or selling."
        )
    if any(w in q for w in ("compost", "kitchen", "food", "peel", "organic", "wet waste", "leaves")):
        return (
            "Recommended Action: Compost\n\n"
            "• Separate 'Greens' (fruit/veggie peels, tea leaves, coffee grounds) from 'Browns' (dry leaves, cocopeat, torn plain cardboard).\n"
            "• Layer roughly 1 part greens to 2 parts browns in an aerated bin or terracotta khamba to prevent odors.\n"
            "• Avoid meat, dairy, oily leftovers, and plastics in home bins.\n"
            "• Turn every 5–7 days; rich compost is ready in 6–8 weeks."
        )
    if any(w in q for w in ("cloth", "clothes", "fabric", "shirt", "jeans", "textile", "shoe")):
        return (
            "Recommended Action: Donate or Upcycle\n\n"
            "• Wearable items: Wash, fold, and donate to local charities, shelters, or community drives.\n"
            "• Damaged cotton/linen: Cut into reusable cleaning cloths, dusting rags, or tote bags.\n"
            "• Bulk scraps: Bale clean, dry textiles by fiber type and list under WasteLoop's Textile section."
        )
    if any(w in q for w in ("glass", "mirror", "bulb", "cfl", "tube")):
        return (
            "Recommended Action: Reuse, Recycle, or Dispose Safely\n\n"
            "• Glass bottles & jars: Rinse, remove lids, and reuse or recycle by colour.\n"
            "• Broken glass: Wrap in thick newspaper/cardboard and label clearly to protect sanitation workers.\n"
            "• CFL bulbs & tube lights: Contain mercury—treat as hazardous e-waste, not regular glass."
        )
    if any(w in q for w in ("metal", "can", "aluminium", "aluminum", "copper", "steel", "iron", "scrap")):
        return (
            "Recommended Action: Sell or Recycle\n\n"
            "• Separate magnetic (steel/iron) from non-magnetic (aluminium, copper, brass) with a magnet.\n"
            "• Rinse beverage/food cans and crush aluminium cans to save space.\n"
            "• Metal scrap holds high resale value—list bulk lots in WasteLoop's Metal section."
        )
    if any(w in q for w in ("paper", "cardboard", "newspaper", "book", "box", "carton")):
        return (
            "Recommended Action: Recycle or Donate\n\n"
            "• Textbooks & novels in good shape: Donate to schools, libraries, or students.\n"
            "• Clean cardboard & newspapers: Remove plastic tape, flatten, keep dry, and recycle or sell in bulk.\n"
            "• Greasy pizza boxes: Tear off greasy sections and compost them instead of recycling."
        )
    return (
        "Here is a quick guide to handle your waste responsibly:\n\n"
        "1. Check condition: If usable, Donate or Reuse first.\n"
        "2. Clean & sort: Rinse food residue from Plastic, Metal, or Glass, and keep Paper/Cardboard dry.\n"
        "3. Hazardous items: Batteries, bulbs, paints, and electronics must be disposed of safely at certified collection points.\n"
        "4. Bulk lots: Scan the item on the Scan page and list it on WasteLoop to earn value and track CO₂ savings.\n\n"
        "(Tip: Add GEMINI_API_KEY in .env for full conversational AI answers.)"
    )


def answer_waste_chat(history: list[dict], question: str) -> str:
    if not GEMINI_API_KEY:
        return fallback_chat_reply(question)

    system_prompt = (
        "You are WasteLoop's AI Waste & Sustainability Assistant. Give practical, accurate, concise advice "
        "on recycling, reusing, composting, selling, donating, or safely disposing of waste materials "
        "(especially relevant to households and recyclers in India). Always start with a clear recommended "
        "action (Recycle / Reuse / Compost / Sell / Donate / Dispose Safely) followed by crisp bullet points. "
        "Keep answers under 180 words and use plain text."
    )
    contents = []
    for m in history[-8:]:
        role = "user" if m["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    contents.append({"role": "user", "parts": [{"text": question}]})

    try:
        reply = call_gemini(contents, system_instruction=system_prompt, timeout=30)
        return (reply or "").strip() or fallback_chat_reply(question)
    except Exception:
        return fallback_chat_reply(question)


def generate_impact_insight(stats: dict) -> str:
    if stats["total_kg"] <= 0:
        return (
            "No diverted waste has been recorded yet. Complete a marketplace trade or log a recycled, reused, "
            "or composted item below to start tracking your real-world CO₂ savings."
        )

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
        reply = call_gemini([{"role": "user", "parts": [{"text": prompt}]}], timeout=20)
        return (reply or "").strip() or fallback
    except Exception:
        return fallback


# ---------------- SQLite Database ----------------
def get_conn(autocommit: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(
        DB_PATH,
        timeout=15.0,
        isolation_level=None if autocommit else "",
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'buyer')),
                pass_hash TEXT NOT NULL,
                created INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created INTEGER NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS listings (
                id TEXT PRIMARY KEY,
                seller_id TEXT NOT NULL,
                seller_name TEXT NOT NULL,
                cat TEXT NOT NULL,
                item TEXT NOT NULL,
                qty REAL NOT NULL,
                price REAL NOT NULL,
                img TEXT NOT NULL,
                created INTEGER NOT NULL,
                FOREIGN KEY(seller_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS carts (
                user_id TEXT NOT NULL,
                listing_id TEXT NOT NULL,
                qty REAL NOT NULL,
                PRIMARY KEY (user_id, listing_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(listing_id) REFERENCES listings(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                buyer_id TEXT NOT NULL,
                total REAL NOT NULL,
                address TEXT NOT NULL,
                method TEXT NOT NULL,
                payment_id TEXT NOT NULL,
                date INTEGER NOT NULL,
                FOREIGN KEY(buyer_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                listing_id TEXT NOT NULL,
                item TEXT NOT NULL,
                cat TEXT NOT NULL,
                seller_id TEXT NOT NULL,
                seller_name TEXT NOT NULL,
                qty REAL NOT NULL,
                price REAL NOT NULL,
                amount REAL NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS temp_scans (
                id TEXT PRIMARY KEY,
                img TEXT NOT NULL,
                cat TEXT NOT NULL,
                item TEXT NOT NULL,
                confidence REAL NOT NULL,
                manual INTEGER NOT NULL,
                note TEXT NOT NULL,
                action TEXT NOT NULL DEFAULT 'Recycle',
                reason TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]',
                reuse_idea TEXT NOT NULL DEFAULT '',
                created INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS impact_logs (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                user_name TEXT NOT NULL,
                cat TEXT NOT NULL,
                item TEXT NOT NULL,
                action TEXT NOT NULL,
                qty REAL NOT NULL,
                co2_saved REAL NOT NULL,
                created INTEGER NOT NULL
            );
            """
        )
        for col_sql in [
            "ALTER TABLE temp_scans ADD COLUMN action TEXT NOT NULL DEFAULT 'Recycle'",
            "ALTER TABLE temp_scans ADD COLUMN reason TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE temp_scans ADD COLUMN steps_json TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE temp_scans ADD COLUMN reuse_idea TEXT NOT NULL DEFAULT ''",
        ]:
            try:
                conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass
        conn.commit()
    finally:
        conn.close()


init_db()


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
    conn = get_conn()
    try:
        row = conn.execute(
            """
            SELECT u.id, u.name, u.email, u.role
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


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
def format_scan_row(row: sqlite3.Row) -> dict:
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


def compute_impact(user_id: Optional[str] = None) -> dict:
    conn = get_conn()
    try:
        trade_rows = conn.execute(
            """
            SELECT oi.cat, oi.qty, oi.seller_id, o.buyer_id
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            """
        ).fetchall()
        direct_rows = conn.execute(
            "SELECT id, user_id, user_name, cat, item, action, qty, co2_saved, created FROM impact_logs ORDER BY created DESC"
        ).fetchall()
    finally:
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
            recent_logs.append(dict(r))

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
@app.get("/health")
def health():
    return {"status": "ok", "ai_enabled": bool(GEMINI_API_KEY)}


@app.get("/api/home")
def get_home():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT cat FROM listings WHERE qty > 0").fetchall()
        orders_count = conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
    finally:
        conn.close()

    cat_counts = {c["n"]: 0 for c in CATS}
    for r in rows:
        if r["cat"] in cat_counts:
            cat_counts[r["cat"]] += 1

    return {
        "live_count": len(rows),
        "orders_count": orders_count,
        "cat_counts": cat_counts,
        "impact": compute_impact(),
    }


# ---------------- Auth Endpoints ----------------
@app.post("/api/auth/signup")
def signup(body: SignupIn):
    name = body.name.strip()
    email = body.email.strip().lower()
    if not name:
        raise HTTPException(status_code=400, detail="Enter your full name.")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(body.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
    role = body.role if body.role in ("user", "buyer") else "user"

    uid = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    now = int(time.time() * 1000)

    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        conn.execute(
            "INSERT INTO users (id, name, email, role, pass_hash, created) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, name, email, role, hash_password(body.password), now),
        )
        conn.execute("INSERT INTO sessions (token, user_id, created) VALUES (?, ?, ?)", (token, uid, now))
        conn.commit()
    finally:
        conn.close()

    return {"token": token, "user": {"id": uid, "name": name, "email": email, "role": role}}


@app.post("/api/auth/login")
def login(body: LoginIn):
    email = body.email.strip().lower()
    if len(body.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not row or not verify_password(body.password, row["pass_hash"]):
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO sessions (token, user_id, created) VALUES (?, ?, ?)",
            (token, row["id"], int(time.time() * 1000)),
        )
        conn.commit()
        user = {"id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"]}
    finally:
        conn.close()

    return {"token": token, "user": user}


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(require_user)):
    cart_count = 0
    if user["role"] == "buyer":
        conn = get_conn()
        try:
            cart_count = conn.execute(
                "SELECT COUNT(*) AS c FROM carts c JOIN listings l ON l.id = c.listing_id WHERE c.user_id = ?",
                (user["id"],),
            ).fetchone()["c"]
        finally:
            conn.close()
    return {"user": user, "cart_count": cart_count}


@app.post("/api/auth/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    token = extract_token(authorization)
    if token:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
        finally:
            conn.close()
    return {"ok": True}


# ---------------- Scan & Smart Disposal Assistant ----------------
@app.post("/api/scan")
def create_scan(body: ScanUploadIn):
    try:
        raw_bytes = base64.b64decode(body.img_b64)
        data_url = shrink_image(raw_bytes)
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read this image. Please upload a valid PNG/JPG photo.")

    res = identify_waste(data_url)
    sid = str(uuid.uuid4())
    now = int(time.time() * 1000)

    conn = get_conn()
    try:
        conn.execute(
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
        conn.commit()
        row = conn.execute("SELECT * FROM temp_scans WHERE id = ?", (sid,)).fetchone()
        return {"scan": format_scan_row(row)}
    finally:
        conn.close()


@app.get("/api/scan/{scan_id}")
def get_scan(scan_id: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM temp_scans WHERE id = ?", (scan_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Scan not found.")
        return {"scan": format_scan_row(row)}
    finally:
        conn.close()


@app.put("/api/scan/{scan_id}")
def update_scan(scan_id: str, body: ScanUpdateIn):
    cat = body.cat if body.cat in CAT_MAP else "Other"
    item = body.item.strip()[:60]
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM temp_scans WHERE id = ?", (scan_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Scan not found.")
        if body.refresh_advice:
            disp = default_disposal_for(cat)
            conn.execute(
                "UPDATE temp_scans SET cat = ?, item = ?, action = ?, reason = ?, steps_json = ?, reuse_idea = ? WHERE id = ?",
                (cat, item, disp["action"], disp["reason"], json.dumps(disp["steps"]), disp["reuse"], scan_id),
            )
        else:
            conn.execute("UPDATE temp_scans SET cat = ?, item = ? WHERE id = ?", (cat, item, scan_id))
        conn.commit()
        updated = conn.execute("SELECT * FROM temp_scans WHERE id = ?", (scan_id,)).fetchone()
        return {"scan": format_scan_row(updated)}
    finally:
        conn.close()


# ---------------- AI Waste Chatbot ----------------
def resolve_chat_owner(user: Optional[dict], guest_id: Optional[str]) -> str:
    if user:
        return "u_" + user["id"]
    if guest_id:
        return "g_" + guest_id
    return "g_default"


@app.get("/api/chat")
def get_chat(guest_id: Optional[str] = None, user: Optional[dict] = Depends(get_optional_user)):
    owner = resolve_chat_owner(user, guest_id)
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT role, content, created FROM chat_messages WHERE owner_id = ? ORDER BY id ASC",
            (owner,),
        ).fetchall()
        return {"messages": [dict(r) for r in rows], "ai_enabled": bool(GEMINI_API_KEY)}
    finally:
        conn.close()


@app.post("/api/chat")
def send_chat(body: ChatMessageIn, user: Optional[dict] = Depends(get_optional_user)):
    question = body.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Enter a question first.")
    owner = resolve_chat_owner(user, body.guest_id)
    conn = get_conn()
    try:
        history = [
            dict(r)
            for r in conn.execute(
                "SELECT role, content FROM chat_messages WHERE owner_id = ? ORDER BY id ASC",
                (owner,),
            ).fetchall()
        ]
        now = int(time.time() * 1000)
        reply = answer_waste_chat(history, question)
        conn.execute(
            "INSERT INTO chat_messages (owner_id, role, content, created) VALUES (?, 'user', ?, ?)",
            (owner, question, now),
        )
        conn.execute(
            "INSERT INTO chat_messages (owner_id, role, content, created) VALUES (?, 'assistant', ?, ?)",
            (owner, reply, now + 1),
        )
        conn.commit()
        return {"reply": reply}
    finally:
        conn.close()


@app.delete("/api/chat")
def clear_chat(guest_id: Optional[str] = None, user: Optional[dict] = Depends(get_optional_user)):
    owner = resolve_chat_owner(user, guest_id)
    conn = get_conn()
    try:
        conn.execute("DELETE FROM chat_messages WHERE owner_id = ?", (owner,))
        conn.commit()
    finally:
        conn.close()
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
    if qty <= 0:
        raise HTTPException(status_code=400, detail="Enter a weight greater than 0 kg.")
    co2 = round2(qty * cat_of(cat)["co2"])

    conn = get_conn()
    try:
        conn.execute(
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
                int(time.time() * 1000),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {"qty": qty, "action": disp_action, "co2_saved": co2}


# ---------------- Marketplace Listings ----------------
@app.get("/api/listings")
def get_listings(cat: str = "All", q: str = "", seller_id: Optional[str] = None):
    conn = get_conn()
    try:
        if seller_id:
            rows = conn.execute(
                "SELECT * FROM listings WHERE seller_id = ? ORDER BY created DESC", (seller_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM listings WHERE qty > 0 ORDER BY created DESC"
            ).fetchall()
    finally:
        conn.close()

    q_lower = q.strip().lower()
    lots = [
        dict(r)
        for r in rows
        if (seller_id or cat == "All" or r["cat"] == cat)
        and (not q_lower or q_lower in (r["item"] + " " + r["seller_name"]).lower())
    ]
    return {"listings": lots}


@app.post("/api/listings")
def create_listing(body: ListingCreateIn, user: dict = Depends(require_role("user"))):
    item = body.item.strip()
    if not item:
        raise HTTPException(status_code=400, detail="Enter a material name.")
    if body.qty < 0.5:
        raise HTTPException(status_code=400, detail="Enter a quantity of at least 0.5 kg.")
    if body.price < 0:
        raise HTTPException(status_code=400, detail="Enter a valid price per kg.")

    conn = get_conn()
    try:
        sc = conn.execute("SELECT img FROM temp_scans WHERE id = ?", (body.scan_id,)).fetchone()
        if not sc:
            raise HTTPException(status_code=400, detail="Add a photo first (upload or scan).")
        lot_id = str(uuid.uuid4())
        conn.execute(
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
                int(time.time() * 1000),
            ),
        )
        conn.commit()
        return {"id": lot_id}
    finally:
        conn.close()


@app.delete("/api/listings/{lot_id}")
def delete_listing(lot_id: str, user: dict = Depends(require_role("user"))):
    conn = get_conn()
    try:
        row = conn.execute("SELECT seller_id FROM listings WHERE id = ?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Lot not found.")
        if row["seller_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="You can only remove your own lots.")
        conn.execute("DELETE FROM listings WHERE id = ?", (lot_id,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


# ---------------- Cart & Atomic Checkout ----------------
@app.get("/api/cart")
def get_cart(user: dict = Depends(require_role("buyer"))):
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT c.listing_id, c.qty AS cart_qty, l.item, l.cat, l.seller_id,
                   l.seller_name, l.qty AS avail_qty, l.price
            FROM carts c
            JOIN listings l ON l.id = c.listing_id
            WHERE c.user_id = ?
            """,
            (user["id"],),
        ).fetchall()
    finally:
        conn.close()

    lines = []
    for r in rows:
        d = dict(r)
        d["amount"] = round2(d["cart_qty"] * d["price"])
        lines.append(d)
    subtotal = round2(sum(x["amount"] for x in lines))
    return {"lines": lines, "subtotal": subtotal}


@app.post("/api/cart/add")
def add_to_cart(body: CartAddIn, user: dict = Depends(require_role("buyer"))):
    qty = round2(body.qty)
    conn = get_conn()
    try:
        lot = conn.execute("SELECT item, qty FROM listings WHERE id = ?", (body.listing_id,)).fetchone()
        if not lot:
            raise HTTPException(status_code=404, detail="This lot is no longer available.")
        if qty <= 0 or qty > lot["qty"]:
            raise HTTPException(status_code=400, detail=f"Choose between 0.5 and {lot['qty']} kg.")
        ex = conn.execute(
            "SELECT qty FROM carts WHERE user_id = ? AND listing_id = ?", (user["id"], body.listing_id)
        ).fetchone()
        total = round2((ex["qty"] if ex else 0.0) + qty)
        if total > lot["qty"]:
            raise HTTPException(
                status_code=400,
                detail=f"Only {lot['qty']} kg available. Your cart already has {ex['qty']} kg.",
            )
        conn.execute(
            """
            INSERT INTO carts (user_id, listing_id, qty) VALUES (?, ?, ?)
            ON CONFLICT(user_id, listing_id) DO UPDATE SET qty = excluded.qty
            """,
            (user["id"], body.listing_id, total),
        )
        conn.commit()
        return {"item": lot["item"], "qty": qty}
    finally:
        conn.close()


@app.put("/api/cart/item")
def update_cart_item(body: CartActionIn, user: dict = Depends(require_role("buyer"))):
    conn = get_conn()
    try:
        if body.action == "remove":
            conn.execute("DELETE FROM carts WHERE user_id = ? AND listing_id = ?", (user["id"], body.listing_id))
            conn.commit()
            return {"ok": True}

        row = conn.execute(
            "SELECT c.qty AS cqty, l.qty AS lqty, l.item FROM carts c JOIN listings l ON l.id = c.listing_id WHERE c.user_id = ? AND c.listing_id = ?",
            (user["id"], body.listing_id),
        ).fetchone()
        if not row:
            return {"ok": True}

        delta = 0.5 if body.action == "inc" else -0.5
        new_qty = round2(row["cqty"] + delta)
        if new_qty <= 0:
            return {"ok": True}
        if new_qty > row["lqty"]:
            raise HTTPException(status_code=400, detail=f"Only {row['lqty']} kg of {row['item']} available.")

        conn.execute(
            "UPDATE carts SET qty = ? WHERE user_id = ? AND listing_id = ?",
            (new_qty, user["id"], body.listing_id),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/checkout")
def checkout(body: CheckoutIn, user: dict = Depends(require_role("buyer"))):
    address = body.address.strip()
    if len(address) < 10:
        raise HTTPException(status_code=400, detail="Enter a complete delivery address (at least 10 characters).")
    method = body.method if body.method in ("UPI", "Card", "Net banking") else "UPI"

    conn = get_conn(autocommit=True)
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT c.listing_id, c.qty AS cart_qty, l.item, l.cat, l.seller_id,
                   l.seller_name, l.qty AS avail_qty, l.price
            FROM carts c
            JOIN listings l ON l.id = c.listing_id
            WHERE c.user_id = ?
            """,
            (user["id"],),
        ).fetchall()

        if not rows:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=400, detail="Your cart is empty.")

        for r in rows:
            if r["cart_qty"] > r["avail_qty"]:
                conn.execute("ROLLBACK")
                raise HTTPException(
                    status_code=400,
                    detail=f"Only {r['avail_qty']} kg of {r['item']} is left. Update your cart.",
                )

        now = int(time.time() * 1000)
        order_id = f"WL{now}"
        payment_id = "demo_" + secrets.token_hex(4)

        total = 0.0
        order_items = []
        for r in rows:
            amt = round2(r["cart_qty"] * r["price"])
            total = round2(total + amt)
            conn.execute(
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

        conn.execute(
            "INSERT INTO orders (id, buyer_id, total, address, method, payment_id, date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (order_id, user["id"], total, address, method, payment_id, now),
        )
        conn.executemany(
            """
            INSERT INTO order_items (order_id, listing_id, item, cat, seller_id, seller_name, qty, price, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            order_items,
        )
        conn.execute("DELETE FROM carts WHERE user_id = ?", (user["id"],))
        conn.execute("COMMIT")
        return {"order_id": order_id, "payment_id": payment_id, "total": total}
    except HTTPException:
        raise
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Checkout failed: {exc}")
    finally:
        conn.close()


# ---------------- Orders & Seller Sales ----------------
@app.get("/api/orders")
def get_orders(user: dict = Depends(require_role("buyer"))):
    conn = get_conn()
    try:
        o_rows = conn.execute(
            "SELECT * FROM orders WHERE buyer_id = ? ORDER BY date DESC", (user["id"],)
        ).fetchall()
        my_orders = []
        for o in o_rows:
            od = dict(o)
            items = conn.execute("SELECT * FROM order_items WHERE order_id = ?", (o["id"],)).fetchall()
            od["items"] = [dict(i) for i in items]
            my_orders.append(od)
    finally:
        conn.close()

    spent = round2(sum(o["total"] for o in my_orders))
    return {"orders": my_orders, "spent": spent}


@app.get("/api/sales")
def get_sales(user: dict = Depends(require_role("user"))):
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT oi.item, oi.qty, oi.amount, o.date
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE oi.seller_id = ?
            ORDER BY o.date DESC
            """,
            (user["id"],),
        ).fetchall()
        sales = [dict(r) for r in rows]
    finally:
        conn.close()

    return {
        "sales": sales,
        "kg_sold": round2(sum(s["qty"] for s in sales)),
        "revenue": round2(sum(s["amount"] for s in sales)),
    }