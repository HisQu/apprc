"""Plan whole-tree cleanup around the exact paths an application offers to keep."""

from pathlib import Path
from stat import S_ISDIR, S_ISLNK, S_ISREG

from apprc.definition.installation import (
    CleanupInventory,
    InstallationError,
    InventoryEntry,
    RetentionChoice,
    UninstallPlan,
)
from apprc.definition.paths import ResourceKind
from apprc.user_files.app_home.locations import (
    AppRCDirectoryError,
    assert_no_links,
)
from apprc.user_files.app_home.ownership import inspect_ownership
from apprc.user_files.app_home.writes import file_revision
from apprc.user_files.installation.inventory import (
    symlink_revision,
    tree_revision,
)

from apprc.user_files.installation.planning import resource_roots


def _entry(path: Path, resource: ResourceKind) -> InventoryEntry:
    mode = path.lstat().st_mode
    if S_ISLNK(mode):
        return InventoryEntry(path, "symlink", symlink_revision(path), resource)
    if S_ISDIR(mode):
        return InventoryEntry(path, "tree", tree_revision(path), resource)
    if S_ISREG(mode):
        return InventoryEntry(path, "file", file_revision(path), resource)
    raise InstallationError(f"Unsupported uninstall retention entry: {path}")


def retain_choices(
    inventory: CleanupInventory,
    choices: tuple[RetentionChoice, ...],
    selected: frozenset[str],
) -> CleanupInventory:
    """Replace owned deletion trees with exact, nonoverlapping Keep and Delete entries."""
    available = {choice.key: choice for choice in choices}
    if unknown := selected - available.keys():
        raise InstallationError(
            "Unknown uninstall retention choice: " + ", ".join(sorted(unknown))
        )
    paths = {path for key in selected for path in available[key].paths}
    by_tree: dict[InventoryEntry, set[Path]] = {}
    for path in sorted(paths):
        try:
            assert_no_links(path)
        except AppRCDirectoryError as error:
            raise InstallationError(str(error)) from error
        root = next(
            (
                entry
                for entry in inventory.entries
                if entry.kind == "tree"
                and entry.resource != "config"
                and path.is_relative_to(entry.path)
            ),
            None,
        )
        if root is None:
            raise InstallationError(
                f"Retention path lies outside owned app data: {path}"
            )
        by_tree.setdefault(root, set()).add(path)

    removed: list[InventoryEntry] = []
    retained = list(inventory.retained)

    def partition(entry: InventoryEntry, keep: set[Path]) -> None:
        if entry.path in keep:
            if entry.kind == "symlink":
                raise InstallationError(
                    f"Cannot retain a symbolic-link target: {entry.path}"
                )
            retained.append(entry)
            return
        if entry.kind != "tree" or entry.resource is None:
            raise InstallationError(
                f"Retention target has a non-directory ancestor: {entry.path}"
            )
        retained.append(
            InventoryEntry(entry.path, "directory", None, entry.resource)
        )
        for child in sorted(entry.path.iterdir()):
            child_entry = _entry(child, entry.resource)
            descendants = {path for path in keep if path.is_relative_to(child)}
            if descendants:
                keep -= descendants
                partition(child_entry, descendants)
            elif child.name == ".apprc-owner.json":
                retained.append(child_entry)
            else:
                removed.append(child_entry)
        if keep:
            raise InstallationError(
                f"Retention paths changed after discovery: {entry.path}"
            )

    for entry in inventory.entries:
        if entry in by_tree:
            partition(entry, by_tree[entry])
        else:
            removed.append(entry)
    return CleanupInventory(tuple(removed), tuple(retained))


def validate_removal_tree_ownership(
    plan: UninstallPlan, entry: InventoryEntry
) -> None:
    """Check recursive deletion against either its own marker or a split owned root."""
    if (
        entry.kind != "tree"
        or entry.resource is None
        or not entry.path.exists()
    ):
        return
    root = entry.path
    if plan.retention:
        roots = resource_roots(plan.placement)
        root = next(
            (
                kept.path
                for kept in plan.inventory.retained
                if kept.kind == "directory"
                and kept.resource == entry.resource
                and (entry.resource, kept.path) in roots
                and entry.path.is_relative_to(kept.path)
            ),
            root,
        )
    if inspect_ownership(root, plan.app_id, entry.resource) != "owned":
        raise InstallationError(
            "Managed directory ownership changed after consent."
        )
