# IT Asset Management

Web-based IT Asset, Accessories, Audit, Movement, Maintenance, and Digital Allotment Form portal built with **Flask**, **SQLite (WAL)**, **Waitress WSGI**, and modular vanilla JavaScript.

## Project Structure
```text
it_inventory_web/
├── app.py                  # Flask application, APIs, DB schema & Word-to-PDF engine
├── config.py               # Development & Production environment configuration (.env)
├── wsgi.py                 # Production Waitress WSGI entry point
├── requirements.txt        # Pinned Python dependencies
├── .env.example            # Environment variable template
├── .gitignore              # Git exclusions (DB, backups, uploads, .env)
├── setup.bat               # One-step clean setup script
├── start_dev.bat           # Launch Development server (auto-reload)
├── start_prod.bat          # Launch Production Waitress WSGI server
├── templates/
│   ├── index.html          # Single-page portal UI
│   └── allotment_template.docx
└── static/
    ├── css/
    │   ├── app.css
    │   └── theme.css
    └── js/
        ├── core.js         # Auth, navigation, alerts, sorting & shared helpers
        ├── dashboard.js    # Active dashboard, ApexCharts & KPI drill-down modals
        ├── assets.js       # IT Assets, Standby, Scrap & Asset Details
        ├── storage.js      # Accessories & per-unit Asset ID breakdown
        ├── qr.js           # QR/Barcode labels & Scanner Audit
        ├── features.js     # Maintenance, Backup/Restore, Email/Teams, My Assets, e-Sign
        └── operations.js   # Audit, Movements, Handover, Approvals, Logs, Settings, Users
```

## Clean Setup
1. Run `setup.bat` (creates `.env` from `.env.example`, installs `requirements.txt`, and initializes `inventory.db`).
2. Edit `.env` and set a strong `IT_SECRET_KEY` before running in production.

## Running Environments
- **Development:** Run `start_dev.bat` (or `set APP_ENV=development && python app.py`). Runs on `http://127.0.0.1:8080` with `DEBUG=True` and template auto-reload.
- **Production:** Run `start_prod.bat` (or `set APP_ENV=production && python wsgi.py`). Serves via **Waitress WSGI** (`threads=8`) on `http://0.0.0.0:8080` with `DEBUG=False` and hardened session cookies.
- **Health Check:** `GET /api/health` returns `{"status": "ok", "env": "...", "db": "connected"}`.

## Docker & GitHub Packages Deployment
- **Local Build & Run:**
  ```bash
  IT_SECRET_KEY="$(openssl rand -hex 32)" docker compose up -d --build
  ```
- **GitHub Packages (`ghcr.io`):** Pushing to `main` or a `v*` tag triggers [`.github/workflows/docker-publish.yml`](.github/workflows/docker-publish.yml) to build and publish `ghcr.io/ramhomelabs-art/it-asset-management:latest`.
  ```bash
  docker compose pull && docker compose up -d
  ```
- Persistent SQLite DB, backups, and uploaded templates are stored in `/app/data` (`itam_data` volume), and `libreoffice-writer` is included in the image for DOCX-to-PDF Allotment Forms.
