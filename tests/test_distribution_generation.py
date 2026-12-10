"""Distribution declaration validation without importing application code."""

from __future__ import annotations

from pathlib import Path

import pytest

from apprc import AppRC, Paths
from apprc.definition.installation import InstallationHooks
from apprc.distribution.metadata import (
    _validate_project_declaration,
    inspect_capabilities,
    read_distribution_spec,
    read_project_metadata,
)
from apprc.distribution.models import relative_destination


def _write_project(
    root: Path,
    *,
    name: str = "Package.Name",
    scripts: str = 'fixture-command = "unimportable_package.cli:main"',
    requires_python: str = ">=3.12",
    settings: str = "",
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        f"[project]\nname = {name!r}\nversion = '2.0.0'\n"
        f"requires-python = {requires_python!r}\n"
        f"[project.scripts]\n{scripts}\n{settings}",
        encoding="utf-8",
    )


def test_project_metadata_keeps_app_distribution_and_import_identity_distinct(
    tmp_path: Path,
) -> None:
    _write_project(
        tmp_path,
        settings=(
            "[tool.apprc.distribution]\n"
            "app-id = 'persistent-identity'\n"
            "import-package = 'unimportable_package'\n"
            "apprc-reference = 'unimportable_package.config:MyRC'\n"
            "command-name = 'fixture-command'\n"
            "runtime-python = '3.13'\n"
            "install-next-step = 'Open a terminal and run fixture-command.'\n"
        ),
    )

    metadata = read_project_metadata(tmp_path)

    assert metadata.identity.app_id == "persistent-identity"
    assert metadata.identity.distribution == "package-name"
    assert metadata.identity.import_package == "unimportable_package"
    assert metadata.identity.commands == ("fixture-command",)
    assert (
        metadata.identity.apprc_reference == "unimportable_package.config:MyRC"
    )
    assert metadata.runtime_python_requirement == ">=3.12,==3.13.*"


def test_unknown_distribution_setting_is_named(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        settings="[tool.apprc.distribution]\ncommand = 'fixture-command'\n",
    )
    with pytest.raises(ValueError, match="setting: command\\."):
        read_project_metadata(tmp_path)


def test_distributable_example_matches_its_apprc_declaration() -> None:
    """The documented example keeps its pyproject capabilities in step."""
    import importlib.util

    root = Path(__file__).resolve().parents[1] / "examples" / "distributed_app"
    module_spec = importlib.util.spec_from_file_location(
        "apprc_demo_config_under_test",
        root / "src" / "apprc_demo" / "config.py",
    )
    assert module_spec is not None and module_spec.loader is not None
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)

    spec = read_distribution_spec(root)

    assert spec.capabilities == inspect_capabilities(module.MyRC)
    assert spec.bootstrap_env_prefix == module.MyRC.schema.bootstrap_env_prefix
    assert spec.metadata.command_name == module.MyRC.schema.command_name
    assert spec.metadata.identity.app_id == module.MyRC.schema.app_id


def test_install_next_step_must_be_text(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        settings="[tool.apprc.distribution]\ninstall-next-step = true\n",
    )
    with pytest.raises(
        ValueError, match="must be text|must be strings|install-next-step"
    ):
        read_project_metadata(tmp_path)


@pytest.mark.parametrize(
    "declaration",
    [
        "true",
        "{ macos = 'app.png' }",
        "{ windows = 'app.png' }",
        "{ linux = '../app.png' }",
        "{ linux = '/app.png' }",
    ],
)
def test_invalid_distribution_icon_declaration(tmp_path, declaration):
    _write_project(
        tmp_path, settings=f"[tool.apprc.distribution]\nicons = {declaration}\n"
    )
    with pytest.raises(ValueError, match="icon|Unsafe relative artifact path"):
        read_project_metadata(tmp_path)


def test_distribution_icon_must_exist_in_committed_project(tmp_path):
    authored, committed = (
        tmp_path / name for name in ("authored", "committed")
    )
    settings = (
        "[tool.apprc.distribution]\nicons = { linux = 'assets/app.png' }\n"
    )
    for root in (authored, committed):
        _write_project(root, settings=settings)
    spec = read_distribution_spec(authored)
    asset = committed / "assets" / "app.png"
    asset.parent.mkdir()
    with pytest.raises(ValueError, match="missing from the committed project"):
        _validate_project_declaration(spec, committed)
    asset.write_bytes(b"image")
    _validate_project_declaration(spec, committed)


def test_distribution_spec_captures_capabilities_hooks_and_launch_setting(
    tmp_path: Path,
) -> None:
    _write_project(
        tmp_path,
        settings=(
            "[tool.apprc.distribution]\n"
            "config = true\n"
            "cache = true\n"
            "workspaces = true\n"
            "workspace-registry = true\n"
            "launch-enabled = true\n"
            "[tool.apprc.distribution.hooks]\n"
            "initialize = 'fixture_app:initialize'\n"
        ),
    )

    spec = read_distribution_spec(tmp_path)

    assert spec.capabilities.paths == Paths(config=True, cache=True)
    assert spec.capabilities.workspaces
    assert spec.capabilities.workspace_registry
    assert spec.hooks == InstallationHooks(initialize="fixture_app:initialize")
    assert spec.launch_enabled
    assert spec.layout.root is None


def test_multiple_console_commands_require_an_explicit_selection(
    tmp_path: Path,
) -> None:
    _write_project(
        tmp_path,
        scripts=(
            'first-command = "fixture_app:first"\n'
            'second-command = "fixture_app:second"'
        ),
        settings=(
            "[tool.apprc.distribution]\nimport-package = 'fixture_app'\n"
        ),
    )

    with pytest.raises(ValueError, match="Multiple console commands"):
        read_distribution_spec(tmp_path)


@pytest.mark.parametrize("value", ("3.13.*", ">=3.13", "python3.13", "3.13.1"))
def test_runtime_python_must_be_an_exact_minor(
    tmp_path: Path, value: str
) -> None:
    _write_project(
        tmp_path,
        settings=(f"[tool.apprc.distribution]\nruntime-python = {value!r}\n"),
    )

    with pytest.raises(ValueError, match="runtime-python"):
        read_project_metadata(tmp_path)


def test_artifact_destination_rejects_escaping_and_platform_specific_paths() -> (
    None
):
    for destination in (
        "../outside",
        "/absolute",
        "C:/outside",
        "nested\\outside",
    ):
        with pytest.raises(ValueError):
            relative_destination(destination)


def test_capability_inspection_does_not_create_installation_state() -> None:
    app = AppRC(app_id="generation-fixture", paths=Paths(cache=True))

    capabilities = inspect_capabilities(app)

    assert capabilities.paths == Paths(cache=True)
    assert not capabilities.workspaces
    assert not app.installation().directory.exists()


def test_preview_keeps_the_regular_installation_identity(
    tmp_path: Path,
) -> None:
    regular = "fixture-command = 'unimportable_package.cli:main'"
    settings = (
        "[tool.apprc.distribution]\n"
        "app-id = 'fixture'\ncommand-name = 'fixture-command'\n"
        "apprc-reference = 'unimportable_package.config:APP_RC'\n"
        "bootstrap-env-prefix = 'FIXTURE'\n"
    )
    _write_project(tmp_path, scripts=regular, settings=settings)
    before = read_project_metadata(tmp_path).identity
    _write_project(
        tmp_path,
        scripts=regular
        + "\nfixture-preview = 'unimportable_package.cli:preview_main'",
        settings=settings
        + (
            "[tool.apprc.distribution.preview]\n"
            "app-id = 'fixture-preview'\ncommand-name = 'fixture-preview'\n"
            "apprc-reference = 'unimportable_package.preview:APP_RC'\n"
            "bootstrap-env-prefix = 'FIXTURE_PREVIEW'\n"
        ),
    )
    product = read_distribution_spec(tmp_path)
    assert product.metadata.identity == before
    assert product.metadata.preview is not None
    assert product.metadata.preview.identity.commands == ("fixture-preview",)
    assert product.metadata.preview.identity.distribution == before.distribution


def test_preview_must_use_a_separate_bootstrap_prefix(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        scripts="fixture-command = 'unimportable_package.cli:main'\n"
        "fixture-preview = 'unimportable_package.cli:preview_main'",
        settings=(
            "[tool.apprc.distribution]\nbootstrap-env-prefix = 'FIXTURE'\n"
            "[tool.apprc.distribution.preview]\n"
            "app-id = 'fixture-preview'\ncommand-name = 'fixture-preview'\n"
            "apprc-reference = 'unimportable_package.preview:APP_RC'\n"
            "bootstrap-env-prefix = 'fixture'\n"
        ),
    )
    with pytest.raises(ValueError, match="distinct bootstrap"):
        read_distribution_spec(tmp_path)


def test_native_clean_start_policy_must_match_committed_declaration(tmp_path):
    from dataclasses import replace

    from apprc import CleanStartPolicy

    authored, committed = tmp_path / "authored", tmp_path / "committed"
    _write_project(authored, settings="[tool.apprc.distribution.clean-start]\n")
    _write_project(committed)
    spec = read_distribution_spec(authored)
    assert spec.clean_start == CleanStartPolicy()
    with pytest.raises(ValueError, match="Committed clean-start policy"):
        _validate_project_declaration(spec, committed)
    with pytest.raises(ValueError, match="Committed clean-start policy"):
        _validate_project_declaration(replace(spec, clean_start=None), authored)
