
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.database import check_database_connection
from app.routes.products import router as products_router
from app.routes.inventory import router as inventory_router
from app.routes.sales import router as sales_router
from app.routes.suppliers import router as suppliers_router
from app.routes.purchase_orders import router as purchase_orders_router
from app.routes.settings import router as settings_router
from app.routes.wastage import router as wastage_router
from app.routes.alerts import router as alerts_router
from app.routes.auth import router as auth_router
from app.routes.users import router as users_router

app = FastAPI(
    title="Stockify AI API",
    description="AI-Based Retail Inventory Management System",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(products_router)
app.include_router(inventory_router)
app.include_router(sales_router)
app.include_router(suppliers_router)
app.include_router(purchase_orders_router)
app.include_router(settings_router)
app.include_router(wastage_router)
app.include_router(alerts_router)
app.include_router(auth_router)
app.include_router(users_router)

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
