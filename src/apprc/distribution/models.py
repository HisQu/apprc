"""Portable author declarations and immutable native product bindings."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import cast
from zipfile import ZipFile

from apprc.definition.installation import (
    CleanStartPolicy,
    InstallationHooks,
    InstallationIdentity,
    ProjectSnapshot,
    RuntimeSelection,
)
from apprc.definition.paths import Layout, Paths
from apprc.user_files.installation.codec import _decode, _encode, _pairs


_PREVIEW_DEFAULT_MEMBER = "preview-default"
_PREVIEW_DEFAULT_POLICY = b"beta-rc\n"
_PREVIEW_ALIAS_MEMBER = "preview-short-alias"
_PREVIEW_ALIAS_POLICY = b"enabled\n"
_CLEAN_START_MEMBER = "clean-start.json"
_CLEAN_START_MAX_BYTES = 65536


def preview_alias_name(
    preview: str, regular_commands: tuple[str, ...]
) -> str | None:
    """Derive the short name when the regular product leaves it available."""
    stem = preview.removesuffix("-preview")
    if not stem or stem == preview:
        return None
    alias = stem + "-p"
    if alias.casefold() in {name.casefold() for name in regular_commands}:
        return None
    return alias


def read_preview_default(archive: ZipFile) -> bool:
    """Read the optional standalone setup policy outside the binding schema."""
    entries = [
        item
        for item in archive.infolist()
        if item.filename == _PREVIEW_DEFAULT_MEMBER
    ]
    if not entries:
        return False
    if (
        len(entries) != 1
        or entries[0].file_size != len(_PREVIEW_DEFAULT_POLICY)
        or archive.read(entries[0]) != _PREVIEW_DEFAULT_POLICY
        or "preview-binding.json" not in archive.namelist()
    ):
        raise ValueError("Native setup has an invalid preview default policy.")
    return True


def relative_destination(value: str | PurePosixPath) -> PurePosixPath:
    """Validate a portable normalized relative file address."""
    path = PurePosixPath(value)
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
        or any(character in str(value) for character in '\\\x00<>:"|?*')
        or str(path) != str(value)
    ):
        raise ValueError(f"Unsafe relative artifact path: {value!s}.")
    return path


@dataclass(frozen=True, slots=True)
class PreviewProduct:
    """The single alternate identity an author may enable in native setup."""

    identity: InstallationIdentity
    command_name: str
    display_name: str
    bootstrap_env_prefix: str
    install_next_step: str | None = None
    default_for_beta_rc: bool = False
    short_alias: bool = True


@dataclass(frozen=True, slots=True)
class ProjectMetadata:
    """Packaging identity and explicit repository-relative project routing."""

    project_root: Path
    identity: InstallationIdentity
    version: str
    project_path: PurePosixPath = PurePosixPath(".")
    distribution_path: PurePosixPath = PurePosixPath("src/app_distr")
    command_name: str | None = None
    python_requirement: str = ">=3.12"
    runtime_python: str | None = None
    preview: PreviewProduct | None = None

    @property
    def runtime_python_requirement(self) -> str:
        """Return the declared package compatibility and runtime selection."""
        if self.runtime_python is None:
            return self.python_requirement
        return f"{self.python_requirement},=={self.runtime_python}.*"


@dataclass(frozen=True, slots=True)
class AppCapabilities:
    """Registered capabilities, without resolving application settings."""

    paths: Paths = Paths()
    user_dotenv: bool = False
    workspaces: bool = False
    workspace_registry: bool = False
    update_alias: bool = True


@dataclass(frozen=True, slots=True)
class DistributionSpec:
    """Author composition used to build a committed native product."""

    metadata: ProjectMetadata
    capabilities: AppCapabilities = AppCapabilities()
    display_name: str | None = None
    layout: Layout = Layout()
    bootstrap_env_prefix: str = "APPRC"
    maintenance_group_name: str = "app"
    hooks: InstallationHooks = InstallationHooks()
    launch_enabled: bool = False
    config_group_name: str = "config"
    clean_start: CleanStartPolicy | None = None

    def __post_init__(self) -> None:
        """Reject ambiguous commands and invalid portable declaration values."""
        if self.metadata.command_name not in {
            None,
            *self.metadata.identity.commands,
        }:
            raise ValueError(
                "command-name must name one declared console command."
            )
        if (
            self.metadata.command_name is None
            and len(self.metadata.identity.commands) != 1
        ):
            raise ValueError("Multiple console commands require command-name.")
        if not self.metadata.version:
            raise ValueError("A native product requires an explicit version.")
        if (
            re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.bootstrap_env_prefix)
            is None
        ):
            raise ValueError(
                "bootstrap_env_prefix must be an environment variable prefix."
            )
        if (
            re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*", self.maintenance_group_name
            )
            is None
        ):
            raise ValueError(
                "maintenance_group_name must be one CLI command name."
            )
        if (
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.config_group_name)
            is None
        ):
            raise ValueError("config_group_name must be one CLI command name.")
        if self.layout.root is not None:
            raise ValueError(
                "Native products cannot embed an author's absolute layout root."
            )
        preview = self.metadata.preview
        if preview is not None and (
            preview.bootstrap_env_prefix.casefold()
            == self.bootstrap_env_prefix.casefold()
        ):
            raise ValueError(
                "Preview must use a distinct bootstrap environment prefix."
            )


@dataclass(frozen=True, slots=True)
class GitHubReleaseSource:
    """Publisher-selected GitHub repository and access mode."""

    repository: str
    public: bool

    def __post_init__(self) -> None:
        if re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", self.repository
        ) is None or self.repository.rsplit("/", 1)[1] in {".", ".."}:
            raise ValueError("RELEASE_REPO_OLIS must be a GitHub OWNER/REPO.")


@dataclass(frozen=True, slots=True)
class NativeBinding:
    """Immutable portable product declaration, never installation authority."""

    identity: InstallationIdentity
    command_name: str
    display_name: str
    version: str
    source: ProjectSnapshot
    selection: RuntimeSelection
    capabilities: AppCapabilities
    layout: Layout
    bootstrap_env_prefix: str
    maintenance_group_name: str = "app"
    hooks: InstallationHooks = InstallationHooks()
    launch_enabled: bool = False
    config_group_name: str = "config"
    release_source: GitHubReleaseSource | None = None
    clean_start: CleanStartPolicy | None = None

    def __post_init__(self) -> None:
        """Reject inconsistent product identity and author-specific locations."""
        if self.command_name not in self.identity.commands:
            raise ValueError("Native command must belong to its distribution.")
        if not self.display_name or not self.version:
            raise ValueError(
                "Native display name and version must be nonempty."
            )
        if self.layout.root is not None:
            raise ValueError(
                "Native bindings cannot contain author filesystem locations."
            )
        if (
            re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.bootstrap_env_prefix)
            is None
        ):
            raise ValueError("Invalid native bootstrap environment prefix.")
        if (
            re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*", self.maintenance_group_name
            )
            is None
        ):
            raise ValueError("Invalid native maintenance command.")
        if (
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.config_group_name)
            is None
        ):
            raise ValueError("config_group_name must be one CLI command name.")


def encode_native_binding(binding: NativeBinding) -> bytes:
    """Encode a binding using the SDK's deterministic dataclass codec."""
    value = cast(dict[str, object], _encode(binding))
    if binding.clean_start is None:
        value.pop("clean_start")
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def decode_native_binding(data: bytes) -> NativeBinding:
    """Decode only the exact SDK binding schema, rejecting unknown fields."""
    binding = json.loads(data, object_pairs_hook=_pairs)
    if isinstance(binding, dict):
        binding.setdefault("config_group_name", "config")
        binding.setdefault("release_source", None)
        binding.setdefault("clean_start", None)
        capabilities = binding.get("capabilities")
        if isinstance(capabilities, dict):
            capabilities.setdefault("update_alias", True)
    return cast(NativeBinding, _decode(binding, NativeBinding, "binding"))


def encode_clean_start_policy(policy: CleanStartPolicy) -> bytes:
    """Encode a setup's optional clean-start policy deterministically."""
    encoded = (
        json.dumps(_encode(policy), sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()
    if len(encoded) > _CLEAN_START_MAX_BYTES:
        raise ValueError("Native setup clean-start policy is too large.")
    return encoded


def read_native_bindings(
    archive: ZipFile,
) -> tuple[NativeBinding, NativeBinding | None]:
    """Read the regular binding and validate the optional alternate identity."""
    regular = decode_native_binding(archive.read("binding.json"))
    preview = (
        decode_native_binding(archive.read("preview-binding.json"))
        if "preview-binding.json" in archive.namelist()
        else None
    )
    entries = [
        item
        for item in archive.infolist()
        if item.filename == _CLEAN_START_MEMBER
    ]
    if entries:
        if len(entries) != 1 or entries[0].file_size > _CLEAN_START_MAX_BYTES:
            raise ValueError("Native setup has an invalid clean-start policy.")
        raw = json.loads(archive.read(entries[0]), object_pairs_hook=_pairs)
        policy = cast(
            CleanStartPolicy, _decode(raw, CleanStartPolicy, "clean_start")
        )
        for binding in (regular, preview):
            if binding is not None and binding.clean_start not in (
                None,
                policy,
            ):
                raise ValueError("Native setup clean-start policies differ.")
        regular = replace(regular, clean_start=policy)
        if preview is not None:
            preview = replace(preview, clean_start=policy)
    if preview is None:
        return regular, None
    if (
        preview.identity.app_id.casefold() == regular.identity.app_id.casefold()
        or preview.identity.distribution != regular.identity.distribution
        or preview.identity.import_package != regular.identity.import_package
        or not preview.identity.apprc_reference
        or preview.identity.apprc_reference == regular.identity.apprc_reference
        or preview.identity.commands != (preview.command_name,)
        or preview.command_name.casefold()
        in {command.casefold() for command in regular.identity.commands}
        or preview.bootstrap_env_prefix.casefold()
        == regular.bootstrap_env_prefix.casefold()
        or preview.layout != Layout.native()
        or replace(
            preview,
            identity=regular.identity,
            command_name=regular.command_name,
            display_name=regular.display_name,
            layout=regular.layout,
            bootstrap_env_prefix=regular.bootstrap_env_prefix,
        )
        != regular
    ):
        raise ValueError(
            "Native preview binding differs from its declared product."
        )
    return regular, preview


@dataclass(frozen=True, slots=True)
class Artifact:
    """Exact output bytes at a repository-relative destination."""

    destination: PurePosixPath
    content: bytes
    executable: bool
    project_root: Path

    def __post_init__(self) -> None:
        """Keep publication inside the selected author repository."""
        relative_destination(self.destination)
        if not self.project_root.is_absolute():
            raise ValueError("Artifact project root must be absolute.")
