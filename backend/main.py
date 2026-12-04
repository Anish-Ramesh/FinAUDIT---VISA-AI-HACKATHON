import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials="*" not in _origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

from api.endpoints import router as api_router  # noqa: E402

app.include_router(api_router, prefix="/api")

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
