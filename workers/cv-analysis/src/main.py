import asyncio
import logging
import signal

from src.adapters.file_storage import S3FileStorage
from src.adapters.job_consumer import JobConsumer
from src.adapters.pdf_reader import DoclingPdfReader
from src.adapters.result_publisher import EventPublisher
from src.agent.cv_analyzer import CVAnalyzer
from src.agent.models import analysis_temperature, create_models
from src.application.analyze_cv import AnalyzeCV
from src.config import Settings


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    # At the debug level these libraries log whole requests and messages with the text of a CV.
    for name in ("aio_pika", "aiormq", "aiobotocore", "botocore", "httpx", "openai", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def main(settings: Settings) -> None:
    publisher = EventPublisher(settings.rabbitmq_settings)
    analyze_cv = AnalyzeCV(
        S3FileStorage(settings.s3_settings),
        DoclingPdfReader(settings.docling_settings.do_ocr, settings.docling_settings.do_table_structure),
        CVAnalyzer(create_models(settings), analysis_temperature(settings)),
        publisher,
        settings.s3_settings.cv_max_upload_bytes,
    )
    task = asyncio.create_task(JobConsumer(settings.rabbitmq_settings, analyze_cv).run())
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
