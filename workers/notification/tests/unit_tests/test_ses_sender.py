import traceback

import boto3
import pytest
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import NoCredentialsError, ReadTimeoutError
from botocore.stub import Stubber
from src.adapters.ses_sender import SESEmailSender, classify, create_ses_client
from src.config import SESSettings
from src.domain.entities import Email
from src.domain.errors import PermanentSendError, SendError, TemporarySendError

from tests.fakes import ADDRESS, SECRET

EMAIL = Email("Subject", f"Text with {SECRET}", f"<p>{SECRET}</p>")


@pytest.fixture
def client() -> BaseClient:
    return create_ses_client(
        SESSettings(aws_access_key="a", aws_secret_access_key="b", aws_region="us-east-1", sender_email="x@example.com")
    )


async def test_sends_both_bodies(client: BaseClient) -> None:
    expected = {
        "Source": "noreply@example.com",
        "Destination": {"ToAddresses": [ADDRESS]},
        "Message": {
            "Subject": {"Charset": "UTF-8", "Data": EMAIL.subject},
            "Body": {
                "Text": {"Charset": "UTF-8", "Data": EMAIL.text},
                "Html": {"Charset": "UTF-8", "Data": EMAIL.html},
            },
        },
    }
    with Stubber(client) as stub:
        stub.add_response("send_email", {"MessageId": "1"}, expected)
        await SESEmailSender(client, "noreply@example.com").send(ADDRESS, EMAIL)
        stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    ("code", "status", "error_type"),
    [
        ("Throttling", 400, TemporarySendError),
        ("ServiceUnavailable", 503, TemporarySendError),
        ("SomethingNew", 500, TemporarySendError),
        ("SomethingNew", 429, TemporarySendError),
        ("MessageRejected", 400, PermanentSendError),
        ("MailFromDomainNotVerifiedException", 400, PermanentSendError),
        ("AccountSendingPausedException", 400, PermanentSendError),
        ("InvalidClientTokenId", 403, PermanentSendError),
        ("SomethingNew", 400, PermanentSendError),
    ],
)
async def test_error_is_classified_and_its_text_is_dropped(
    client: BaseClient, code: str, status: int, error_type: type[SendError]
) -> None:
    with Stubber(client) as stub:
        stub.add_client_error("send_email", code, f"Not verified: {ADDRESS} {SECRET}", status)
        with pytest.raises(SendError) as caught:
            await SESEmailSender(client, "noreply@example.com").send(ADDRESS, EMAIL)
    assert type(caught.value) is error_type and caught.value.code == code
    text = "".join(traceback.format_exception(caught.value))
    assert ADDRESS not in text and SECRET not in text


async def test_unreachable_provider_is_temporary() -> None:
    client = boto3.client(
        "ses",
        region_name="us-east-1",
        aws_access_key_id="a",
        aws_secret_access_key="b",
        endpoint_url="http://127.0.0.1:1",
        config=Config(retries={"total_max_attempts": 1}),
    )
    with pytest.raises(TemporarySendError) as caught:
        await SESEmailSender(client, "noreply@example.com").send(ADDRESS, EMAIL)
    assert caught.value.code == "EndpointConnectionError"


def test_library_errors() -> None:
    assert type(classify(ReadTimeoutError(endpoint_url="x"))) is TemporarySendError
    assert type(classify(NoCredentialsError())) is PermanentSendError


def test_client_never_repeats_a_call_by_itself(client: BaseClient) -> None:
    assert client.meta.config.retries["total_max_attempts"] == 1
