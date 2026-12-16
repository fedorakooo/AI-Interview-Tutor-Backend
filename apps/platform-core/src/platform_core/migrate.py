"""Alembic with the migrations of the configured extensions. Core stays the only application that runs migrations.

``python -m platform_core.migrate upgrade heads`` takes the same arguments as ``alembic``. An extension adds its own
branch, so the target is ``heads``. Before an extension is switched off, remove its tables with
``downgrade <extension name>@base``.
"""

import os
from argparse import Namespace
from collections.abc import Iterable
from pathlib import Path

from alembic.config import CommandLine, Config
from alembic.script import ScriptDirectory

from platform_core.config import ExtensionSettings
from platform_core.platform.extensions import Extension, ExtensionError, load_extensions


def add_extension_migrations(config: Config, extensions: Iterable[Extension]) -> None:
    folders = {item.name: item.migrations.resolve() for item in extensions if item.migrations is not None}
    if not folders:
        return
    core = Path(ScriptDirectory.from_config(config).versions)
    locations = os.pathsep.join(map(str, [core, *folders.values()]))
    config.set_main_option("version_locations", locations.replace("%", "%%"))

    script = ScriptDirectory.from_config(config)
    for name, folder in folders.items():
        _check_branch(script, name, folder)


def check_extension_migrations(config: Config, extensions: Iterable[Extension]) -> None:
    """The plain ``alembic`` command knows only the migrations of Core and would leave the others out in silence."""
    known = {Path(item).resolve() for item in config.get_version_locations_list() or ()}
    for item in extensions:
        if item.migrations is not None and item.migrations.resolve() not in known:
            raise ExtensionError(f"Run python -m platform_core.migrate to apply the migrations of {item.name}")


def _check_branch(script: ScriptDirectory, name: str, folder: Path) -> None:
    """The revisions of an extension form their own branch and do not continue the history of Core."""
    revisions = {item.revision: item for item in script.walk_revisions() if Path(item.path).parent.resolve() == folder}
    for revision in revisions.values():
        parents = revision._versioned_down_revisions
        if not revisions.keys() >= set(parents):
            raise ExtensionError(
                f"Revision {revision.revision} of {name} continues another history. Use depends_on instead."
            )
        if name not in revision.branch_labels:
            raise ExtensionError(f"The first revision of {name} needs branch_labels = ({name!r},)")


class ExtensionCommandLine(CommandLine):
    def run_cmd(self, config: Config, options: Namespace) -> None:
        add_extension_migrations(config, load_extensions(ExtensionSettings().extensions))
        super().run_cmd(config, options)


if __name__ == "__main__":
    ExtensionCommandLine(prog="python -m platform_core.migrate").main()
