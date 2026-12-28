"""A deleted account leaves nothing personal in any database schema, in the storage of the files and in Redis."""

import os
import socket
from collections import Counter
from random import choices
from string import ascii_lowercase
from uuid import uuid4

from api_client import ApiClient, has_file, wait_until
from cv_pdf import build_cv_pdf
from interview_client import InterviewClient
from scenario import CV_PHRASE, TURNS
from test_database_roles import SCHEMAS, run
from test_interview_lifecycle import Interview, start_own_interview

PROFILE = "/api/v1/user/me/"
ERASURE_TIMEOUT_SECONDS = 90
# The id leads to nobody without the account, and both tables prove what was done with the data.
TABLES_WITH_THE_USER_ID = {"public.account_deletions", "public.audit_records"}
READ_EVERYTHING = """
local found = {}
for index, key in ipairs(redis.call('KEYS', '*')) do found[index] = key .. ' ' .. redis.call('GET', key) end
return found
"""


def find_rows(text: str) -> Counter[str]:
    """Count the rows with the text in every table of all services. Only the owner of the tables sees every row."""
    tables = run(
        "migrator",
        "SELECT format('%I.%I', schemaname, tablename) AS name FROM pg_tables"
        f" WHERE schemaname IN ({', '.join(f"'{schema}'" for schema in SCHEMAS)})",
    )
    counts = " UNION ALL ".join(
        f"SELECT '{table['name']}' AS name, count(*) AS rows FROM {table['name']} AS item"
        f" WHERE strpos(lower(item::text), lower('{text}')) > 0"
        for table in tables
    )
    return Counter({row["name"]: row["rows"] for row in run("migrator", counts) if row["rows"]})


def read_redis() -> list[str]:
    """Return every key with its value. A key of another type than a string fails the command."""
    with socket.create_connection((os.environ["REDIS_HOST"], int(os.environ["REDIS_PORT"])), timeout=10) as connection:
        with connection.makefile("rwb") as stream:

            def send(*parts: str) -> None:
                stream.write(b"*%d\r\n" % len(parts))
                for part in parts:
                    stream.write(b"$%d\r\n%s\r\n" % (len(part.encode()), part.encode()))
                stream.flush()

            send("AUTH", os.environ["REDIS_USER"], os.environ["REDIS_USER_PASSWORD"])
            assert stream.readline() == b"+OK\r\n"
            send("EVAL", READ_EVERYTHING, "0")
            header = stream.readline()
            assert header.startswith(b"*"), "Redis has refused the command"
            items = []
            for _ in range(int(header[1:])):
                size = int(stream.readline()[1:])
                items.append(stream.read(size + 2)[:-2].decode(errors="replace"))
            return items


def finish_interview(api: ApiClient, email: str, token: str, answer: str) -> Interview:
    interview = start_own_interview(api, email, token)
    with InterviewClient(interview.token) as client:
        client.read_messages(1)
        client.send_answer(answer)
        client.read_messages(1)
        client.send_skip(str(uuid4()))
        client.read_messages(1)
        client.send_end()
        client.read_session_completed()
    wait_until(lambda: interview.report()["status"] == "ready", description="the report", timeout=90)
    return interview


def test_nothing_personal_is_left_after_the_deletion_of_an_account(api: ApiClient) -> None:
    # The fake model reads the same phrase in the CV of every test.
    others = find_rows(CV_PHRASE)
    user, token = api.sign_up_verified()
    # A name has no digits.
    first_name, second_name = (prefix + "".join(choices(ascii_lowercase, k=10)) for prefix in ("First", "Second"))
    api.call("PATCH", PROFILE, token=token, json={"first_name": first_name, "second_name": second_name})
    answer = f"{TURNS[0].answer} {uuid4().hex}"
    interview = finish_interview(api, user["email"], token, answer)
    api.upload_cv(token, interview.workspace_id, (f"{second_name}.pdf", build_cv_pdf(), "application/pdf"))
    tokens = api.log_in(user["username"])
    refreshed = api.call("POST", "/api/v1/auth/refresh", data={"refresh_token": tokens["refresh_token"]})

    texts = [user["email"], user["username"], user["phone_number"], first_name, second_name, answer]
    ids = [interview.session_id, interview.workspace_id]
    # The scan has to see the person first, also in the tables with row level security and in the other schemas.
    assert {"public.users"} == set(find_rows(user["email"]))
    assert {"public.cv_documents", "public.interview_sessions", "public.users"} <= set(find_rows(user["id"]))
    assert {"interview.session_events"} == set(find_rows(answer))
    assert find_rows(CV_PHRASE) - others == Counter({"public.cv_documents": 1})
    assert has_file(f"cvs/{user['id']}/")
    assert read_redis(), "The refresh has stored the hash of the used token"

    api.call("DELETE", PROFILE, expect=204, token=refreshed["access_token"])
    wait_until(
        lambda: not has_file(f"cvs/{user['id']}/") and not find_rows(answer),
        description="the deletion of the CV file and of the interview",
        timeout=ERASURE_TIMEOUT_SECONDS,
    )

    assert {text: found for text in texts if (found := find_rows(text))} == {}
    assert find_rows(CV_PHRASE) - others == Counter()
    assert set(find_rows(user["id"])) == TABLES_WITH_THE_USER_ID
    # The mark of an erased session holds only its id, so a late write cannot bring the interview back.
    left = [name for name in find_rows(interview.session_id) if name.startswith("interview.session")]
    assert left == ["interview.sessions"]
    [mark] = run("migrator", f"SELECT erased_at FROM interview.sessions WHERE session_id = '{interview.session_id}'")
    assert mark["erased_at"] is not None
    assert not [item for item in read_redis() if any(text in item for text in [*texts, *ids, user["id"]])]
