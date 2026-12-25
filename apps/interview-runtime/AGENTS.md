# Interview Runtime

Follow the [backend instructions](../../AGENTS.md). Run `make test-unit SERVICE=interview-runtime`
from the repository root. Check [layer constraints](tests/unit_tests/test_architecture.py) before moving code.

## Boundaries

- Keep employer and vacancy concepts in legacy adapters. Use session_id internally.
- Use I-prefixed ports and inject dependencies through the composition root. Keep public services independent.
- Preserve the original session context on reconnect. Check access again and reject erased sessions.
- Only the latest connection epoch may write. Redis locks alone cannot guarantee this.
- Use append_many for atomic journal and outbox writes. Keep evidence with coverage and completion
  with its closing message. Acknowledge completion only after commit.
- Persist model usage even if the answer is discarded. Never disclose reference answers in hints or after skips.
- Preserve WebSocket replay, deduplication and the session_replaced close code 4409.

## Errors and tests

- Raise InterviewServiceError subclasses in domain and application code. Translate driver errors in adapters.
- Extend [error mapping](src/api/errors/error_mapping.py) and its completeness test for new errors.
  HTTPException for the internal service token belongs in the API layer.
- Keep logging outside domain. Use tests/fakes for new ports and substitute the model in agent tests.
- Test WebSocket behavior with the application container and fakes.
- Integration tests erase the target database. Use isolated PostgreSQL and Redis and a database ending in _test.
- Until step 5.12, verify verdict changes against [shared cases](../../libs/contracts/tests/session_results/verdicts.json)
  in both Core and Runtime. Regenerate intentionally with `poetry run python -m tests.fakes.verdict_samples`
  from this directory when the rules change.
