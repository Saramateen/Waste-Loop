import base64
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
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

# ---------------- Logging & Configuration ----------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wasteloop.frontend")

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
API_TIMEOUT = int(os.getenv("API_TIMEOUT", "65"))
IST = timezone(timedelta(hours=5, minutes=30))

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "wasteloop-frontend-secret")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = os.getenv("COOKIE_SAMESITE", "Lax")
app.config["SESSION_COOKIE_SECURE"] = os.getenv("COOKIE_SECURE", "false").lower() == "true"

http = requests.Session()

CATS = [
    {"n": "Plastic", "c": "#2563eb", "i": "🧴", "co2": 1.7},
    {"n": "Paper & Cardboard", "c": "#b45309", "i": "📦", "co2": 1.1},
    {"n": "Metal", "c": "#475569", "i": "🔩", "co2": 6.0},
    {"n": "Glass", "c": "#0d9488", "i": "🫙", "co2": 0.35},
    {"n": "E-Waste", "c": "#7c3aed", "i": "🔌", "co2": 8.5},
    {"n": "Organic", "c": "#15803d", "i": "🍂", "co2": 0.6},
    {"n": "Textile", "c": "#db2777", "i": "👕", "co2": 3.6},
    {"n": "Other", "c": "#334155", "i": "♻️", "co2": 0.8},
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
    "How can I reuse plastic bottles creatively?",
    "How do I compost kitchen waste at home?",
    "Explain how circular economy reduces CO₂",
]


# ---------------- Helpers & Security ----------------
def cat_of(name: str) -> dict:
    return CAT_MAP.get(name, CATS[-1])


def action_meta(action: str) -> dict:
    return ACTION_META.get(action, ACTION_META["Recycle"])


def fmt_inr(n: Optional[float]) -> str:
    val = round(float(n or 0), 2)
    neg = val < 0
    val = abs(val)
    if val == int(val):
        s = str(int(val))
        dec = ""
    else:
        s, dec = f"{val:.2f}".split(".")
        dec = "." + dec.rstrip("0")
    if len(s) <= 3:
        out = s + dec
    else:
        last3, rest, parts = s[-3:], s[:-3], []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        out = ",".join(reversed(parts)) + "," + last3 + dec
    return f"-{out}" if neg else out


def fmt_datetime(ms: Optional[int]) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=IST).strftime("%d %b %Y, %I:%M %p")


def fmt_date(ms: Optional[int]) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=IST).strftime("%d/%m/%Y")


def guest_id() -> str:
    if "guest_chat_id" not in session:
        session["guest_chat_id"] = secrets.token_hex(8)
    return session["guest_chat_id"]


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        expected = session.get("csrf_token", "")
        sent = request.form.get("csrf_token", "")
        if not expected or not sent or not hmac.compare_digest(expected, sent):
            flash("Session expired or invalid form submission. Please try again.", "warn")
            return redirect(request.referrer or url_for("home"))


@app.errorhandler(413)
def handle_too_large(_err):
    flash("Image is too large. Please upload a photo under 10 MB.", "warn")
    return redirect(request.referrer or url_for("home"))


# ---------------- Backend API Client ----------------
def api_call(
    method: str,
    path: str,
    payload: Optional[dict] = None,
    params: Optional[dict] = None,
) -> tuple[Optional[dict], Optional[str], int]:
    headers = {}
    token = session.get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = http.request(
            method,
            f"{BACKEND_URL}{path}",
            json=payload,
            params=params,
            headers=headers,
            timeout=API_TIMEOUT,
        )
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}
        if resp.ok:
            return data, None, resp.status_code
        detail = data.get("detail") if isinstance(data, dict) else None
        return None, detail or f"Request failed ({resp.status_code}). Please try again.", resp.status_code
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
        logger.warning("Backend unreachable on %s %s: %s", method, path, exc)
        return None, "Service is waking up or temporarily unavailable. Please retry in a few seconds.", 503
    except Exception as exc:
        logger.exception("Unexpected API error on %s %s", method, path)
        return None, f"Unexpected error: {exc}", 500


def api(
    method: str,
    path: str,
    payload: Optional[dict] = None,
    params: Optional[dict] = None,
) -> tuple[Optional[dict], Optional[str]]:
    data, err, _ = api_call(method, path, payload=payload, params=params)
    return data, err


def fetch_session_user() -> tuple[Optional[dict], int]:
    if not session.get("token"):
        return None, 0
    data, err, status = api_call("GET", "/api/auth/me")
    if err or not data:
        if status == 401:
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
        csrf_token=get_csrf_token,
        **ctx,
    )


# ---------------- Routes ----------------
@app.route("/health", methods=["GET", "HEAD"])
def health():
    return {"status": "ok"}, 200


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
            _, err = api(
                "PUT",
                f"/api/scan/{sid}",
                {"cat": request.form.get("cat", "Other"), "item": request.form.get("item", "")},
            )
            if err:
                flash(err, "warn")
                return redirect(url_for("scan_page"))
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
        res, err, status = api_call("GET", f"/api/scan/{sid}")
        if res and not err:
            scan = res["scan"]
        elif status == 404:
            session.pop("scan_id", None)
        elif err:
            flash(err, "warn")
    return render_page("scan", scan=scan)


@app.route("/chat", methods=["GET", "POST"])
def chat_page():
    gid = guest_id()
    if request.method == "POST":
        if request.form.get("action") == "clear":
            _, err = api("DELETE", "/api/chat", params={"guest_id": gid})
            flash(err or "Chat history cleared.", "warn" if err else "ok")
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
        return render_page("impact", stats=empty, ai_insight="Live environmental impact is temporarily unavailable.")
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
        sres, _, status = api_call("GET", f"/api/scan/{sid}")
        if sres:
            pf = sres["scan"]
        elif status == 404:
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
    flash(err or "Lot removed.", "warn" if err else "ok")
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
        flash(f"Welcome, {user['name'].split()[0]}!", "ok")
        return redirect(url_for("market_page" if user["role"] == "buyer" else "sell_page"))

    return render_page("login", mode=mode)


@app.route("/logout", methods=["POST"])
def logout():
    api("POST", "/api/auth/logout")
    session.clear()
    flash("Logged out.", "ok")
    return redirect(url_for("home"))


# ---------------- Glassmorphic WasteLoop HTML/CSS/JS Template ----------------
TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#5FC52E">
<title>WasteLoop – AI Waste-to-Resource Marketplace</title>
<script>
(function(){
  try {
    var saved = localStorage.getItem("wl-theme");
    if (saved === "dark" || saved === "light") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  } catch (e) {}
})();
</script>
<style>
:root{
  --grad: linear-gradient(90deg, #6EEE87, #5FC52E);
  --p: #0a6831;
  --p2: #043318;
  --acc: #f59e0b;
  --red: #dc2626;
  --card: rgba(255, 255, 255, 0.64);
  --card-hover: rgba(255, 255, 255, 0.76);
  --nav-bg: rgba(255, 255, 255, 0.56);
  --tx: #031d0e;
  --mut: #254a34;
  --on-bg: #031d0e;
  --on-bg-mut: #063519;
  --bd: rgba(4, 51, 24, 0.16);
  --glass-bd: rgba(255, 255, 255, 0.58);
  --glass-sheen: inset 0 1px 0 rgba(255, 255, 255, 0.78), inset 0 -1px 0 rgba(4, 51, 24, 0.05);
  --input-bg: rgba(255, 255, 255, 0.76);
  --btn-bg: #043318;
  --btn-tx: #ffffff;
  --btn-hover: #074f26;
  --chip-bg: rgba(255, 255, 255, 0.60);
  --chip-tx: #031d0e;
  --sh: 0 8px 28px -10px rgba(4, 35, 17, 0.20), 0 2px 6px -2px rgba(4, 35, 17, 0.08);
  --sh-hover: 0 16px 38px -12px rgba(4, 35, 17, 0.28), 0 4px 12px -4px rgba(4, 35, 17, 0.12);
  --r: 22px;
}
html[data-theme="dark"]{
  --p: #6EEE87;
  --p2: #5FC52E;
  --card: rgba(6, 22, 13, 0.58);
  --card-hover: rgba(8, 30, 18, 0.70);
  --nav-bg: rgba(5, 19, 11, 0.62);
  --tx: #ecfdf5;
  --mut: #a3cbb2;
  --on-bg: #f0fdf4;
  --on-bg-mut: #bbf7d0;
  --bd: rgba(110, 238, 135, 0.20);
  --glass-bd: rgba(110, 238, 135, 0.26);
  --glass-sheen: inset 0 1px 0 rgba(255, 255, 255, 0.16), inset 0 -1px 0 rgba(0, 0, 0, 0.25);
  --input-bg: rgba(4, 15, 9, 0.72);
  --btn-bg: linear-gradient(90deg, #6EEE87, #5FC52E);
  --btn-tx: #031d0e;
  --btn-hover: linear-gradient(90deg, #86f49b, #6cd13a);
  --chip-bg: rgba(6, 22, 13, 0.56);
  --chip-tx: #ecfdf5;
  --sh: 0 12px 34px -12px rgba(0, 0, 0, 0.58);
  --sh-hover: 0 18px 44px -12px rgba(0, 0, 0, 0.72);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;
  font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  background: linear-gradient(90deg, #6EEE87, #5FC52E);
  background-attachment: fixed;
  color:var(--tx);
  min-height:100vh;
  display:flex;
  flex-direction:column;
  -webkit-font-smoothing:antialiased;
}
/* Subtle specular light orbs so glass panels refract smoothly */
body::after{
  content:"";
  position:fixed;
  inset:0;
  z-index:0;
  pointer-events:none;
  background:
    radial-gradient(620px circle at 12% 14%, rgba(255, 255, 255, 0.28), transparent 62%),
    radial-gradient(540px circle at 88% 82%, rgba(255, 255, 255, 0.18), transparent 60%);
}
html[data-theme="dark"] body::before{
  content:"";
  position:fixed;
  inset:0;
  z-index:0;
  pointer-events:none;
  background:
    radial-gradient(680px circle at 16% 12%, rgba(110, 238, 135, 0.16), transparent 52%),
    radial-gradient(600px circle at 86% 84%, rgba(95, 197, 46, 0.14), transparent 54%),
    rgba(3, 16, 9, 0.80);
}
html[data-theme="dark"] body::after{display:none}
a{color:inherit;text-decoration:none}
h1,h2,h3{line-height:1.2;margin:0 0 .45rem;letter-spacing:-.02em}
h1{font-size:clamp(2rem,5vw,3.25rem);letter-spacing:-.035em}
h2{font-size:clamp(1.35rem,2.6vw,1.7rem)}
h3{font-size:1.06rem}
.meta{color:var(--mut);font-size:13.5px}
.on-bg{color:var(--on-bg)}
.on-bg-mut{color:var(--on-bg-mut);font-size:15px;font-weight:500;margin:0}
.page-head{margin-bottom:20px}
.page-head h2{color:var(--on-bg)}
.sec-title{color:var(--on-bg);margin:0 0 14px;font-size:1.35rem}

/* Frosted Glass Navbar */
.nav{
  position:sticky;top:0;z-index:30;
  display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;
  padding:11px clamp(14px,4vw,40px);
  background:var(--nav-bg);
  backdrop-filter:blur(22px) saturate(185%);
  -webkit-backdrop-filter:blur(22px) saturate(185%);
  border-bottom:1px solid var(--glass-bd);
  box-shadow:0 6px 26px -14px rgba(4, 35, 17, 0.28), var(--glass-sheen);
}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:18.5px;letter-spacing:-.02em}
.logo{
  display:grid;place-items:center;width:36px;height:36px;border-radius:12px;
  background:var(--grad);color:#031d0e;font-size:19px;font-weight:900;
  box-shadow:0 6px 16px -6px rgba(4, 51, 24, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.65);
  border:1px solid rgba(4, 51, 24, 0.14);
}
.links{display:flex;gap:5px;flex-wrap:wrap;align-items:center}
.links a{
  padding:7px 12px;border-radius:11px;color:var(--mut);font-weight:700;
  position:relative;transition:background .16s,color .16s,transform .15s;
}
.links a:hover{background:rgba(255, 255, 255, 0.42);color:var(--tx)}
html[data-theme="dark"] .links a:hover{background:rgba(110, 238, 135, 0.14)}
.links a.on{
  color:#031d0e;
  background:var(--grad);
  box-shadow:0 6px 14px -8px rgba(4, 51, 24, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.55);
}
.count{
  position:absolute;top:-3px;right:-3px;
  background:#043318;color:#6EEE87;
  font-size:11px;font-weight:800;border-radius:99px;padding:1px 6px;min-width:18px;text-align:center;
  border:1.5px solid #6EEE87;
}
.user-badge{
  display:inline-flex;align-items:center;gap:6px;
  padding:5px 11px;border-radius:99px;font-size:12.5px;font-weight:700;
  background:var(--input-bg);color:var(--tx);border:1px solid var(--glass-bd);
  backdrop-filter:blur(10px);
}

/* Theme Toggle Switch */
.theme-btn{
  display:inline-flex;align-items:center;gap:6px;
  padding:6px 12px;border-radius:99px;border:1px solid var(--glass-bd);
  background:var(--input-bg);color:var(--tx);font:inherit;font-size:12.5px;font-weight:700;
  cursor:pointer;backdrop-filter:blur(10px);
  box-shadow:var(--glass-sheen);
  transition:transform .16s,border-color .16s,background .16s;
}
.theme-btn:hover{transform:translateY(-1px);border-color:var(--p)}

/* Layout */
main{
  position:relative;z-index:1;
  width:100%;max-width:1180px;margin:0 auto;
  padding:clamp(18px,3vw,34px) clamp(14px,3vw,28px) 44px;
  flex:1;
}
.page{animation:rise .32s cubic-bezier(.2,.7,.2,1) both}
@keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}

/* Tactile Glass Cards */
.card{
  background:var(--card);
  backdrop-filter:blur(22px) saturate(180%);
  -webkit-backdrop-filter:blur(22px) saturate(180%);
  border:1px solid var(--glass-bd);
  border-radius:var(--r);
  padding:clamp(16px,2.4vw,24px);
  box-shadow:var(--sh), var(--glass-sheen);
}
.hero{
  position:relative;overflow:hidden;border-radius:28px;
  padding:clamp(26px,5.5vw,58px);
  background:
    radial-gradient(circle at 86% 14%, rgba(110, 238, 135, 0.30), transparent 45%),
    radial-gradient(circle at 12% 90%, rgba(95, 197, 46, 0.24), transparent 48%),
    linear-gradient(135deg, rgba(4, 28, 14, 0.84), rgba(6, 56, 29, 0.78));
  backdrop-filter:blur(22px) saturate(170%);
  -webkit-backdrop-filter:blur(22px) saturate(170%);
  border:1px solid rgba(110, 238, 135, 0.38);
  color:#f0fdf4;
  display:grid;gap:24px;grid-template-columns:1.35fr 1fr;align-items:center;
  box-shadow:0 24px 52px -24px rgba(4, 30, 15, 0.56), inset 0 1px 0 rgba(255, 255, 255, 0.18);
}
.hero p{color:rgba(240, 253, 244, 0.92);max-width:52ch;font-size:1.04rem;margin:0}
.hero .btn.alt{color:#f0fdf4;border-color:rgba(110, 238, 135, 0.65);background:rgba(110, 238, 135, 0.10);backdrop-filter:blur(10px)}
.hero .btn.alt:hover{background:rgba(110, 238, 135, 0.20)}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.stat{
  background:rgba(255, 255, 255, 0.10);
  border:1px solid rgba(110, 238, 135, 0.26);
  border-radius:17px;padding:16px;
  backdrop-filter:blur(14px);
  box-shadow:inset 0 1px 0 rgba(255, 255, 255, 0.18);
}
.stat b{display:block;font-size:1.75rem;color:#6EEE87;letter-spacing:-.02em}
.stat span{font-size:13px;color:rgba(240, 253, 244, 0.88)}

.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:15px}
.g4{display:grid;grid-template-columns:repeat(4,1fr);gap:15px}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(235px,1fr))}
.two{display:grid;gap:18px;grid-template-columns:1fr 1fr;align-items:start}
@media(max-width:860px){.hero,.two,.g3,.g4{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}}

.tile{
  display:block;width:100%;text-align:left;cursor:pointer;
  background:var(--card);color:var(--tx);font:inherit;
  border:1px solid var(--glass-bd);border-radius:var(--r);padding:18px;
  backdrop-filter:blur(20px) saturate(175%);
  -webkit-backdrop-filter:blur(20px) saturate(175%);
  box-shadow:var(--sh), var(--glass-sheen);
  transition:transform .18s,border-color .18s,box-shadow .18s,background .18s;
}
.tile:hover{transform:translateY(-4px);background:var(--card-hover);border-color:var(--c, var(--p));box-shadow:var(--sh-hover), var(--glass-sheen)}
.step{transition:transform .18s,box-shadow .18s,background .18s}
.step:hover{transform:translateY(-3px);background:var(--card-hover);box-shadow:var(--sh-hover), var(--glass-sheen)}
.step .n{
  width:38px;height:38px;border-radius:12px;display:grid;place-items:center;
  background:var(--grad);color:#031d0e;font-weight:900;margin-bottom:10px;
  box-shadow:inset 0 1px 0 rgba(255, 255, 255, 0.6);
}

/* Buttons */
.btn{
  display:inline-flex;align-items:center;justify-content:center;gap:8px;
  padding:11px 18px;border-radius:12px;border:1.5px solid transparent;
  background:var(--btn-bg);color:var(--btn-tx);
  font:inherit;font-weight:700;cursor:pointer;
  transition:transform .15s,box-shadow .15s,opacity .15s,background .15s;
  box-shadow:0 10px 22px -12px rgba(4, 35, 17, 0.55);
}
.btn:hover:not(:disabled){transform:translateY(-1px);background:var(--btn-hover)}
.btn:disabled{opacity:.55;cursor:not-allowed;box-shadow:none;transform:none}
.btn.alt{background:rgba(255, 255, 255, 0.28);color:var(--tx);border-color:var(--glass-bd);box-shadow:none;backdrop-filter:blur(10px)}
html[data-theme="dark"] .btn.alt{background:rgba(255, 255, 255, 0.06)}
.btn.alt:hover:not(:disabled){background:rgba(255, 255, 255, 0.50);border-color:var(--p)}
html[data-theme="dark"] .btn.alt:hover:not(:disabled){background:rgba(110, 238, 135, 0.16)}
.btn.grad{
  background:var(--grad);color:#031d0e;
  box-shadow:0 10px 24px -10px rgba(95, 197, 46, 0.65), inset 0 1px 0 rgba(255, 255, 255, 0.55);
}
.btn.grad:hover:not(:disabled){filter:brightness(1.04);background:var(--grad)}
.btn.warm{
  background:var(--acc);color:#1c1300;
  box-shadow:0 10px 20px -12px rgba(245, 158, 11, 0.7);
}
.btn.warm:hover:not(:disabled){background:#fbbf24}
.btn.danger{
  background:rgba(220, 38, 38, 0.08);color:var(--red);
  border-color:color-mix(in srgb,var(--red) 45%,transparent);box-shadow:none;
}
.btn.danger:hover:not(:disabled){background:color-mix(in srgb,var(--red) 16%,transparent)}
.btn.sm{padding:7px 12px;font-size:13px;border-radius:10px}
.btn.block{width:100%}

/* Inputs */
.field{display:grid;gap:6px;margin-bottom:13px}
.field label{font-size:13px;font-weight:700;color:var(--mut)}
input,select,textarea{
  font:inherit;color:var(--tx);background:var(--input-bg);
  border:1.5px solid var(--bd);border-radius:12px;padding:10px 13px;width:100%;
  outline:none;backdrop-filter:blur(8px);
  transition:border-color .15s,box-shadow .15s,background .15s;
}
input:focus,select:focus,textarea:focus{
  border-color:var(--p);
  box-shadow:0 0 0 4px rgba(95, 197, 46, 0.28);
}
.pw-wrap{position:relative;display:flex;align-items:center}
.pw-wrap input{padding-right:64px}
.pw-toggle{
  position:absolute;right:8px;border:0;background:transparent;color:var(--mut);
  font:inherit;font-size:12.5px;font-weight:700;cursor:pointer;padding:4px 8px;border-radius:8px;
}
.pw-toggle:hover{color:var(--tx);background:rgba(4, 51, 24, 0.08)}

.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.between{justify-content:space-between}

/* Segmented Controls */
.seg{display:flex;background:var(--input-bg);border:1px solid var(--glass-bd);border-radius:13px;padding:4px;gap:4px;backdrop-filter:blur(10px)}
.seg a,.seg label{flex:1;text-align:center;border-radius:9px;font-weight:700;color:var(--mut);cursor:pointer;display:block}
.seg a{padding:8px 14px;transition:background .16s,color .16s}
.seg a.on{background:var(--grad);color:#031d0e;box-shadow:0 4px 10px -4px rgba(4, 51, 24, 0.35)}
.seg input[type=radio]{display:none}
.seg input[type=radio]+span{display:block;padding:8px 14px;border-radius:9px;font-weight:700;color:var(--mut);transition:background .16s,color .16s}
.seg input[type=radio]:checked+span{background:var(--grad);color:#031d0e;box-shadow:0 4px 10px -4px rgba(4, 51, 24, 0.35)}

/* Glass Chips & Pills */
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{
  border:1px solid var(--glass-bd);background:var(--chip-bg);color:var(--chip-tx);
  padding:8px 14px;border-radius:99px;font:inherit;font-size:13.5px;font-weight:700;
  cursor:pointer;display:inline-flex;align-items:center;gap:6px;
  backdrop-filter:blur(16px) saturate(160%);
  -webkit-backdrop-filter:blur(16px) saturate(160%);
  box-shadow:var(--glass-sheen);
  transition:transform .15s,background .15s,border-color .15s;
}
.chip:hover{transform:translateY(-1px);background:var(--card-hover);border-color:var(--p2)}
.chip.on{background:#043318;border-color:#043318;color:#6EEE87;box-shadow:0 6px 16px -6px rgba(4, 35, 17, 0.5)}
html[data-theme="dark"] .chip.on{background:var(--grad);border-color:transparent;color:#031d0e}

.pill{
  display:inline-flex;align-items:center;gap:6px;
  font-size:12px;font-weight:700;padding:4px 10px;border-radius:99px;
  background:color-mix(in srgb,var(--c,var(--p)) 16%,transparent);
  color:var(--c,var(--p));
}
.pill.sold{background:rgba(220, 38, 38, 0.14);color:var(--red)}

/* Listings & Media */
.lst{display:flex;flex-direction:column;transition:transform .2s,box-shadow .2s,background .2s}
.lst:hover{transform:translateY(-4px);background:var(--card-hover);box-shadow:var(--sh-hover), var(--glass-sheen)}
.cover{width:100%;height:158px;object-fit:cover;border-radius:14px;background:var(--input-bg);margin-bottom:12px;border:1px solid var(--glass-bd)}
.thumb{width:46px;height:46px;object-fit:cover;border-radius:10px;border:1px solid var(--glass-bd);flex-shrink:0}
.price{font-size:1.32rem;font-weight:800;color:var(--p)}
.stepper{display:inline-flex;align-items:center;border:1.5px solid var(--bd);border-radius:12px;overflow:hidden;background:var(--input-bg)}
.stepper button{border:0;background:transparent;width:34px;height:36px;font-size:18px;font-weight:700;cursor:pointer;color:var(--tx)}
.stepper button:hover{background:rgba(95, 197, 46, 0.22)}
.stepper span{width:54px;text-align:center;font-weight:700;font-size:14px}

.kpi{padding:18px}
.kpi b{display:block;font-size:1.55rem;margin-top:4px;letter-spacing:-.02em}
.empty{text-align:center;padding:34px 16px;color:var(--mut)}
.empty .big{font-size:44px;margin-bottom:6px}

/* Scanner Dropzone */
.cam{
  position:relative;aspect-ratio:4/3;border-radius:16px;overflow:hidden;
  background:rgba(4, 24, 12, 0.88);display:grid;place-items:center;border:1px solid var(--glass-bd);
}
.cam img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.cam .ph{color:#bbf7d0;text-align:center;padding:24px;position:relative}
.cam .ph .big{font-size:48px}
.dropzone{
  border:2px dashed color-mix(in srgb,var(--p) 45%,transparent);
  border-radius:14px;padding:12px;background:var(--input-bg);margin-bottom:12px;
  backdrop-filter:blur(10px);
  transition:border-color .15s,background .15s;
}
.dropzone:hover{border-color:var(--p)}
.conf{height:9px;border-radius:99px;background:var(--bd);overflow:hidden;margin:8px 0 4px}
.conf div{height:100%;background:var(--grad);border-radius:99px}

.tip{
  background:color-mix(in srgb,var(--acc) 15%,transparent);
  border-left:3.5px solid var(--acc);
  padding:11px 14px;border-radius:12px;font-size:14px;margin:14px 0;
  backdrop-filter:blur(8px);
}
.disposal-box{
  background:color-mix(in srgb,var(--c,var(--p)) 10%,transparent);
  border:1.5px solid color-mix(in srgb,var(--c,var(--p)) 34%,transparent);
  border-radius:15px;padding:14px 16px;margin:14px 0;
  backdrop-filter:blur(8px);
}
.disposal-box ol{margin:8px 0 0 18px;padding:0;font-size:14px}
.disposal-box li{margin-bottom:4px}

/* Chat */
.chat-wrap{
  display:flex;flex-direction:column;gap:12px;
  max-height:470px;overflow-y:auto;padding:6px 4px;margin-bottom:16px;
}
.msg{max-width:84%;padding:12px 16px;border-radius:17px;font-size:14.5px;white-space:pre-wrap;line-height:1.55;word-wrap:break-word}
.msg.user{align-self:flex-end;background:#043318;color:#f0fdf4;border-bottom-right-radius:4px;box-shadow:0 8px 20px -10px rgba(4, 35, 17, 0.55)}
html[data-theme="dark"] .msg.user{background:var(--grad);color:#031d0e}
.msg.assistant{
  align-self:flex-start;background:var(--input-bg);
  border:1px solid var(--glass-bd);color:var(--tx);border-bottom-left-radius:4px;
  backdrop-filter:blur(12px);
}
.msg-time{display:block;font-size:11px;opacity:.72;margin-top:6px;text-align:right}

/* Bars & Tables */
.bar-track{height:10px;border-radius:99px;background:var(--bd);overflow:hidden;margin-top:6px}
.bar-fill{height:100%;border-radius:99px;background:var(--c,var(--p))}
.table-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
.table{width:100%;border-collapse:collapse;min-width:480px}
.table th,.table td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--bd);font-size:14px;vertical-align:middle}
.table th{color:var(--mut);font-size:11.5px;font-weight:800;text-transform:uppercase;letter-spacing:.06em}
.table tr:last-child td{border-bottom:0}

/* Frosted Search Bar */
.search-box{
  display:flex;gap:8px;align-items:center;
  background:var(--card);padding:6px;border-radius:15px;
  border:1px solid var(--glass-bd);
  backdrop-filter:blur(20px) saturate(175%);
  box-shadow:var(--sh), var(--glass-sheen);
  max-width:380px;width:100%;
}
.search-box input{border:0;background:transparent;padding:7px 10px;box-shadow:none;backdrop-filter:none}
.search-box input:focus{box-shadow:none}

/* Frosted Footer */
.foot{
  position:relative;z-index:1;
  text-align:center;padding:16px 20px;font-size:13px;font-weight:600;
  color:var(--on-bg-mut);
  background:rgba(255, 255, 255, 0.30);
  border-top:1px solid rgba(255, 255, 255, 0.45);
  backdrop-filter:blur(16px) saturate(160%);
}
html[data-theme="dark"] .foot{
  background:rgba(4, 18, 10, 0.60);
  border-top:1px solid rgba(110, 238, 135, 0.18);
}

/* Frosted Toasts */
.toasts{position:fixed;right:16px;bottom:16px;display:grid;gap:8px;z-index:60;pointer-events:none}
.toast{
  pointer-events:auto;display:flex;align-items:center;justify-content:space-between;gap:12px;
  background:rgba(4, 30, 15, 0.88);color:#f0fdf4;padding:12px 15px;border-radius:14px;
  backdrop-filter:blur(16px);
  border:1px solid rgba(110, 238, 135, 0.38);
  box-shadow:0 16px 36px -10px rgba(0, 0, 0, 0.5);
  max-width:360px;font-size:14px;font-weight:600;
  animation:toastIn .28s ease both;
}
.toast.ok{background:rgba(4, 51, 24, 0.90);border-color:#6EEE87}
.toast.warn{background:rgba(120, 53, 15, 0.92);border-color:#fbbf24}
.toast-x{border:0;background:transparent;color:inherit;font-size:17px;line-height:1;cursor:pointer;opacity:.8;padding:0 2px}
.toast-x:hover{opacity:1}
@keyframes toastIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}

/* Spinner */
.spin{
  width:15px;height:15px;border-radius:50%;
  border:2px solid currentColor;border-top-color:transparent;
  display:inline-block;animation:rot .65s linear infinite;
}
@keyframes rot{to{transform:rotate(360deg)}}

@media(max-width:640px){
  .links a{padding:6px 9px;font-size:13px}
  .stats{grid-template-columns:1fr}
  .g3,.g4{grid-template-columns:1fr}
  .user-badge{display:none}
  .msg{max-width:92%}
}
</style>
</head>
<body>

<nav class="nav">
  <a class="brand" href="{{ url_for('home') }}"><span class="logo">♻</span>WasteLoop</a>
  <div class="links">
    <a href="{{ url_for('home') }}" class="{{ 'on' if page=='home' else '' }}">Home</a>
    <a href="{{ url_for('scan_page') }}" class="{{ 'on' if page=='scan' else '' }}">Scan waste</a>
    <a href="{{ url_for('market_page') }}" class="{{ 'on' if page=='market' else '' }}">Marketplace</a>
    <a href="{{ url_for('chat_page') }}" class="{{ 'on' if page=='chat' else '' }}">AI Assistant</a>
    <a href="{{ url_for('impact_page') }}" class="{{ 'on' if page=='impact' else '' }}">Impact</a>
    {% if me and me.role == 'user' %}
      <a href="{{ url_for('sell_page') }}" class="{{ 'on' if page=='sell' else '' }}">Sell</a>
    {% endif %}
    {% if me and me.role == 'buyer' %}
      <a href="{{ url_for('cart_page') }}" class="{{ 'on' if page=='cart' else '' }}">Cart<span class="count">{{ cart_count }}</span></a>
      <a href="{{ url_for('orders_page') }}" class="{{ 'on' if page=='orders' else '' }}">Orders</a>
    {% endif %}
    <button type="button" class="theme-btn" id="themeToggle" aria-label="Toggle color theme" title="Switch Light / Dark Glass">
      <span id="themeIcon">🌙</span><span id="themeLabel">Dark</span>
    </button>
    {% if me %}
      <span class="user-badge">{{ me.name.split()[0] }} · {{ 'Supplier' if me.role == 'user' else 'Buyer' }}</span>
      <form method="post" action="{{ url_for('logout') }}" style="margin:0">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <button class="btn sm alt" type="submit">Log out</button>
      </form>
    {% else %}
      <a href="{{ url_for('login_page') }}" class="{{ 'on' if page=='login' else '' }}">Log in</a>
    {% endif %}
  </div>
</nav>

<main><section class="page">

{% if page == 'home' %}
  <section class="hero">
    <div>
      <span class="pill" style="--c:#6EEE87;background:rgba(110, 238, 135, 0.18)">✨ AI-powered recycling marketplace</span>
      <h1 style="margin:16px 0 14px">Snap waste.<br>Get it identified.<br>Trade it in bulk.</h1>
      <p>Photograph any waste material. Our AI identifies it, tells you whether to recycle, reuse, compost, sell, donate, or dispose safely, and tracks your real-world CO₂ impact.</p>
      <div class="row" style="margin-top:24px">
        <a class="btn grad" href="{{ url_for('scan_page') }}">📸 Scan waste now</a>
        <a class="btn alt" href="{{ url_for('chat_page') }}">💬 Ask AI Assistant</a>
        <a class="btn alt" href="{{ url_for('impact_page') }}">🌍 Impact Tracker</a>
      </div>
    </div>
    <div class="stats">
      <div class="stat"><b>{{ live_count }}</b><span>Live lots</span></div>
      <div class="stat"><b>{{ orders_count }}</b><span>Orders placed</span></div>
      <div class="stat"><b>{{ fmt(impact.total_kg) }} kg</b><span>Waste diverted</span></div>
      <div class="stat"><b>{{ fmt(impact.total_co2) }} kg</b><span>CO₂ avoided</span></div>
    </div>
  </section>

  <div class="g3" style="margin:22px 0 30px">
    <a class="card step" href="{{ url_for('scan_page') }}">
      <div class="n">1</div>
      <h3>📸 Smart Disposal Assistant</h3>
      <p class="meta" style="font-size:14px;margin:0">Snap a photo and get exact guidance: recycle, reuse, compost, sell, donate, or dispose safely.</p>
    </a>
    <a class="card step" href="{{ url_for('chat_page') }}">
      <div class="n">2</div>
      <h3>💬 Open AI Assistant</h3>
      <p class="meta" style="font-size:14px;margin:0">Ask any question with no topic limits — recycling, sustainability, coding, studies, or everyday advice.</p>
    </a>
    <a class="card step" href="{{ url_for('impact_page') }}">
      <div class="n">3</div>
      <h3>🌍 Environmental Impact</h3>
      <p class="meta" style="font-size:14px;margin:0">Track landfill diversion, materials recycled, and estimated CO₂ emissions avoided in real time.</p>
    </a>
  </div>

  <h2 class="sec-title">Browse by section</h2>
  <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(195px,1fr))">
    {% for c in CATS %}
      <a class="tile" href="{{ url_for('market_page', cat=c.n) }}" style="--c:{{ c.c }}">
        <div style="font-size:30px">{{ c.i }}</div>
        <h3 style="margin:10px 0 6px">{{ c.n }}</h3>
        <span class="pill" style="--c:{{ c.c }}">{{ cat_counts[c.n] }} {{ 'lot' if cat_counts[c.n] == 1 else 'lots' }}</span>
      </a>
    {% endfor %}
  </div>

{% elif page == 'scan' %}
  <div class="page-head">
    <h2>Scan &amp; Smart Disposal Assistant</h2>
    <p class="on-bg-mut">Capture or upload a photo. AI classifies the material and recommends whether to recycle, reuse, compost, sell, donate, or dispose safely.</p>
  </div>
  <div class="two">
    <div class="card">
      <div class="cam">
        {% if scan %}
          <img id="scanPreview" src="{{ scan.img }}" alt="Captured waste">
        {% else %}
          <img id="scanPreview" src="" alt="Preview" style="display:none">
          <div class="ph" id="scanPlaceholder"><div class="big">📷</div><p>Captured or uploaded photo appears here.</p></div>
        {% endif %}
      </div>
      <form method="post" enctype="multipart/form-data" style="margin-top:14px" data-loading="Analyzing with AI…">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <input type="hidden" name="action" value="upload">
        <div class="dropzone">
          <div class="field" style="margin:0">
            <label>Camera / Photo (JPG or PNG, max 10 MB)</label>
            <input type="file" name="photo" accept="image/*" capture="environment" data-preview="scanPreview" data-placeholder="scanPlaceholder" required>
          </div>
        </div>
        <button class="btn grad block" type="submit">📸 Identify &amp; get disposal plan</button>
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
            <span class="meta" style="font-weight:800;text-transform:uppercase;letter-spacing:.05em">Smart Disposal Assistant</span>
            <span class="pill" style="--c:{{ am.c }}">{{ am.i }} Recommended: {{ scan.action }}</span>
          </div>
          <p style="margin:8px 0 6px;font-weight:600">{{ scan.reason }}</p>
          <ol>
            {% for step in scan.steps %}<li>{{ step }}</li>{% endfor %}
          </ol>
        </div>

        <div class="tip">🔁 <b>Reuse idea:</b> {{ scan.reuse_idea }}</div>

        <form method="post">
          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
          <div class="two" style="gap:12px;margin-top:12px">
            <div class="field" style="margin:0"><label>Section</label>
              <select name="cat">{% for x in CATS %}<option {{ 'selected' if x.n == c.n else '' }}>{{ x.n }}</option>{% endfor %}</select>
            </div>
            <div class="field" style="margin:0"><label>Material name</label><input name="item" value="{{ scan.item }}" maxlength="60"></div>
          </div>
          <input type="hidden" name="disp_action" value="{{ scan.action }}">
          <div class="row" style="margin-top:14px">
            <button class="btn" type="submit" name="action" value="to_sell">List this for sale</button>
            <button class="btn alt sm" type="submit" name="action" value="refresh_advice">Update advice for section</button>
            <button class="btn alt sm" type="submit" name="action" value="reset">Scan another</button>
          </div>
          <div class="row" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--bd)">
            <span class="meta">Not selling? Log it to Impact Tracker:</span>
            <input type="number" name="log_qty" value="1" min="0.1" max="100000" step="0.1" style="width:88px;padding:7px 10px">
            <span class="meta">kg</span>
            <button class="btn warm sm" type="submit" name="action" value="log_impact">🌍 Log {{ scan.action }}</button>
          </div>
        </form>
      {% endif %}
    </div>
  </div>

{% elif page == 'chat' %}
  <div class="row between page-head">
    <div>
      <h2>💬 AI Assistant</h2>
      <p class="on-bg-mut">Ask anything — waste &amp; recycling, coding, studies, or any general question.</p>
    </div>
    <div class="row">
      <span class="chip" style="cursor:default">
        {{ '✨ Gemini AI Connected' if ai_enabled else '⚠️ AI Key Not Configured' }}
      </span>
      {% if messages %}
        <form method="post" style="margin:0">
          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
          <button class="chip" type="submit" name="action" value="clear">Clear chat</button>
        </form>
      {% endif %}
    </div>
  </div>

  <div class="card">
    <div class="chips" style="margin-bottom:16px">
      {% for q in CHAT_STARTERS %}
        <form method="post" style="margin:0" data-loading="Asking…">
          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
          <input type="hidden" name="message" value="{{ q }}">
          <button class="chip" type="submit">{{ q }}</button>
        </form>
      {% endfor %}
    </div>

    <div class="chat-wrap" id="chatWrap">
      {% if not messages %}
        <div class="empty">
          <div class="big">🤖</div>
          <h3>Ask me anything</h3>
          <p>Tap a quick prompt above or type any question below — no topic limits.</p>
        </div>
      {% else %}
        {% for m in messages %}
          <div class="msg {{ m.role }}">{{ m.content }}{% if m.created %}<span class="msg-time">{{ fmt_dt(m.created) }}</span>{% endif %}</div>
        {% endfor %}
      {% endif %}
    </div>

    <form method="post" class="row" data-loading="Thinking…">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      <input name="message" maxlength="4000" placeholder="Ask anything..." style="flex:1" required>
      <button class="btn" type="submit">Send</button>
    </form>
  </div>

{% elif page == 'impact' %}
  <div class="page-head">
    <h2>🌍 AI Environmental Impact Tracker</h2>
    <p class="on-bg-mut">Live calculation of landfill waste diverted, materials recycled/reused, and estimated CO₂ emissions avoided.</p>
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
          {% set raw_pct = ((b.co2 / (stats.max_co2 or 1)) * 100)|round|int %}
          {% set bar_pct = [100, [4, raw_pct]|max]|min %}
          <div style="margin-bottom:14px">
            <div class="row between">
              <span><b>{{ c.i }} {{ b.cat }}</b> <span class="meta">({{ fmt(b.qty) }} kg)</span></span>
              <span class="pill" style="--c:{{ c.c }}">{{ fmt(b.co2) }} kg CO₂</span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="--c:{{ c.c }};width:{{ bar_pct }}%"></div></div>
          </div>
        {% endfor %}
      {% endif %}
    </div>

    <div class="card">
      <h3>Log a Reuse / Compost / Recycling Action</h3>
      <p class="meta" style="margin:0 0 14px">Diverted waste outside a marketplace sale? Record it here to calculate CO₂ savings.</p>
      <form method="post" data-loading="Logging…">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <div class="two" style="gap:12px">
          <div class="field"><label>Material section</label>
            <select name="cat">{% for c in CATS %}<option value="{{ c.n }}">{{ c.i }} {{ c.n }} ({{ c.co2 }} kg CO₂/kg)</option>{% endfor %}</select>
          </div>
          <div class="field"><label>Action taken</label>
            <select name="action">{% for a in VALID_ACTIONS %}<option value="{{ a }}">{{ a }}</option>{% endfor %}</select>
          </div>
        </div>
        <div class="two" style="gap:12px">
          <div class="field"><label>Item description</label><input name="item" maxlength="60" placeholder="e.g. Old kitchen scraps, PET bottles" required></div>
          <div class="field"><label>Estimated weight (kg)</label><input name="qty" type="number" min="0.1" max="100000" step="0.1" value="2" required></div>
        </div>
        <button class="btn block" type="submit">Add to Impact Tracker</button>
      </form>
    </div>
  </div>

  {% if stats.recent_logs %}
    <div class="card" style="margin-top:18px">
      <h3>Recent logged eco-actions</h3>
      <div class="table-wrap">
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
    </div>
  {% endif %}

{% elif page == 'market' %}
  <div class="row between page-head">
    <div>
      <h2>Marketplace</h2>
      <p class="on-bg-mut">Buy sorted waste in bulk, grouped by section.</p>
    </div>
    <form method="get" action="{{ url_for('market_page') }}" class="search-box">
      <input type="hidden" name="cat" value="{{ selected_cat }}">
      <input name="q" placeholder="Search material or seller…" value="{{ query }}" style="flex:1">
      {% if query %}
        <a class="btn sm alt" href="{{ url_for('market_page', cat=selected_cat) }}" title="Clear search">✕</a>
      {% endif %}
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
      <div class="card empty" style="grid-column:1/-1">
        <div class="big">🗂️</div>
        <h3>No lots found</h3>
        <p>{{ 'Be the first to scan and list this material.' if me and me.role=='user' else 'Try another section or clear your search filter.' }}</p>
        {% if selected_cat != 'All' or query %}
          <a class="btn sm" href="{{ url_for('market_page') }}">Show all lots</a>
        {% endif %}
      </div>
    {% else %}
      {% for l in lots %}
        {% set c = cat_of(l.cat) %}
        {% set min_q = [0.5, l.qty]|min %}
        <article class="card lst" style="--c:{{ c.c }}">
          <img class="cover" src="{{ l.img }}" alt="{{ l.item }}" loading="lazy">
          <div><span class="pill" style="--c:{{ c.c }}">{{ c.i }} {{ c.n }}</span></div>
          <h3 style="margin:10px 0 2px">{{ l.item }}</h3>
          <div class="meta">{{ l.qty }} kg available · {{ l.seller_name }}</div>
          <div class="price" style="margin:12px 0">₹{{ fmt(l.price) }}<span class="meta" style="font-size:13px">/kg</span></div>
          <form method="post" action="{{ url_for('cart_add') }}" class="row between" style="margin-top:auto">
            <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
            <input type="hidden" name="listing_id" value="{{ l.id }}">
            <input type="hidden" name="cat" value="{{ selected_cat }}">
            <input type="hidden" name="q" value="{{ query }}">
            <input type="number" name="qty" value="{{ [10, l.qty]|min }}" min="{{ min_q }}" max="{{ l.qty }}" step="{{ '0.1' if l.qty < 0.5 else '0.5' }}" style="width:92px" aria-label="Quantity in kg">
            <button class="btn sm" type="submit">Add to cart</button>
          </form>
        </article>
      {% endfor %}
    {% endif %}
  </div>

{% elif page == 'cart' %}
  <div class="page-head">
    <h2>Your cart</h2>
    <p class="on-bg-mut">Review quantities and complete atomic checkout.</p>
  </div>
  <div class="two">
    <div class="card">
      {% if lines %}
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>Lot</th><th>Quantity (kg)</th><th style="text-align:right">Amount</th><th></th></tr></thead>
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
                        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
                        <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                        <input type="hidden" name="action" value="dec">
                        <button type="submit" title="Decrease by 0.5 kg (removes at 0)">−</button>
                      </form>
                      <span>{{ x.cart_qty }}</span>
                      <form method="post" action="{{ url_for('cart_update') }}" style="margin:0">
                        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
                        <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                        <input type="hidden" name="action" value="inc">
                        <button type="submit" title="Increase by 0.5 kg">+</button>
                      </form>
                    </div>
                  </td>
                  <td style="text-align:right;font-weight:800">₹{{ fmt(x.amount) }}</td>
                  <td>
                    <form method="post" action="{{ url_for('cart_update') }}" style="margin:0">
                      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
                      <input type="hidden" name="listing_id" value="{{ x.listing_id }}">
                      <input type="hidden" name="action" value="remove">
                      <button class="btn sm danger" type="submit">Remove</button>
                    </form>
                  </td>
                </tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      {% else %}
        <div class="empty"><div class="big">🛒</div><h3>Your cart is empty</h3><p>Add waste lots from the marketplace.</p><a class="btn" href="{{ url_for('market_page') }}">Go to marketplace</a></div>
      {% endif %}
    </div>

    <div class="card">
      <h3>Order summary</h3>
      <div class="row between" style="margin-top:12px"><span class="meta">Lots</span><span><b>{{ lines|length }}</b></span></div>
      <div class="row between" style="font-size:1.25rem;margin:10px 0 18px"><b>Total</b><b class="price">₹{{ fmt(subtotal) }}</b></div>
      {% if lines %}
        <form method="post" action="{{ url_for('checkout') }}" data-loading="Placing order…">
          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
          <div class="field"><label>Delivery address (min 10 characters)</label><textarea name="address" rows="3" minlength="10" maxlength="300" placeholder="Plot / street, city, PIN code" required></textarea></div>
          <div class="field"><label>Payment method</label>
            <div class="seg">
              <label><input type="radio" name="method" value="UPI" checked><span>UPI</span></label>
              <label><input type="radio" name="method" value="Card"><span>Card</span></label>
              <label><input type="radio" name="method" value="Net banking"><span>Net banking</span></label>
            </div>
          </div>
          <button class="btn grad block" type="submit">Pay ₹{{ fmt(subtotal) }} securely</button>
          <p class="meta" style="font-size:12px;text-align:center;margin:10px 0 0">🔒 Demo checkout: no real payment is taken.</p>
        </form>
      {% endif %}
    </div>
  </div>

{% elif page == 'orders' %}
  <div class="page-head">
    <h2>Your orders</h2>
    <p class="on-bg-mut">{{ my_orders|length }} {{ 'order' if my_orders|length == 1 else 'orders' }} · ₹{{ fmt(spent) }} total spend</p>
  </div>
  <div style="display:grid;gap:14px">
    {% if my_orders %}
      {% for o in my_orders %}
        <div class="card">
          <div class="row between">
            <div><b>{{ o.id }}</b><div class="meta">{{ fmt_dt(o.date) }} · {{ o.method }} · Payment {{ o.payment_id }}</div></div>
            <span class="pill" style="--c:#15803d">✓ Paid ₹{{ fmt(o.total) }}</span>
          </div>
          <div class="table-wrap" style="margin-top:12px">
            <table class="table">
              <tbody>
                {% for i in o.items %}
                  <tr><td>{{ cat_of(i.cat).i }} {{ i.item }}</td><td>{{ i.qty }} kg</td><td>₹{{ fmt(i.price) }}/kg</td><td style="text-align:right;font-weight:700">₹{{ fmt(i.amount) }}</td></tr>
                {% endfor %}
              </tbody>
            </table>
          </div>
          <p class="meta" style="margin:10px 0 0">Deliver to: {{ o.address }}</p>
        </div>
      {% endfor %}
    {% else %}
      <div class="card empty"><div class="big">📦</div><h3>No orders yet</h3><p>Completed purchases will appear here with itemized receipts.</p><a class="btn" href="{{ url_for('market_page') }}">Browse marketplace</a></div>
    {% endif %}
  </div>

{% elif page == 'sell' %}
  <div class="page-head">
    <h2>Sell waste</h2>
    <p class="on-bg-mut">Upload a photo for AI detection, set your weight and price, and track bulk sales.</p>
  </div>
  <div class="g3" style="margin-bottom:20px">
    <div class="card kpi"><span class="meta">Active lots</span><b>{{ active_lots }}</b></div>
    <div class="card kpi"><span class="meta">Kg sold</span><b>{{ fmt(kg_sold) }} kg</b></div>
    <div class="card kpi"><span class="meta">Revenue</span><b style="color:var(--p)">₹{{ fmt(revenue) }}</b></div>
  </div>

  <div class="two">
    <div class="card">
      <div class="row between" style="margin-bottom:10px">
        <h3 style="margin:0">New lot</h3>
        {% if pf %}
          <span class="pill" style="--c:#15803d">✓ Photo ready</span>
        {% else %}
          <span class="pill" style="--c:#b45309">Step 1: Add photo</span>
        {% endif %}
      </div>
      <div class="row" style="margin-bottom:10px">
        <img id="sellPreview" src="{{ pf.img if pf else '' }}" alt="Lot preview" style="width:92px;height:92px;object-fit:cover;border-radius:14px;border:1px solid var(--glass-bd);{{ '' if pf else 'display:none' }}">
        {% if pf %}
          <div>
            <span class="pill" style="--c:{{ cat_of(pf.cat).c }}">{{ cat_of(pf.cat).i }} {{ pf.cat }}</span>
            <div class="meta" style="margin-top:6px">Recommended: <b>{{ pf.action }}</b></div>
          </div>
        {% endif %}
      </div>
      <form method="post" action="{{ url_for('sell_photo') }}" enctype="multipart/form-data" class="row" style="margin:10px 0 16px" data-loading="Identifying…">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <input type="file" name="photo" accept="image/*" capture="environment" data-preview="sellPreview" style="flex:1;min-width:180px" required>
        <button class="btn grad sm" type="submit">Upload &amp; identify</button>
        <a class="btn alt sm" href="{{ url_for('scan_page') }}">Full scanner</a>
      </form>

      <form method="post" action="{{ url_for('sell_publish') }}" data-loading="Publishing…">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <div class="field"><label>Section</label>
          <select name="cat">{% for c in CATS %}<option {{ 'selected' if pf and pf.cat == c.n else '' }}>{{ c.n }}</option>{% endfor %}</select>
        </div>
        <div class="field"><label>Material name</label><input name="item" maxlength="80" value="{{ pf.item if pf else '' }}" placeholder="e.g. Clean HDPE bottles" required></div>
        <div class="two" style="gap:12px">
          <div class="field"><label>Quantity (kg)</label><input name="qty" type="number" min="0.5" max="100000" step="0.5" required></div>
          <div class="field"><label>Price per kg (₹)</label><input name="price" type="number" min="0" max="1000000" step="0.5" required></div>
        </div>
        <button class="btn block" type="submit" {{ '' if pf else 'disabled title="Upload a photo first"' }}>Publish lot</button>
      </form>
    </div>

    <div class="card">
      <h3>My lots</h3>
      {% if mine %}
        {% for l in mine %}
          <div class="row between" style="padding:11px 0;border-bottom:1px solid var(--bd)">
            <div class="row" style="gap:11px">
              <img class="thumb" src="{{ l.img }}" alt="{{ l.item }}" loading="lazy">
              <div>
                <div class="row" style="gap:6px">
                  <b>{{ l.item }}</b>
                  {% if l.qty <= 0 %}<span class="pill sold">Sold out</span>{% endif %}
                </div>
                <div class="meta">{{ cat_of(l.cat).i }} {{ l.cat }} · {{ l.qty }} kg · ₹{{ fmt(l.price) }}/kg</div>
              </div>
            </div>
            <form method="post" action="{{ url_for('sell_delete', lot_id=l.id) }}" style="margin:0">
              <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
              <button class="btn sm danger" type="submit" data-confirm="Remove '{{ l.item }}' from the marketplace?">Remove</button>
            </form>
          </div>
        {% endfor %}
      {% else %}
        <div class="empty"><div class="big">📋</div><h3>No lots yet</h3><p>Upload a photo on the left and publish your first bulk lot.</p></div>
      {% endif %}
    </div>
  </div>

  <div class="card" style="margin-top:18px">
    <h3>Sales history</h3>
    {% if not sales %}
      <p class="meta" style="margin:0">No sales yet. Completed buyer orders appear here automatically.</p>
    {% else %}
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>Item</th><th>Qty (kg)</th><th>Amount</th><th>Date</th></tr></thead>
          <tbody>
            {% for s in sales %}
              <tr><td>{{ s.item }}</td><td>{{ s.qty }} kg</td><td><b>₹{{ fmt(s.amount) }}</b></td><td>{{ fmt_date(s.date) }}</td></tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    {% endif %}
  </div>

{% elif page == 'login' %}
  <div class="two" style="align-items:center;max-width:960px;margin:20px auto">
    <div class="hero" style="grid-template-columns:1fr;padding:clamp(24px,4vw,40px)">
      <div>
        <span class="pill" style="--c:#6EEE87;background:rgba(110, 238, 135, 0.18)">♻ WasteLoop Account</span>
        <h1 style="font-size:clamp(1.9rem,4vw,2.75rem);margin:14px 0 10px">Welcome to WasteLoop</h1>
        <p>Suppliers photograph and list sorted waste. Buyers purchase verified material in bulk by the kilogram.</p>
        <div class="stats" style="margin-top:20px">
          <div class="stat"><b>🧑‍🏭</b><span>Supplier: scan, list &amp; sell waste</span></div>
          <div class="stat"><b>🛒</b><span>Buyer: purchase bulk lots by kg</span></div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="seg" style="margin-bottom:18px">
        <a href="{{ url_for('login_page', mode='login') }}" class="{{ 'on' if mode=='login' else '' }}">Log in</a>
        <a href="{{ url_for('login_page', mode='signup') }}" class="{{ 'on' if mode=='signup' else '' }}">Sign up</a>
      </div>

      <form method="post" action="{{ url_for('login_page') }}" data-loading="{{ 'Creating account…' if mode=='signup' else 'Logging in…' }}">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <input type="hidden" name="mode" value="{{ mode }}">
        {% if mode == 'signup' %}
          <div class="field"><label>Full name</label><input name="name" maxlength="80" autocomplete="name" required></div>
          <div class="field"><label>I am a</label>
            <div class="seg">
              <label><input type="radio" name="role" value="user" checked><span>Supplier</span></label>
              <label><input type="radio" name="role" value="buyer"><span>Buyer</span></label>
            </div>
          </div>
        {% endif %}
        <div class="field"><label>Email</label><input name="email" type="email" maxlength="120" autocomplete="email" required></div>
        <div class="field">
          <label>Password (min 6 characters)</label>
          <div class="pw-wrap">
            <input id="pwInput" name="password" type="password" minlength="6" maxlength="128" autocomplete="{{ 'new-password' if mode=='signup' else 'current-password' }}" required>
            <button type="button" class="pw-toggle" id="pwToggle" aria-label="Toggle password visibility">Show</button>
          </div>
        </div>
        <button class="btn grad block" type="submit">{{ 'Create account' if mode=='signup' else 'Log in' }}</button>
      </form>
    </div>
  </div>
{% endif %}

</section></main>

<footer class="foot">
  WasteLoop · AI Waste-to-Resource Marketplace · Turning sorted waste into measurable climate impact
</footer>

<div class="toasts" id="toastBox">
  {% with messages = get_flashed_messages(with_categories=true) %}
    {% for cat, msg in messages %}
      <div class="toast {{ cat }}">
        <span>{{ msg }}</span>
        <button type="button" class="toast-x" aria-label="Dismiss">&times;</button>
      </div>
    {% endfor %}
  {% endwith %}
</div>

<script>
(function(){
  // 1. Theme toggle (Light Glass / Dark Glass)
  var root = document.documentElement;
  var toggleBtn = document.getElementById("themeToggle");
  var iconEl = document.getElementById("themeIcon");
  var labelEl = document.getElementById("themeLabel");
  function syncThemeUI() {
    var dark = root.getAttribute("data-theme") === "dark";
    if (iconEl) iconEl.textContent = dark ? "☀️" : "🌙";
    if (labelEl) labelEl.textContent = dark ? "Light" : "Dark";
  }
  syncThemeUI();
  if (toggleBtn) {
    toggleBtn.addEventListener("click", function() {
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("wl-theme", next); } catch (e) {}
      syncThemeUI();
    });
  }

  // 2. Instant client-side image preview on /scan and /sell
  document.querySelectorAll("input[type=file][data-preview]").forEach(function(input) {
    input.addEventListener("change", function() {
      var file = input.files && input.files[0];
      if (!file) return;
      var img = document.getElementById(input.getAttribute("data-preview"));
      var phId = input.getAttribute("data-placeholder");
      var ph = phId ? document.getElementById(phId) : null;
      if (img) {
        img.src = URL.createObjectURL(file);
        img.style.display = "block";
      }
      if (ph) ph.style.display = "none";
    });
  });

  // 3. Loading indicator on AI / checkout forms (resets safely on bfcache back-nav)
  document.querySelectorAll("form[data-loading]").forEach(function(form) {
    form.addEventListener("submit", function() {
      var btn = form.querySelector("button[type=submit]");
      var text = form.getAttribute("data-loading") || "Working…";
      if (!btn || btn.disabled) return;
      if (!btn.dataset.origHtml) btn.dataset.origHtml = btn.innerHTML;
      setTimeout(function() {
        btn.disabled = true;
        btn.innerHTML = '<span class="spin"></span> ' + text;
      }, 0);
    });
  });
  window.addEventListener("pageshow", function(evt) {
    if (!evt.persisted) return;
    document.querySelectorAll("button[data-orig-html]").forEach(function(btn) {
      btn.disabled = false;
      btn.innerHTML = btn.dataset.origHtml;
    });
  });

  // 4. Delete confirmation prompts
  document.querySelectorAll("button[data-confirm]").forEach(function(btn) {
    btn.addEventListener("click", function(e) {
      if (!window.confirm(btn.getAttribute("data-confirm"))) {
        e.preventDefault();
      }
    });
  });

  // 5. Auto-scroll chat to latest message
  var chatWrap = document.getElementById("chatWrap");
  if (chatWrap) {
    chatWrap.scrollTop = chatWrap.scrollHeight;
  }

  // 6. Password Show/Hide toggle on /login
  var pwInput = document.getElementById("pwInput");
  var pwToggle = document.getElementById("pwToggle");
  if (pwInput && pwToggle) {
    pwToggle.addEventListener("click", function() {
      var showing = pwInput.type === "text";
      pwInput.type = showing ? "password" : "text";
      pwToggle.textContent = showing ? "Show" : "Hide";
    });
  }

  // 7. Dismissible auto-fading toasts
  document.querySelectorAll("#toastBox .toast").forEach(function(toast) {
    var closeBtn = toast.querySelector(".toast-x");
    var remove = function() {
      toast.style.transition = "opacity .25s ease, transform .25s ease";
      toast.style.opacity = "0";
      toast.style.transform = "translateY(8px)";
      setTimeout(function() { toast.remove(); }, 260);
    };
    if (closeBtn) closeBtn.addEventListener("click", remove);
    setTimeout(remove, 4500);
  });
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000)),
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
