import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from shared_models.messaging import CVAnalysisJobMessage

os.environ.setdefault("RABBITMQ_USER", "guest")
os.environ.setdefault("RABBITMQ_PASSWORD", "guest")


@pytest.fixture
def job() -> CVAnalysisJobMessage:
    return CVAnalysisJobMessage(
        correlation_id=uuid4(),
        user_id=uuid4(),
        s3_object_key="cvs/user/resume.pdf",
        published_at=datetime.now(UTC),
    )
