# CLI behavior at the shell boundary

## Can an operator discover and run the installed tool?

### Takeaway

Root and nested help work, and the Russian README has a short first workflow and detailed command guides. A version flag and a separate installation example for operators would make support and onboarding easier. [README](../../README.md#установка) · [root parser](../../cveta2/interfaces/cli.py#L208) · [CLI Guidelines on help](https://clig.dev/#help)

### Cited Findings

- At commit `813816e7fd67e8f233a4ccd60f50b3c9320eff49` on 2026-11-28, I exercised the checkout's existing installed console script under CPython 3.12.13 from a temporary working directory with a temporary home, configuration path, and no inherited application credentials. Both `cveta2 --help` and `python -m cveta2 --help` exited 0 with help exclusively on stdout. The same held for `task delete --help`, `dataset --help` and `verify --help`. With no arguments, the program printed usage and a required-command error to stderr and exited 2. `cveta2 --version` produced the same error. The registry provides descriptions and uses stdlib argparse. Package version 0.17.0 already has one authoritative source. [Entry point](../../pyproject.toml#L46) · [module launcher](../../cveta2/__main__.py#L3) · [parser](../../cveta2/interfaces/cli.py#L208) · [version](../../cveta2/__init__.py#L8)
- The README documents tagged Git installs via `uv add` and `pip install`, plus the first operator workflow. PyPA recommends isolated tool environments for a CLI accessed across projects. Astral supports Git sources and a requested Python interpreter for tool installation. [README](../../README.md#установка) · [PyPA standalone tools](https://packaging.python.org/en/latest/guides/installing-stand-alone-command-line-tools/) · [uv tool guide](https://docs.astral.sh/uv/guides/tools/) · [uv tool interpreters](https://docs.astral.sh/uv/concepts/tools/#python-versions)
- Help text combines Russian and English. The root descriptions for dataset, verify and setup are Russian while fetch, upload and others are English. That is a reader-facing consistency question given the Russian command docs. The parser imports the doctor module at startup. Doctor imports the Unix-only `pwd` module unconditionally. This dependency affects even help on native Windows by code inspection. The README setup section names Python versions and server requirements without identifying an OS. [Command descriptions](../../cveta2/interfaces/cli.py#L66) · [doctor import](../../cveta2/interfaces/cli.py#L13) · [Unix dependency](../../cveta2/interfaces/commands/doctor.py#L9) · [CPython availability](https://docs.python.org/3.12/library/pwd.html) · [README](../../README.md#установка)

### Inferences

- **Small, early improvement.** Add root `--version` using argparse's version action and the existing version source. Verify zero exit, only the version on stdout, and parity across console/module entry points. This helps operators diagnose a mismatching Git install. Cost is one more stable flag and a small regression check. Optionally include one root help example and a docs pointer. Preserve the usage-error status for missing required arguments. [argparse actions](https://docs.python.org/3.12/library/argparse.html#action) · [CLI Guidelines on flags](https://clig.dev/#arguments-and-flags)
- **Small documentation change.** Add a CLI-only tagged Git recipe, e.g. `uv tool install --python 3.12 'git+ssh://git@<host>/<org>/cveta2@vX.Y.Z'`, alongside the library recipe. Benefit is isolation from application dependencies. Costs include a separate environment, disk use, selecting the intended interpreter, and updating the pinned tag deliberately. Explicitly list tested OSes. If native Windows is required later, isolate POSIX-only checks and verify every supported CLI entry point on Windows. Maintaining platform-specific permission behavior and testing it locally on Windows would take additional effort. [Distribution decision](../../docs/adr/engineering/0015-packaging-release-and-github-automation.md) · [CLI tool environments](https://docs.astral.sh/uv/concepts/tools/)
- Retain argparse. It already implements the command tree, dispatch and usage help. A framework migration would require rechecking error codes, option parsing and presentation across commands, with no demonstrated operator benefit here. [Parser](../../cveta2/interfaces/cli.py#L185) · [Python argparse](https://docs.python.org/3.12/library/argparse.html)

### Gaps

- Windows was not executed. Actual OS population, localization demand, and appetite for another install workflow are unknown. Native tagged Git installation was not performed in this CLI probe. [Current requirements](../../README.md#установка)

## Can shell automation rely on results, status, and prompts?

### Takeaway

Managed operations already produce JSON, detailed status codes are documented, and destructive task deletion requests confirmation. Two concrete gaps affect unattended jobs: SDK messages can contaminate JSON stdout on documented paths, and an open pipe can leave the setup wizard waiting for input. [Managed contract](../../docs/commands/dataset.md#общие-аргументы) · [confirmation](../../cveta2/interfaces/commands/task_ops.py#L162) · [interactive guard](../../cveta2/adapters/config/settings.py#L59) · [CLI Guidelines](https://clig.dev/#the-basics)

### Cited Findings

- A temporary global YAML with schema version 1, an example.invalid CVAT hostname, and empty project and dataset maps allowed `dataset list --global-config FILE` to run offline. With and without `--json`, the result was `[]` plus a newline, empty stderr, exit 0. Managed code always serializes JSON. The command manual explicitly warns that ClearML-backed operations can print SDK progress or warnings on stdout before the JSON document and suggests Python for reliable parsing. This is documented for the SDK paths, distinct from the clean local probe. `dataset prepare` documents exit 1 for an unready result and 2 for operational errors. Product tests exercise the distinction. [Managed CLI](../../cveta2/interfaces/commands/managed.py#L84) · [documentation, including stdout caveat and statuses](../../docs/commands/dataset.md#общие-аргументы) · [exit tests](../../tests/test_managed_cli.py#L22)
- Incorrect invocation, operational errors, and a usable but unready bundle have command-specific meanings. An offline `verify` against a missing CSV with `--non-interactive` returned 2 with a path diagnosis on stderr and no stdout. `task mark-deleted --task demo` with no frames/images returned 1 with a corrective hint on stderr before opening a client. Preserve command-specific contracts in changes. [Verify implementation](../../cveta2/interfaces/commands/verification.py#L216) · [task validation](../../cveta2/interfaces/commands/task_ops.py#L135) · [verification manual](../../docs/commands/verify.md)
- With an isolated home and `CVETA2_NO_INTERACTIVE` unset, `cveta2 setup` with stdin on /dev/null exited 1 with a non-terminal warning and corrective hint. In a second subprocess with stdin connected to an open pipe whose writer supplied no bytes, it entered the personal wizard, emitted its host question, and was still waiting after 5 seconds. I terminated it. Shell automation can encounter the second case even without anyone available to answer. The shared guard checks only the environment flag, and the primitive wraps EOF after a prompt begins. Bundle preparation already uses `sys.stdin.isatty()`. [Shared guard](../../cveta2/adapters/config/settings.py#L59) · [EOF handling](../../cveta2/interfaces/commands/interactive/primitives.py#L37) · [setup](../../cveta2/interfaces/commands/setup.py#L394) · [bundle preparation](../../cveta2/interfaces/commands/verification.py#L209) · [guidance on prompting](https://clig.dev/#interactivity)
- The purpose of `whats-new` is to list completed tasks. It currently sends both the main list and commentary to Loguru. Thus normal stdout is a poor integration surface for that command, unlike the CSVs and verification report already available for file-producing commands. [List implementation](../../cveta2/interfaces/commands/whats_new.py#L36) · [verified file formats](../../docs/dataset-format.md) · [output guidance](https://clig.dev/#output)

### Inferences

- **High for scripted managed workflows.** Make explicit `dataset … --json` guarantee exactly one JSON result on stdout when a result exists, with SDK chatter on stderr. Keep current defaults compatible. Verify a noisy SDK test double and an actual ClearML-backed path with separate file descriptors, including the unready result and failures with no result. Operators gain direct pipes to jq and schedulers. Cost includes SDK integration work and a promise about JSON fields across releases. Prefer SDK output controls or confinement at the CLI boundary so importing the library does not globally redirect streams. [Existing machine contract](../../docs/commands/dataset.md#общие-аргументы) · [CLI Guidelines on output](https://clig.dev/#output)
- **High for unattended setup; low implementation scope.** Have the shared prompt guard reject non-TTY input with each command's existing flag hint before entering the widget. Keep explicit noninteractive options and `--yes` confirmation for approved task edits. Check with an open pipe and with a real pseudo-terminal. Benefit is bounded behavior and clean diagnostics in jobs. Trade-off is that any script feeding answers through a pipe must use documented options or a PTY. Reflect the change in the current setup guide. [Current documented behavior](../../docs/commands/setup.md) · [interactive policy](https://clig.dev/#interactivity)
- **Conditional.** If a shell consumer needs task discovery, give `whats-new` an opt-in JSON output with task IDs, names and timestamps and cover the empty list. This avoids scraping timestamped logs, at the cost of supporting one more schema. File-producing commands already have structured outputs, so imposing a universal output format is unnecessary. [Current result](../../cveta2/interfaces/commands/whats_new.py#L50) · [managed formats](../../docs/dataset-format.md)

### Gaps

- No live CVAT, S3 or ClearML operation was started. The scope and severity of SDK stdout leakage come from the project's current documentation, without an independent live reproduction. The open-pipe result is a direct observation on Linux. [Managed manual](../../docs/commands/dataset.md#общие-аргументы) · [setup wizard](../../cveta2/interfaces/commands/setup.py#L394)

## Do configuration and diagnostics support safe troubleshooting?

### Takeaway

Personal versus global configuration, precedence, origin-aware listings, and redacted YAML error tests are strong. One observed timeout warning still prints the offending value despite the repository's redaction decision. [Configuration ADR](../../docs/adr/0005-configuration-and-project-selection.md) · [redaction ADR](../../docs/adr/0004-error-texts-never-echo-input-values.md)

### Cited Findings

- Global configuration resolution prioritizes explicit path, environment and saved personal reference. Setup listing reports which file supplied each value. On CLI dispatch, Pydantic diagnostics use location and message and exclude input values from the error details. Subprocess tests cover invalid configuration and malformed YAML with a dummy secret. [Path resolution](../../cveta2/adapters/config/project.py#L195) · [listing](../../cveta2/interfaces/commands/setup.py#L402) · [dispatch](../../cveta2/interfaces/cli.py#L225) · [subprocess tests](../../tests/test_review_interfaces.py#L140) · [configuration guidelines](https://clig.dev/#configuration)
- In a fresh process with disposable home/config and `CVETA2_DATA_TIMEOUT=audit_dummy`, calling the same `CvatConfig.load()` used by CLI doctor emitted the full dummy string on stderr and exited normally. The parser explicitly interpolates the rejected input. ADR 0004 cites an existing tracking issue. [Parser](../../cveta2/adapters/config/settings.py#L396) · [doctor loader](../../cveta2/interfaces/commands/doctor.py#L93) · [existing ADR and ticket](../../docs/adr/0004-error-texts-never-echo-input-values.md#observed-exception-at-the-snapshot)

### Inferences

- **Early, small fix.** Print the field name, accepted form and fallback behavior and add a negative assertion on the dummy value across both streams. Operators retain troubleshooting guidance, at the cost of having to inspect their own environment to see the malformed value. This implements a previously agreed policy, so build on the existing tracking issue. [ADR 0004](../../docs/adr/0004-error-texts-never-echo-input-values.md)

### Gaps

- This targeted exercise establishes one redaction mismatch. It does not measure the prevalence of real credentials accidentally placed in timeout variables or establish that other diagnostic paths are uniformly safe. [Timeout parser](../../cveta2/adapters/config/settings.py#L396)
