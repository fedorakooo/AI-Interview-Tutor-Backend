"""Searches the logs of the services for secrets and personal data of the tests.

scripts/run_e2e.sh calls it after the tests with the output of "docker compose logs" on stdin and the names of the
services as arguments. It names the kind and the line of a finding and never prints the value.
"""

import json
import re
import sys
from collections.abc import Iterable, Mapping

# Values that are secret wherever they come from.
PATTERNS = {
    "JWT": re.compile(r"eyJ[\w-]{8,}\.[\w-]+"),
    "bearer token": re.compile(r"bearer\s+[\w.~+/-]{8,}", re.IGNORECASE),
    "token in a link": re.compile(r"[?&](?:\w+_)?token=[^&\s\"']+", re.IGNORECASE),
    # The length of secrets.token_urlsafe(32), which makes the tokens of invitations and downloads.
    "random token": re.compile(r"(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[a-z])(?=[\w-]*[A-Z])[\w-]{43}(?![\w-])"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    "password in a URL": re.compile(r"://[^:/\s]+:[^@/\s]+@"),
    "email address": re.compile(r"[\w.%+-]+@(?:[a-z\d-]+\.)+[a-z]{2,}", re.IGNORECASE),
}
# A shorter text could be an ordinary word of a log line.
MIN_TEXT_LENGTH = 8


def find_secrets(lines: Iterable[str], known: Mapping[str, Iterable[str]]) -> list[tuple[int, str]]:
    """Return the number of the line and the kind of every finding. known has the values of the run by their kind."""
    values = {kind: _spellings(texts) for kind, texts in known.items()}
    found = []
    for number, line in enumerate(lines, start=1):
        found += [(number, kind) for kind, pattern in PATTERNS.items() if pattern.search(line)]
        found += [(number, kind) for kind, texts in values.items() if any(text in line for text in texts)]
    return found


def _spellings(texts: Iterable[str]) -> set[str]:
    """Return the texts as they are and as JSON writes them."""
    chosen = {text for text in texts if len(text) >= MIN_TEXT_LENGTH}
    return chosen | {json.dumps(text)[1:-1] for text in chosen}


def read_known_values() -> dict[str, list[str]]:
    """Collect what the tests have sent: accounts, links and texts."""
    import httpx
    from api_client import FAKE_SES_URL, PASSWORD
    from scenario import CV_LINES
    from test_database_roles import run

    users = run("core_app", "SELECT email, username, phone_number, first_name || ' ' || second_name AS name FROM users")
    messages = [
        message
        for user in users
        for message in httpx.get(f"{FAKE_SES_URL}/messages", params={"to": user["email"]}, trust_env=False).json()
    ]
    answers = run(
        "interview_app",
        "SELECT payload ->> 'text' AS text FROM interview.session_events"
        " WHERE event_type IN ('candidate_message', 'interviewer_message')",
    )
    if not users or not messages or not answers:
        raise SystemExit("The stand has no accounts, emails or interviews, so the check would prove nothing")
    return {
        "password": [PASSWORD],
        "internal token": ["e2e-internal-token"],
        "account": [str(value) for user in users for value in user.values() if value],
        "token of an email": [token for item in messages for token in re.findall(r"token=(\S+)", item["text"])],
        "text of an interview": [row["text"] for row in answers if row["text"]],
        "text of a CV": list(CV_LINES),
        "text of the scenario": scenario_texts(),
    }


def scenario_texts() -> list[str]:
    """Return every text of scenario.py that is long enough to be a sentence and not a name of a topic."""
    import scenario

    def strings(value: object) -> Iterable[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list | tuple):
            for item in value:
                yield from strings(item)
        elif isinstance(value, scenario.Turn):
            yield from strings([value.question, value.answer, value.evidence])

    constants = [value for name, value in vars(scenario).items() if name.isupper()]
    return [text for text in strings(constants) if len(text) >= 20]


def split_by_service(output: Iterable[str], services: Iterable[str]) -> dict[str, list[str]]:
    """Return the lines of every service. Compose starts a line with the name of the container and a bar."""
    logs: dict[str, list[str]] = {service: [] for service in services}
    for line in output:
        name, _, text = line.partition("|")
        service = re.sub(r"-\d+$", "", name.strip())
        # Compose itself can write a warning between the logs.
        if service in logs:
            logs[service].append(text)
    return logs


def main(services: list[str]) -> int:
    logs = split_by_service(sys.stdin.read().splitlines(), services)
    known = read_known_values()
    problems = [f"{service}: the log is empty" for service, lines in logs.items() if not lines]
    for service, lines in logs.items():
        problems += [f"{service}: line {number} holds: {kind}" for number, kind in find_secrets(lines, known)]
    print("\n".join(problems) or f"The logs of {len(logs)} services hold no secrets and no personal data")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
