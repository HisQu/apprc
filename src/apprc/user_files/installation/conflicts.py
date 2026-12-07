"""Inventory and move exact legacy entries for first-install recovery."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import stat
from uuid import uuid4

import apprc.utils as ut
from apprc.definition.installation import (
    CleanStartEntry,
    CleanStartPlan,
    CleanStartPolicy,
    InstallationError,
    NativeAppdataConflict,
)
from apprc.user_files.app_home.locations import assert_no_links
from apprc.user_files.app_home.writes import managed_write_lock
from apprc.user_files.installation.validation import (
    check_native_appdata_container,
)


def _entry_revision(path: Path, *, device: int) -> str:
    """Fingerprint the entry and descendants without reading user data."""
    digest = sha256()
    pending = [path]
    while pending:
        item = pending.pop()
        info = item.lstat()
        directory = stat.S_ISDIR(info.st_mode)
        if (
            not (directory or stat.S_ISREG(info.st_mode))
            or info.st_dev != device
            or (directory and item.is_mount())
        ):
            raise InstallationError(f"Unsafe clean-start entry: {item}.")
        identity = (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_size,
            info.st_mtime_ns,
        )
        digest.update(
            repr((item.relative_to(path).parts, identity)).encode(
                "utf-8", "surrogateescape"
            )
        )
        if directory:
            pending.extend(sorted(item.iterdir(), reverse=True))
    return digest.hexdigest()


def _disposable(path: Path, digest: str) -> bool:
    info = path.lstat()
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and ut.sha256_file(path) == digest
    )


def inspect_clean_start(
    conflict: NativeAppdataConflict,
    policy: CleanStartPolicy = CleanStartPolicy(),
) -> CleanStartPlan:
    """Capture the exact read-only backup and any positively identified files."""
    container = conflict.container
    assert_no_links(container)
    device = container.stat().st_dev
    if container.parent.stat().st_dev != device or container.is_mount():
        raise InstallationError(
            f"Clean-start backup would cross a mount at {container}."
        )
    disposable = {item.name: item.sha256 for item in policy.disposable_files}
    entries = []
    for path in conflict.entries:
        if path.parent != container:
            raise InstallationError(
                f"Clean-start entry is outside {container}."
            )
        revision = _entry_revision(path, device=device)
        digest = disposable.get(path.name)
        entries.append(
            CleanStartEntry(
                path.name,
                revision,
                digest
                if digest is not None and _disposable(path, digest)
                else None,
            )
        )
    return CleanStartPlan(
        container,
        container.with_name(f".{container.name}.apprc-backup-{uuid4().hex}"),
        tuple(entries),
    )


def retain_all_entries(plan: CleanStartPlan) -> CleanStartPlan:
    """Keep every backed-up entry when separate deletion consent is absent."""
    return replace(
        plan,
        entries=tuple(
            replace(entry, discard_sha256=None) for entry in plan.entries
        ),
    )


def _backup_contents(plan: CleanStartPlan) -> dict[str, Path]:
    assert_no_links(plan.backup)
    try:
        info = plan.backup.stat()
    except FileNotFoundError:
        return {}
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != plan.container.stat().st_uid
        or info.st_mode & 0o077
        or info.st_dev != plan.container.stat().st_dev
        or plan.backup.is_mount()
    ):
        raise InstallationError(f"Unsafe clean-start backup: {plan.backup}.")
    return {entry.name: entry for entry in plan.backup.iterdir()}


def _remaining_conflicts(
    plan: CleanStartPlan, *, app_id: str
) -> dict[str, Path]:
    try:
        check_native_appdata_container(plan.container, app_id=app_id)
    except NativeAppdataConflict as conflict:
        return {entry.name: entry for entry in conflict.entries}
    return {}


def validate_clean_start(
    plan: CleanStartPlan, *, app_id: str, fresh: bool
) -> None:
    """Require every reviewed entry in exactly one location with its original identity."""
    originals = _remaining_conflicts(plan, app_id=app_id)
    staged = _backup_contents(plan)
    names = {entry.name for entry in plan.entries}
    if (
        (fresh and plan.backup.exists())
        or set(originals) & set(staged)
        or set(originals) | set(staged) != names
    ):
        raise InstallationError(
            f"Clean-start inventory changed at {plan.container}. Review it again before installing."
        )
    device = plan.container.stat().st_dev
    locations = originals | staged
    for entry in plan.entries:
        actual = locations[entry.name]
        if _entry_revision(actual, device=device) != entry.revision or (
            entry.discard_sha256 is not None
            and not _disposable(actual, entry.discard_sha256)
        ):
            raise InstallationError(
                f"Clean-start entry changed: {actual}. Review it again before installing."
            )


def stage_clean_start(plan: CleanStartPlan, *, app_id: str) -> None:
    """Resume the recorded moves under the product's native resource locks."""
    child = plan.container / "appdata"
    with managed_write_lock(plan.container, child):
        validate_clean_start(plan, app_id=app_id, fresh=False)
        plan.backup.mkdir(mode=0o700, exist_ok=True)
        for entry in plan.entries:
            source = plan.container / entry.name
            destination = plan.backup / entry.name
            if source.exists():
                source.rename(destination)
        validate_clean_start(plan, app_id=app_id, fresh=False)


def restore_clean_start(plan: CleanStartPlan) -> None:
    """Restore only stashed entries and keep any unresolved backup recoverable."""
    if not os.path.lexists(plan.backup):
        return
    with managed_write_lock(plan.container, plan.container / "appdata"):
        staged = _backup_contents(plan)
        entries = {entry.name: entry for entry in plan.entries}
        device = plan.container.stat().st_dev
        for name, source in staged.items():
            target = plan.container / name
            if (
                name not in entries
                or _entry_revision(source, device=device)
                != entries[name].revision
                or os.path.lexists(target)
            ):
                raise InstallationError(
                    f"Cannot restore {source} to {target}. Backup remains at {plan.backup}."
                )
        for name, source in staged.items():
            source.rename(plan.container / name)
        plan.backup.rmdir()


def discard_clean_start_files(plan: CleanStartPlan) -> None:
    """Remove only confirmed generated files from a committed backup."""
    with managed_write_lock(plan.container, plan.container / "appdata"):
        staged = _backup_contents(plan)
        for entry in plan.entries:
            digest = entry.discard_sha256
            if digest is None or entry.name not in staged:
                continue
            path = staged[entry.name]
            if _entry_revision(
                path, device=plan.backup.stat().st_dev
            ) != entry.revision or not _disposable(path, digest):
                raise InstallationError(
                    f"Confirmed disposable file changed: {path}."
                )
            path.unlink()
            staged.pop(entry.name)
        if not staged:
            plan.backup.rmdir()
