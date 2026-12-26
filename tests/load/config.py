import argparse
import math
import random
import shlex
from dataclasses import dataclass, replace
from typing import Any, Self

# Standard normal quantile of 95 %.
Z95 = 1.6449
MAX_LATENCY_SECONDS = 25.0
# A training template allows no more questions and minutes than this.
MAX_QUESTIONS = 30
TEMPLATE_MINUTES = 60
# The template must not end an interview by time before the planned questions are asked.
SPARE_MINUTES = 15


@dataclass(frozen=True)
class Latency:
    """A log-normal delay in seconds, described by its median and 95th percentile."""

    median: float
    p95: float

    @classmethod
    def parse(cls, value: str) -> Self:
        try:
            median, p95 = (float(part) for part in value.split(":"))
        except ValueError:
            raise argparse.ArgumentTypeError(f"{value!r} is not MEDIAN:P95 in seconds") from None
        if not 0 < median <= p95 <= MAX_LATENCY_SECONDS:
            raise argparse.ArgumentTypeError(f"needs 0 < median <= p95 <= {MAX_LATENCY_SECONDS:.0f}")
        return cls(median, p95)

    def sample(self, rng: random.Random) -> float:
        sigma = math.log(self.p95 / self.median) / Z95
        return min(rng.lognormvariate(math.log(self.median), sigma), MAX_LATENCY_SECONDS)

    def __str__(self) -> str:
        return f"{self.median:g}:{self.p95:g}"


@dataclass(frozen=True)
class LoadConfig:
    preset: str
    sessions: int
    duration_seconds: int
    turn_seconds: float
    ramp_seconds: float
    disconnect_share: float = 0.1
    seed: int = 1
    # Assumed latency of a small hosted model. These are not measurements of a provider.
    evaluation_latency: Latency = Latency(2.0, 4.5)
    first_token_latency: Latency = Latency(0.7, 1.8)
    token_interval: Latency = Latency(0.03, 0.08)
    report_latency: Latency = Latency(8.0, 15.0)

    @property
    def question_count(self) -> int:
        """Questions of the template. The introduction comes on top, because the interviews have no CV."""
        return min(max(round(self.duration_seconds / self.turn_seconds) - 1, 1), MAX_QUESTIONS)

    @property
    def answer_count(self) -> int:
        return self.question_count + 1

    @property
    def disconnecting_sessions(self) -> int:
        if self.disconnect_share == 0:
            return 0
        return max(round(self.sessions * self.disconnect_share), 1)

    def command(self) -> str:
        """Return the command that repeats this run, with every parameter written out."""
        arguments = [
            *("--preset", self.preset),
            *("--sessions", str(self.sessions)),
            *("--duration", str(self.duration_seconds)),
            *("--turn-seconds", f"{self.turn_seconds:g}"),
            *("--ramp-seconds", f"{self.ramp_seconds:g}"),
            *("--disconnect-share", f"{self.disconnect_share:g}"),
            *("--seed", str(self.seed)),
            *("--evaluation-latency", str(self.evaluation_latency)),
            *("--first-token-latency", str(self.first_token_latency)),
            *("--token-interval", str(self.token_interval)),
            *("--report-latency", str(self.report_latency)),
        ]
        return shlex.join(["bash", "scripts/run_load.sh", *arguments])

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        latencies = {name: Latency(**data[name]) for name in LATENCY_FIELDS}
        return cls(**{**data, **latencies})


LATENCY_FIELDS = ("evaluation_latency", "first_token_latency", "token_interval", "report_latency")

PRESETS = {
    "full": LoadConfig("full", sessions=20, duration_seconds=1800, turn_seconds=60, ramp_seconds=30),
    # 300 replies give a p95 that is right within about 2.5 percentile points.
    "acceptance": LoadConfig("acceptance", sessions=20, duration_seconds=300, turn_seconds=20, ramp_seconds=20),
    "headroom": LoadConfig("headroom", sessions=50, duration_seconds=300, turn_seconds=30, ramp_seconds=20),
    "smoke": LoadConfig("smoke", sessions=4, duration_seconds=60, turn_seconds=10, ramp_seconds=3),
}


def parse_config(arguments: list[str]) -> LoadConfig:
    parser = argparse.ArgumentParser(prog="scripts/run_load.sh", allow_abbrev=False)
    parser.add_argument("--preset", choices=PRESETS, default="smoke", help="base values (default: smoke)")
    parser.add_argument("--sessions", type=int, help="number of concurrent interviews")
    parser.add_argument(
        "--duration", type=int, dest="duration_seconds", help="planned length of one interview, seconds"
    )
    parser.add_argument("--turn-seconds", type=float, help="target time from one candidate answer to the next")
    parser.add_argument("--ramp-seconds", type=float, help="time over which the interviews start")
    parser.add_argument("--disconnect-share", type=float, help="share of interviews that lose the connection, 0 to 1")
    parser.add_argument("--seed", type=int, help="seed of latencies, texts, pauses and disconnects")
    parser.add_argument("--evaluation-latency", type=Latency.parse, metavar="MEDIAN:P95")
    parser.add_argument("--first-token-latency", type=Latency.parse, metavar="MEDIAN:P95")
    parser.add_argument("--token-interval", type=Latency.parse, metavar="MEDIAN:P95")
    parser.add_argument("--report-latency", type=Latency.parse, metavar="MEDIAN:P95")
    values = {name: value for name, value in vars(parser.parse_args(arguments)).items() if value is not None}
    config = replace(PRESETS[values.pop("preset")], **values)

    if not 1 <= config.sessions <= 200:
        parser.error("--sessions must be between 1 and 200")
    longest = (TEMPLATE_MINUTES - SPARE_MINUTES) * 60
    if not 30 <= config.duration_seconds <= longest:
        parser.error(f"--duration must be between 30 and {longest} seconds")
    if config.turn_seconds < 5:
        parser.error("--turn-seconds must be at least 5")
    if not 0 <= config.ramp_seconds <= config.duration_seconds / 2:
        parser.error("--ramp-seconds must be between 0 and half of the duration")
    if not 0 <= config.disconnect_share <= 1:
        parser.error("--disconnect-share must be between 0 and 1")
    return config
