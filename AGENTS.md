# cveta2

- Before exploring product behavior, read the relevant terms in `GLOSSARY.md` and the decision for the operation in `docs/adr/`. For architecture, tests, packaging, releases or repository coordination, use `docs/adr/engineering/glossary.md` and `docs/adr/engineering/`.
- Use the glossary's English terms in issues, code and tests, and its Russian equivalents in user guides. Check existing usage for unlisted terms. Snapshot examples describe the revision cited. Check current behavior in code and identify the affected ADR and rationale when proposing a different decision.
- When filing a GitHub feature issue, including a child implementation ticket, fill in the Markdown body from `.github/ISSUE_TEMPLATE/feature.md`.
- For GitHub issue triage, blockers, wayfinding or PR issue references, use `docs/agents/issue-tracker.md`. For stand discovery, admission waits, reconnects, wheel refresh or replay, use `docs/agents/kept-session.md`.
- After changing the root `README.md`, the packaging tables of `pyproject.toml` or `scripts/check_wheel.sh`, run `uv run --locked task check-wheel`. The release tag runs the same check on the PyPI description built from `README.md`, and a failure there leaves that version off PyPI.

## Documentation

- Write the root `README.md`, command pages and workflow guides in Russian for practicing computer vision engineers. Preserve the existing voice, familiar terms such as `bbox` and `split`, and examples that show what happens to images and annotations. Write agent instructions, ADRs and architecture reports in English.
- Keep the root `README.md` as the sole user entry point for installation, first fetch and where to go next. Give each command a focused page for behavior and recovery. Put multi-command examples in workflow guides and shared rules in the topic guide that owns them.
- Apply `writing-for-agents` to agent guidance. Put each rule in one place. In `AGENTS.md`, name the task that calls for a glossary, ADR or tracker guide and give its path directly. Cut common knowledge, duplicated explanations and copied `--help` output. Keep project-specific defaults, edge cases, irreversible effects and recovery steps.
