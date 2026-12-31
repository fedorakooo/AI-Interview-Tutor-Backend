import asyncio
import logging
import signal
from contextlib import ExitStack

import asyncpg

from src.adapters.delivery_repository import PostgresDeliveryRepository
from src.adapters.email_consumer import EmailConsumer
from src.adapters.ses_sender import SESEmailSender, create_ses_client
from src.adapters.smtp_sender import SMTPEmailSender
from src.application.send_email import SendEmail
from src.config import EmailProvider, PostgresSettings, SESSettings, Settings, SMTPSettings
from src.domain.interfaces import IEmailSender


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    # At the debug level these libraries log whole requests and messages with the links.
    for name in ("aio_pika", "aiormq", "boto3", "botocore", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


def create_pool(settings: PostgresSettings) -> asyncpg.Pool:
    """The pool connects on the first use."""
    return asyncpg.create_pool(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password.get_secret_value(),
        database=settings.name,
        min_size=0,
        max_size=2,
        timeout=5,
        command_timeout=10,
    )


def create_sender(provider: EmailProvider) -> IEmailSender:
    if provider == EmailProvider.SMTP:
        return SMTPEmailSender(SMTPSettings())
    ses = SESSettings()
    return SESEmailSender(create_ses_client(ses), ses.sender_email)


async def main(settings: Settings) -> None:
    sender = create_sender(settings.email_provider)
    async with create_pool(settings.postgres) as pool:
        consumer = EmailConsumer(settings.rabbitmq, SendEmail(PostgresDeliveryRepository(pool), sender))
        await run_consumer(consumer)


async def run_consumer(consumer: EmailConsumer) -> None:
    loop = asyncio.get_running_loop()
    stopped: asyncio.Future[None] = loop.create_future()

    def request_stop() -> None:
        if not stopped.done():
            stopped.set_result(None)

    with ExitStack() as handlers:
        for name in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(name, request_stop)
            except NotImplementedError:
                # On Windows asyncio.run handles Ctrl+C by cancelling main.
                break
            handlers.callback(loop.remove_signal_handler, name)
        task = asyncio.create_task(consumer.run())
        try:
            await asyncio.wait((task, stopped), return_when=asyncio.FIRST_COMPLETED)
        finally:
            if task.done():
                await task
            else:
                await consumer.stop(task)
        if not stopped.done():
            raise RuntimeError("Email consumer exited unexpectedly")


if __name__ == "__main__":
    settings = Settings()
    configure_logging(settings.log_level)
    asyncio.run(main(settings))
