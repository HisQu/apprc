"""Distribution backend used by `apprc-demo dist build` and `dist check`."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from apprc.distribution import (
    NativeTarget,
    build_native_distribution,
    build_project_snapshot,
    check_native_distribution,
    read_distribution_spec,
)


def build(
    root: Path,
    *,
    revision: str,
    targets: tuple[NativeTarget, ...],
    olis_repo: str | None = None,
) -> None:
    """Build setup executables for the committed revision into `dist/`.

    :param root: Verified editable project directory.
    :param revision: Full Git commit to snapshot.
    :param targets: Native platforms to build.
    :param olis_repo: Optional `OWNER/REPO` for one-line install scripts.
    """
    spec = read_distribution_spec(root)
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("uv was not found on PATH.")
    environment = dict(os.environ)
    if olis_repo is not None:
        environment["RELEASE_REPO_OLIS"] = olis_repo
    cache = root / ".cache" / "apprc"
    cache.mkdir(parents=True, exist_ok=True)
    # > Both builders reject an existing destination, so each build gets a
    #   fresh directory that is removed afterwards.
    with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as temporary:
        base = Path(temporary)
        project = build_project_snapshot(
            spec, revision=revision, destination=base / "project.zip"
        )
        build_native_distribution(
            spec,
            project,
            uv=Path(uv).resolve(),
            workspace=base / "workspace",
            targets=targets,
            environment=environment,
        )


def check(
    root: Path, *, revision: str, targets: tuple[NativeTarget, ...]
) -> tuple[Path, ...]:
    """Verify the published setups and return them in target order.

    :param root: Verified editable project directory.
    :param revision: Full Git commit the setups must match.
    :param targets: Native platforms that must be present and current.
    :return: Verified setup paths.
    """
    spec = read_distribution_spec(root)
    return check_native_distribution(
        root,
        app_id=spec.metadata.identity.app_id,
        targets=targets,
        revision=revision,
    )
