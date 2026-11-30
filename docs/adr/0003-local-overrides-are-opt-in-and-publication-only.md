# The team owns project publication settings

The team requires CLI and Python fetches of a project to produce the same publication draft. Each reader uses the project definition in the selected global file. Team edits update only the requested fields and preserve unrelated project definitions and retired global metadata.

This supersedes the opt-in publication overrides from ADR 0003 at `82339b4`. Old versions allowed a personal trial publication destination with `local_overrides: true`. A current client accepts the historical switch as inert. Verified setup drops old personal overrides and keeps the original bytes in the migration backup. See ADR 0005.
