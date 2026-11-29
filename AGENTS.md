# cveta2

- Before exploring product behavior, read the relevant terms in `GLOSSARY.md` and the decision for the operation in `docs/adr/`. For architecture, tests, packaging, releases or repository coordination, use `docs/adr/engineering/glossary.md` and `docs/adr/engineering/`.
- Use the glossary's English terms in issues, code and tests, and its Russian equivalents in user guides. Check existing usage for unlisted terms. Snapshot examples describe the revision cited. Check current behavior in code and identify the affected ADR and rationale when proposing a different decision.
- For GitHub issue triage, blockers, wayfinding or PR issue references, use `docs/agents/issue-tracker.md`. For a seeded integration session, wheel refresh or replay, use `docs/agents/kept-session.md`.

## Documentation

- Write the root `README.md`, command pages and workflow guides in Russian for practicing computer vision engineers. Preserve the existing voice, familiar terms such as `bbox` and `split`, and examples that show what happens to images and annotations. Write agent instructions, ADRs and architecture reports in English.
- Keep the root `README.md` as the sole user entry point for installation, first fetch and where to go next. Give each command a focused page for behavior and recovery. Put multi-command examples in workflow guides and shared rules in the topic guide that owns them.
- Apply `writing-for-agents` to agent guidance. Put each rule in one place. In `AGENTS.md`, name the task that calls for a glossary, ADR or tracker guide and give its path directly. Cut common knowledge, duplicated explanations and copied `--help` output. Keep project-specific defaults, edge cases, irreversible effects and recovery steps.
- Write cross-file references as plain repository-root paths in backticks, including references to code. Use plain identifiers for all GitHub references, including commits, PRs, issues and CI runs. Apply this convention to the changelog, ADRs and dated evidence too. Preserve the cited repository, revision, path and line range, and retain the original meaning of historical records.
- For a documentation consolidation, present the top-level plan first, then use `grill-me` to settle scope and ownership before editing. Split independent audits across multiple agents using lower-cost models suited to the work. When the task includes architecture review, use `improve-codebase-architecture` to present a ranked visual report. Let the user select a candidate and agree on its design before scoping implementation.
- Verify changed paths against the checkout or cited revision. Run the repository’s `docs-check` task and exercise changed examples, including documented failure or retry cases. Keep observed test counts, timings and deployment status in dated evidence.

## Code review

1. Would the regression test fail if the user still saw the defect? Exercise the CLI or public Python operation. For a refusal with a suggested flag, retry with that flag and check that execution gets past the refusal.
2. Does the rendered diagnostic identify the permitted field, file, row or line while protecting rejected values and credentials, including in nested causes? Use a unique sentinel to check what the caller sees (ADR 0004).
3. Do all callers that make the same decision use the same predicate? Keep command-specific remedies with the caller that knows which flags it accepts.
