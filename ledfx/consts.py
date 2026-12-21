import ledfx_assets

PROJECT_VERSION = "2.2.0"  # x-release-please-version
PROJECT_NAME = "LedFx"
PROJECT_AUTHOR = "LedFx Developers"
PROJECT_LICENSE = "GPL-3.0"

# Dev turns sentry logging on and off
DEV = 0

# Written to every config.json forever: pre-overhaul LedFx builds re-run their
# destructive migrate_config() on files that lack it (see ConfigStore).
LEGACY_CONFIGURATION_VERSION = "2.3.6"
# What the silence scene has to put back (ledfx.silence_scene). It names
# virtuals and scenes, so a migration that changes ids changes it too.
SILENCE_RECOVERY_FILE_NAME = "silence_scene_recovery.json"
LEDFX_ASSETS_PATH = ledfx_assets.where()

if __name__ == "__main__":
    print(PROJECT_VERSION)
