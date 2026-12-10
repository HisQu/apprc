from __future__ import annotations

import json
from pathlib import Path

import click
import pytest
import typer
from dotenv import dotenv_values
from typer.testing import CliRunner

import apprc as rc
from apprc.definition.paths import Layout, Paths
from apprc.interfaces.cli.mount import mount_app_cli
from apprc.user_files.app_home.application import AppFiles
from apprc.user_files.app_home.writes import StaleEditError
from apprc.user_files.env_files import secret_migration
from apprc.user_files.env_files.secrets import ensure_secret_file


def _root_cli(app_rc: rc.AppRC) -> tuple[typer.Typer, dict[str, typer.Typer]]:
    app = typer.Typer()
    groups = mount_app_cli(app, app_rc)
    return app, groups


def test_root_paths_is_zero_write_and_uses_captured_config_location(
    tmp_path: Path,
) -> None:
    kit = rc.AppRC(
        app_id="read_only_paths",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
    )
    app, groups = _root_cli(kit)

    result = CliRunner().invoke(app, ["app", "paths", "--json"])

    assert result.exit_code == 0, result.output
    assert set(groups) >= {"config"}
    payload = json.loads(result.output)
    config_dir = kit.paths(environment={}).require("config")
    assert payload["paths"]["config"] == str(config_dir)
    assert payload["exists"]["config"] is False
    assert not config_dir.exists()


def test_config_setup_and_edit_are_persisted_and_reload(tmp_path: Path) -> None:
    kit = rc.AppRC(
        app_id="saved_config",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
    )

    @kit.config("global", prefix="SAVED_CONFIG_")
    class Settings(rc.Config):
        profile: str = rc.field("SAVED_CONFIG_PROFILE", default="default")

    app, _ = _root_cli(kit)
    runner = CliRunner()
    setup = runner.invoke(app, ["config", "setup", "--yes"])
    update = runner.invoke(
        app,
        ["config", "set", "global.profile", "local", "--scope", "user"],
    )

    assert setup.exit_code == 0, setup.output
    assert update.exit_code == 0, update.output
    assert (
        kit.resolve(environment={}).source.values["SAVED_CONFIG_PROFILE"]
        == "local"
    )
    assert (tmp_path / "home" / "config" / "apprc.user.env").read_text(
        encoding="utf-8"
    ) == 'SAVED_CONFIG_PROFILE="local"\n'


def _plain_error(output: str) -> str:
    """Join a Rich error panel into one line, whatever color and width CI forces."""
    return " ".join(click.unstyle(output).replace("│", " ").split())


def test_config_set_errors_name_the_argument_to_fix(tmp_path: Path) -> None:
    kit = rc.AppRC(
        app_id="set_errors",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
    )

    @kit.config("global", prefix="SET_ERRORS_")
    class Settings(rc.Config):
        mode: str = rc.field(
            "SET_ERRORS_MODE", default="fast", choices=("fast", "safe")
        )

    app, _ = _root_cli(kit)
    runner = CliRunner()
    before_setup = runner.invoke(
        app,
        ["config", "set", "global.mode", "safe", "--scope", "user"],
    )
    setup = runner.invoke(app, ["config", "setup", "--yes"])
    bad_value = runner.invoke(
        app,
        ["config", "set", "global.mode", "slow", "--scope", "user"],
    )

    before_message = _plain_error(before_setup.output)
    bad_message = _plain_error(bad_value.output)
    assert before_setup.exit_code == 2
    assert "Invalid value for --scope" in before_message
    assert "Run `set_errors config setup`." in before_message
    assert setup.exit_code == 0, setup.output
    assert bad_value.exit_code == 2
    assert "Invalid value for KEY / VALUE" in bad_message
    assert "--scope" not in bad_message


def test_workspace_lifecycle_is_root_group_and_config_setup_does_not_initialize_it(
    tmp_path: Path,
) -> None:
    kit = rc.AppRC(
        app_id="workspace_commands",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
        workspaces=rc.Workspaces(),
    )
    app, groups = _root_cli(kit)
    runner = CliRunner()
    setup = runner.invoke(app, ["config", "setup", "--yes"])
    root = tmp_path / "workspace"
    assert setup.exit_code == 0, setup.output
    assert not root.exists()
    add = runner.invoke(app, ["workspace", "add", "work", str(root)])
    listing = runner.invoke(app, ["workspace", "list", "--json"])

    assert "workspace" in groups
    assert add.exit_code == 0, add.output
    assert (root / "apprc.workspace.env").is_file()
    assert listing.exit_code == 0, listing.output
    payload = json.loads(listing.output)
    assert payload["registry"]["selected_workspace"] == "work"
    assert payload["registry"]["workspaces"] == [
        {"name": "work", "root": str(root.resolve())}
    ]


def test_workspace_registration_owns_config_and_purge_preserves_workspace(
    tmp_path: Path,
) -> None:
    kit = rc.AppRC(
        app_id="workspace_owned_config",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        workspaces=rc.Workspaces(),
    )
    manager = kit.workspaces(environment={})
    config = kit.paths(environment={}).require("config")
    root = tmp_path / "workspace"
    root.mkdir()
    data = root / "data.txt"
    data.write_text("external workspace data", encoding="utf-8")
    assert not config.exists()

    registry = manager.register_workspace("work", root)

    assert registry.workspaces["work"].root == root
    assert manager.registry().selected_workspace == "work"
    assert json.loads(
        (config / ".apprc-owner.json").read_text(encoding="utf-8")
    ) == {
        "schema_version": 1,
        "app_id": "workspace_owned_config",
        "category": "config",
    }
    assert not (config / "apprc.user.env").exists()
    workspace_files = {
        path: path.read_bytes() for path in root.iterdir() if path.is_file()
    }
    maintenance = kit.maintain(environment={})
    plans = maintenance.plan_purge(("config",))
    assert manager.registry_path() in plans[0].targets

    (result,) = maintenance.apply_purge(plans)

    assert manager.registry_path() in result.removed
    assert not config.exists()
    assert data.read_text(encoding="utf-8") == "external workspace data"
    assert {
        path: path.read_bytes() for path in root.iterdir() if path.is_file()
    } == workspace_files


def test_workspace_registration_refuses_nonempty_unowned_config(
    tmp_path: Path,
) -> None:
    kit = rc.AppRC(
        app_id="workspace_unowned_config",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        workspaces=rc.Workspaces(),
    )
    config = kit.paths(environment={}).require("config")
    config.mkdir(parents=True)
    user_file = config / "apprc.user.env"
    user_file.write_text("USER_VALUE=keep\n", encoding="utf-8")
    manager = kit.workspaces(environment={})
    root = tmp_path / "workspace"

    with pytest.raises(ValueError, match="nonempty unowned"):
        manager.register_workspace("work", root)

    assert not manager.registry_path().exists()
    assert not (config / ".apprc-owner.json").exists()
    assert user_file.read_text(encoding="utf-8") == "USER_VALUE=keep\n"
    assert set(config.iterdir()) == {user_file}
    assert not root.exists()


@pytest.mark.parametrize(
    ("stored", "expected"),
    (
        ("private-value", "private-value"),
        ("${LEGACY_SOURCE} café", "private-value café"),
    ),
)
def test_secret_migration_moves_value_to_private_companion(
    tmp_path: Path, stored: str, expected: str
) -> None:
    kit = rc.AppRC(
        app_id="secret_migration",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
    )

    @kit.config("credentials", prefix="SECRET_MIGRATION_")
    class Credentials(rc.Config):
        token: str = rc.field("SECRET_MIGRATION_TOKEN", secret=True)

    manager = kit.manage(environment={"LEGACY_SOURCE": "private-value"})
    manager.setup()
    files = AppFiles(kit.schema, manager.paths)
    ordinary = files.user_dotenv_path()
    secret = files.user_secret_dotenv_path()
    ordinary.write_text(
        f'SECRET_MIGRATION_TOKEN="{stored}"\n', encoding="utf-8"
    )
    plan = manager.plan_secret_migration("user")

    assert plan.keys == ("SECRET_MIGRATION_TOKEN",)
    assert "private-value" not in repr(plan)
    manager.apply_secret_migration(plan)

    assert "SECRET_MIGRATION_TOKEN" not in ordinary.read_text(encoding="utf-8")
    assert "SECRET_MIGRATION_TOKEN" in secret.read_text(encoding="utf-8")
    assert "private-value" not in repr(manager.inspect())
    assert manager.resolve().source.values["SECRET_MIGRATION_TOKEN"] == expected


@pytest.mark.parametrize("changed_file", ("ordinary", "secret"))
def test_secret_migration_rejects_an_intervening_write_during_planning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed_file: str
) -> None:
    managed = tmp_path / "managed"
    ordinary = managed / "apprc.user.env"
    secret = managed / "apprc.user.secret.env"
    captured_ordinary = b'MIGRATION_TOKEN="fixture-token"\r\n'
    assert ensure_secret_file(secret).available
    ordinary.write_bytes(captured_ordinary)
    changed = ordinary if changed_file == "ordinary" else secret
    foreign = b"# Another writer changed this file\r\n"
    original = secret_migration.set_dotenv_document_value

    def set_after_intervening_write(
        text: str, *, env_key: str, value: str, literal: bool = False
    ):
        changed.write_bytes(foreign)
        return original(text, env_key=env_key, value=value, literal=literal)

    # > Interleave a write after the planner has read both source documents.
    monkeypatch.setattr(
        secret_migration,
        "set_dotenv_document_value",
        set_after_intervening_write,
    )
    plan = secret_migration.plan_secret_migration(
        ordinary, secret, {"MIGRATION_TOKEN"}
    )

    with pytest.raises(StaleEditError):
        secret_migration.apply_secret_migration(plan)
    assert changed.read_bytes() == foreign
    if changed_file == "secret":
        assert ordinary.read_bytes() == captured_ordinary


@pytest.mark.parametrize("companion_exists", (False, True))
def test_secret_migration_distinguishes_an_absent_and_empty_companion(
    tmp_path: Path, companion_exists: bool
) -> None:
    managed = tmp_path / "managed"
    ordinary = managed / "apprc.user.env"
    secret = managed / "apprc.user.secret.env"
    assert ensure_secret_file(secret).available
    captured_ordinary = b'MIGRATION_TOKEN="fixture-token"\r\nKEEP=true\r\n'
    ordinary.write_bytes(captured_ordinary)
    if not companion_exists:
        secret.unlink()
    plan = secret_migration.plan_secret_migration(
        ordinary, secret, {"MIGRATION_TOKEN"}
    )

    if companion_exists:
        secret.unlink()
    else:
        assert ensure_secret_file(secret).available

    with pytest.raises(StaleEditError):
        secret_migration.apply_secret_migration(plan)
    assert secret.exists() is not companion_exists
    assert ordinary.read_bytes() == captured_ordinary

    fresh = secret_migration.plan_secret_migration(
        ordinary, secret, {"MIGRATION_TOKEN"}
    )
    secret_migration.apply_secret_migration(fresh)
    assert ordinary.read_bytes() == b"KEEP=true\n"
    assert dotenv_values(secret)["MIGRATION_TOKEN"] == "fixture-token"


def test_secret_migration_recovers_with_fresh_plan_after_ordinary_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit = rc.AppRC(
        app_id="secret_migration_recovery",
        paths=Paths(config=True),
        layout=Layout.single_root(tmp_path / "home"),
        user_dotenv=rc.UserDotenv(),
    )

    @kit.config("credentials", prefix="SECRET_RECOVERY_")
    class Credentials(rc.Config):
        token: str = rc.field("SECRET_RECOVERY_TOKEN", secret=True)
        password: str = rc.field("SECRET_RECOVERY_PASSWORD", secret=True)
        retained_token: str = rc.field(
            "SECRET_RECOVERY_RETAINED_TOKEN", secret=True
        )
        label: str = rc.field("SECRET_RECOVERY_LABEL")

    manager = kit.manage(environment={})
    manager.setup()
    manager.apply_edit(
        manager.plan_update(
            "SECRET_RECOVERY_RETAINED_TOKEN", "existing-private", scope="user"
        )
    )
    ordinary = manager.writable_path("user")
    secret = manager.writable_path("user", secret=True)
    retained_ordinary = (
        '# Retain this setting.\nSECRET_RECOVERY_LABEL="saved"\n'
    )
    ordinary.write_text(
        retained_ordinary
        + 'SECRET_RECOVERY_TOKEN="migrating-token"\n'
        + 'SECRET_RECOVERY_PASSWORD="migrating-password"\n',
        encoding="utf-8",
    )
    ordinary_before = ordinary.read_bytes()
    expected_secret = {
        "SECRET_RECOVERY_RETAINED_TOKEN": "existing-private",
        "SECRET_RECOVERY_TOKEN": "migrating-token",
        "SECRET_RECOVERY_PASSWORD": "migrating-password",
    }
    plan = manager.plan_secret_migration("user")
    write_text_atomic = secret_migration.write_text_atomic

    def fail_ordinary_write(
        path: Path, text: str, *, private: bool = False
    ) -> Path:
        if path == ordinary:
            assert dotenv_values(secret) == expected_secret
            assert ordinary.read_bytes() == ordinary_before
            raise OSError("ordinary file write interrupted")
        return write_text_atomic(path, text, private=private)

    with monkeypatch.context() as interruption:
        interruption.setattr(
            secret_migration, "write_text_atomic", fail_ordinary_write
        )
        with pytest.raises(OSError):
            manager.apply_secret_migration(plan)

    assert ordinary.read_bytes() == ordinary_before
    assert dotenv_values(secret) == expected_secret
    partial_values = manager.resolve().source.values
    for key, value in expected_secret.items():
        assert partial_values[key] == value
    assert partial_values["SECRET_RECOVERY_LABEL"] == "saved"
    status = manager.secret_status("user")
    assert status.available
    assert status.reason is None

    secret_after_interruption = secret.read_bytes()
    with pytest.raises(StaleEditError) as stale:
        manager.apply_secret_migration(plan)
    assert stale.value.path == secret
    assert ordinary.read_bytes() == ordinary_before
    assert secret.read_bytes() == secret_after_interruption

    fresh_plan = manager.plan_secret_migration("user")
    manager.apply_secret_migration(fresh_plan)

    assert ordinary.read_text(encoding="utf-8") == retained_ordinary
    assert dotenv_values(ordinary) == {"SECRET_RECOVERY_LABEL": "saved"}
    assert dotenv_values(secret) == expected_secret
    recovered_values = manager.resolve().source.values
    for key, value in expected_secret.items():
        assert recovered_values[key] == value
    assert recovered_values["SECRET_RECOVERY_LABEL"] == "saved"
    status = manager.secret_status("user")
    assert status.available
    assert status.reason is None
