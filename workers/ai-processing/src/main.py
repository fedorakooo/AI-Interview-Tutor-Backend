import asyncio
import logging
import signal

from ai_providers import AiModels
from shared_models.messaging import QuizAnswerCheckRequested, QuizRequested, ReportTextsRequested, TextRequested

from src.adapters.event_publisher import EventPublisher
from src.adapters.platform_core import PlatformCoreTasks, create_client
from src.adapters.task_consumer import TaskConsumer
from src.agent.answer_checker import AnswerChecker
from src.agent.quiz_writer import QuizWriter
from src.agent.report_writer import ReportWriter
from src.agent.text_writer import TextWriter
from src.application.quiz_tasks import CheckQuizAnswer, WriteQuiz
from src.application.write_report_texts import WriteReportTexts
from src.application.write_text import WriteText
from src.config import Settings


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    # At the debug level these libraries log whole requests and messages with the quotes of a person.
    for name in ("aio_pika", "aiormq", "httpcore", "httpx", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def main(settings: Settings) -> None:
    report_models = AiModels(settings.report_models, settings.ai_provider)
    text_models = AiModels(settings.text_models or settings.report_models, settings.ai_provider)
    quiz_models = AiModels(settings.quiz_models or settings.report_models, settings.ai_provider)
    for models in (report_models, text_models, quiz_models):
        models.ensure_configured()
    queues = settings.rabbitmq
    publisher = EventPublisher(settings.rabbitmq)
    async with create_client(settings.platform_core) as client:
        tasks = PlatformCoreTasks(client)
        write_texts = WriteReportTexts(tasks, ReportWriter(report_models), publisher)
        write_text = WriteText(tasks, TextWriter(text_models), publisher)
        reports = TaskConsumer(queues, queues.report_writer_queue_name, ReportTextsRequested, write_texts)
        texts = TaskConsumer(queues, queues.text_writer_queue_name, TextRequested, write_text)
        write_quiz = WriteQuiz(tasks, QuizWriter(quiz_models), publisher)
        check_answer = CheckQuizAnswer(tasks, AnswerChecker(quiz_models), publisher)
        quizzes = TaskConsumer(queues, queues.quiz_writer_queue_name, QuizRequested, write_quiz)
        answers = TaskConsumer(queues, queues.quiz_checker_queue_name, QuizAnswerCheckRequested, check_answer)
        task = asyncio.gather(reports.run(), texts.run(), quizzes.run(), answers.run())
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
