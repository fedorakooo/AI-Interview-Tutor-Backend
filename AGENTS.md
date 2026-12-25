# Backend instructions

## Development

- Use Python 3.12 and Poetry 2. Run `make help` from the repository root.
- Run `make setup SERVICE=platform-core` for one component or omit SERVICE for all.
- Run `make check-fast` during development and `make check` before handoff.
- Use [README](README.md) for prerequisites, test isolation and Docker commands.

## Architecture

- Core modules import each other through public.py. Keep domain code independent of storage and frameworks.
- Core, Runtime and workers exchange contracts. Only libs/ai_providers may import AI SDKs.
- Run `python tests/architecture/checker.py` before committing. See [rules](tests/architecture/checker.py).
  Never add exceptions. Remove resolved entries from [exceptions](tests/architecture/exceptions.toml).
- Keep one writer per table. Mark temporary hiring code with `TEMP(step-5.12): reason`.
- Never log tokens, CV contents, candidate answers or personal information.

## Code style

- Use descriptive names and type hints. Skip file summaries, decorative dividers and obvious comments.
- Explain non-obvious constraints, workarounds and failure modes next to the relevant operation.
- Give ports, service interfaces and their methods a short English purpose or guarantee.
  Describe the condition for domain errors. Prefer one sentence, without restating parameter types.
- Avoid repeating contracts on implementations. Document other public operations only where intent is unclear.
- Preserve API schema metadata, prompt strings, tool directives and operational instructions for migrations and CLIs.

## Testing

- Run `make test-unit SERVICE=interview-runtime` or select another component below.
- Unit tests use fakes without network or live models. Integration tests require disposable dependencies.
- For a message change, add a new sample to [message_samples](libs/contracts/tests/message_samples/).
  Never edit stored samples. Run `make test-unit SERVICE=contracts` and affected consumer tests.

## Git

- Default to `feat/<short-kebab-case-description>`. Choose commit type independently of the branch.
- Use `<type>(<service-name>): <Description>` with a capitalized English imperative verb.
  Choose feat, fix, refactor, test, docs, chore or ci. Split independent changes by component.
- Use the changed component's scope below, even when Compose uses an older name.
  For infrastructure use the affected component, e.g. postgres or e2e.
- Never add Codex as co-author. Verify branch, subjects, authors and trailers before pushing.
- Commit README, docs, plans, handoffs or AGENTS.md only with explicit documentation commit permission.

| Scope | Path |
| --- | --- |
| platform-core | apps/platform-core |
| interview-runtime | apps/interview-runtime |
| cv-analysis-worker | workers/cv-analysis |
| ai-processing-worker | workers/ai-processing |
| notification-worker | workers/notification |
| user-management-service | user-management-service |
| contracts | libs/contracts |
| ai-providers | libs/ai_providers |
| jwt-handler | libs/jwt_handler |

## References

Start with the [index](docs/index.md), [glossary](GLOSSARY.md) and relevant [decisions](docs/adr/).
Follow the [domain guide](docs/agents/domain.md), [GitHub Issues guide](docs/agents/issue-tracker.md)
and [triage labels](docs/agents/triage-labels.md) when working in those areas.
