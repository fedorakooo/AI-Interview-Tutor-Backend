from uuid import UUID

from shared_models.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

CANDIDATE_FEEDBACK_EVENT_TYPE = "candidate_feedback_email.v1"


def build_candidate_feedback_email(event_id: UUID, payload: dict, email: str) -> SendEmailRequested:
    """Join the stored approved text with the candidate address, which never enters the outbox payload."""
    return SendEmailRequested(
        # It is the same for every attempt of the dispatcher, so the candidate gets one email.
        message_id=event_id,
        to=email,
        template=EmailTemplate.CANDIDATE_FEEDBACK,
        params={"text": payload["body"]},
        category=EmailCategory.SERVICE,
    )
