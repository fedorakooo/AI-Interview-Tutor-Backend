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
- Keep one writer per table. Use read_subscription for plan limits to respect self-hosted mode.
- Never log tokens, CV contents, candidate answers or personal information.

## Naming and structure

- Choose unambiguous names that describe the domain. Prefer full words to abbreviations unless the short form is
  standard in context, such as HTTP or ID. Use verbs for actions and nouns for values, classes and constants.
- Give each function, method and class one responsibility. Split complex operations into focused steps and group
  related code by feature.
- Reuse logic that implements the same rule. Prefer the simplest solution that meets the requirement.
  Avoid wrappers and abstractions that only anticipate future use.
- When adding or moving a directory or entry point, update the [project map](CLAUDE.md) in the same change.
- Use snake_case for functions, methods and variables, PascalCase for classes and UPPER_SNAKE_CASE for constants.
  Keep established protocol names and public contract fields.
- Keep business rules in their owning module. Reuse its public operations across modules. Keep transport and storage
  details in adapters.

## Code style

- Follow PEP 8, Black and Ruff with 120 characters per line. Use descriptive names and type hints.
- Write code, comments, names and commit messages in English. Other languages appear only in localized content and its tests.
- Keep behavior consistent with the name. Make side effects explicit.
- Return early. Handle the exceptional case first with `return`, `raise` or `continue`. Do not wrap the main path in
  `if`, and do not add `else` after a jump.
- Start a file with code. No file descriptions, module docstrings or header comments. Shebangs, tool directives, licences and notices
  of generated files are allowed.
  Alembic revisions keep their docstring, because `alembic history` shows it.
- Skip decorative dividers, obvious comments, and adjectives or adverbs without technical information.
- Explain non-obvious constraints, workarounds and failure modes next to the relevant operation.
- Give ports, service interfaces and their methods a short English purpose or guarantee.
  Describe the condition for domain errors. Prefer one sentence, without restating parameter types.
- Avoid repeating contracts on implementations. Document other public operations only where intent is unclear.
- Preserve API schema metadata, prompt strings and tool directives. Put usage in `--help` or a README.
- `make conventions` checks file headers, and Ruff checks names (`N`) and early returns (`RET`).

## Testing

- Run `make test-unit SERVICE=interview-runtime` or select another [component](CLAUDE.md#commit-scopes).
- Unit tests use fakes without network or live models. Integration tests require disposable dependencies.
- For a message change, add a new sample to [message_samples](libs/contracts/tests/message_samples/).
  Never edit stored samples. Run `make test-unit SERVICE=contracts` and affected consumer tests.

## Git

- Default to `feat/<short-kebab-case-description>`. Choose commit type independently of the branch.
- Use `<type>(<service-name>): <Description>` with a capitalized English imperative verb.
  Choose feat, fix, refactor, test, docs, chore or ci. Split independent changes by component.
- Use the changed component's [scope](CLAUDE.md#commit-scopes), even when Compose uses an older name.
  For infrastructure use the affected component, e.g. postgres or e2e.
- Never add Codex as co-author. Verify branch, subjects, authors and trailers before pushing.
- Commit README, docs, plans, handoffs or AGENTS.md only with explicit documentation commit permission.

## References

Start with the [project map](CLAUDE.md), [index](docs/index.md), [glossary](GLOSSARY.md) and relevant [decisions](docs/adr/).
Follow the [domain guide](docs/agents/domain.md), [GitHub Issues guide](docs/agents/issue-tracker.md)
and [triage labels](docs/agents/triage-labels.md) when working in those areas.
