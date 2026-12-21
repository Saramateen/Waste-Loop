# ♻️ WasteLoop — AI Waste-to-Resource Marketplace

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-46E3B7?style=for-the-badge&logo=render&logoColor=000)](https://YOUR-RENDER-URL.onrender.com)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=fff)](https://fastapi.tiangolo.com/)
[![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=fff)](https://flask.palletsprojects.com/)
[![PostgreSQL](https://img.shields.io/badge/Neon%20PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=fff)](https://neon.tech/)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=fff)](https://www.docker.com/)

**WasteLoop** is a full-stack AI waste management and bulk recycling marketplace. Users photograph any waste item to classify it automatically, receive tailored disposal or reuse plans, track real-world CO₂ savings, chat with an open-ended AI assistant, and trade sorted recyclables by the kilogram.

---

## 🌐 Live Demo

* **Web App:** [Launch WasteLoop](https://wasteloop-lroc.onrender.com/)
* **Health Check:** [Check API Status](https://wasteloop-lroc.onrender.com/health)


---

## ✨ Key Features

* **AI Waste Scanner & Smart Disposal Assistant:** Upload or capture a waste photo to classify it across 8 material streams (`Plastic`, `Paper & Cardboard`, `Metal`, `Glass`, `E-Waste`, `Organic`, `Textile`, `Other`) with confidence scores, a recommended action (`Recycle`, `Reuse`, `Compost`, `Sell`, `Donate`, or `Dispose Safely`), step-by-step instructions, and practical reuse ideas.
* **Bulk Recycling Marketplace:** Role-based marketplace where **Suppliers** list sorted lots with live photo previews and per-kg pricing, and **Buyers** search, filter by category, manage carts, and complete atomic checkout transactions with database-level inventory locking.
* **Open-Ended AI Assistant:** Conversational chatbot powered by the Google Gemini API with automatic retry and model failover (`gemini-3.5-flash-lite` → `gemini-4-hydrogen`) for uninterrupted responses.
* **Environmental Impact Tracker:** Calculates total landfill waste diverted (kg), estimated CO₂ emissions avoided, real-world equivalents (trees, driving distance, smartphone charges), category breakdowns, and AI-generated sustainability insights from both marketplace orders and logged eco-actions.
* **Security & Glassmorphic UI:** Responsive interface with Light Glass and Dark Glass theme modes, CSRF protection, PBKDF2-SHA256 password hashing, and secure session-token authentication.

---

## 🛠️ Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend API** | FastAPI, Uvicorn, Pydantic, Pillow |
| **Frontend Web App** | Flask, Gunicorn, Jinja2, Custom Glassmorphic CSS |
| **AI Vision & Chat** | Google Gemini API (`gemini-3.5-flash-lite` with `gemini-4-hydrogen` failover) |
| **Database** | Neon PostgreSQL (`psycopg` v3) in production · SQLite for local development |
| **Container & Hosting** | Single-container Docker service deployed on Render |

---

## 📁 Project Structure

```text
WasteLoop/
├── backend.py          # FastAPI REST API, Gemini pipeline, dual PostgreSQL/SQLite database layer
├── frontend.py         # Flask UI routes, session & CSRF handling, glassmorphic templates
├── requirements.txt    # Pinned Python dependencies
├── start.sh            # Launches FastAPI internally (:8000) and Flask via Gunicorn on $PORT
├── Dockerfile          # Production container build for Render
└── README.md           # Project documentation
```

---

## 🚀 Run Locally

1. **Clone the repository and create a virtual environment:**
   ```bash
   git clone [https://github.com/riteshh-01/WasteLoop.git](https://github.com/riteshh-01/WasteLoop.git)
   cd WasteLoop
   python -m venv venv
   ```
   Activate the virtual environment:
   * **Windows (PowerShell):** `.\venv\Scripts\Activate.ps1`
   * **Windows (CMD):** `venv\Scripts\activate.bat`
   * **macOS / Linux:** `source venv/bin/activate`

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Create a `.env` file in the project root:**
   ```env
   GEMINI_API_KEY=your_google_ai_studio_key
   GEMINI_MODEL=gemini-3.5-flash-lite
   GEMINI_FALLBACK_MODELS=gemini-4-hydrogen
   SECRET_KEY=your_64_char_hex_secret
   BACKEND_URL=[http://127.0.0.1:8000](http://127.0.0.1:8000)
   COOKIE_SECURE=false
   COOKIE_SAMESITE=Lax
   # Optional: omit DATABASE_URL to use local SQLite automatically
   # DATABASE_URL=postgresql://user:pass@host/neondb?sslmode=require
   ```

4. **Start the backend and frontend in two separate terminals:**
   ```bash
   # Terminal 1 — FastAPI Backend
   uvicorn backend:app --reload --port 8000

   # Terminal 2 — Flask Frontend
   python frontend.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

---

## 🐳 Production Deployment (Render + Neon)

WasteLoop ships as a single Docker container running FastAPI privately on `127.0.0.1:8000` and Flask publicly via Gunicorn on `$PORT`, with `/health` configured as the Render health-check endpoint.

| Environment Variable | Value / Description |
| :--- | :--- |
| `GEMINI_API_KEY` | Google AI Studio API key |
| `DATABASE_URL` | Neon PostgreSQL connection URI (`postgresql://...?sslmode=require`) |
| `SECRET_KEY` | Random 64-character hex string for Flask session signing |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` |
| `GEMINI_FALLBACK_MODELS` | `gemini-4-hydrogen` |
| `BACKEND_URL` | `http://127.0.0.1:8000` |
| `COOKIE_SECURE` | `true` |
| `COOKIE_SAMESITE` | `Lax` |

---

## 👥 Team Contributors

| Name | GitHub | Role |
| :--- | :--- | :--- |
| **Ritesh Kumar Anand** | [@riteshh-01](https://github.com/riteshh-01) | Backend, AI Pipeline, Cloud Deployment & Testing |
| **Sara Mateen** | [@Saramateen](https://github.com/Saramateen) | Frontend, AI Pipeline Development & Testing |
