from platform_core.config import Settings
from platform_core.main import create_app


async def test_interview_uses_the_cv_document_id_and_not_the_analysis_job_id(settings: Settings) -> None:
    app = create_app(settings)
    try:
        schemas = app.openapi()["components"]["schemas"]
        for name in ("CvResponse", "CvDetailResponse"):
            fields = schemas[name]["properties"]
            assert "cv_id" in fields["id"]["description"]
            assert "analysis job" in fields["correlation_id"]["description"]
        for name in ("SessionRequest", "SessionFromDraftRequest"):
            assert "CvResponse.id" in schemas[name]["properties"]["cv_id"]["description"]
    finally:
        await app.state.container.close()
