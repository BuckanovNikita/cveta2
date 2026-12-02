# Attach one team configuration through verified setup

## Project selection

At the snapshot, select a project by numeric ID or name. Configuration commands can also use the project definition key. An organization prefix scopes a name to that workspace, and a leading slash selects the personal workspace. The global configuration path comes from the explicit API argument, then the environment, then the saved personal reference. Project selection tests (`tests/test_org_resolution.py`) · Global file selection (`tests/test_config_global_selection.py`)

## Verified attachment and upgrades

The team provides the global YAML, including its CVAT identity, project definitions, publication settings and ordered shared cache folders. Bare `cveta2 setup` selects an existing team file, authenticates the candidate credentials and reads the selected workspace. An empty list of projects is a successful read. Setup probes each existing folder by creating, reading and removing a temporary file. One usable folder suffices. These checks catch an inaccessible workspace or disconnected mounts before saving credentials.

Setup writes a private version 2 personal file containing the global reference and the accepted username and password. Temporary runtime credentials from the environment never become saved defaults. An upgrade starts from the original bytes. A changed server requires fresh credentials. An unknown previous server requires an explicit choice to reuse them. After confirmation and successful verification, setup keeps a private byte-for-byte backup of the legacy file and atomically replaces the reviewed version. A concurrent edit requires a new review. Identical reruns verify access again and keep the existing backup.

The saved reference binds credentials to the attached server. When a per-run selector chooses a different team file, reuse requires the two files to resolve to the same server. Provision a distinct team file when changing servers, since the minimal personal schema stores the reference and cannot recover a previous host overwritten in place.

This supersedes the automatic migration, personal settings writers and team creation modes at `82339b4`. Ordinary commands that need the legacy personal file direct users to setup. Configuration-independent commands can still run. Existing cache data stays in place. ADR 0003 covers publication ownership and ADR 0007 covers ordinary cache operations.

## Diagnostics

`doctor` checks required CVAT configuration without authenticating to CVAT. Optional checks report AWS credentials, ClearML connectivity and cache access separately. `doctor --cache` repairs permissions on owned paths and identifies paths requiring another owner. CLI exit contract (`tests/test_review_interfaces.py`) · Permission checks (`tests/test_doctor_checks.py`)
