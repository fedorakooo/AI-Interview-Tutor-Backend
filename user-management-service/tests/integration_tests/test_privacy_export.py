from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert
from src.infrastructure.postgres.schemas.cv_document import CvDocumentORM

from tests.integration_tests.test_db import engine


@pytest.mark.asyncio
async def test_export_lists_the_cvs_of_the_user_from_platform_core(test_client, create_account):
    user, other = await create_account("first"), await create_account("second")
    rows = [
        {
            "id": uuid4(),
            "user_id": account.id,
            "correlation_id": uuid4(),
            "original_filename": f"{day}.pdf",
            "status": "completed",
            "created_at": datetime(2026, 12, day, tzinfo=UTC),
        }
        for account, day in ((user, 1), (other, 2), (user, 3))
    ]
    async with engine.begin() as connection:
        await connection.execute(insert(CvDocumentORM), rows)

    response = await test_client.get("/api/v1/privacy/export", headers=user.headers)

    assert response.status_code == 200
    assert response.json()["cv_uploads"] == [
        {
            "id": str(row["id"]),
            "correlation_id": str(row["correlation_id"]),
            "status": "completed",
            "original_filename": row["original_filename"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in (rows[2], rows[0])
    ]
    assert "CV files are in object storage" in response.json()["note"]
    assert "interview sessions are in PostgreSQL" in response.json()["note"]
