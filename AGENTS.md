# cveta2

- Before exploring product behavior, read the relevant terms in `GLOSSARY.md` and the decision for the operation in `docs/adr/`. For architecture, tests, packaging, releases or repository coordination, use `docs/adr/engineering/glossary.md` and `docs/adr/engineering/`.
- Use the glossary's English terms in issues, code and tests, and its Russian equivalents in user guides. Check existing usage for unlisted terms. Snapshot examples describe the revision cited. Check current behavior in code and identify the affected ADR and rationale when proposing a different decision.
- For GitHub issue triage, blockers, wayfinding or PR issue references, use `docs/agents/issue-tracker.md`. For a seeded integration session, wheel refresh or replay, use `docs/agents/kept-session.md`.

## Code review

1. Would the regression test fail if the user still saw the defect? Exercise the CLI or public Python operation. For a refusal with a suggested flag, retry with that flag and check that execution gets past the refusal.
2. Does the rendered diagnostic identify the permitted field, file, row or line while protecting rejected values and credentials, including in nested causes? Use a unique sentinel to check what the caller sees (ADR 0004).
3. Do all callers that make the same decision use the same predicate? Keep command-specific remedies with the caller that knows which flags it accepts.
