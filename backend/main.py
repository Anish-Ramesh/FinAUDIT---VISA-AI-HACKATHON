import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

load_dotenv()

app = FastAPI(
    title="FinAUDIT — Financial Data Health & Compliance System",
    description="Metadata-only, deterministic, signed regulatory compliance auditing (Phase 2).",
    version="2.0.0",
)

# Same-origin in production; set FINAUDIT_CORS_ORIGINS for split deployments.
_origins = [o.strip() for o in os.environ.get("FINAUDIT_CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials="*" not in _origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

from api.endpoints import router as api_router  # noqa: E402

app.include_router(api_router, prefix="/api")

SEED_DB = Path(__file__).resolve().parent / "seed" / "demo_history.db"


@app.on_event("startup")
def _load_demo_history():
    """Committed demo audits (Dataset 1 + 2, all six standards) appear in an empty History,
    re-signed with this instance's key. Set FINAUDIT_SEED_DEMO=0 to start empty."""
    if os.environ.get("FINAUDIT_SEED_DEMO", "1") != "0":
        from services import history
        from services.provenance import provenance_service
        n = history.load_seed(SEED_DB, provenance_service.sign_record)
        if n:
            print(f"[History] loaded {n} demo audits from {SEED_DB.name}")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
ASSETS_DIR = STATIC_DIR / "assets"

if STATIC_DIR.exists():
    if ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")

    @app.get("/{full_path:path}")
    async def serve_react_app(full_path: str):
        if full_path.startswith("api"):
            return JSONResponse({"error": "API endpoint not found"}, status_code=404)
        target = (STATIC_DIR / full_path).resolve()
        if target.is_file() and STATIC_DIR.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(STATIC_DIR / "index.html")
else:
    @app.get("/")
    def read_root():
        return {"status": "backend-running", "message": "Frontend build not found in backend/static/"}
