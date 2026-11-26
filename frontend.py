import base64
import os
import secrets
from datetime import datetime
from typing import Optional

import requests
from flask import (
    Flask,
    flash,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ---------------- Configuration ----------------
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "wasteloop-frontend-secret")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB

CATS = [
    {"n": "Plastic", "c": "#2563eb", "i": "🧴", "co2": 1.7},
    {"n": "Paper & Cardboard", "c": "#b45309", "i": "📦", "co2": 1.1},
    {"n": "Metal", "c": "#64748b", "i": "🔩", "co2": 6.0},
    {"n": "Glass", "c": "#0d9488", "i": "🫙", "co2": 0.35},
    {"n": "E-Waste", "c": "#7c3aed", "i": "🔌", "co2": 8.5},
    {"n": "Organic", "c": "#15803d", "i": "🍂", "co2": 0.6},
    {"n": "Textile", "c": "#db2777", "i": "👕", "co2": 3.6},
    {"n": "Other", "c": "#475569", "i": "♻️", "co2": 0.8},
]
CAT_MAP = {c["n"]: c for c in CATS}

ACTION_META = {
    "Recycle": {"c": "#2563eb", "i": "♻️"},
    "Reuse": {"c": "#0d9488", "i": "🔁"},
    "Compost": {"c": "#15803d", "i": "🌱"},
    "Sell": {"c": "#b45309", "i": "💰"},
    "Donate": {"c": "#db2777", "i": "🤝"},
    "Dispose Safely": {"c": "#dc2626", "i": "⚠️"},
}
VALID_ACTIONS = list(ACTION_META.keys())

CHAT_STARTERS = [
    "What should I do with old batteries?",
    "Can this plastic be recycled?",
    "How can I reuse these bottles?",
    "How do I compost kitchen waste at home?",
]


# ---------------- Helpers ----------------
def cat_of(name: str) -> dict:
    return CAT_MAP.get(name, CATS[-1])


def action_meta(action: str) -> dict:
    return ACTION_META.get(action, ACTION_META["Recycle"])


def fmt_inr(n: float) -> str:
    val = round(float(n), 2)
    if val == int(val):
        s = str(int(val))
        dec = ""
    else:
        s, dec = f"{val:.2f}".split(".")
        dec = "." + dec.rstrip("0")
    if len(s) <= 3:
        return s + dec
    last3, rest, parts = s[-3:], s[:-3], []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    return ",".join(reversed(parts)) + "," + last3 + dec


def fmt_datetime(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%d %b %Y, %I:%M %p")


def fmt_date(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%d/%m/%Y")


def guest_id() -> str:
    if "guest_chat_id" not in session:
        session["guest_chat_id"] = secrets.token_hex(8)
    return session["guest_chat_id"]


# ---------------- Backend API Client ----------------
def api(method: str, path: str, payload: Optional[dict] = None, params: Optional[dict] = None) -> tuple[Optional[dict], Optional[str]]:
    headers = {}
    token = session.get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = requests.request(
            method,
            f"{BACKEND_URL}{path}",
            json=payload,
            params=params,
            headers=headers,
            timeout=35,
        )
        data = resp.json() if resp.content else {}
        if resp.ok:
            return data, None
        return None, data.get("detail") or f"Backend error ({resp.status_code})"
    except requests.exceptions.ConnectionError:
        return None, f"Backend server offline at {BACKEND_URL}. Start it with: uvicorn backend:app --port 8000"
    except Exception as exc:
        return None, str(exc)


def fetch_session_user() -> tuple[Optional[dict], int]:
    if not session.get("token"):
        return None, 0
    data, err = api("GET", "/api/auth/me")
    if err or not data:
        if err and "offline" not in err.lower():
            session.pop("token", None)
        return None, 0
    return data["user"], data.get("cart_count", 0)


def render_page(page: str, me: Optional[dict] = None, cart_count: int = 0, **ctx):
    if me is None and session.get("token"):
        me, cart_count = fetch_session_user()
    return render_template_string(
        TEMPLATE,
        page=page,
        me=me,
        cart_count=cart_count,
        CATS=CATS,
        VALID_ACTIONS=VALID_ACTIONS,
        CHAT_STARTERS=CHAT_STARTERS,
        cat_of=cat_of,
        action_meta=action_meta,
        fmt=fmt_inr,
        fmt_dt=fmt_datetime,
        fmt_date=fmt_date,
        **ctx,
    )


# ---------------- Routes ----------------
@app.route("/")
def home():
    data, err = api("GET", "/api/home")
    if err:
        flash(err, "warn")
        return render_page(
            "home",
            live_count=0,
            orders_count=0,
            cat_counts={c["n"]: 0 for c in CATS},
            impact={"total_kg": 0, "total_co2": 0},
        )
    return render_page(
        "home",
        live_count=data["live_count"],
        orders_count=data["orders_count"],
        cat_counts=data["cat_counts"],
        impact=data["impact"],
    )


@app.route("/scan", methods=["GET", "POST"])
def scan_page():
    if request.method == "POST":
        action = request.form.get("action", "upload")

        if action == "reset":
            session.pop("scan_id", None)
            return redirect(url_for("scan_page"))

        if action == "refresh_advice":
            sid = session.get("scan_id")
            if sid:
                cat = request.form.get("cat", "Other")
                item = request.form.get("item", "")
                _, err = api("PUT", f"/api/scan/{sid}", {"cat": cat, "item": item, "refresh_advice": True})
                flash(err or f"Updated disposal guidance for {cat}.", "warn" if err else "ok")
            return redirect(url_for("scan_page"))

        if action == "log_impact":
            cat = request.form.get("cat", "Other")
            item = request.form.get("item", "")
            disp_action = request.form.get("disp_action", "Recycle")
            try:
                qty = float(request.form.get("log_qty", "1"))
            except ValueError:
                qty = 1.0
            res, err = api("POST", "/api/impact/log", {"cat": cat, "item": item, "action": disp_action, "qty": qty})
            if err:
                flash(err, "warn")
                return redirect(url_for("scan_page"))
            flash(f"Logged {res['qty']} kg ({res['action']}) · ~{res['co2_saved']} kg CO₂ avoided!", "ok")
            return redirect(url_for("impact_page"))

        if action == "to_sell":
            sid = session.get("scan_id")
            if not sid:
                flash("Scan or upload a photo first.", "warn")
                return redirect(url_for("scan_page"))
            api("PUT", f"/api/scan/{sid}", {"cat": request.form.get("cat", "Other"), "item": request.form.get("item", "")})
            session["sell_scan_id"] = sid
            me, _ = fetch_session_user()
            if not me:
                flash("Please log in to list your waste lot.", "warn")
                return redirect(url_for("login_page"))
            if me["role"] != "user":
                flash("Switch to a supplier account to list waste.", "warn")
                return redirect(url_for("scan_page"))
            return redirect(url_for("sell_page"))

        photo = request.files.get("photo")
        if not photo or not photo.filename:
            flash("Please choose or capture an image file.", "warn")
            return redirect(url_for("scan_page"))
        b64 = base64.b64encode(photo.read()).decode("ascii")
        res, err = api("POST", "/api/scan", {"img_b64": b64})
        if err:
            flash(err, "warn")
        else:
            session["scan_id"] = res["scan"]["id"]
        return redirect(url_for("scan_page"))

    scan = None
    sid = session.get("scan_id")
    if sid:
        res, err = api("GET", f"/api/scan/{sid}")
        if res and not err:
            scan = res["scan"]
        elif err and "offline" in err.lower():
            flash(err, "warn")
        else:
            session.pop("scan_id", None)
    return render_page("scan", scan=scan)


@app.route("/chat", methods=["GET", "POST"])
def chat_page():
    gid = guest_id()
    if request.method == "POST":
        if request.form.get("action") == "clear":
            _, err = api("DELETE", "/api/chat", params={"guest_id": gid})
            flash(err or "Chat history cleared.", "warn" if err else "")
            return redirect(url_for("chat_page"))

        msg = request.form.get("message", "").strip()
        if msg:
            _, err = api("POST", "/api/chat", {"message": msg, "guest_id": gid})
            if err:
                flash(err, "warn")
        return redirect(url_for("chat_page"))

    data, err = api("GET", "/api/chat", params={"guest_id": gid})
    if err:
        flash(err, "warn")
        return render_page("chat", messages=[], ai_enabled=False)
    return render_page("chat", messages=data["messages"], ai_enabled=data["ai_enabled"])


@app.route("/impact", methods=["GET", "POST"])
def impact_page():
    if request.method == "POST":
        try:
            qty = float(request.form.get("qty", "0"))
        except ValueError:
            qty = 0.0
        res, err = api(
            "POST",
            "/api/impact/log",
            {
                "cat": request.form.get("cat", "Plastic"),
                "item": request.form.get("item", ""),
                "action": request.form.get("action", "Recycle"),
                "qty": qty,
            },
        )
        if err:
            flash(err, "warn")
        else:
            flash(f"Impact logged: {res['qty']} kg diverted · ~{res['co2_saved']} kg CO₂ avoided!", "ok")
        return redirect(url_for("impact_page"))

    data, err = api("GET", "/api/impact")
    if err:
        flash(err, "warn")
        empty = {
            "total_kg": 0, "total_co2": 0, "trade_kg": 0, "direct_kg": 0,
            "my_kg": 0, "my_co2": 0, "trees": 0, "car_km": 0,
            "phone_charges": 0, "breakdown": [], "max_co2": 1, "recent_logs": [],
        }
        return render_page("impact", stats=empty, ai_insight="Start backend.py to view live environmental impact.")
    return render_page("impact", stats=data["stats"], ai_insight=data["ai_insight"])


@app.route("/market")
def market_page():
    selected_cat = request.args.get("cat", "All")
    query = request.args.get("q", "").strip()
    data, err = api("GET", "/api/listings", params={"cat": selected_cat, "q": query})
    if err:
        flash(err, "warn")
        lots = []
    else:
        lots = data["listings"]
    return render_page("market", lots=lots, selected_cat=selected_cat, query=query)


@app.route("/cart/add", methods=["POST"])
def cart_add():
    me, _ = fetch_session_user()
    if not me:
        flash("Please log in to continue.", "warn")
        return redirect(url_for("login_page"))
    if me["role"] != "buyer":
        flash("Only buyer accounts can purchase.", "warn")
        return redirect(url_for("market_page"))

    try:
        qty = float(request.form.get("qty", "0"))
    except ValueError:
        qty = 0.0

    res, err = api("POST", "/api/cart/add", {"listing_id": request.form.get("listing_id", ""), "qty": qty})
    if err:
        flash(err, "warn")
    else:
        flash(f"Added {res['qty']} kg of {res['item']} to cart.", "ok")
    return redirect(url_for("market_page", cat=request.form.get("cat", "All"), q=request.form.get("q", "")))


@app.route("/cart")
def cart_page():
    me, cart_count = fetch_session_user()
    if not me or me["role"] != "buyer":
        flash("That page is for buyers." if me else "Please log in to continue.", "warn")
        return redirect(url_for("home" if me else "login_page"))

    data, err = api("GET", "/api/cart")
    if err:
        flash(err, "warn")
        return render_page("cart", me=me, cart_count=cart_count, lines=[], subtotal=0)
    return render_page("cart", me=me, cart_count=len(data["lines"]), lines=data["lines"], subtotal=data["subtotal"])


@app.route("/cart/update", methods=["POST"])
def cart_update():
    _, err = api(
        "PUT",
        "/api/cart/item",
        {"listing_id": request.form.get("listing_id", ""), "action": request.form.get("action", "")},
    )
    if err:
        flash(err, "warn")
    return redirect(url_for("cart_page"))


@app.route("/checkout", methods=["POST"])
def checkout():
    res, err = api(
        "POST",
        "/api/checkout",
        {"address": request.form.get("address", ""), "method": request.form.get("method", "UPI")},
    )
    if err:
        flash(err, "warn")
        return redirect(url_for("cart_page"))
    flash(f"Order placed · ID {res['payment_id']}", "ok")
    return redirect(url_for("orders_page"))


@app.route("/orders")
def orders_page():
    me, cart_count = fetch_session_user()
    if not me or me["role"] != "buyer":
        flash("That page is for buyers." if me else "Please log in to continue.", "warn")
        return redirect(url_for("home" if me else "login_page"))

    data, err = api("GET", "/api/orders")
    if err:
        flash(err, "warn")
        return render_page("orders", me=me, cart_count=cart_count, my_orders=[], spent=0)
    return render_page("orders", me=me, cart_count=cart_count, my_orders=data["orders"], spent=data["spent"])


@app.route("/sell")
def sell_page():
    me, cart_count = fetch_session_user()
    if not me or me["role"] != "user":
        flash("That page is for suppliers." if me else "Please log in to continue.", "warn")
        return redirect(url_for("home" if me else "login_page"))

    ldata, lerr = api("GET", "/api/listings", params={"seller_id": me["id"]})
    sdata, serr = api("GET", "/api/sales")
    if lerr or serr:
        flash(lerr or serr, "warn")

    mine = ldata["listings"] if ldata else []
    sales = sdata["sales"] if sdata else []
    kg_sold = sdata["kg_sold"] if sdata else 0
    revenue = sdata["revenue"] if sdata else 0
    active_lots = sum(1 for l in mine if l["qty"] > 0)

    pf = None
    sid = session.get("sell_scan_id")
    if sid:
        sres, _ = api("GET", f"/api/scan/{sid}")
        if sres:
            pf = sres["scan"]
        else:
            session.pop("sell_scan_id", None)

    return render_page(
        "sell",
        me=me,
        cart_count=cart_count,
        mine=mine,
        sales=sales,
        active_lots=active_lots,
        kg_sold=kg_sold,
        revenue=revenue,
        pf=pf,
    )


@app.route("/sell/photo", methods=["POST"])
def sell_photo():
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        flash("Please choose an image file.", "warn")
        return redirect(url_for("sell_page"))
    b64 = base64.b64encode(photo.read()).decode("ascii")
    res, err = api("POST", "/api/scan", {"img_b64": b64})
    if err:
        flash(err, "warn")
        return redirect(url_for("sell_page"))
    sc = res["scan"]
    session["sell_scan_id"] = sc["id"]
    if not sc["manual"] and sc["confidence"] > 0:
        flash(f"Detected {sc['cat']} ({sc['action']}) · {round(sc['confidence']*100)}% confident", "ok")
    else:
        flash("Photo added. Choose the section manually.", "warn")
    return redirect(url_for("sell_page"))


@app.route("/sell/publish", methods=["POST"])
def sell_publish():
    sid = session.get("sell_scan_id")
    if not sid:
        flash("Add a photo first (upload or scan).", "warn")
        return redirect(url_for("sell_page"))
    try:
        qty = float(request.form.get("qty", "0"))
        price = float(request.form.get("price", "-1"))
    except ValueError:
        qty, price = 0.0, -1.0

    _, err = api(
        "POST",
        "/api/listings",
        {
            "scan_id": sid,
            "cat": request.form.get("cat", "Other"),
            "item": request.form.get("item", ""),
            "qty": qty,
            "price": price,
        },
    )
    if err:
        flash(err, "warn")
    else:
        session.pop("sell_scan_id", None)
        flash("Lot published to the marketplace.", "ok")
    return redirect(url_for("sell_page"))


@app.route("/sell/delete/<lot_id>", methods=["POST"])
def sell_delete(lot_id: str):
    _, err = api("DELETE", f"/api/listings/{lot_id}")
    flash(err or "Lot removed.", "warn" if err else "")
    return redirect(url_for("sell_page"))


@app.route("/login", methods=["GET", "POST"])
def login_page():
    me, _ = fetch_session_user()
    if me:
        return redirect(url_for("market_page" if me["role"] == "buyer" else "sell_page"))

    mode = request.args.get("mode", "login")
    if mode not in ("login", "signup"):
        mode = "login"

    if request.method == "POST":
        mode = request.form.get("mode", "login")
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if mode == "signup":
            res, err = api(
                "POST",
                "/api/auth/signup",
                {
                    "name": request.form.get("name", ""),
                    "email": email,
                    "password": password,
                    "role": request.form.get("role", "user"),
                },
            )
        else:
            res, err = api("POST", "/api/auth/login", {"email": email, "password": password})

        if err:
            flash(err, "warn")
            return redirect(url_for("login_page", mode=mode))

        session["token"] = res["token"]
        user = res["user"]
        flash(f"Welcome, {user['name'].split()[0]}", "ok")
        return redirect(url_for("market_page" if user["role"] == "buyer" else "sell_page"))

    return render_page("login", mode=mode)


@app.route("/logout", methods=["POST"])
def logout():
    api("POST", "/api/auth/logout")
    session.clear()
    flash("Logged out.")
    return redirect(url_for("home"))


# ---------------- Exact WasteLoop HTML/CSS Template ----------------
TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>WasteLoop – AI Waste-to-Resource Marketplace</title>
<style>
:root{--p:#15803d;--p2:#0b4d2c;--acc:#f59e0b;--bg:#f3f6f4;--card:#fff;--tx:#0f172a;--mut:#64748b;--bd:#e2e8f0;--red:#dc2626;--sh:0 1px 2px rgba(15,23,42,.05),0 14px 30px -16px rgba(15,23,42,.25);--r:18px}
@media(prefers-color-scheme:dark){:root{--bg:#08110d;--card:#101b15;--tx:#e7f3ec;--mut:#8fa89a;--bd:#1f3129;--sh:none}}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:radial-gradient(1200px 500px at 10% -10%,color-mix(in srgb,var(--p) 14%,transparent),transparent),var(--bg);color:var(--tx);min-height:100vh}
a{color:inherit;text-decoration:none}
h1,h2,h3{line-height:1.2;margin:0 0 .5rem;letter-spacing:-.01em}
h1{font-size:clamp(2rem,5vw,3.2rem);letter-spacing:-.03em}h2{font-size:1.5rem}h3{font-size:1.05rem}
.meta{color:var(--mut);font-size:13px}
.nav{position:sticky;top:0;z-index:20;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px clamp(14px,4vw,40px);background:color-mix(in srgb,var(--card) 82%,transparent);backdrop-filter:blur(14px);border-bottom:1px solid var(--bd)}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:18px}
.logo{display:grid;place-items:center;width:36px;height:36px;border-radius:11px;background:linear-gradient(135deg,var(--p),var(--acc));color:#fff;font-size:18px}
.links{display:flex;gap:4px;flex-wrap:wrap;align-items:center}
.links a{padding:8px 12px;border-radius:10px;color:var(--mut);font-weight:600;position:relative}
.links a:hover{background:var(--bd);color:var(--tx)}
.links a.on{color:var(--p);background:color-mix(in srgb,var(--p) 12%,transparent)}
.count{position:absolute;top:0;right:-2px;background:var(--acc);color:#1c1300;font-size:11px;font-weight:800;border-radius:99px;padding:0 6px;min-width:18px;text-align:center}
main{max-width:1180px;margin:0 auto;padding:clamp(16px,3vw,32px)}
.page{animation:rise .35s ease both}
@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.card{background:var(--card);border:1px solid var(--bd);border-radius:var(--r);padding:clamp(16px,2.4vw,24px);box-shadow:var(--sh)}
.hero{position:relative;overflow:hidden;border-radius:26px;padding:clamp(26px,6vw,64px);background:radial-gradient(circle at 85% 15%,rgba(245,158,11,.4),transparent 42%),linear-gradient(135deg,var(--p2),var(--p) 60%,#22c55e);color:#fff;display:grid;gap:22px;grid-template-columns:1.3fr 1fr;align-items:center}
.hero p{opacity:.92;max-width:52ch;font-size:1.05rem}
.hero .btn.alt{color:#fff;border-color:rgba(255,255,255,.7)}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.stat{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.22);border-radius:16px;padding:16px;backdrop-filter:blur(6px)}
.stat b{display:block;font-size:1.8rem}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.g4{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.two{display:grid;gap:18px;grid-template-columns:1fr 1fr;align-items:start}
@media(max-width:820px){.hero,.two,.g3,.g4{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}}
.tile{display:block;width:100%;text-align:left;cursor:pointer;background:var(--card);color:var(--tx);font:inherit;border:1px solid var(--bd);border-radius:var(--r);padding:18px;box-shadow:var(--sh);transition:transform .15s,border-color .15s}
.tile:hover{transform:translateY(-3px);border-color:var(--c)}
.step .n{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;background:color-mix(in srgb,var(--p) 14%,transparent);color:var(--p);font-weight:800;margin-bottom:10px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:11px 18px;border-radius:12px;border:1.5px solid transparent;background:var(--p);color:#fff;font:inherit;font-weight:700;cursor:pointer;transition:transform .15s,box-shadow .15s,opacity .15s;box-shadow:0 10px 20px -12px var(--p)}
.btn:hover:not(:disabled){transform:translateY(-1px)}
.btn:disabled{opacity:.45;cursor:not-allowed;box-shadow:none}
.btn.alt{background:transparent;color:var(--p);border-color:var(--p);box-shadow:none}
.btn.warm{background:var(--acc);color:#1c1300;box-shadow:0 10px 20px -12px var(--acc)}
.btn.danger{background:transparent;color:var(--red);border-color:color-mix(in srgb,var(--red) 40%,transparent);box-shadow:none}
.btn.sm{padding:7px 12px;font-size:13px;border-radius:10px}
.btn.block{width:100%}
.field{display:grid;gap:6px;margin-bottom:12px}
.field label{font-size:13px;font-weight:600;color:var(--mut)}
input,select,textarea{font:inherit;color:var(--tx);background:var(--bg);border:1.5px solid var(--bd);border-radius:12px;padding:11px 13px;width:100%;outline:none;transition:border-color .15s,box-shadow .15s}
input:focus,select:focus,textarea:focus{border-color:var(--p);box-shadow:0 0 0 4px color-mix(in srgb,var(--p) 18%,transparent)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.between{justify-content:space-between}
.seg{display:flex;background:var(--bg);border:1px solid var(--bd);border-radius:12px;padding:4px;gap:4px}
.seg a,.seg label{flex:1;text-align:center;border-radius:9px;font-weight:600;color:var(--mut);cursor:pointer;display:block}
.seg a{padding:8px 14px}
.seg a.on{background:var(--card);color:var(--tx);box-shadow:var(--sh)}
.seg input[type=radio]{display:none}
.seg input[type=radio]+span{display:block;padding:8px 14px;border-radius:9px;font-weight:600;color:var(--mut)}
.seg input[type=radio]:checked+span{background:var(--card);color:var(--tx);box-shadow:var(--sh)}
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{border:1px solid var(--bd);background:var(--card);color:var(--tx);padding:8px 14px;border-radius:99px;font:inherit;font-weight:600;cursor:pointer;display:inline-block}
.chip:hover{border-color:var(--p)}
.chip.on{background:var(--p);border-color:var(--p);color:#fff}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700;padding:4px 10px;border-radius:99px;background:color-mix(in srgb,var(--c,var(--p)) 16%,transparent);color:var(--c,var(--p))}
.lst{display:flex;flex-direction:column;transition:transform .2s,box-shadow .2s}
.lst:hover{transform:translateY(-3px);box-shadow:0 22px 40px -22px rgba(15,23,42,.4)}
.cover{width:100%;height:150px;object-fit:cover;border-radius:12px;background:var(--bg);margin-bottom:12px}
.price{font-size:1.3rem;font-weight:800;color:var(--p)}
.stepper{display:inline-flex;align-items:center;border:1.5px solid var(--bd);border-radius:12px;overflow:hidden}
.stepper button{border:0;background:var(--bg);width:34px;height:38px;font-size:18px;cursor:pointer;color:var(--tx)}
.stepper input,.stepper span{border:0;width:64px;text-align:center;padding:8px 4px;font-weight:600}
.kpi{padding:18px}.kpi b{display:block;font-size:1.5rem}
.empty{text-align:center;padding:36px 16px;color:var(--mut)}
.empty .big{font-size:44px;margin-bottom:6px}
.cam{position:relative;aspect-ratio:4/3;border-radius:16px;overflow:hidden;background:#050806;display:grid;place-items:center}
.cam img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.cam .ph{color:#cbd5e1;text-align:center;padding:24px;position:relative}
.cam .ph .big{font-size:48px}
.conf{height:8px;border-radius:99px;background:var(--bd);overflow:hidden;margin:6px 0 2px}
.conf div{height:100%;background:linear-gradient(90deg,var(--p),var(--acc))}
.tip{background:color-mix(in srgb,var(--acc) 13%,transparent);border-left:3px solid var(--acc);padding:10px 12px;border-radius:10px;font-size:14px;margin:14px 0}
.disposal-box{background:color-mix(in srgb,var(--c,var(--p)) 9%,transparent);border:1.5px solid color-mix(in srgb,var(--c,var(--p)) 32%,transparent);border-radius:14px;padding:14px 16px;margin:14px 0}
.disposal-box ol{margin:8px 0 0 18px;padding:0;font-size:14px}
.disposal-box li{margin-bottom:4px}
.chat-wrap{display:flex;flex-direction:column;gap:12px;max-height:480px;overflow-y:auto;padding:4px 2px;margin-bottom:16px}
.msg{max-width:82%;padding:12px 15px;border-radius:16px;font-size:14.5px;white-space:pre-wrap;line-height:1.55}
.msg.user{align-self:flex-end;background:var(--p);color:#fff;border-bottom-right-radius:4px}
.msg.assistant{align-self:flex-start;background:var(--bg);border:1px solid var(--bd);color:var(--tx);border-bottom-left-radius:4px}
.bar-track{height:10px;border-radius:99px;background:var(--bd);overflow:hidden;margin-top:6px}
.bar-fill{height:100%;border-radius:99px;background:var(--c,var(--p))}
.table{width:100%;border-collapse:collapse}
.table th,.table td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--bd);font-size:14px;vertical-align:top}
.table th{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
.toasts{position:fixed;right:16px;bottom:16px;display:grid;gap:8px;z-index:50;pointer-events:none}
.toast{background:#0f172a;color:#fff;padding:12px 16px;border-radius:12px;box-shadow:0 14px 34px -10px rgba(0,0,0,.5);max-width:340px;font-size:14px;animation:toastfade 4.2s ease forwards}
.toast.ok{background:var(--p2)}.toast.warn{background:#92400e}
@keyframes toastfade{0%{opacity:0;transform:translateY(8px)}10%,82%{opacity:1;transform:none}100%{opacity:0;transform:translateY(8px)}}
@media(max-width:600px){.links a{padding:6px 8px;font-size:13px}.stats{grid-template-columns:1fr}.g3,.g4{grid-template-columns:1fr}}
</style></head><body>

<nav class="nav">
  <a class="brand" href="{{ url_for('home') }}"><span class="logo">♻</span>WasteLoop</a>
  <div class="links">
    <a href="{{ url_for('home') }}" class="{{ 'on' if page=='home' else '' }}">Home</a>
    <a href="{{ url_for('scan_page') }}" class="{{ 'on' if page=='scan' else '' }}">Scan waste</a>
    <a href="{{ url_for('market_page') }}" class="{{ 'on' if page=='market' else '' }}">Marketplace</a>
    <a href="{{ url_for('chat_page') }}" class="{{ 'on' if page=='chat' else '' }}">AI Chatbot</a>
    <a href="{{ url_for('impact_page') }}" class="{{ 'on' if page=='impact' else '' }}">Impact</a>
    {% if me and me.role == 'user' %}
      <a href="{{ url_for('sell_page') }}" class="{{ 'on' if page=='sell' else '' }}">Sell</a>
    {% endif %}
    {% if me and me.role == 'buyer' %}
      <a href="{{ url_for('cart_page') }}" class="{{ 'on' if page=='cart' else '' }}">Cart<span class="count">{{ cart_count }}</span></a>
      <a href="{{ url_for('orders_page') }}" class="{{ 'on' if page=='orders' else '' }}">Orders</a>
    {% endif %}
    {% if me %}
      <form method="post" action="{{ url_for('logout') }}" style="margin:0"><button class="btn sm alt" type="submit">Log out</button></form>
    {% else %}
      <a href="{{ url_for('login_page') }}" class="{{ 'on' if page=='login' else '' }}">Log in</a>
    {% endif %}
  </div>
</nav>

<main><section class="page">

{% if page == 'home' %}
  <section class="hero">
    <div>
      <span class="pill" style="--c:#fff;background:rgba(255,255,255,.16)">✨ AI-powered recycling marketplace</span>
      <h1 style="margin:16px 0 14px">Snap waste.<br>Get it identified.<br>Trade it in bulk.</h1>
      <p>Photograph any waste material. Our AI identifies it, tells you whether to recycle, reuse, compost, sell, donate, or dispose safely, and tracks your CO₂ impact.</p>
      <div class="row" style="margin-top:22px">
        <a class="btn warm" href="{{ url_for('scan_page') }}">📸 Scan waste now</a>
        <a class="btn alt" href="{{ url_for('chat_page') }}">💬 Ask AI Chatbot</a>
        <a class="btn alt" href="{{ url_for('impact_page') }}">🌍 Impact Tracker</a>
      </div>
    </div>
    <div class="stats">
      <div class="stat"><b>{{ live_count }}</b>Live lots</div>
      <div class="stat"><b>{{ orders_count }}</b>Orders placed</div>
      <div class="stat"><b>{{ fmt(impact.total_kg) }} kg</b>Waste diverted</div>
      <div class="stat"><b>{{ fmt(impact.total_co2) }} kg</b>CO₂ avoided</div>
    </div>
  </section>

  <div class="g3" style="margin:22px 0 30px">
    <div class="card step"><div class="n">1</div><h3>📸 Smart Disposal Assistant</h3><p class="meta" style="font-size:14px;margin:0">Snap a photo and get exact guidance: recycle, reuse, compost, sell, donate, or dispose safely.</p></div>
    <div class="card step"><div class="n">2</div><h3>💬 AI Waste Chatbot</h3><p class="meta" style="font-size:14px;margin:0">Ask about old batteries, tricky plastics, composting, or bottle upcycling anytime.</p></div>
    <div class="card step"><div class="n">3</div><h3>🌍 Environmental Impact</h3><p class="meta" style="font-size:14px;margin:0">Track landfill diversion, materials recycled, and CO₂ emissions avoided in real time.</p></div>
  </div>

  <h2 style="margin-bottom:14px">Browse by section</h2>
  <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(190px,1fr))">
    {% for c in CATS %}
      <a class="tile" href="{{ url_for('market_page', cat=c.n) }}" style="--c:{{ c.c }}">
        <div style="font-size:30px">{{ c.i }}</div>
        <h3 style="margin:10px 0 6px">{{ c.n }}</h3>
        <span class="pill" style="--c:{{ c.c }}">{{ cat_counts[c.n] }} lots</span>
      </a>
    {% endfor %}
  </div>

{% elif page == 'scan' %}
  <div style="margin-bottom:18px">
    <h2>Scan &amp; Smart Disposal Assistant</h2>
    <p class="meta" style="font-size:15px">Capture or upload a photo. AI classifies the material and recommends whether to recycle, reuse, compost, sell, donate, or dispose safely.</p>
  </div>
  <div class="two">
    <div class="card">
      <div class="cam">
        {% if scan %}
          <img src="{{ scan.img }}" alt="Captured waste">
        {% else %}
          <div class="ph"><div class="big">📷</div><p>Captured or uploaded photo appears here.</p></div>
        {% endif %}
      </div>
      <form method="post" enctype="multipart/form-data" style="margin-top:14px">
        <input type="hidden" name="action" value="upload">
        <div class="field"><label>Camera / Photo</label><input type="file" name="photo" accept="image/*" capture="environment" required></div>
        <button class="btn warm block" type="submit">📸 Identify &amp; get disposal plan</button>
      </form>
    </div>

    <div class="card">
      {% if not scan %}
        <div class="empty"><div class="big">🔎</div><h3>No scan yet</h3><p>Capture or upload a photo. The category, Smart Disposal recommendation, step-by-step plan, and reuse idea appear here.</p></div>
      {% else %}
        {% set c = cat_of(scan.cat) %}
        {% set am = action_meta(scan.action) %}
        {% set pct = (scan.confidence * 100)|round|int %}
        <div class="row between">
          <span class="pill" style="--c:{{ c.c }}">{{ c.i }} {{ c.n }}</span>
          <span class="pill" style="--c:{{ '#b45309' if scan.manual else '#15803d' }}">
            {% if scan.manual %}Manual{% elif pct > 0 %}AI · {{ pct }}% confident{% else %}AI · unsure{% endif %}
          </span>
        </div>
        <h2 style="margin:14px 0 4px">{{ scan.item or c.n }}</h2>
        {% if pct > 0 %}<div class="conf"><div style="width:{{ pct }}%"></div></div>{% endif %}
        {% if scan.note %}<p class="meta">{{ scan.note }}</p>{% endif %}

        <div class="disposal-box" style="--c:{{ am.c }}">
          <div class="row between">
            <span class="meta" style="font-weight:700;text-transform:uppercase;letter-spacing:.05em">Smart Disposal Assistant</span>
            <span class="pill" style="--c:{{ am.c }}">{{ am.i }} Recommended: {{ scan.action }}</span>
          </div>
          <p style="margin:8px 0 6px;font-weight:600">{{ scan.reason }}</p>
          <ol>
            {% for step in scan.steps %}<li>{{ step }}</li>{% endfor %}
          </ol>
        </div>

        <div class="tip">🔁 <b>Reuse idea:</b> {{ scan.reuse_idea }}</div>

        <form method="post">
          <div class="two" style="gap:12px;margin-top:12px">
            <div class="field" style="margin:0"><label>Section</label>
              <select name="cat">{% for x in CATS %}<option {{ 'selected' if x.n == c.n else '' }}>{{ x.n }}</option>{% endfor %}</select>
            </div>
            <div class="field" style="margin:0"><label>Material name</label><input name="item" value="{{ scan.item }}"></div>
          </div>
          <input type="hidden" name="disp_action" value="{{ scan.action }}">
          <div class="row" style="margin-top:14px">
            <button class="btn" type="submit" name="action" value="to_sell">List this for sale</button>
            <button class="btn alt sm" type="submit" name="action" value="refresh_advice">Update advice for section</button>
            <button class="btn alt sm" type="submit" name="action" value="reset">Scan another</button>
          </div>
          <div class="row" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--bd)">
            <span class="meta">Not selling? Log it to Impact Tracker:</span>
            <input type="number" name="log_qty" value="1" min="0.1" step="0.1" style="width:86px;padding:7px 10px">
            <span class="meta">kg</span>
            <button class="btn warm sm" type="submit" name="action" value="log_impact">🌍 Log {{ scan.action }}</button>
          </div>
        </form>
      {% endif %}
    </div>
  </div>

{% elif page == 'chat' %}
  <div class="row between" style="margin-bottom:16px">
    <div>
      <h2>💬 AI Waste Chatbot</h2>
      <p class="meta" style="font-size:15px">Ask anything about recycling rules, battery disposal, composting, or creative bottle reuse.</p>
    </div>
    <div class="row">
      <span class="pill" style="--c:{{ '#15803d' if ai_enabled else '#b45309' }}">
        {{ '✨ Gemini AI Connected' if ai_enabled else '📘 Built-in Eco Guide' }}
      </span>
      {% if messages %}
        <form method="post" style="margin:0"><button class="btn sm alt" type="submit" name="action" value="clear">Clear chat</button></form>
      {% endif %}
    </div>
  </div>

  <div class="card">
    <div class="chips" style="margin-bottom:16px">
      {% for q in CHAT_STARTERS %}
        <form method="post" style="margin:0">
          <input type="hidden" name="message" value="{{ q }}">
          <button class="chip" type="submit">{{ q }}</button>
        </form>
      {% endfor %}
    </div>

    <div class="chat-wrap">
      {% if not messages %}
        <div class="empty">
          <div class="big">🤖</div>
          <h3>Ask your waste &amp; recycling assistant</h3>
          <p>Tap one of the sample questions above or type your own below.</p>
        </div>
      {% else %}
        {% for m in messages %}
          <div class="msg {{ m.role }}">{{ m.content }}</div>
        {% endfor %}
      {% endif %}
    </div>

    <form method="post" class="row">
      <input name="message" placeholder='Ask e.g. "What should I do with old batteries?" or "Can this plastic be recycled?"' style="flex:1" required>
      <button class="btn" type="submit">Send</button>
    </form>
  </div>

{% elif page == 'impact' %}
  <div style="margin-bottom:18px">
    <h2>🌍 AI Environmental Impact Tracker</h2>
    <p class="meta" style="font-size:15px">Live calculation of landfill waste diverted, materials recycled/reused, and estimated CO₂ emissions avoided.</p>
  </div>

  <div class="g4" style="margin-bottom:18px">
    <div class="card kpi"><span class="meta">Waste diverted</span><b>{{ fmt(stats.total_kg) }} kg</b></div>
    <div class="card kpi"><span class="meta">CO₂ avoided (est.)</span><b style="color:var(--p)">{{ fmt(stats.total_co2) }} kg</b></div>
    <div class="card kpi"><span class="meta">Trees equivalent / yr</span><b>🌳 {{ fmt(stats.trees) }}</b></div>
    <div class="card kpi"><span class="meta">Car driving avoided</span><b>🚗 {{ fmt(stats.car_km) }} km</b></div>
  </div>

  <div class="card" style="margin-bottom:18px">
    <div class="row between" style="margin-bottom:8px">
      <h3 style="margin:0">✨ AI Sustainability Insight</h3>
      <span class="pill" style="--c:#15803d">⚡ {{ fmt(stats.phone_charges) }} smartphone charges saved</span>
    </div>
    <p style="margin:0;font-size:15px">{{ ai_insight }}</p>
    {% if me %}
      <p class="meta" style="margin:10px 0 0">Your personal contribution ({{ me.name }}): <b>{{ fmt(stats.my_kg) }} kg</b> diverted · <b>{{ fmt(stats.my_co2) }} kg CO₂</b> avoided.</p>
    {% endif %}
  </div>

  <div class="two">
    <div class="card">
      <h3>Impact by material section</h3>
      <p class="meta" style="margin:0 0 14px">Combines marketplace trades ({{ fmt(stats.trade_kg) }} kg) + direct eco-actions ({{ fmt(stats.direct_kg) }} kg).</p>
      {% if not stats.breakdown %}
        <div class="empty"><div class="big">📊</div><h3>No impact data yet</h3><p>Complete a bulk trade or log an eco-action on the right to see material breakdowns.</p></div>
      {% else %}
        {% for b in stats.breakdown %}
          {% set c = cat_of(b.cat) %}
          <div style="margin-bottom:14px">
            <div class="row between">
              <span><b>{{ c.i }} {{ b.cat }}</b> <span class="meta">({{ fmt(b.qty) }} kg)</span></span>
              <span class="pill" style="--c:{{ c.c }}">{{ fmt(b.co2) }} kg CO₂</span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="--c:{{ c.c }};width:{{ ((b.co2 / stats.max_co2) * 100)|round|int }}%"></div></div>
          </div>
        {% endfor %}
      {% endif %}
    </div>

    <div class="card">
      <h3>Log a Reuse / Compost / Recycling Action</h3>
      <p class="meta" style="margin:0 0 14px">Diverted waste outside a marketplace sale? Record it here to calculate CO₂ savings.</p>
      <form method="post">
        <div class="two" style="gap:12px">
          <div class="field"><label>Material section</label>
            <select name="cat">{% for c in CATS %}<option value="{{ c.n }}">{{ c.i }} {{ c.n }} ({{ c.co2 }} kg CO₂/kg)</option>{% endfor %}</select>
          </div>
          <div class="field"><label>Action taken</label>
            <select name="action">{% for a in VALID_ACTIONS %}<option value="{{ a }}">{{ a }}</option>{% endfor %}</select>
          </div>
        </div>
        <div class="two" style="gap:12px">
          <div class="field"><label>Item description</label><input name="item" placeholder="e.g. Old kitchen scraps, PET bottles" required></div>
          <div class="field"><label>Estimated weight (kg)</label><input name="qty" type="number" min="0.1" step="0.1" value="2" required></div>
        </div>
        <button class="btn block" type="submit">Add to Impact Tracker</button>
      </form>
    </div>
  </div>

  {% if stats.recent_logs %}
    <div class="card" style="margin-top:18px">
      <h3>Recent logged eco-actions</h3>
      <table class="table">
        <thead><tr><th>Material</th><th>Action</th><th>Weight</th><th>CO₂ avoided</th><th>Logged by</th><th>Date</th></tr></thead>
        <tbody>
          {% for log in stats.recent_logs %}
            {% set c = cat_of(log.cat) %}
            {% set am = action_meta(log.action) %}
            <tr>
              <td>{{ c.i }} {{ log.item }}</td>
              <td><span class="pill" style="--c:{{ am.c }}">{{ am.i }} {{ log.action }}</span></td>
              <td>{{ fmt(log.qty) }} kg</td>
              <td><b>{{ fmt(log.co2_saved) }} kg</b></td>
              <td>{{ log.user_name }}</td>
              <td>{{ fmt_date(log.created) }}</td>
            </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  {% endif %}

{% elif page == 'market' %}
  <div class="row between" style="margin-bottom:18px">
    <div><h2>Marketplace</h2><p class="meta" style="font-size:15px">Buy waste in bulk, grouped by section.</p></div>
    <form method="get" action="{{ url_for('market_page') }}" class="row" style="max-width:340px;width:100%">
      <input type="hidden" name="cat" value="{{ selected_cat }}">
      <input name="q" placeholder="Search material or seller…" value="{{ query }}" style="flex:1">
      <button class="btn sm" type="submit">Search</button>
    </form>
  </div>

  <div class="chips" style="margin-bottom:20px">
    <a class="chip {{ 'on' if selected_cat == 'All' else '' }}" href="{{ url_for('market_page', cat='All', q=query) }}">All</a>
    {% for c in CATS %}
      <a class="chip {{ 'on' if selected_cat == c.n else '' }}" href="{{ url_for('market_page', cat=c.n, q=query) }}">{{ c.i }} {{ c.n }}</a>
    {% endfor %}
  </div>

  <div class="grid">
    {% if not lots %}
      <div class="card empty" style="grid-column:1/-1"><div class="big">🗂️</div><h3>No lots here yet</h3><p>{{ 'Be the first to scan and list this material.' if me and me.role=='user' else 'Check back soon or try another section.' }}</p></div>
    {% else %}
      {% for l in lots %}
        {% set c = cat_of(l.cat) %}
        <article class="card lst" style="--c:{{ c.c }}">
          <img class="cover" src="{{ l.img }}" alt="{{ l.item }}">
          <span class="pill" style="--c:{{ c.c }}">{{ c.i }} {{ c.n }}</span>
          <h3 style="margin:10px 0 2px">{{ l.item }}</h3>
          <div class="meta">{{ l.qty }} kg available · {{ l.seller_name }}</div>
          <div class="price" style="margin:12px 0">₹{{ fmt(l.price) }}<span class="meta" style="font-size:13px">/kg</span></div>
          <form method="post" action="{{ url_for('cart_add') }}" class="row between" style="margin-top:auto">
            <input type="hidden" name="listing_id" value="{{ l.id }}">
            <input type="hidden" name="cat" value="{{ selected_cat }}">
            <input type="hidden" name="q" value="{{ query }}">
            <input type="number" name="qty" value="{{ [10, l.qty]|min }}" min="0.5" max="{{ l.qty }}" step="0.5" style="width:90px">
            <button class="btn sm" type="submit">Add to cart</button>
          </form>
        </article>
      {% endfor %}
    {% endif %}
  </div>

{% elif page == 'cart' %}
  <h2>Your cart</h2>
  <div class="two" style="margin-top:14px">
    <div class="card">
      {% if lines %}
        <table class="table">
          <thead><tr><th>Lot</th><th>Quantity</th><th style="text-align:right">Amount</th><th></th></tr></thead>
          <tbody>
            {% for x in lines %}
              {% set c = cat_of(x.cat) %}
              <tr>
                <td>
                  <span class="pill" style="--c:{{ c.c }}">{{ c.i }} {{ x.cat }}</span>
                  <div style="font-weight:700;margin-top:6px">{{ x.item }}</div>
                  <div class="meta">₹{{ fmt(x.price) }}/kg · {{ x.seller_name }}</div>
                </td>
                <td>
                  <div class="stepper">
                    <form method="post" action="{{ url_for('cart_update') }}" style="margin:0">
                      <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                      <input type="hidden" name="action" value="dec">
                      <button type="submit">−</button>
                    </form>
                    <span>{{ x.cart_qty }}</span>
                    <form method="post" action="{{ url_for('cart_update') }}" style="margin:0">
                      <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                      <input type="hidden" name="action" value="inc">
                      <button type="submit">+</button>
                    </form>
                  </div>
                </td>
                <td style="text-align:right;font-weight:700">₹{{ fmt(x.amount) }}</td>
                <td>
                  <form method="post" action="{{ url_for('cart_update') }}" style="margin:0">
                    <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                    <input type="hidden" name="action" value="remove">
                    <button class="btn sm danger" type="submit">Remove</button>
                  </form>
                </td>
              </tr>
            {% endfor %}
          </tbody>
        </table>
      {% else %}
        <div class="empty"><div class="big">🛒</div><h3>Your cart is empty</h3><p>Add waste lots from the marketplace.</p><a class="btn" href="{{ url_for('market_page') }}">Go to marketplace</a></div>
      {% endif %}
    </div>

    <div class="card">
      <h3>Order summary</h3>
      <div class="row between" style="margin-top:12px"><span class="meta">Lots</span><span>{{ lines|length }}</span></div>
      <div class="row between" style="font-size:1.25rem;margin:10px 0 18px"><b>Total</b><b class="price">₹{{ fmt(subtotal) }}</b></div>
      {% if lines %}
        <form method="post" action="{{ url_for('checkout') }}">
          <div class="field"><label>Delivery address</label><textarea name="address" rows="3" placeholder="Plot / street, city, PIN code" required></textarea></div>
          <div class="field"><label>Payment method</label>
            <div class="seg">
              <label><input type="radio" name="method" value="UPI" checked><span>UPI</span></label>
              <label><input type="radio" name="method" value="Card"><span>Card</span></label>
              <label><input type="radio" name="method" value="Net banking"><span>Net banking</span></label>
            </div>
          </div>
          <button class="btn warm block" type="submit">Pay ₹{{ fmt(subtotal) }} securely</button>
          <p class="meta" style="font-size:12px;text-align:center;margin-top:8px">🔒 Demo checkout: no real payment is taken.</p>
        </form>
      {% endif %}
    </div>
  </div>

{% elif page == 'orders' %}
  <h2>Your orders</h2>
  <p class="meta" style="font-size:15px">{{ my_orders|length }} orders · ₹{{ fmt(spent) }} total spend</p>
  <div style="display:grid;gap:14px;margin-top:14px">
    {% if my_orders %}
      {% for o in my_orders %}
        <div class="card">
          <div class="row between">
            <div><b>{{ o.id }}</b><div class="meta">{{ fmt_dt(o.date) }} · {{ o.method }} · Payment {{ o.payment_id }}</div></div>
            <span class="pill" style="--c:#15803d">✓ Paid ₹{{ fmt(o.total) }}</span>
          </div>
          <table class="table" style="margin-top:12px"><tbody>
            {% for i in o.items %}
              <tr><td>{{ cat_of(i.cat).i }} {{ i.item }}</td><td>{{ i.qty }} kg</td><td>₹{{ fmt(i.price) }}/kg</td><td style="text-align:right">₹{{ fmt(i.amount) }}</td></tr>
            {% endfor %}
          </tbody></table>
          <p class="meta" style="margin:10px 0 0">Deliver to: {{ o.address }}</p>
        </div>
      {% endfor %}
    {% else %}
      <div class="card empty"><div class="big">📦</div><h3>No orders yet</h3><a class="btn" href="{{ url_for('market_page') }}">Browse marketplace</a></div>
    {% endif %}
  </div>

{% elif page == 'sell' %}
  <h2>Sell waste</h2>
  <div class="g3" style="margin:14px 0 22px">
    <div class="card kpi"><span class="meta">Active lots</span><b>{{ active_lots }}</b></div>
    <div class="card kpi"><span class="meta">Kg sold</span><b>{{ kg_sold }}</b></div>
    <div class="card kpi"><span class="meta">Revenue</span><b>₹{{ fmt(revenue) }}</b></div>
  </div>

  <div class="two">
    <div class="card">
      <h3>New lot</h3>
      {% if pf %}
        <img src="{{ pf.img }}" alt="" style="width:96px;height:96px;object-fit:cover;border-radius:14px;margin:8px 0">
      {% endif %}
      <form method="post" action="{{ url_for('sell_photo') }}" enctype="multipart/form-data" class="row" style="margin:10px 0 14px">
        <input type="file" name="photo" accept="image/*" capture="environment" style="flex:1" required>
        <button class="btn alt sm" type="submit">Upload &amp; identify</button>
        <a class="btn alt sm" href="{{ url_for('scan_page') }}">Use scanner</a>
      </form>

      <form method="post" action="{{ url_for('sell_publish') }}">
        <div class="field"><label>Section</label>
          <select name="cat">{% for c in CATS %}<option {{ 'selected' if pf and pf.cat == c.n else '' }}>{{ c.n }}</option>{% endfor %}</select>
        </div>
        <div class="field"><label>Material name</label><input name="item" value="{{ pf.item if pf else '' }}" placeholder="e.g. Clean HDPE bottles" required></div>
        <div class="two" style="gap:12px">
          <div class="field"><label>Quantity (kg)</label><input name="qty" type="number" min="0.5" step="0.5" required></div>
          <div class="field"><label>Price per kg (₹)</label><input name="price" type="number" min="0" step="0.5" required></div>
        </div>
        <button class="btn block" type="submit">Publish lot</button>
      </form>
    </div>

    <div class="card">
      <h3>My lots</h3>
      {% if mine %}
        {% for l in mine %}
          <div class="row between" style="padding:10px 0;border-bottom:1px solid var(--bd)">
            <div><b>{{ l.item }}</b><div class="meta">{{ cat_of(l.cat).i }} {{ l.cat }} · {{ l.qty }} kg · ₹{{ fmt(l.price) }}/kg</div></div>
            <form method="post" action="{{ url_for('sell_delete', lot_id=l.id) }}" style="margin:0">
              <button class="btn sm danger" type="submit">Remove</button>
            </form>
          </div>
        {% endfor %}
      {% else %}
        <div class="empty">No lots yet. Publish your first one.</div>
      {% endif %}
    </div>
  </div>

  <div class="card" style="margin-top:18px">
    <h3>Sales</h3>
    {% if not sales %}
      <p class="meta">No sales yet. Sales appear here after buyers pay.</p>
    {% else %}
      <table class="table">
        <thead><tr><th>Item</th><th>Qty (kg)</th><th>Amount</th><th>Date</th></tr></thead>
        <tbody>
          {% for s in sales %}
            <tr><td>{{ s.item }}</td><td>{{ s.qty }}</td><td>₹{{ fmt(s.amount) }}</td><td>{{ fmt_date(s.date) }}</td></tr>
          {% endfor %}
        </tbody>
      </table>
    {% endif %}
  </div>

{% elif page == 'login' %}
  <div class="two" style="align-items:center;max-width:960px;margin:24px auto">
    <div>
      <h1 style="font-size:clamp(2rem,4.5vw,2.9rem)">Welcome to WasteLoop</h1>
      <p class="meta" style="font-size:16px">Suppliers photograph and list waste. Buyers purchase it in bulk by section. Choose your role when you sign up.</p>
      <div class="two" style="margin-top:20px;gap:14px">
        <div class="card kpi"><b>🧑‍🏭</b><span class="meta">Supplier: list and sell waste</span></div>
        <div class="card kpi"><b>🛒</b><span class="meta">Buyer: purchase by the kilogram</span></div>
      </div>
    </div>

    <div class="card">
      <div class="seg" style="margin-bottom:18px">
        <a href="{{ url_for('login_page', mode='login') }}" class="{{ 'on' if mode=='login' else '' }}">Log in</a>
        <a href="{{ url_for('login_page', mode='signup') }}" class="{{ 'on' if mode=='signup' else '' }}">Sign up</a>
      </div>

      <form method="post" action="{{ url_for('login_page') }}">
        <input type="hidden" name="mode" value="{{ mode }}">
        {% if mode == 'signup' %}
          <div class="field"><label>Full name</label><input name="name" autocomplete="name" required></div>
          <div class="field"><label>I am a</label>
            <div class="seg">
              <label><input type="radio" name="role" value="user" checked><span>Supplier</span></label>
              <label><input type="radio" name="role" value="buyer"><span>Buyer</span></label>
            </div>
          </div>
        {% endif %}
        <div class="field"><label>Email</label><input name="email" type="email" autocomplete="email" required></div>
        <div class="field"><label>Password (min 6 characters)</label><input name="password" type="password" minlength="6" required></div>
        <button class="btn block" type="submit">{{ 'Create account' if mode=='signup' else 'Log in' }}</button>
      </form>
    </div>
  </div>
{% endif %}

</section></main>

<div class="toasts">
  {% with messages = get_flashed_messages(with_categories=true) %}
    {% for cat, msg in messages %}
      <div class="toast {{ cat }}">{{ msg }}</div>
    {% endfor %}
  {% endwith %}
</div>
</body></html>
"""

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=True)