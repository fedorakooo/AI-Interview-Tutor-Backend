import argparse
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "workers/cv-analysis"
CASES = WORKER / "tests/fixtures/cv_samples/synthetic"
FAULT_MARK = "FAULT:"
TEMPERATURE = 0.2
MODELS = {"openai": "gpt-4o-mini", "openrouter": "openai/gpt-4o-mini", "google": "gemini-2.0-flash"}
KEY_VARIABLES = {"openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "google": "GOOGLE_API_KEY"}

DESCRIPTION = """Compare CV analysis through LangChain with CV analysis through libs/ai_providers.

run     analyse every synthetic CV with one implementation and save the results as JSON
report  compare two saved results with each other and with the expected data

Without --live the replies come from a local server: the expected data of each CV and a set of faulty replies.
With --live the CVs go to the provider named in --provider, with the key from its usual environment variable.
"""

REPLIES: dict[str, str | int] = {
    "missing-keys": json.dumps({"user_name": "Casey Example"}),
    "null-lists": json.dumps({"user_name": "Casey Example", "skills": None, "experience": [{"achievements": None}]}),
    "blank-strings": json.dumps({"user_name": "  ", "specialization": "QA", "experience": [{"company": ""}]}),
    "empty-object": "{}",
    "extra-key": json.dumps({"user_name": "Casey Example", "score": 100}),
    "invalid-link": json.dumps({"user_name": "Casey Example", "pet_projects": [{"name": "A", "link": "no link"}]}),
    "not-json": "I cannot do that.",
    "markdown-fence": '```json\n{"user_name": "Casey Example"}\n```',
    "http-400": 400,
    "http-401": 401,
    "http-429": 429,
    "http-500": 500,
}


class StubProvider(BaseHTTPRequestHandler):
    requests: list[dict[str, Any]] = []
    answers: dict[str, str | int] = {}
    provider = "openai"

    def log_message(self, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append({"path": self.path.split("?")[0], "body": body})
        text = json.dumps(body, ensure_ascii=False)
        reply = next(
            answer for mark, answer in self.answers.items() if json.dumps(mark, ensure_ascii=False)[1:-1] in text
        )
        if isinstance(reply, int):
            self._send({"error": {"message": "stub", "code": reply, "status": "STUB"}}, reply)
        elif "generateContent" in self.path:
            self._send(self._google(body, reply))
        else:
            message = {"role": "assistant", "content": reply, "refusal": None}
            choice = {"index": 0, "message": message, "finish_reason": "stop", "logprobs": None}
            if self.provider == "openrouter":
                choice["native_finish_reason"] = "stop"
            usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
            base = {"id": "stub", "object": "chat.completion", "created": 0, "model": body["model"]}
            self._send({**base, "provider": "stub", "choices": [choice], "usage": usage})

    @staticmethod
    def _google(body: dict[str, Any], reply: str) -> dict[str, Any]:
        part: dict[str, Any] = {"text": reply}
        if tools := body.get("tools"):
            declaration = next(iter(tools[0].values()))[0]
            try:
                part = {"functionCall": {"name": declaration["name"], "args": json.loads(reply)}}
            except json.JSONDecodeError:
                pass
        usage = {"promptTokenCount": 100, "candidatesTokenCount": 20, "totalTokenCount": 120}
        content = {"role": "model", "parts": [part]}
        return {"candidates": [{"content": content, "finishReason": "STOP", "index": 0}], "usageMetadata": usage}

    def _send(self, payload: object, status: int = 200) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def load_cases() -> dict[str, tuple[str, dict[str, Any]]]:
    return {
        path.stem: (path.read_text(encoding="utf-8"), json.loads(path.with_suffix(".json").read_text(encoding="utf-8")))
        for path in sorted(CASES.glob("*.md"))
    }


def load_prompt() -> str:
    namespace: dict[str, Any] = {}
    exec((WORKER / "src/agent/prompts.py").read_text(encoding="utf-8"), namespace)
    return namespace["SYSTEM_CV_PARSER_PROMPT"]


def build_analyze(implementation: str, provider: str, model: str, api_key: str, base_url: str | None) -> Any:
    if implementation == "legacy":
        from legacy import analyze, create_model

        llm = create_model(provider, model, api_key, base_url, TEMPERATURE)
        return lambda content: analyze(llm, load_prompt(), content)
    from current import create_analyze

    return create_analyze(provider, model, api_key, base_url, TEMPERATURE)


async def run(arguments: argparse.Namespace) -> None:
    cases = load_cases()
    inputs = {name: text for name, (text, _) in cases.items()}
    api_key, base_url, server = "stub-key", None, None
    if arguments.live:
        api_key = os.environ.get(KEY_VARIABLES[arguments.provider], "")
        if not api_key:
            sys.exit(f"Set {KEY_VARIABLES[arguments.provider]} for a live run")
    else:
        StubProvider.provider = arguments.provider
        inputs |= {name: f"{FAULT_MARK}{name}" for name in REPLIES}
        StubProvider.answers = {f"{FAULT_MARK}{name}": reply for name, reply in REPLIES.items()} | {
            text: json.dumps(expected, ensure_ascii=False) for text, expected in cases.values()
        }
        server = ThreadingHTTPServer(("127.0.0.1", 0), StubProvider)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{server.server_port}" + ("" if arguments.provider == "google" else "/v1")

    model = arguments.model or MODELS[arguments.provider]
    analyze = build_analyze(arguments.implementation, arguments.provider, model, api_key, base_url)
    results: dict[str, Any] = {}
    for name, content in inputs.items():
        StubProvider.requests.clear()
        try:
            outcome: dict[str, Any] = {"output": (await analyze(content)).model_dump(mode="json")}
        except Exception as exc:
            outcome = {"error": type(exc).__name__}
        results[name] = outcome | {"requests": list(StubProvider.requests)}
    if server is not None:
        server.shutdown()
    Path(arguments.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(results)} results to {arguments.output}")


def lost_fields(expected: Any, actual: Any, path: str = "") -> list[str]:
    """List the fields that have a value in the expected data and none in the actual data."""
    if expected in (None, [], {}):
        return []
    if actual in (None, [], {}, ""):
        return [path]
    if isinstance(expected, dict) and isinstance(actual, dict):
        return [lost for key in expected for lost in lost_fields(expected[key], actual.get(key), f"{path}.{key}")]
    if isinstance(expected, list) and isinstance(actual, list):
        lost = [f"{path}: {len(actual)} of {len(expected)} items"] if len(actual) < len(expected) else []
        for index, (left, right) in enumerate(zip(expected, actual, strict=False)):
            lost += lost_fields(left, right, f"{path}[{index}]")
        return lost
    return []


def report(arguments: argparse.Namespace) -> None:
    legacy, current = (json.loads(Path(path).read_text(encoding="utf-8")) for path in arguments.results)
    cases = load_cases()
    failed = False
    for name in legacy:
        old, new = legacy[name], current[name]
        same = old.get("output") == new.get("output") and ("error" in old) == ("error" in new)
        calls = f"{len(old['requests'])}/{len(new['requests'])}"
        outcome = f"{old.get('error', 'ok')} / {new.get('error', 'ok')}"
        print(f"{name}: {'same' if same else 'DIFFERENT'}; legacy/current: {outcome}; requests {calls}")
        if name in cases:
            lost_in_new = lost_fields(cases[name][1], new.get("output"))
            for label, result in (("legacy", old), ("current", new)):
                for field in lost_fields(cases[name][1], result.get("output")):
                    print(f"  {label} lost {field or 'everything'}")
            failed |= bool(lost_in_new)
        if not same and "output" in old and "output" in new:
            for key in old["output"]:
                if old["output"][key] != new["output"][key]:
                    print(f"  {key}: {old['output'][key]!r}\n    -> {new['output'][key]!r}")
    print(
        "Fields are lost in the current implementation" if failed else "No field is lost in the current implementation"
    )
    sys.exit(failed)


def main() -> None:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    run_parser = commands.add_parser("run")
    run_parser.add_argument("implementation", choices=["legacy", "current"])
    run_parser.add_argument("output")
    run_parser.add_argument("--provider", choices=list(MODELS), default="openai")
    run_parser.add_argument("--model")
    run_parser.add_argument("--live", action="store_true")
    run_parser.set_defaults(handler=lambda arguments: asyncio.run(run(arguments)))
    report_parser = commands.add_parser("report")
    report_parser.add_argument("results", nargs=2, metavar="RESULT", help="legacy result, then current result")
    report_parser.set_defaults(handler=report)
    arguments = parser.parse_args()
    arguments.handler(arguments)


if __name__ == "__main__":
    main()
