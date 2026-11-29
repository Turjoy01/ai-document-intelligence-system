from fastapi import APIRouter

from app.api.v1.documents import router as documents_router
from app.api.v1.health import config_router
from app.api.v1.invoices import router as invoices_router
from app.api.v1.reconciliation import router as reconciliation_router
from app.api.v1.review import router as review_router
from app.api.v1.search import router as search_router
from app.api.v1.stats import router as stats_router

api_v1_router = APIRouter()
api_v1_router.include_router(config_router, prefix="/api/v1")
api_v1_router.include_router(documents_router)
api_v1_router.include_router(invoices_router)
api_v1_router.include_router(search_router)
api_v1_router.include_router(review_router)
api_v1_router.include_router(reconciliation_router)
api_v1_router.include_router(stats_router)
