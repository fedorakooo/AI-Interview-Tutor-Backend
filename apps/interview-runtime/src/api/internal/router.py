from fastapi import APIRouter

from src.api.internal.erasure import router as erasure_router
from src.api.internal.session_results import router as session_results_router

router = APIRouter()

router.include_router(session_results_router)
router.include_router(erasure_router)
