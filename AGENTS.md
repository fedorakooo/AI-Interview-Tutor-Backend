# Repository rules

## Commit messages

- Use `<type>(<service-name>): <Description>` for backend service commits.
- Never add Codex as a co-author. Verify the branch name, commit subjects,
  author and trailers before pushing.
- The scope in parentheses is mandatory. Use the name of the component affected
  by the commit:

  | Scope | Folder |
  |---|---|
  | `platform-core` | `apps/platform-core` |
  | `interview-runtime` | `apps/interview-runtime` |
  | `cv-analysis-worker` | `workers/cv-analysis` |
  | `ai-processing-worker` | `workers/ai-processing` |
  | `notification-worker` | `workers/notification` |
  | `contracts` | `libs/contracts` |
  | `ai-providers` | `libs/ai_providers` |
  | `jwt-handler` | `libs/jwt_handler` |

- For infrastructure, use the established component name, such as `postgres` or
  `e2e`. Compose services, queues and images keep their old names, such as
  `interview-service`; do not use those names as scopes.
- Choose the scope from the actual changes, not from the service that initiated
  the overall feature.
- Write the description in English, start it with a capital letter, and use
  an imperative verb, such as `Add`, `Implement`, `Extend`, or `Remove`.
- Choose the type according to the change: `feat`, `fix`, `refactor`, `test`,
  `docs`, `chore`, or `ci`. Use `feat` for new functionality.
- Split independent changes into logical commits by service or shared component.
- Do not commit documentation unless the user explicitly requests documentation
  commits. General permission to implement a task or create logical commits
  does not authorize committing README files, docs, plans, handoffs, or AGENTS.md.
  Leave those changes uncommitted by default.

Examples:

```text
feat(cv-analysis-worker): Extract and validate detailed CV data
feat(contracts): Add detailed CV experience models
fix(platform-core): Validate upload ownership
refactor(interview-runtime): Simplify report generation
```

## Architecture rules

- `tests/architecture` checks the boundaries of components and modules in CI.
  Run `python tests/architecture/checker.py` before a commit.
- Known violations are in `tests/architecture/exceptions.toml`. Do not add new
  ones, and remove an entry together with its violation.
- Every check of a plan limit reads the plan with `read_subscription`, or the
  self-hosted mode of one organization would enforce it.
- When a message contract changes, add a sample to
  `libs/contracts/tests/message_samples`. Never edit a stored sample.

## Branch names

- Default new task branches to `feat/<short-kebab-case-description>` unless the
  user explicitly requests another name.
- Recent project history uses `feat/cv-analysis`, `feat/user-management-service`,
  and `feat/backend-api-gaps`. Older `feature/...` names are legacy; do not
  copy that prefix or default to `codex/`.
- Branch naming is independent of commit types: use `refactor`, `chore`, `fix`,
  and other appropriate types for the actual changes even on a `feat/` branch.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Triage uses the default label vocabulary. See `docs/agents/triage-labels.md`.

### Domain docs

Domain documentation uses a multi-context layout. See `docs/agents/domain.md`.

## Code Comments & Documentation Policy

- **Code as Source of Truth:** Write self-documenting code using clear, descriptive variable and function names instead of relying on comments.
- **No Obvious Comments:** NEVER write comments that merely narrate or summarize what the code is doing (e.g., `// increment counter`, `// fetch user data`).
- **Explain "Why", Not "What":** Only add comments when explaining *why* a non-obvious decision was made (e.g., workarounds for external API quirks, specific business constraints, performance optimizations).
- **Keep Comments Synced:** If you modify existing logic, you MUST update or delete any adjacent comments that become outdated. Outdated comments are worse than no comments.
- **No AI Chatter:** Do not leave placeholder comments, conversational notes, or section dividers like `// --- Methods ---` in the final code.
- **Types & Docstrings:** Rely on strict type annotations (TypeScript, Python type hints, etc.) rather than verbose docstrings. Write docstrings/JSDoc only for complex public APIs or non-trivial data structures.
