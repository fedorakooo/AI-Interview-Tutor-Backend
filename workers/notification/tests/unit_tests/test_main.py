import logging

from src.main import configure_logging


def test_debug_level_does_not_reach_the_libraries_that_log_content() -> None:
    root = logging.getLogger()
    level = root.level
    try:
        root.setLevel("DEBUG")
        configure_logging("DEBUG")
        for name in ("aio_pika", "aiormq.connection", "botocore.endpoint", "boto3", "urllib3.connectionpool"):
            assert not logging.getLogger(name).isEnabledFor(logging.INFO), name
    finally:
        root.setLevel(level)
