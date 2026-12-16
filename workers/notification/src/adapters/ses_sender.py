import asyncio
import re

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectionError, HTTPClientError

from src.config import SESSettings
from src.domain.entities import Email
from src.domain.errors import PermanentSendError, SendError, TemporarySendError
from src.domain.interfaces import IEmailSender

TEMPORARY_CODES = frozenset(
    {
        "InternalFailure",
        "InternalServiceError",
        "PriorRequestNotComplete",
        "RequestLimitExceeded",
        "RequestTimeout",
        "RequestTimeoutException",
        "ServiceUnavailable",
        # SES also uses this code when the daily quota is over.
        "Throttling",
        "ThrottlingException",
        "TooManyRequestsException",
    }
)


def create_ses_client(settings: SESSettings) -> BaseClient:
    return boto3.client(
        "ses",
        aws_access_key_id=settings.aws_access_key.get_secret_value(),
        aws_secret_access_key=settings.aws_secret_access_key.get_secret_value(),
        region_name=settings.aws_region,
        # The queue repeats a failed attempt, and one attempt must be shorter than the reservation of the delivery.
        config=Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1}),
    )


class SESEmailSender(IEmailSender):
    def __init__(self, client: BaseClient, sender_email: str) -> None:
        self._client = client
        self._sender_email = sender_email

    async def send(self, to: str, email: Email) -> None:
        try:
            await asyncio.to_thread(
                self._client.send_email,
                Source=self._sender_email,
                Destination={"ToAddresses": [to]},
                Message={
                    "Subject": {"Charset": "UTF-8", "Data": email.subject},
                    "Body": {
                        "Text": {"Charset": "UTF-8", "Data": email.text},
                        "Html": {"Charset": "UTF-8", "Data": email.html},
                    },
                },
            )
        except (BotoCoreError, ClientError) as error:
            # The text of the original error can quote the address or the content, so only its code goes on.
            raise classify(error) from None


def classify(error: BotoCoreError | ClientError) -> SendError:
    """Unknown codes are permanent: the dead-letter queue keeps the message, and nobody gets a series of copies."""
    if isinstance(error, ClientError):
        code = re.sub(r"[^A-Za-z0-9._]", "", str(error.response.get("Error", {}).get("Code", "")))[:64] or "Unknown"
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        is_temporary = code in TEMPORARY_CODES or status == 429 or status >= 500
    else:
        code = type(error).__name__
        is_temporary = isinstance(error, ConnectionError | HTTPClientError)
    return TemporarySendError(code) if is_temporary else PermanentSendError(code)
