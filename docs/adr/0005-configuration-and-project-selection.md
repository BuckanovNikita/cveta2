# Keep personal credentials and cache paths separate from team project definitions

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Project selection

At the snapshot, select a project by numeric ID or name. Configuration commands can also use the project definition key. An organization prefix scopes a name to that workspace, and a leading slash selects the personal workspace. The global configuration path comes from the explicit option, then the environment, then the saved personal reference. Project selection tests (`tests/test_org_resolution.py`) · Global file selection (`tests/test_config_global_selection.py`)

## Configuration writes

`setup --global` writes team settings. Attaching a global file changes the personal reference. `--unset` removes a setting from its owning file, and `--list` shows its effective value and origin. An older personal configuration is migrated one way before the first command: connection and machine settings are kept, per-project entries are dropped without a preview, the original stays in a private backup, and no global file is written. `setup --global --from-cvat` defines the projects that commands through the resulting file will list: with an organization, that organization's projects; without one, it selects none and defines every project the user can reach in CVAT, the personal workspace and the user's organizations alike. The owner chose this on 2026-11-29 over selecting the personal workspace, so that commands without an organization keep their behaviour and the file never defines fewer projects than they see. Setup options (`tests/test_setup_options.py`) · Listing behavior (`tests/test_setup_list.py`) · Global file from CVAT (`tests/test_setup_from_cvat.py`)

## Diagnostics

`doctor` checks required CVAT configuration without authenticating to CVAT. Optional checks report AWS credentials, ClearML connectivity and cache access separately. `doctor --cache` repairs permissions on owned paths and identifies paths requiring another owner. CLI exit contract (`tests/test_review_interfaces.py`) · Permission checks (`tests/test_doctor_checks.py`)

## Timeout warning

A nonnumeric `CVETA2_DATA_TIMEOUT` leaves the timeout unset. The warning omits the supplied value. Pinned parser (`cveta2/adapters/config/settings.py:399`) · [SIP-342](https://linear.app/sip-ds-team/issue/SIP-342/reconcile-timeout-diagnostics-with-the-input-redaction-adr)

## Shared cache folders

Cache locations may come from the team: the global configuration's optional `cache_folders` key lists the shared cache folders. For that one key this reverses the rule that the global configuration holds no local paths. It still holds no credentials, and the shared cache folders are its only local paths. The owner wants the team to control where the caches live, so that nobody sets cache paths in a personal configuration. A global file without the key behaves as before: cache paths come from the personal configuration. The key is validated by path arithmetic alone and nothing is checked on disk at load. A version that does not know the key rejects a global file that has it, so the whole team upgrades before the key is added.

With folders listed in the selected global file, the personal cache paths (`cache.images_root`, `cache.tasks_root`, the per-project roots under `cache.projects` and the `image_cache` entries) are ignored. A leftover path gives one warning per command that names the keys and never a value. The CLI pre-flight removes the `cache` and `image_cache` sections from a current personal file, with the same backup as the migration of an older file, only when the folders come from the global file that the personal file's own `global_config` names and that file is the one selected for the command. A personal file that cannot be rewritten gives a warning and stops no command. The Python API never rewrites a personal file. `setup` refuses to set a personal cache path and names `setup --global --cache-folder`; `--unset` of the same flags stays allowed. Files in the former cache directories are never moved or deleted. `tests/test_cache_folders_config.py` · `tests/test_config_migration.py` · `docs/adr/0007-image-and-annotation-caches.md`
