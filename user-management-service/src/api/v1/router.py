from fastapi import APIRouter

from src.api.v1.endpoints.admin_ops import router as admin_ops_router
from src.api.v1.endpoints.billing import router as billing_router
from src.api.v1.endpoints.cv import router as cv_router
from src.api.v1.endpoints.notification_preferences import router as notification_preferences_router
from src.api.v1.endpoints.orgs import router as orgs_router
from src.api.v1.endpoints.privacy import router as privacy_router
from src.api.v1.endpoints.vacancies import assessment_router
from src.api.v1.endpoints.vacancies import router as vacancies_router

router = APIRouter(prefix="/api/v1")

router.include_router(notification_preferences_router)
router.include_router(cv_router)
router.include_router(billing_router)
router.include_router(privacy_router)
router.include_router(admin_ops_router)
router.include_router(orgs_router)
router.include_router(vacancies_router)
router.include_router(assessment_router)
