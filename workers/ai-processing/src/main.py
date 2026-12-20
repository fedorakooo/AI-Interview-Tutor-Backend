import asyncio
import logging
import signal

from ai_providers import AiModels

from src.adapters.event_publisher import EventPublisher
from src.adapters.platform_core import PlatformCoreReports, create_client
from src.adapters.task_consumer import TaskConsumer
from src.agent.report_writer import ReportWriter
from src.application.write_report_texts import WriteReportTexts
from src.config import Settings


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    # At the debug level these libraries log whole requests and messages with the quotes of a person.
    for name in ("aio_pika", "aiormq", "httpcore", "httpx", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def main(settings: Settings) -> None:
    models = AiModels(settings.report_models, settings.ai_provider)
    models.ensure_configured()
    publisher = EventPublisher(settings.rabbitmq)
    async with create_client(settings.platform_core) as client:
        write_texts = WriteReportTexts(PlatformCoreReports(client), ReportWriter(models), publisher)
        task = asyncio.create_task(TaskConsumer(settings.rabbitmq, write_texts).run())
        for name in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(name, task.cancel)
        try:
            await task
        except asyncio.CancelledError:
            logging.getLogger(__name__).info("The worker is stopped")
        finally:
            await publisher.close()


if __name__ == "__main__":
    settings = Settings()
    configure_logging(settings.log_level)
    asyncio.run(main(settings))
