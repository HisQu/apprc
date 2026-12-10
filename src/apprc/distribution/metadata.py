"""Read project declarations without importing application code."""

from __future__ import annotations

import re
import tomllib
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from apprc.definition.installation import (
    InstallationIdentity,
    CleanStartPolicy,
    DisposableInstallFile,
    InstallationHooks,
)
from apprc.distribution.models import (
    AppCapabilities,
    DistributionSpec,
    ProjectMetadata,
    PreviewProduct,
    relative_destination,
)
from apprc.definition.paths import Layout, Paths
from apprc.user_files.app_home.locations import assert_no_links

if TYPE_CHECKING:
    from apprc.public.app_rc import AppRC


def _validate_project_declaration(
    spec: DistributionSpec,
    committed_project: Path,
) -> None:
    """Require committed declarations while retaining explicit product composition.

    :param spec: Authored product to validate against its selected source.
    :param committed_project: Exported project directory from the requested commit.
    :return: ``None`` when all committed declarations match.
    """
    committed_spec = read_distribution_spec(committed_project)
    authored_spec = read_distribution_spec(spec.metadata.project_root)
    for metadata in (spec.metadata, authored_spec.metadata):
        if (
            committed_spec.metadata.identity != metadata.identity
            or committed_spec.metadata.version != metadata.version
            or committed_spec.metadata.command_name != metadata.command_name
            or committed_spec.metadata.project_path != metadata.project_path
            or committed_spec.metadata.distribution_path
            != metadata.distribution_path
            or committed_spec.metadata.preview != metadata.preview
            or committed_spec.metadata.python_requirement
            != metadata.python_requirement
            or committed_spec.metadata.runtime_python != metadata.runtime_python
        ):
            raise ValueError(
                "Committed project metadata does not match the author declaration."
            )
    if (
        authored_spec.capabilities != committed_spec.capabilities
        or authored_spec.display_name != committed_spec.display_name
        or authored_spec.bootstrap_env_prefix
        != committed_spec.bootstrap_env_prefix
        or authored_spec.maintenance_group_name
        != committed_spec.maintenance_group_name
        or authored_spec.launch_enabled != committed_spec.launch_enabled
    ):
        raise ValueError(
            "Committed project metadata does not match the author declaration."
        )
    if (
        spec.clean_start != committed_spec.clean_start
        or authored_spec.clean_start != committed_spec.clean_start
    ):
        raise ValueError(
            "Committed clean-start policy does not match the author declaration."
        )
    authored_hooks = _declared_hooks(spec.metadata.project_root)
    committed_hooks = _declared_hooks(committed_project)
    if authored_hooks != committed_hooks:
        raise ValueError(
            "Committed installation hook declarations do not match the author tree."
        )
    with (committed_project / "pyproject.toml").open("rb") as stream:
        icons = _icon_paths(tomllib.load(stream))
    for platform, relative in icons.items():
        path = committed_project.joinpath(*relative.parts)
        assert_no_links(path)
        if not path.is_file():
            raise ValueError(
                f"Declared {platform} icon is missing from the committed project: {relative}."
            )


def _icon_paths(document: dict[str, object]) -> dict[str, PurePosixPath]:
    """Read the optional paths to committed platform artwork."""
    settings: object = document
    for key in ("tool", "apprc", "distribution"):
        settings = settings.get(key, {}) if isinstance(settings, dict) else {}
    icons = settings.get("icons", {}) if isinstance(settings, dict) else {}
    extensions = {"windows": ".ico", "linux": ".png"}
    if not isinstance(icons, dict) or set(icons) - extensions.keys():
        raise ValueError(
            "Distribution icons must be a table with windows or linux keys."
        )
    paths: dict[str, PurePosixPath] = {}
    for platform, value in icons.items():
        if not isinstance(value, str):
            raise ValueError(
                f"Distribution {platform} icon must be a project-relative path."
            )
        path = relative_destination(value)
        if path.suffix.lower() != extensions[platform]:
            raise ValueError(
                f"Distribution {platform} icon must have a {extensions[platform]} extension."
            )
        paths[platform] = path
    return paths


def _declared_hooks(project_root: Path) -> InstallationHooks:
    """Read only hook strings explicitly authored in project metadata.

    :param project_root: Project directory containing ``pyproject.toml``.
    :return: The declared hook references, or empty hooks when omitted.
    """
    with (project_root / "pyproject.toml").open("rb") as stream:
        document = tomllib.load(stream)
    tool = document.get("tool", {})
    apprc = tool.get("apprc", {}) if isinstance(tool, dict) else {}
    settings = apprc.get("distribution", {}) if isinstance(apprc, dict) else {}
    values = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    if (
        not isinstance(values, dict)
        or set(values)
        - {"initialize", "inventory", "cleanup", "migrate", "retention"}
        or any(not isinstance(value, str) for value in values.values())
    ):
        raise ValueError("hooks must contain only string callback references.")
    return InstallationHooks(**values)


def _preview_product(
    value: object, identity: InstallationIdentity
) -> PreviewProduct:
    """Read the opt-in alternate identity from committed project metadata."""
    required = {
        "app-id",
        "command-name",
        "apprc-reference",
        "bootstrap-env-prefix",
    }
    if (
        not isinstance(value, dict)
        or not required.issubset(value)
        or set(value)
        - required
        - {
            "display-name",
            "install-next-step",
            "default-for-beta-rc",
            "short-alias",
        }
        or not isinstance(value.get("default-for-beta-rc", False), bool)
        or not isinstance(value.get("short-alias", True), bool)
        or not all(
            isinstance(item, str) and item.strip()
            for key, item in value.items()
            if key not in {"default-for-beta-rc", "short-alias"}
        )
    ):
        raise ValueError(
            "Preview requires an app ID, command, application reference, and environment prefix."
        )
    command = value["command-name"]
    if command not in identity.commands or any(
        existing != command and existing.casefold() == command.casefold()
        for existing in identity.commands
    ):
        raise ValueError("Preview command must name a distinct project script.")
    app_id = value["app-id"]
    reference = value["apprc-reference"]
    prefix = value["bootstrap-env-prefix"]
    if (
        app_id.casefold() == identity.app_id.casefold()
        or reference == identity.apprc_reference
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", prefix) is None
    ):
        raise ValueError(
            "Preview must declare a distinct app ID and application reference, and a valid environment prefix."
        )
    preview_identity = replace(
        identity, app_id=app_id, apprc_reference=reference, commands=(command,)
    )
    return PreviewProduct(
        preview_identity,
        command,
        value.get("display-name", app_id),
        prefix,
        value.get("install-next-step"),
        value.get("default-for-beta-rc", False),
        value.get("short-alias", True),
    )


def read_project_metadata(project_root: Path) -> ProjectMetadata:
    """Read PEP 621 identity and portable AppRC routing declarations."""
    root = project_root.expanduser().absolute()
    with (root / "pyproject.toml").open("rb") as stream:
        document = tomllib.load(stream)
    project = document.get("project")
    if not isinstance(project, dict):
        raise ValueError("Distribution generation requires a [project] table.")
    name, version, scripts = (
        project.get("name"),
        project.get("version"),
        project.get("scripts"),
    )
    if not isinstance(name, str) or not isinstance(version, str):
        raise ValueError(
            "Distribution generation requires project.name and project.version."
        )
    if (
        not isinstance(scripts, dict)
        or not scripts
        or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in scripts.items()
        )
    ):
        raise ValueError(
            "Declare project.scripts before generating native management support."
        )
    tool = document.get("tool", {})
    apprc = tool.get("apprc", {}) if isinstance(tool, dict) else {}
    settings = apprc.get("distribution", {}) if isinstance(apprc, dict) else {}
    if not isinstance(settings, dict):
        raise ValueError("tool.apprc.distribution must be a table.")
    allowed = {
        "app-id",
        "import-package",
        "apprc-reference",
        "project-path",
        "distribution-path",
        "command-name",
        "runtime-python",
        "display-name",
        "install-next-step",
        "icons",
        "bootstrap-env-prefix",
        "maintenance-group-name",
        "config-group-name",
        "launch-enabled",
        "hooks",
        "authoring",
        "preview",
        "clean-start",
        "config",
        "appdata",
        "cache",
        "state",
        "user-dotenv",
        "workspaces",
        "workspace-registry",
    }
    if unknown := sorted(set(settings) - allowed):
        raise ValueError(
            "Unknown tool.apprc.distribution setting: "
            + ", ".join(unknown)
            + ". See References: Distribution project settings."
        )
    string_keys = allowed - {
        "icons",
        "hooks",
        "authoring",
        "preview",
        "clean-start",
        "launch-enabled",
        "config",
        "appdata",
        "cache",
        "state",
        "user-dotenv",
        "workspaces",
        "workspace-registry",
    }
    if any(
        not isinstance(value, str)
        for key, value in settings.items()
        if key in string_keys
    ):
        raise ValueError("String distribution settings must be strings.")
    _icon_paths(document)
    distribution = re.sub(r"[-_.]+", "-", name).lower()
    packages = {
        value.split(":", 1)[0].split(".", 1)[0] for value in scripts.values()
    }
    import_package = settings.get("import-package")
    if import_package is None:
        if len(packages) != 1:
            raise ValueError("Multiple script packages require import-package.")
        import_package = packages.pop()
    if not all(part.isidentifier() for part in import_package.split(".")):
        raise ValueError("import-package must name a Python package.")
    app_id = settings.get("app-id", distribution)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", app_id) is None:
        raise ValueError("app-id must be one safe filename component.")
    reference = settings.get("apprc-reference")
    if reference is not None:
        module, separator, attribute = reference.partition(":")
        if (
            not separator
            or not all(part.isidentifier() for part in module.split("."))
            or not attribute.isidentifier()
        ):
            raise ValueError("apprc-reference must be module:object.")
    identity = InstallationIdentity(
        app_id, distribution, import_package, reference, tuple(sorted(scripts))
    )
    preview = (
        _preview_product(settings["preview"], identity)
        if "preview" in settings
        else None
    )
    if preview is not None:
        identity = replace(
            identity,
            commands=tuple(
                command
                for command in identity.commands
                if command != preview.command_name
            ),
        )
    project_path = PurePosixPath(settings.get("project-path", "."))
    if project_path != PurePosixPath("."):
        relative_destination(project_path)
    distribution_path = relative_destination(
        settings.get(
            "distribution-path", f"src/{import_package.split('.')[0]}_distr"
        )
    )
    python_requirement = project.get("requires-python", ">=3.12")
    if (
        not isinstance(python_requirement, str)
        or not python_requirement
        or "\n" in python_requirement
        or "\r" in python_requirement
    ):
        raise ValueError(
            "project.requires-python must be one explicit Python requirement."
        )
    runtime_python = settings.get("runtime-python")
    if (
        runtime_python is not None
        and re.fullmatch(r"3\.(?:0|[1-9][0-9]*)", runtime_python) is None
    ):
        raise ValueError(
            "runtime-python must be an exact CPython minor string."
        )
    return ProjectMetadata(
        root,
        identity,
        version,
        project_path,
        distribution_path,
        settings.get("command-name"),
        python_requirement,
        runtime_python,
        preview,
    )


def _clean_start_policy(value: object) -> CleanStartPolicy | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"disposable-files"}:
        raise ValueError(
            "clean-start must be a table with optional disposable-files."
        )
    files = value.get("disposable-files", {})
    if not isinstance(files, dict) or any(
        not isinstance(name, str) or not isinstance(digest, str)
        for name, digest in files.items()
    ):
        raise ValueError(
            "disposable-files must map exact file names to SHA-256 digests."
        )
    return CleanStartPolicy(
        tuple(
            DisposableInstallFile(name, digest)
            for name, digest in files.items()
        )
    )


def read_distribution_spec(project_root: Path) -> DistributionSpec:
    """Read product capabilities and runtime hook references from the project."""
    metadata = read_project_metadata(project_root)
    with (metadata.project_root / "pyproject.toml").open("rb") as stream:
        document = tomllib.load(stream)
    tool = document.get("tool", {})
    apprc = tool.get("apprc", {}) if isinstance(tool, dict) else {}
    settings = apprc.get("distribution", {}) if isinstance(apprc, dict) else {}
    if not isinstance(settings, dict):
        raise ValueError("tool.apprc.distribution must be a table.")
    hook_values = settings.get("hooks", {})
    if (
        not isinstance(hook_values, dict)
        or set(hook_values)
        - {"initialize", "inventory", "cleanup", "migrate", "retention"}
        or any(not isinstance(value, str) for value in hook_values.values())
    ):
        raise ValueError("hooks must contain only string callback references.")
    hooks = InstallationHooks(**hook_values)
    boolean_keys = (
        "config",
        "appdata",
        "cache",
        "state",
        "user-dotenv",
        "workspaces",
        "workspace-registry",
        "launch-enabled",
    )
    if any(
        key in settings and type(settings[key]) is not bool
        for key in boolean_keys
    ):
        raise ValueError(
            "Distribution capabilities and launch-enabled must be booleans."
        )
    project = document["project"]
    capabilities = AppCapabilities(
        Paths(
            **{
                key: settings.get(key, False)
                for key in ("config", "appdata", "cache", "state")
            }
        ),
        settings.get("user-dotenv", False),
        settings.get("workspaces", False),
        settings.get("workspace-registry", False),
    )
    return DistributionSpec(
        metadata,
        capabilities,
        settings.get("display-name", project["name"]),
        Layout.native(),
        settings.get("bootstrap-env-prefix", "APPRC"),
        settings.get("maintenance-group-name", "app"),
        hooks,
        settings.get("launch-enabled", False),
        config_group_name=settings.get("config-group-name", "config"),
        clean_start=_clean_start_policy(settings.get("clean-start")),
    )


def select_editable_product(
    spec: DistributionSpec, app_id: str
) -> tuple[DistributionSpec, str | None]:
    """Select the registered product and report its declared sibling."""
    regular = spec.metadata.identity.app_id
    preview = spec.metadata.preview
    if app_id == regular:
        return spec, preview.identity.app_id if preview is not None else None
    if preview is None or app_id != preview.identity.app_id:
        raise ValueError("The checkout does not declare the mounted product.")
    return replace(
        spec,
        metadata=replace(
            spec.metadata,
            identity=preview.identity,
            command_name=preview.command_name,
            preview=None,
        ),
        display_name=preview.display_name,
        bootstrap_env_prefix=preview.bootstrap_env_prefix,
    ), regular


def inspect_capabilities(apprc: AppRC) -> AppCapabilities:
    """Read registered capabilities, never application configuration values."""
    spec = apprc.schema
    return AppCapabilities(
        spec.paths,
        spec.user_dotenv is not None,
        spec.workspaces is not None,
        spec.workspaces.registry if spec.workspaces is not None else False,
        spec.update_alias,
    )
