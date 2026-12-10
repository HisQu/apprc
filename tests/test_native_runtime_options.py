"""Native selector declarations and placement capture preserve CLI contracts."""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import apprc as rc
from apprc.definition.installation import (
    InstallationIdentity,
    InstallationPlacement,
    ProjectSnapshot,
    RuntimeSelection,
)
from apprc.distribution.models import AppCapabilities, NativeBinding
from apprc.interfaces.cli.options import native_runtime_parser
from apprc.services.installation import InstallationManager


def _native_install_case(
    tmp_path: Path,
) -> tuple[NativeBinding, InstallationManager]:
    """Provide real domain objects while tests replace the install operation."""
    binding = NativeBinding(
        identity=InstallationIdentity(
            "example", "example", "example", None, ("example",)
        ),
        command_name="example",
        display_name="Example",
        version="1.0",
        source=ProjectSnapshot("a" * 64, "b" * 64, "c" * 40),
        selection=RuntimeSelection("3.14"),
        capabilities=AppCapabilities(),
        layout=rc.Layout.native(),
        bootstrap_env_prefix="EXAMPLE",
    )
    manager = InstallationManager(
        rc.AppRC(app_id="example", paths=rc.Paths()).schema,
        directory=tmp_path / "installation",
        environment={},
    )
    return binding, manager


def test_native_selectors_share_declarations_without_consuming_install_arguments() -> (
    None
):
    """Root capture preserves repeated selectors while installer validation is strict."""
    runtime = native_runtime_parser()
    install = argparse.ArgumentParser(add_help=False, parents=[runtime])
    install.add_argument("--yes", "-y", action="store_true")
    args = [
        "--env-file",
        "first.env",
        "app",
        "install",
        "--env-file",
        "last.env",
        "-o",
        "--yes",
    ]
    selected, remaining = runtime.parse_known_args(args)
    assert selected.env_file == [Path("first.env"), Path("last.env")]
    assert selected.env_file_overrides_os_environ
    assert remaining == ["app", "install", "--yes"]
    installed, unknown = install.parse_known_args(args[4:])
    assert installed.env_file == [Path("last.env")]
    assert installed.yes
    assert unknown == []


def test_placement_capture_masks_disabled_paths_and_subordinate_logs(
    tmp_path: Path,
) -> None:
    """Resolved roots never enable capabilities absent from the declaration."""
    app = rc.AppRC(
        app_id="placement-capture",
        paths=rc.Paths(config=True, appdata=True, cache=True, state=True),
        layout=rc.Layout.single_root(tmp_path),
    )
    paths = app.paths(environment={})
    placement = InstallationPlacement.from_paths(paths, rc.Paths(cache=True))
    assert placement.layout == paths.layout
    assert placement.cache_dir == paths.cache_dir
    assert placement.capabilities == frozenset({"cache"})
    assert placement.config_dir is None
    assert placement.appdata_dir is None
    assert placement.state_dir is None
    assert placement.logs_dir is None


def test_native_install_reports_rollback_after_live_progress(
    tmp_path, monkeypatch, capsys
):
    from apprc.distribution.runtime import _manager
    from apprc.distribution.runtime._install_progress import report

    def fail(*args, **kwargs):
        report("stage", "Preparing Runtime")
        assert "1. Preparing Runtime" in capsys.readouterr().out
        report("result", "Installed runtime", "VALIDATED")
        error = OSError("Command is in use")
        error.add_note("AppRC installation changes were rolled back.")
        raise error

    monkeypatch.setattr(_manager, "_install_managed", fail)
    binding, manager = _native_install_case(tmp_path)
    assert _manager._install(binding, manager, tmp_path / "manager", ()) == 1
    captured = capsys.readouterr()
    assert "VALIDATED" in captured.out
    assert "installation complete" not in captured.out
    assert "Installation failed: Command is in use" in captured.err
    assert "installation changes were rolled back" in captured.err


@pytest.mark.parametrize(
    "color,no_color,expected",
    [(True, False, True), (False, False, False), (True, True, False)],
)
def test_managed_install_delegate_honors_click_color(
    tmp_path, monkeypatch, color, no_color, expected
):
    import typer
    from typer.testing import CliRunner

    from apprc.distribution.runtime import _manager
    from apprc.distribution.runtime._install_progress import report
    from apprc.interfaces.cli.installation_command import (
        mount_installation_group,
    )

    binding, manager = _native_install_case(tmp_path)

    def install(*args, **kwargs):
        report("summary", "Reinstall")
        report("result", "Environment", "CREATED", tmp_path / "environment")
        return None, manager.inspect()

    monkeypatch.setattr(_manager, "_install_managed", install)
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    app = typer.Typer(context_settings={"color": color})
    mount_installation_group(
        app,
        installer_entrypoint=lambda args: _manager._install(
            binding, manager, tmp_path / "manager", tuple(args)
        ),
    )
    result = CliRunner().invoke(app, ["install"], color=color)
    assert result.exit_code == 0, result.output
    title = f"{binding.display_name} · Reinstall"
    assert title in result.output
    assert (f"\x1b[35m{title}" in result.output) is expected
    for code in (32, 35, 36):
        assert (f"\x1b[{code}m" in result.output) is expected
    assert "managed installation complete" in result.output


@pytest.mark.parametrize(
    ("with_preview", "arguments"),
    [(False, ["--help"]), (True, ["--help"]), (True, ["-p", "--help"])],
)
def test_setup_help_lists_setup_options(
    tmp_path, monkeypatch, capsys, with_preview, arguments
):
    from apprc.distribution.runtime import _manager

    regular, _ = _native_install_case(tmp_path)
    preview = (
        replace(
            regular,
            identity=replace(
                regular.identity,
                app_id="example-preview",
                commands=("example-preview",),
            ),
            command_name="example-preview",
            bootstrap_env_prefix="EXAMPLE_PREVIEW",
        )
        if with_preview
        else None
    )
    setup = tmp_path / "example-setup"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PYAPP", str(setup))
    monkeypatch.setattr(sys, "argv", [str(setup), *arguments])
    monkeypatch.setattr(
        _manager,
        "_read_products",
        lambda: (regular, preview, None, False, False),
    )

    def install(*_args, **_kwargs):
        raise AssertionError("help must not install")

    monkeypatch.setattr(_manager, "_install", install)

    assert _manager.main() == 0

    output = capsys.readouterr().out
    assert output.index("Native setup options:") < output.index("Usage:")
    assert "--command-directory DIR" in output
    assert ("--preview" in output) is with_preview


@pytest.mark.skipif(os.name == "nt", reason="POSIX termination signals")
def test_forwarded_runtime_receives_termination_signals(tmp_path):
    """Stopping the installed command must not orphan the application."""
    import signal
    import subprocess

    from apprc.distribution.runtime import _manager

    marker = tmp_path / "terminated"
    script = (
        "import pathlib, signal, sys, time\n"
        f"marker = pathlib.Path({str(marker)!r})\n"
        "def stop(signum, _frame):\n"
        "    marker.write_text(str(signum))\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n"
    )
    previous = signal.getsignal(signal.SIGTERM)
    with (
        subprocess.Popen(
            [sys.executable, "-c", script], stdout=subprocess.PIPE
        ) as process,
        _manager._forwarded_termination_signals(process),
    ):
        assert process.stdout is not None
        assert process.stdout.readline() == b"ready\n"
        os.kill(os.getpid(), signal.SIGTERM)
        assert process.wait(timeout=10) == 0

    assert marker.read_text() == str(int(signal.SIGTERM))
    assert signal.getsignal(signal.SIGTERM) is previous


@pytest.mark.skipif(os.name == "nt", reason="POSIX termination signals")
def test_signal_relay_keeps_an_inherited_ignore():
    """A command started under nohup keeps ignoring SIGHUP."""
    import signal
    import subprocess

    from apprc.distribution.runtime import _manager

    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with (
            subprocess.Popen([sys.executable, "-c", "pass"]) as process,
            _manager._forwarded_termination_signals(process),
        ):
            assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) is not signal.SIG_IGN
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, previous)


@pytest.mark.parametrize(("returncode", "status"), [(0, 0), (3, 3), (-15, 143)])
def test_forwarded_exit_status_follows_shell_convention(returncode, status):
    """A runtime ended by SIGTERM reports 143, not a wrapped negative code."""
    from apprc.distribution.runtime import _manager

    assert _manager._exit_status(returncode) == status


@pytest.mark.parametrize(
    ("arguments", "version", "expected"),
    [
        ([], "2.0b1", "example-preview"),
        (["app", "install"], "2.0rc1", "example-preview"),
        (["app", "--", "install"], "2.0b1", "example-preview"),
        (["app", "--", "install", "-ye"], "2.0b1", None),
        (["--regular", "app", "install"], "2.0b1", "example"),
        (["app", "install"], "2.0", "example"),
        (["--regular", "app", "install", "--preview"], "2.0b1", None),
        (["--regular", "app", "install", "-ys"], "2.0b1", None),
    ],
)
def test_standalone_setup_selects_one_product(
    tmp_path, monkeypatch, capsys, arguments, version, expected
):
    from apprc.distribution.runtime import _manager

    regular, _ = _native_install_case(tmp_path)
    regular = replace(regular, version=version)
    preview = replace(
        regular,
        identity=replace(
            regular.identity,
            app_id="example-preview",
            commands=("example-preview",),
        ),
        command_name="example-preview",
        bootstrap_env_prefix="EXAMPLE_PREVIEW",
    )
    setup = tmp_path / "example-setup"
    monkeypatch.setenv("PYAPP", str(setup))
    monkeypatch.setenv("_APPRC_NATIVE_MANAGER", "1")
    monkeypatch.setenv("_APPRC_NATIVE_EXECUTABLE", str(setup))
    monkeypatch.setattr(sys, "argv", [str(setup), *arguments])
    monkeypatch.setattr(
        _manager, "_read_products", lambda: (regular, preview, None, True, True)
    )
    selected = []

    def install(binding, manager, *_args, **_kwargs):
        selected.append((binding.identity.app_id, manager.spec.app_id))
        return 0

    monkeypatch.setattr(_manager, "_install", install)
    assert _manager.main() == (0 if expected else 2)
    assert selected == ([(expected, expected)] if expected else [])
    if "-ye" in arguments:
        assert "cannot register an editable runtime" in capsys.readouterr().err
