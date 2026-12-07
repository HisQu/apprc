"""Immutable installation authority shared by runtime and standalone support.

Records contain identities and owned locations, never configuration values or
credentials. Inspection is deliberately separate from ordinary path resolution
so recovery remains available when the authority cannot be used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal
from uuid import UUID

from apprc.definition.config_filenames import (
    DEFAULT_APPRC_TOML_FILENAME,
    DEFAULT_DEFAULTS_DOTENV_FILENAME,
    DEFAULT_USER_DOTENV_FILENAME,
    DEFAULT_WORKSPACE_DOTENV_FILENAME,
)
from apprc.definition.paths import AppPaths, Layout, Paths, ResourceKind


class InstallationError(ValueError):
    """Installation authority is unsafe, stale, incomplete or incompatible."""


class NativeAppdataConflict(InstallationError):
    """Legacy entries occupying a product's native Linux data container."""

    def __init__(self, container: Path, entries: tuple[Path, ...]) -> None:
        self.container = container
        self.entries = entries
        paths = ", ".join(repr(path.name) for path in entries)
        super().__init__(
            f"Legacy native appdata at {container} blocks setup: {paths}."
        )


@dataclass(frozen=True, slots=True)
class DisposableInstallFile:
    """A specific top-level generated file positively identified by SHA-256."""

    name: str
    sha256: str

    def __post_init__(self) -> None:
        if (
            not self.name.isprintable()
            or self.name
            in {
                ".",
                "..",
                "appdata",
                "installation",
                ".apprc-owner.json",
                DEFAULT_APPRC_TOML_FILENAME,
                DEFAULT_DEFAULTS_DOTENV_FILENAME,
                DEFAULT_USER_DOTENV_FILENAME,
                DEFAULT_WORKSPACE_DOTENV_FILENAME,
            }
            or any(character in self.name for character in "/\\")
            or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None
        ):
            raise InstallationError(
                "Invalid disposable clean-start file declaration."
            )


@dataclass(frozen=True, slots=True)
class CleanStartPolicy:
    """App opt-in to a confirmed backup on first native Linux installation."""

    disposable_files: tuple[DisposableInstallFile, ...] = ()

    def __post_init__(self) -> None:
        if len({item.name for item in self.disposable_files}) != len(
            self.disposable_files
        ):
            raise InstallationError(
                "Duplicate disposable clean-start file name."
            )


@dataclass(frozen=True, slots=True)
class CleanStartEntry:
    """One inventoried legacy entry and its optional confirmed deletion."""

    name: str
    revision: str
    discard_sha256: str | None = None

    def __post_init__(self) -> None:
        if (
            not self.name
            or self.name in {".", "..", "appdata", "installation"}
            or "/" in self.name
            or "\x00" in self.name
            or re.fullmatch(r"[0-9a-f]{64}", self.revision) is None
        ):
            raise InstallationError("Invalid clean-start inventory entry.")
        if self.discard_sha256 is not None:
            DisposableInstallFile(self.name, self.discard_sha256)


@dataclass(frozen=True, slots=True)
class CleanStartPlan:
    """Exact caller-approved inventory and private backup destination."""

    container: Path
    backup: Path
    entries: tuple[CleanStartEntry, ...]

    def __post_init__(self) -> None:
        prefix = f".{self.container.name}.apprc-backup-"
        suffix = self.backup.name.removeprefix(prefix)
        if (
            not self.container.is_absolute()
            or ".." in self.container.parts
            or self.container.parent == self.container
            or self.backup.parent != self.container.parent
            or self.backup.name != prefix + suffix
            or re.fullmatch(r"[0-9a-f]{32}", suffix) is None
            or not self.entries
            or len({entry.name for entry in self.entries}) != len(self.entries)
        ):
            raise InstallationError("Invalid clean-start backup or inventory.")


class OperationStep(StrEnum):
    """Durable checkpoints; repository-specific actions remain ordinary calls."""

    SOURCE_VERIFIED = "source_verified"
    PROVIDER_CLEANUP = "provider_cleanup"
    RUNTIME_PREPARED = "runtime_prepared"
    RUNTIME_VALIDATED = "runtime_validated"
    RESOURCES_READY = "resources_ready"
    SUPPORT_READY = "support_ready"
    REGISTRATION_READY = "registration_ready"
    MIGRATION_HOOK_COMPLETED = "migration_hook_completed"
    RUNTIME_REMOVED = "runtime_removed"
    DATA_REMOVED = "data_removed"


@dataclass(frozen=True, slots=True)
class InstallationDiagnostic:
    """A machine-readable problem and actionable recovery guidance."""

    code: str
    message: str
    recovery: str


@dataclass(frozen=True, slots=True)
class InstallationIdentity:
    """Keep application, packaging, import and entry-point identities distinct."""

    app_id: str
    distribution: str
    import_package: str
    apprc_reference: str | None
    commands: tuple[str, ...]

    def __post_init__(self) -> None:
        """Reject invalid package, import and console-script identities."""
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.app_id) is None:
            raise InstallationError("Application ID is invalid.")
        if (
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.distribution)
            is None
        ):
            raise InstallationError("Distribution identity is invalid.")
        if (
            re.fullmatch(
                r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*",
                self.import_package,
                flags=re.ASCII,
            )
            is None
        ):
            raise InstallationError("Import package identity is invalid.")
        if (
            not self.commands
            or len(set(self.commands)) != len(self.commands)
            or any(
                re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", command) is None
                for command in self.commands
            )
        ):
            raise InstallationError(
                "Console command identities must be valid and unique."
            )
        if self.apprc_reference is not None:
            module, separator, attribute = self.apprc_reference.partition(":")
            if (
                not separator
                or not attribute
                or not all(part.isidentifier() for part in module.split("."))
                or not attribute.isidentifier()
            ):
                raise InstallationError(
                    "AppRC reference must be a module:attribute."
                )


@dataclass(frozen=True, slots=True)
class OwnedOutput:
    """One expressly owned support file, shortcut or HKCU registration."""

    kind: Literal["support", "shortcut", "hkcu", "command"]
    path: str
    digest: str | None
    values: tuple[tuple[str, str], ...] = ()

    def _validate_registration(self) -> None:
        if self.kind != "hkcu" and self.values:
            raise InstallationError(
                "Only HKCU outputs may record registration values."
            )
        if self.kind == "hkcu" and (
            not self.path.startswith("HKCU\\")
            or not self.values
            or len({name for name, _ in self.values}) != len(self.values)
            or any(
                not isinstance(name, str)
                or not name
                or not isinstance(value, str)
                for name, value in self.values
            )
        ):
            raise InstallationError(
                "HKCU output requires an exact value recipe."
            )

    def __post_init__(self) -> None:
        self._validate_registration()
        if self.kind == "support":
            from pathlib import PurePosixPath, PureWindowsPath

            path = PurePosixPath(self.path)
            if (
                not path.parts
                or path.is_absolute()
                or PureWindowsPath(self.path).drive
                or ".." in path.parts
                or any(character in self.path for character in '\\\x00<>:"|?*')
                or str(path) != self.path
            ):
                raise InstallationError(
                    "Owned support path must be portable and relative."
                )
        elif self.kind in {"command", "shortcut"}:
            path = Path(self.path)
            if (
                not path.is_absolute()
                or ".." in path.parts
                or str(path) != self.path
                or "\x00" in self.path
            ):
                raise InstallationError(
                    "Owned command path must be normalized and absolute."
                )


@dataclass(frozen=True, slots=True)
class RetiredResource:
    """An earlier location retained until explicitly migrated or removed."""

    kind: ResourceKind
    path: Path


@dataclass(frozen=True, slots=True)
class InstallationPlacement:
    """Committed absolute locations, including native paths captured at install."""

    layout: Layout
    config_dir: Path | None = None
    appdata_dir: Path | None = None
    cache_dir: Path | None = None
    state_dir: Path | None = None
    logs_dir: Path | None = None
    capabilities: frozenset[ResourceKind] = frozenset()
    retired: tuple[RetiredResource, ...] = ()

    @classmethod
    def from_paths(
        cls, paths: AppPaths, declared: Paths
    ) -> InstallationPlacement:
        """Capture resolved locations for only the declared capabilities.

        :param paths: Invocation-bound resolved application paths.
        :param declared: Independently enabled resource categories.
        :return: Validated immutable placement, with disabled roots omitted.
        """
        enabled: tuple[tuple[ResourceKind, bool], ...] = (
            ("config", declared.config),
            ("appdata", declared.appdata),
            ("cache", declared.cache),
            ("state", declared.state),
        )
        return cls(
            layout=paths.layout,
            config_dir=paths.config_dir if declared.config else None,
            appdata_dir=paths.appdata_dir if declared.appdata else None,
            cache_dir=paths.cache_dir if declared.cache else None,
            state_dir=paths.state_dir if declared.state else None,
            logs_dir=paths.logs_dir if declared.state else None,
            capabilities=frozenset(
                kind for kind, selected in enabled if selected
            ),
        )

    def __post_init__(self) -> None:
        """Reject incomplete or contradictory resource declarations."""
        for kind in ("config", "appdata", "cache", "state"):
            path = {
                "config": self.config_dir,
                "appdata": self.appdata_dir,
                "cache": self.cache_dir,
                "state": self.state_dir,
            }[kind]
            if (path is not None) != (kind in self.capabilities):
                raise InstallationError(
                    f"Placement capability mismatch: {kind}."
                )
            if path is not None and not path.is_absolute():
                raise InstallationError(
                    f"Placement path must be absolute: {kind}."
                )
        if self.logs_dir is not None and (
            self.state_dir is None or not self.logs_dir.is_absolute()
        ):
            raise InstallationError(
                "Logs require an enabled state and an absolute path."
            )
        for resource in self.retired:
            if not resource.path.is_absolute():
                raise InstallationError(
                    "Retired resource path must be absolute."
                )


@dataclass(frozen=True, slots=True)
class InstallationHooks:
    """Importable application callbacks captured with one runtime."""

    initialize: str | None = None
    inventory: str | None = None
    cleanup: str | None = None
    migrate: str | None = None
    retention: str | None = None

    def __post_init__(self) -> None:
        for reference in (
            self.initialize,
            self.inventory,
            self.cleanup,
            self.migrate,
            self.retention,
        ):
            if (
                reference is not None
                and re.fullmatch(
                    r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*",
                    reference,
                    flags=re.ASCII,
                )
                is None
            ):
                raise InstallationError(
                    "Hooks must be module:function references."
                )


@dataclass(frozen=True, slots=True)
class ProjectSnapshot:
    """Immutable project archive and lock identity."""

    digest: str
    lock_digest: str
    commit: str
    project_path: str = "."

    def __post_init__(self) -> None:
        from pathlib import PurePosixPath

        if any(
            re.fullmatch(r"[0-9a-f]{64}", value) is None
            for value in (self.digest, self.lock_digest)
        ):
            raise InstallationError(
                "Project and lock digests must be lowercase SHA-256."
            )
        if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", self.commit) is None:
            raise InstallationError(
                "Project commit must be a full lowercase Git commit ID."
            )
        path = PurePosixPath(self.project_path)
        if (
            not self.project_path
            or path.is_absolute()
            or ".." in path.parts
            or any(
                character in self.project_path for character in '\\\x00<>:"|?*'
            )
            or str(path) != self.project_path
        ):
            raise InstallationError(
                "Project path must be normalized and relative."
            )


@dataclass(frozen=True, slots=True)
class RuntimeSelection:
    """Locked project interpreter and explicitly selected extras."""

    python: str
    extras: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.python.strip() or "\x00" in self.python:
            raise InstallationError(
                "Runtime Python selection is empty or invalid."
            )
        if len(set(self.extras)) != len(self.extras) or any(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", extra) is None
            for extra in self.extras
        ):
            raise InstallationError("Runtime extras must be valid and unique.")


@dataclass(frozen=True, slots=True)
class RuntimeSlot:
    """One immutable managed candidate or observed active runtime."""

    slot_id: UUID
    source: ProjectSnapshot
    selection: RuntimeSelection
    version: str | None = None
    python_version: str | None = None
    hooks: InstallationHooks = InstallationHooks()

    def __post_init__(self) -> None:
        if any(
            value is not None and not value.strip()
            for value in (self.version, self.python_version)
        ):
            raise InstallationError("Runtime observations cannot be empty.")


@dataclass(frozen=True, slots=True)
class EditableCheckout:
    """Developer-owned checkout and existing environment, never deletion roots."""

    project: Path
    environment: Path
    hooks: InstallationHooks = InstallationHooks()
    sibling_app_id: str | None = None

    def __post_init__(self) -> None:
        if (
            self.sibling_app_id is not None
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.sibling_app_id)
            is None
        ):
            raise InstallationError(
                "Editable sibling app ID must be one safe filename segment."
            )
        paths = (self.project, self.environment)
        if any(not path.is_absolute() for path in paths):
            raise InstallationError("Editable checkout paths must be absolute.")
        if any(".." in path.parts or "\x00" in str(path) for path in paths):
            raise InstallationError(
                "Editable checkout paths must be normalized and valid."
            )


@dataclass(frozen=True, slots=True)
class InstallationTarget:
    """Exact pending identity, placement and runtime candidate."""

    identity: InstallationIdentity
    placement: InstallationPlacement
    runtime: RuntimeSlot | EditableCheckout


@dataclass(frozen=True, slots=True)
class InventoryEntry:
    """An exact target or explicitly authorized whole-directory removal.

    Only tree and repository entries grant removal of descendants.

    Symbolic-link revisions digest the link's own identity and target data.
    """

    path: Path
    kind: Literal["file", "directory", "symlink", "tree", "repository"]
    revision: str | None
    resource: ResourceKind | None = None

    def __post_init__(self) -> None:
        """Keep symbolic-link entries scoped and revision checked."""
        if self.kind in {"tree", "repository"} and (
            self.revision is None
            or re.fullmatch(r"[0-9a-f]{64}", self.revision) is None
        ):
            raise InstallationError(
                "Whole-directory removal requires its filesystem identity."
            )
        if self.kind == "tree" and self.resource is None:
            raise InstallationError(
                "Whole-directory resource removal requires a category."
            )
        if self.kind == "repository" and self.resource is not None:
            raise InstallationError(
                "Repository removal is separate from resource categories."
            )
        if self.kind == "symlink" and (
            self.revision is None
            or re.fullmatch(r"[0-9a-f]{64}", self.revision) is None
        ):
            raise InstallationError(
                "Symbolic-link inventory requires a SHA-256 revision."
            )


@dataclass(frozen=True, slots=True)
class RetentionChoice:
    """One named uninstall choice and its exact application-owned paths."""

    key: str
    prompt: str
    paths: tuple[Path, ...]

    def __post_init__(self) -> None:
        """Validate the choice before it crosses the installed bridge."""
        if (
            re.fullmatch(r"[a-z][a-z0-9-]*", self.key) is None
            or self.key == "config"
        ):
            raise InstallationError("Invalid uninstall retention choice ID.")
        if not self.prompt.strip() or not self.prompt.isprintable():
            raise InstallationError(
                "A retention choice requires a single-line prompt."
            )
        if (
            not self.paths
            or len(set(self.paths)) != len(self.paths)
            or any(
                not path.is_absolute() or ".." in path.parts
                for path in self.paths
            )
        ):
            raise InstallationError(
                "Retention paths must be unique absolute paths."
            )


@dataclass(frozen=True, slots=True)
class CleanupInventory:
    """Exact removable entries and known targets that cannot yet be removed."""

    entries: tuple[InventoryEntry, ...] = ()
    retained: tuple[InventoryEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class MigrationInventory:
    """Explicit source/destination mapping supplied by the owning repository."""

    source_root: Path
    destination_root: Path
    entries: tuple[InventoryEntry, ...] = ()
    destinations: tuple[Path, ...] = ()
    unknown: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        """Each enumerated source needs exactly one destination."""
        if len(self.entries) != len(self.destinations):
            raise InstallationError(
                "Migration source/destination counts differ."
            )
        if (
            not self.source_root.is_absolute()
            or not self.destination_root.is_absolute()
        ):
            raise InstallationError("Migration roots must be absolute.")


@dataclass(frozen=True, slots=True)
class InstallationMigration:
    """Durable progress for an explicit resource placement migration."""

    source: Path
    destination: Path
    phase: Literal["staged", "activated"]
    inventory: MigrationInventory


@dataclass(frozen=True, slots=True)
class PublicationImage:
    """Authenticated retained bytes or an exact symlink target for publication."""

    digest: str
    content: str | None = None
    link_target: str | None = None
    mode: int | None = None

    def __post_init__(self) -> None:
        if re.fullmatch(r"[0-9a-f]{64}", self.digest) is None:
            raise InstallationError(
                "Publication image requires a lowercase SHA-256."
            )
        if self.mode is not None and (
            type(self.mode) is not int
            or self.mode < 0
            or self.mode > 0o7777
            or self.content is None
        ):
            raise InstallationError("Publication file mode is invalid.")
        if (self.content is None) == (self.link_target is None):
            raise InstallationError(
                "Publication image requires bytes or a symlink target."
            )
        if self.content is not None and (
            not self.content.startswith(".publication-")
            or Path(self.content).name != self.content
            or any(character in self.content for character in "/\\\x00")
        ):
            raise InstallationError(
                "Publication bytes must use an owned local filename."
            )
        if self.link_target is not None and (
            not Path(self.link_target).is_absolute()
            or "\x00" in self.link_target
        ):
            raise InstallationError(
                "Publication symlink target must be absolute."
            )


@dataclass(frozen=True, slots=True)
class PublicationOutput:
    """Recoverable old/new command images recorded before replacing one output."""

    path: Path
    previous: PublicationImage | None
    intended: PublicationImage
    update_user_path: bool = False

    def __post_init__(self) -> None:
        OwnedOutput("command", str(self.path), self.intended.digest)
        if type(self.update_user_path) is not bool or (
            self.update_user_path and self.intended.link_target is not None
        ):
            raise InstallationError(
                "User PATH intent requires a native command."
            )


@dataclass(frozen=True, slots=True)
class RepositorySibling:
    """The observed sibling authority a repository removal must recheck."""

    directory: Path
    revision: str | None

    def __post_init__(self) -> None:
        if (
            not self.directory.is_absolute()
            or ".." in self.directory.parts
            or (
                self.revision is not None
                and re.fullmatch(r"[0-9a-f]{64}", self.revision) is None
            )
        ):
            raise InstallationError("Invalid repository sibling observation.")


@dataclass(frozen=True, slots=True)
class InstallationOperation:
    """Validated pending work, recorded before destructive mutation."""

    operation_id: UUID
    kind: Literal["install", "replace", "repair", "migrate", "uninstall"]
    phase: Literal["pending", "running", "failed"]
    intended: InstallationTarget | None
    placement: InstallationPlacement
    steps: tuple[OperationStep, ...] = ()
    diagnostic: InstallationDiagnostic | None = None
    categories: frozenset[ResourceKind] = frozenset()
    complete: bool = False
    forget_retained: bool = False
    inventory: CleanupInventory = CleanupInventory()
    publication: tuple[PublicationOutput, ...] = ()
    registration: OwnedOutput | None = None
    retention: frozenset[str] = frozenset()
    clean_start: CleanStartPlan | None = None
    repository_sibling: RepositorySibling | None = None


@dataclass(frozen=True, slots=True)
class InstallationRecord:
    """The single durable schema-3 authority for one application generation."""

    schema_version: Literal[3]
    identity: InstallationIdentity
    command_name: str
    generation_id: UUID
    support_version: str
    placement: InstallationPlacement
    status: Literal["provisional", "ready", "incomplete", "removed-retained"]
    active_runtime: RuntimeSlot | EditableCheckout | None = None
    retiring_runtime_ids: tuple[UUID, ...] = ()
    operation: InstallationOperation | None = None
    owned_outputs: tuple[OwnedOutput, ...] = ()
    migration: InstallationMigration | None = None

    def __post_init__(self) -> None:
        """Keep active authority distinct from unfinished replacement work."""
        if (
            not self.identity.app_id
            or self.command_name not in self.identity.commands
        ):
            raise InstallationError(
                "Installation identity or primary command is invalid."
            )
        if self.status == "ready" and (
            self.active_runtime is None or self.operation is not None
        ):
            raise InstallationError(
                "Ready installation requires an active runtime and no operation."
            )
        if self.status == "removed-retained" and (
            self.active_runtime is not None
            or self.operation is not None
            or self.retiring_runtime_ids
        ):
            raise InstallationError(
                "Removed installation cannot retain live runtime work."
            )
        if isinstance(self.active_runtime, RuntimeSlot) and (
            self.active_runtime.version is None
            or self.active_runtime.python_version is None
        ):
            raise InstallationError(
                "Active managed runtime requires both observed versions."
            )
        ids = list(self.retiring_runtime_ids)
        if isinstance(self.active_runtime, RuntimeSlot):
            ids.append(self.active_runtime.slot_id)
        if self.operation is not None and self.operation.intended is not None:
            target = self.operation.intended
            if (
                target.identity != self.identity
                or target.placement != self.operation.placement
            ):
                raise InstallationError(
                    "Pending target differs from its authority."
                )
            if isinstance(target.runtime, RuntimeSlot):
                if (target.runtime.version is None) != (
                    target.runtime.python_version is None
                ):
                    raise InstallationError(
                        "Pending runtime observations must be both absent or both present."
                    )
                ids.append(target.runtime.slot_id)
        if len(ids) != len(set(ids)):
            raise InstallationError("Runtime slot IDs must be unique.")


@dataclass(frozen=True, slots=True)
class InstallationSnapshot:
    """Captured discovery address/revision, not a purgeable data capability."""

    directory: Path
    revision: str | None
    generation_id: UUID | None
    diagnostics: tuple[InstallationDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class InstallationInspection:
    """Read-only discriminated result, including malformed on-disk records."""

    status: Literal[
        "missing",
        "invalid",
        "provisional",
        "ready",
        "incomplete",
        "removed-retained",
    ]
    directory: Path
    revision: str | None
    app_id: str
    record: InstallationRecord | None = None
    diagnostics: tuple[InstallationDiagnostic, ...] = ()

    @property
    def snapshot(self) -> InstallationSnapshot:
        """Capture the namespace identity for subsequent resource operations."""
        return InstallationSnapshot(
            self.directory,
            self.revision,
            self.record.generation_id if self.record is not None else None,
            self.diagnostics,
        )

    def require_usable(self) -> InstallationRecord | None:
        """Return usable placement or fail without silently choosing a store."""
        if self.status == "incomplete" and (
            self.record is not None
            and self.record.active_runtime is not None
            and self.record.operation is not None
            and self.record.operation.kind in {"replace", "repair"}
        ):
            return self.record
        if self.status not in {"missing", "ready", "removed-retained"}:
            detail = "; ".join(item.message for item in self.diagnostics)
            raise InstallationError(
                detail
                or f"Installation is {self.status}. Run the application's installation diagnostics."
            )
        return self.record


@dataclass(frozen=True, slots=True)
class OperationContext:
    """Explicit authority for a provider running inside one pending operation."""

    directory: Path
    operation_id: UUID
    generation_id: UUID
    placement: InstallationPlacement


@dataclass(frozen=True, slots=True)
class InitializationReport:
    """Resources initialized by an authorized installed declaration probe."""

    paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class InstallPlan:
    """Read-only acquisition decision with compare-and-replace preconditions."""

    directory: Path
    expected_revision: str | None
    expected_generation: UUID | None
    target: InstallationTarget
    operation_id: UUID
    generation_id: UUID
    kind: Literal["install", "replace", "repair"] = "install"
    command_name: str = ""
    clean_start: CleanStartPlan | None = None


@dataclass(frozen=True, slots=True)
class UninstallPlan:
    """Exact retained/removed targets confirmed before program removal."""

    directory: Path
    expected_revision: str
    expected_generation: UUID
    app_id: str
    operation_id: UUID
    placement: InstallationPlacement
    inventory: CleanupInventory
    categories: frozenset[ResourceKind] = frozenset()
    complete: bool = False
    forget_retained: bool = False
    retention: frozenset[str] = frozenset()
    repository_sibling: RepositorySibling | None = None


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    """Explicit revision-checked ownership-preserving placement cutover."""

    directory: Path
    expected_revision: str | None
    expected_generation: UUID | None
    app_id: str
    operation_id: UUID
    generation_id: UUID
    placement: InstallationPlacement
    inventory: MigrationInventory
    quiescent: bool
    identity: InstallationIdentity | None = None
    command_name: str | None = None


OperationPlan = InstallPlan | UninstallPlan | MigrationPlan


@dataclass(frozen=True, slots=True)
class UninstallCommit:
    """Irreversible retirement or reconnectable retained authority."""

    kind: Literal["retained", "retired"]
    directory: Path
    generation_id: UUID
    inspection: InstallationInspection | None = None


@dataclass(frozen=True, slots=True)
class InstallationWriteAuthority:
    """Host identity and captured generation attached to a managed edit."""

    app_id: str
    snapshot: InstallationSnapshot
    context: OperationContext | None = None


@dataclass(frozen=True, slots=True)
class InstallationRetirement:
    """Old authority is gone; container cleanup can safely leave residue."""

    generation_id: UUID
    directory: Path
    container: Literal["removed", "occupied", "residue"]
    diagnostic: str | None = None
