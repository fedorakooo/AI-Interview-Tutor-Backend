"""A quiz goes through the worker twice, for its questions and for an open answer, and hides the solutions till then."""

import json
from typing import Any
from uuid import uuid4

from api_client import ApiClient, wait_until
from scenario import QUIZ_ANSWER, QUIZ_FEEDBACK, QUIZ_OPEN_QUESTION, QUIZ_RUBRIC, QUIZ_SOLUTION

WORKER_TIMEOUT_SECONDS = 60


def with_key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid4())}


def test_quiz_from_the_order_to_the_result(api: ApiClient) -> None:
    _, token = api.sign_up_verified()
    [workspace] = api.call("GET", "/api/v1/workspaces", token=token)
    path = f"/api/v1/workspaces/{workspace['id']}"
    order = {"topic": {"title": "Python sets"}, "level": "junior", "language": "en", "question_count": 3}

    created = api.call("POST", f"{path}/quizzes", expect=201, token=token, headers=with_key(), json=order)
    assert (created["status"], created["questions"]) == ("generating", [])
    url = f"{path}/quizzes/{created['id']}"

    def read() -> dict[str, Any]:
        return api.call("GET", url, token=token)

    wait_until(lambda: read()["status"] != "generating", description="the quiz", timeout=WORKER_TIMEOUT_SECONDS)
    quiz = read()
    assert (quiz["status"], quiz["result"]["total"]) == ("ready", 3)
    *_, opened = quiz["questions"]
    first = quiz["questions"][0]
    assert opened["prompt"] == QUIZ_OPEN_QUESTION["prompt"]
    # The explanation, the reference and the points of the rubric all contain this text.
    assert QUIZ_SOLUTION not in json.dumps(quiz) and "correct_choice" not in json.dumps(quiz)
    assert all(item["solution"] is None for item in quiz["questions"])
    assert {key for item in quiz["questions"] for choice in item["choices"] for key in choice} == {"id", "text"}

    def answer(question: dict[str, Any], **body: Any) -> dict[str, Any]:
        attempts = f"{url}/questions/{question['id']}/attempts"
        return api.call("POST", attempts, expect=201, token=token, headers=with_key(), json=body)

    [right] = [choice["id"] for choice in first["choices"] if choice["text"] == "Right"]
    chosen = answer(first, choice_ids=[right])
    assert (chosen["attempt"]["score"], chosen["question"]["solution"]["correct_choice_ids"]) == (10, [right])
    sent = answer(opened, text=QUIZ_ANSWER)
    assert sent["attempt"]["status"] == "checking" and QUIZ_SOLUTION not in json.dumps(sent)

    def checked() -> dict[str, Any] | None:
        [attempt] = read()["questions"][-1]["attempts"]
        return attempt if attempt["status"] != "checking" else None

    graded = wait_until(checked, description="the check of the answer", timeout=WORKER_TIMEOUT_SECONDS)
    # The model gave the same quote for both points, and one quote proves one point.
    assert (graded["status"], graded["score"], graded["is_correct"]) == ("graded", 5, False)
    assert (graded["feedback"], graded["missed_points"]) == (QUIZ_FEEDBACK, QUIZ_RUBRIC[1:])
    done = read()
    assert done["result"] == {"total": 3, "answered": 2, "correct": 1, "is_finished": False}
    assert done["questions"][-1]["solution"]["reference_answer"] == QUIZ_OPEN_QUESTION["reference_answer"]
    assert done["questions"][1]["solution"] is None

    _, stranger = api.sign_up_verified()
    api.call("GET", url, expect=404, token=stranger)
    body = {"headers": with_key(), "json": {"choice_ids": [right]}}
    api.call("POST", f"{url}/questions/{first['id']}/attempts", expect=404, token=stranger, **body)
    api.call("DELETE", url, expect=404, token=stranger)

    # The trial has one quiz, and the deletion of a delivered one gives no other.
    refused = api.call("POST", f"{path}/quizzes", expect=409, token=token, headers=with_key(), json=order)
    assert refused["code"] == "QUIZ_LIMIT_EXCEEDED"
    api.call("DELETE", url, expect=204, token=token)
    usage = api.call("GET", f"{path}/billing/entitlements", token=token)["quizzes"]
    assert (usage["used"], usage["limit"]) == (1, 1)
    api.assert_llm_requests_expected()
