"""Deterministic replacement for the OpenAI API.

It implements only what the services call: chat completions with a JSON schema (analyze-service), and responses
with an output tool, a JSON schema or streamed text (platform-core, interview-service, ai-processing-service).
A reply depends only on the request and on scenario.py.
A request that does not match the scenario gets HTTP 400 and is listed at GET /unexpected.
GET /calls lists the usage of every reply that was sent to the end.
GET /interview-requests lists the level and the language of every request about a question of an interview.
"""

import json
import re
import time

from scenario import (
    CLOSING,
    CV_DATA,
    CV_PHRASE,
    HINT,
    HINT_REQUEST,
    INTERVIEW_SETTINGS,
    JOB_ANSWER,
    JOB_DRAFT,
    JOB_QUOTE,
    JOB_TEXT,
    JOB_VERDICTS,
    QUIZ_CHOICES,
    QUIZ_FEEDBACK,
    QUIZ_OPEN_QUESTION,
    QUIZ_QUOTE,
    REPORT_SUMMARY,
    RUSSIAN_QUESTION,
    RUSSIAN_REQUEST,
    RUSSIAN_SUMMARY,
    TOPIC_GUIDANCE,
    TURNS,
    WRITTEN_TEXT,
)

from fakes.http import FakeHandler, serve

# Slow enough for a test to reconnect in the middle of a message, and well below the 2 seconds that the interview
# service waits for a reply in progress.
DELTA_DELAY_SECONDS = 0.1
USAGE = {
    "input_tokens": 1,
    "input_tokens_details": {"cached_tokens": 0},
    "output_tokens": 1,
    "output_tokens_details": {"reasoning_tokens": 0},
    "total_tokens": 2,
}
# The data of a report is JSON inside of the JSON of the request, so its quotation marks are escaped.
QUESTION_COUNT = re.compile(r"number_of_questions\W+(\d+)")
TOPIC_ID = re.compile(r'\\"topic_id\\": \\"([\w-]+)\\"')
TARGET_ID = re.compile(r"Target focus id: ([\w-]+)")
# The topic with its level, and the language, in the prompts of Interview Runtime. A line break is escaped in JSON.
INTERVIEW_PROMPTS = {
    "question": (
        re.compile(r"Topic to explore: (.+?)\. Goal: .*?\\nExpected level: (\w+)\."),
        re.compile(r"Conduct the interview in this language: (\w+)\."),
    ),
    "evaluation": (
        re.compile(r"\\nSkill: (.+?) \(expected level: (\w+)\)"),
        re.compile(r"Interview language: (\w+)"),
    ),
    "hint": (re.compile(r"\\nTopic: (.+?)\\nExpected level: (\w+)\\n"), re.compile(r"Language: (\w+)")),
}
# These two messages are about no topic, so they have no level.
OTHER_MESSAGES = ("Task: greet the candidate briefly", "say that the interview is finished")
UNEXPECTED: list[str] = []
CALLS: list[dict] = []
INTERVIEW_REQUESTS: list[dict] = []


class UnexpectedRequestError(Exception):
    pass


def quiz_question(number: int) -> dict:
    return {"type": "single_choice", "prompt": f"Scripted question {number}?", **QUIZ_CHOICES}


def check_interview_settings(kind: str, prompt: str) -> str:
    """Refuse a request that has lost the level or the language of its interview, and return the name of its topic."""
    topic_pattern, language_pattern = INTERVIEW_PROMPTS[kind]
    topic, language = topic_pattern.search(prompt), language_pattern.search(prompt)
    if topic is None or language is None:
        raise UnexpectedRequestError(f"{kind} without the topic, the level or the language of the interview")
    skill, found = topic[1], (topic[2], language[1])
    if found != (expected := INTERVIEW_SETTINGS.get(skill, found)):
        raise UnexpectedRequestError(f"{kind} about {skill} has the level and the language {found}, not {expected}")
    INTERVIEW_REQUESTS.append({"kind": kind, "level": found[0], "language": found[1]})
    return skill


def job_evaluation(skill: str, prompt: str) -> dict:
    evidence = {
        "focus_id": TARGET_ID.findall(prompt)[-1],
        "level": JOB_VERDICTS[skill],
        "matched_signals": [],
        "quotes": [JOB_QUOTE],
        "reasoning": "Starts with the plan.",
    }
    return {"answer_was_complete": True, "evidence": [evidence], "covered_must_cover": []}


def structured_output(fields: set[str], prompt: str) -> dict:
    """Pick the scripted object for the requested schema, identified by its field names."""
    if "answer_was_complete" in fields:
        skill = check_interview_settings("evaluation", prompt)
        if skill in JOB_VERDICTS and JOB_ANSWER in prompt:
            return job_evaluation(skill, prompt)
        turns = [turn for turn in TURNS if turn.answer in prompt]
        if len(turns) != 1:
            raise UnexpectedRequestError(f"evaluation matches {len(turns)} scripted answers")
        return {
            "answer_was_complete": turns[0].evidence is not None,
            "evidence": [turns[0].evidence] if turns[0].evidence else [],
            "covered_must_cover": list(turns[0].covered_must_cover),
        }
    if "topic_texts" in fields:
        if "Language of the report: Russian" in prompt:
            summary = RUSSIAN_SUMMARY
            texts = {"explanation": "Вопрос пропущен.", "improvement": "Повторите основы темы."}
        elif "Language of the report: English" in prompt:
            summary = REPORT_SUMMARY
            texts = {"explanation": "The answer names the right tool.", "improvement": "Practise with a real case."}
        else:
            raise UnexpectedRequestError("report request without the language of the interview")
        return {
            "summary": summary,
            "topic_texts": [{"topic_id": topic_id, **texts} for topic_id in TOPIC_ID.findall(prompt)],
        }
    if {"topics", "custom_questions"} <= fields:
        if JOB_TEXT not in prompt:
            raise UnexpectedRequestError("training draft request without the scripted text")
        return JOB_DRAFT
    if fields == {"topics"}:
        # The answer leaves the other topics out, and Core keeps them without the texts of the model.
        return {"topics": [{"topic_number": 1, "guidance": TOPIC_GUIDANCE}]}
    if "user_name" in fields:
        if CV_PHRASE not in prompt:
            raise UnexpectedRequestError("CV request without the text of the test PDF")
        return CV_DATA
    if fields == {"matches"}:
        # No topic of the scenario has an equal one in the catalogue.
        return {"matches": []}
    if fields == {"questions"}:
        count = int(QUESTION_COUNT.findall(prompt)[-1])
        return {"questions": [*(quiz_question(number) for number in range(1, count)), QUIZ_OPEN_QUESTION]}
    if fields == {"covered", "false_statements", "feedback"}:
        if QUIZ_QUOTE not in prompt:
            raise UnexpectedRequestError("a check of an answer that is not scripted")
        # The same words for the second point must not count.
        covered = [{"point": point, "quote": QUIZ_QUOTE} for point in (1, 2)]
        return {"covered": covered, "false_statements": [], "feedback": QUIZ_FEEDBACK}
    if fields == {"text"}:
        return {"text": WRITTEN_TEXT}
    raise UnexpectedRequestError(f"unknown output schema with fields {sorted(fields)}")


def interviewer_text(prompt: str) -> str:
    """Return the message that follows the answers already in the conversation."""
    if not any(message in prompt for message in OTHER_MESSAGES):
        check_interview_settings("question", prompt)
    if RUSSIAN_REQUEST in prompt:
        return RUSSIAN_QUESTION
    answered = sum(turn.answer in prompt for turn in TURNS)
    return TURNS[answered].question if answered < len(TURNS) else CLOSING


def response_object(body: dict, output: list[dict], status: str = "completed") -> dict:
    return {
        "id": "resp_e2e",
        "object": "response",
        "created_at": 0,
        "status": status,
        "model": body["model"],
        "output": output,
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": USAGE if status == "completed" else None,
    }


def text_output(text: str) -> dict:
    part = {"type": "output_text", "text": text, "annotations": [], "logprobs": []}
    return {"type": "message", "id": "msg_e2e", "role": "assistant", "status": "completed", "content": [part]}


def output_schema(body: dict) -> dict | None:
    """Return the JSON schema that the text of a response must follow."""
    text_format = body.get("text", {}).get("format", {})
    return text_format["schema"] if text_format.get("type") == "json_schema" else None


def record_call(model: str) -> None:
    CALLS.append({"model": model, "input_tokens": USAGE["input_tokens"], "output_tokens": USAGE["output_tokens"]})


class LlmHandler(FakeHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_json({"status": "ok"})
        elif self.path == "/unexpected":
            self.send_json(UNEXPECTED)
        elif self.path == "/calls":
            self.send_json(CALLS)
        elif self.path == "/interview-requests":
            self.send_json(INTERVIEW_REQUESTS)
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        raw = self.read_body()
        body = json.loads(raw)
        try:
            if self.path == "/v1/chat/completions":
                self._chat_completion(body, raw)
            elif self.path == "/v1/responses":
                self._response(body, raw)
            else:
                raise UnexpectedRequestError(f"unsupported path {self.path}")
        except UnexpectedRequestError as exc:
            UNEXPECTED.append(str(exc))
            self.send_json({"error": {"message": str(exc), "type": "invalid_request_error"}}, 400)

    def _chat_completion(self, body: dict, prompt: str) -> None:
        response_format = body.get("response_format", {})
        if response_format.get("type") != "json_schema" or body.get("stream"):
            raise UnexpectedRequestError("chat completion without a JSON schema")
        fields = set(response_format["json_schema"]["schema"]["properties"])
        message = {"role": "assistant", "content": json.dumps(structured_output(fields, prompt)), "refusal": None}
        record_call(body["model"])
        self.send_json(
            {
                "id": "chatcmpl-e2e",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "stop", "logprobs": None}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )

    def _response(self, body: dict, prompt: str) -> None:
        tools = body.get("tools") or []
        if body.get("stream") and not tools:
            self._stream_text(body, interviewer_text(prompt))
        elif len(tools) == 1 and not body.get("stream"):
            arguments = structured_output(set(tools[0]["parameters"]["properties"]), prompt)
            call = {
                "type": "function_call",
                "id": "fc_e2e",
                "call_id": "call_e2e",
                "name": tools[0]["name"],
                "arguments": json.dumps(arguments),
                "status": "completed",
            }
            record_call(body["model"])
            self.send_json(response_object(body, [call]))
        elif not tools and not body.get("stream") and (schema := output_schema(body)):
            reply = json.dumps(structured_output(set(schema["properties"]), prompt))
            record_call(body["model"])
            self.send_json(response_object(body, [text_output(reply)]))
        elif not tools and not body.get("stream"):
            # JSON may escape the text, but this phrase has only ASCII characters.
            if HINT_REQUEST not in prompt:
                raise UnexpectedRequestError("a request for a text that is not a hint")
            check_interview_settings("hint", prompt)
            record_call(body["model"])
            self.send_json(response_object(body, [text_output(HINT)]))
        else:
            raise UnexpectedRequestError(f"unsupported response request with {len(tools)} tools")

    def _stream_text(self, body: dict, text: str) -> None:
        item = text_output(text)
        [part] = item["content"]
        position = {"item_id": "msg_e2e", "output_index": 0, "content_index": 0}
        events = [
            {"type": "response.created", "response": response_object(body, [], "in_progress")},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {**item, "status": "in_progress", "content": []},
            },
            {"type": "response.content_part.added", **position, "part": {**part, "text": ""}},
            *(
                {"type": "response.output_text.delta", **position, "delta": word, "logprobs": []}
                for word in text.split(" ")
            ),
            {"type": "response.output_text.done", **position, "text": text, "logprobs": []},
            {"type": "response.content_part.done", **position, "part": part},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": response_object(body, [item])},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        first_delta = True
        for number, event in enumerate(events):
            if event["type"] == "response.output_text.delta":
                event["delta"] = event["delta"] if first_delta else f" {event['delta']}"
                first_delta = False
                time.sleep(DELTA_DELAY_SECONDS)
            payload = json.dumps({**event, "sequence_number": number})
            if event["type"] == "response.completed":
                record_call(body["model"])
            self.wfile.write(f"event: {event['type']}\ndata: {payload}\n\n".encode())
            self.wfile.flush()


if __name__ == "__main__":
    serve(LlmHandler)
