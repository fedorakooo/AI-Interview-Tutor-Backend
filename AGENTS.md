# Repository rules

## Commit messages

- Use `<type>(<service-name>): <Description>` for backend service commits.
- Never add Codex as a co-author. Verify the branch name, commit subjects,
  author and trailers before pushing.
- The scope in parentheses is mandatory. Use the full name of the service
  affected by the commit, such as `analyze-service`, `interview-service`,
  `practice-service`, `user-management-service`, or `notification-service`.
- For shared libraries or infrastructure, use the established component name,
  such as `shared-models` or `jwt-handler`.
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
feat(analyze-service): Extract and validate detailed CV data
feat(shared-models): Add detailed CV experience models
fix(user-management-service): Validate upload ownership
refactor(interview-service): Simplify report generation
```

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
