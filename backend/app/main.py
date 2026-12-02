
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.database import check_database_connection
from app.account_lifecycle import reapply_deletion_ledger, run_due_deletions
from app.routes.products import router as products_router
from app.routes.inventory import router as inventory_router
from app.routes.sales import router as sales_router
from app.routes.returns import router as returns_router
from app.routes.suppliers import router as suppliers_router
from app.routes.purchase_orders import router as purchase_orders_router
from app.routes.settings import router as settings_router
from app.routes.wastage import router as wastage_router
from app.routes.alerts import router as alerts_router
from app.routes.auth import router as auth_router
from app.routes.users import router as users_router
from app.routes.invitations import router as invitations_router
from app.routes.analytics import router as analytics_router
from app.routes.uploads import router as uploads_router
from app.routes.categories import router as categories_router
from app.routes.search import router as search_router
from app.routes.assistant import router as assistant_router
from app.routes.ownership import router as ownership_router

logger = logging.getLogger("stockify.main")

# How often the background sweep looks for businesses whose 168-hour recovery
# window has elapsed. Set DISABLE_DELETION_SWEEPER=1 to turn the in-process
# sweeper off (e.g. tests, or deployments that run the sweep out-of-band).
DELETION_SWEEP_INTERVAL_SECONDS = int(
    os.getenv("DELETION_SWEEP_INTERVAL_SECONDS", "1800")
)
DELETION_SWEEPER_DISABLED = os.getenv(
    "DISABLE_DELETION_SWEEPER", ""
).strip().lower() in {"1", "true", "yes"}


def _deletion_sweep_loop(stop_event):
    """Run the permanent-deletion sweep at startup, then periodically.

    A failure while sweeping one business is caught and logged inside
    ``run_due_deletions`` so the loop itself never dies."""
    while True:
        try:
            run_due_deletions()
        except Exception:  # noqa: BLE001 - keep the sweeper alive
            logger.exception("Business deletion sweep failed")

        if stop_event.wait(DELETION_SWEEP_INTERVAL_SECONDS):
            return


@asynccontextmanager
async def lifespan(app):
    stop_event = threading.Event()
    sweeper = None

    if not DELETION_SWEEPER_DISABLED:
        # Re-apply the permanent-deletion ledger synchronously, before the app
        # serves any traffic. If a database backup has just been restored, this
        # re-erases every tenant whose permanent deletion already completed, so
        # a restore cannot resurrect an already-deleted business. Idempotent and
        # safe to run on every boot.
        #
        # Fail closed: if the replay cannot complete, startup is aborted rather
        # than continuing to serve traffic that may still expose a deleted
        # tenant. The exception propagates out of the lifespan so the app does
        # not start.
        reapply_deletion_ledger()

        sweeper = threading.Thread(
            target=_deletion_sweep_loop,
            args=(stop_event,),
            name="business-deletion-sweeper",
            daemon=True,
        )
        sweeper.start()

    try:
        yield
    finally:
        stop_event.set()


app = FastAPI(
    title="Stockify AI API",
    description="AI-Based Retail Inventory Management System",
    version="1.0.0",
    lifespan=lifespan
)

# Allowed browser origins are configurable so production deployments do
# not need code changes. Local development origins remain the default.
DEFAULT_FRONTEND_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"

allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS", DEFAULT_FRONTEND_ORIGINS
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(products_router)
app.include_router(inventory_router)
app.include_router(sales_router)
app.include_router(returns_router)
app.include_router(suppliers_router)
app.include_router(purchase_orders_router)
app.include_router(settings_router)
app.include_router(wastage_router)
app.include_router(alerts_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(invitations_router)
app.include_router(analytics_router)
app.include_router(uploads_router)
app.include_router(categories_router)
app.include_router(search_router)
app.include_router(assistant_router)
app.include_router(ownership_router)

# Serve uploaded images (product photos, profile pictures) from disk.
UPLOAD_DIR = Path(__file__).resolve().parents[1] / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


@app.get("/")
def home():
    return {
        "message": "Welcome to Stockify AI Backend!"
    }


@app.get("/health")
def health_check():
    if check_database_connection():
        return {
            "status": "healthy",
            "database": "connected",
            "project": "Stockify AI"
        }

    raise HTTPException(
        status_code=503,
        detail="MongoDB connection failed"
    )
