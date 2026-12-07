"""Opt-in native end-to-end installation, ownership, and editable acceptance."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile
from typing import Any

import pytest

from apprc.distribution import build_native_distribution
from apprc.distribution.models import DistributionSpec, decode_native_binding
from apprc.distribution.project import PreparedProject
from apprc.user_files.installation.discovery import installation_directory
from tests.support_pyapp import authoring_environment, isolated_environment, run

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("APPRC_TEST_PYAPP") != "1",
        reason="Set APPRC_TEST_PYAPP=1 to enable native feasibility tests.",
    ),
    pytest.mark.skipif(
        sys.platform != "linux",
        reason="The native managed lifecycle fixture uses Linux setup artifacts.",
    ),
]

NativeProduct = tuple[Path, Path, Path, Path, DistributionSpec, PreparedProject]


@pytest.fixture(autouse=True)
def _require_serial_native_product(request: pytest.FixtureRequest) -> None:
    if hasattr(request.config, "workerinput"):
        pytest.fail("Run native PyApp tests serially with pytest -n 0.")


def _record(directory: Path) -> dict[str, Any]:
    result = json.loads(
        (directory / "installation.json").read_text(encoding="utf-8")
    )
    assert isinstance(result, dict)
    return result


def _active_slot(record: dict[str, Any]) -> str:
    active = record.get("active_runtime")
    assert isinstance(active, dict)
    slot = active.get("slot_id")
    assert isinstance(slot, str)
    return slot


def _pending_slot(record: dict[str, Any]) -> str:
    operation = record.get("operation")
    assert isinstance(operation, dict)
    intended = operation.get("intended")
    assert isinstance(intended, dict)
    runtime = intended.get("runtime")
    assert isinstance(runtime, dict)
    slot = runtime.get("slot_id")
    assert isinstance(slot, str)
    return slot


def _host(root: Path) -> tuple[dict[str, str], Path]:
    environment = isolated_environment(root)
    command_directory = Path(environment["HOME"]).parent / "commands"
    command_directory.mkdir(exist_ok=True)
    environment["PATH"] = str(command_directory)
    return environment, command_directory


def _install(setup: Path, command_directory: Path) -> list[str]:
    return [
        str(setup),
        "app",
        "install",
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(command_directory),
    ]


def _inspect(
    command: Path, environment: dict[str, str], cwd: Path
) -> dict[str, Any]:
    result = run([str(command), "inspect"], environment=environment, cwd=cwd)
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict)
    return payload


def _package_metadata(
    project: Path, environment: dict[str, str]
) -> dict[str, str | None]:
    code = (
        "import importlib.metadata as metadata\n"
        "import json\n"
        "from importlib.metadata import PackageNotFoundError\n"
        "names = ('fixture-feature-dependency', 'fixture-dev-dependency')\n"
        "result = {}\n"
        "for name in names:\n"
        "    try:\n"
        "        result[name] = metadata.version(name)\n"
        "    except PackageNotFoundError:\n"
        "        result[name] = None\n"
        "print(json.dumps(result, sort_keys=True))\n"
    )
    output = run(
        [str(project / ".venv" / "bin" / "python"), "-I", "-c", code],
        environment=environment,
        cwd=project,
    ).stdout
    payload = json.loads(output)
    assert isinstance(payload, dict)
    return payload


@pytest.mark.parametrize("editable", [False, True])
def test_first_install_backs_up_legacy_linux_appdata(
    tmp_path: Path, native_product: NativeProduct, editable: bool
) -> None:
    import pty

    project, uv, setup, _, spec, _ = native_product
    host, commands = _host(tmp_path / "host")
    host["PATH"] += os.pathsep + str(uv.parent)
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=host
    )
    legacy = directory.parent
    (legacy / "storage").mkdir(parents=True)
    (legacy / "storage" / "results.sqlite").write_bytes(b"synthetic database")
    (legacy / "apprc.toml").write_text("synthetic configuration")
    (legacy / "apprc.user.env").write_text("synthetic settings")
    arguments = _install(setup, commands)
    if editable:
        run(
            [str(uv), "sync", "--locked", "--no-default-groups"],
            environment=host,
            cwd=project,
        )
        arguments[0] = str(project / ".venv" / "bin" / "fixture-app")
        arguments.append("-e")
    declined = run(arguments, environment=host, cwd=project, check=False)
    assert (
        declined.returncode != 0
        and "interactively" in declined.stdout + declined.stderr
    )
    assert not (directory / "installation.json").exists()
    assert (
        legacy / "storage" / "results.sqlite"
    ).read_bytes() == b"synthetic database"
    arguments.remove("--yes")
    master, terminal = pty.openpty()
    try:
        with subprocess.Popen(
            arguments,
            stdin=terminal,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=project,
            env=host,
            text=True,
        ) as process:
            os.write(master, b"y\nn\n")
            try:
                output, _ = process.communicate(timeout=180)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        assert process.returncode == 0, output
    finally:
        os.close(terminal)
        os.close(master)
    assert _record(directory)["status"] == "ready"
    assert (commands / "fixture-app").is_file()
    assert (legacy / "appdata").is_dir() and not (legacy / "storage").exists()
    (backup,) = legacy.parent.glob(f".{legacy.name}.apprc-backup-*")
    assert "Backup destination" in output and str(backup) in output
    assert (
        backup / "storage" / "results.sqlite"
    ).read_bytes() == b"synthetic database"
    assert (backup / "apprc.toml").read_text() == "synthetic configuration"
    assert (backup / "apprc.user.env").read_text() == "synthetic settings"


@pytest.mark.parametrize("preview_first", [False, True])
def test_editable_preview_shares_checkout_with_independent_records(
    tmp_path: Path,
    native_checkout: tuple[Path, Path, dict[str, str]],
    preview_first: bool,
) -> None:
    source, uv, author = native_checkout
    project = tmp_path / "checkout"
    shutil.copytree(
        source,
        project,
        ignore=shutil.ignore_patterns(".git", ".venv", ".cache", "dist"),
    )
    metadata = project / "pyproject.toml"
    metadata.write_text(
        metadata.read_text()
        .replace(
            "[project.scripts]\n",
            "[project.scripts]\nfixture-preview = 'fixture_preview:main'\n",
        )
        .replace(
            "'fixture_app', 'fixture_config'",
            "'fixture_app', 'fixture_config', 'fixture_preview', 'fixture_preview_config'",
        )
        + "\n[tool.apprc.distribution.preview]\n"
        "app-id = 'fixture-preview'\ncommand-name = 'fixture-preview'\n"
        "apprc-reference = 'fixture_preview_config:APP_RC'\n"
        "bootstrap-env-prefix = 'FIXTURE_PREVIEW'\n"
    )
    (project / "fixture_preview.py").write_text(
        (project / "fixture_app.py")
        .read_text()
        .replace(
            "from fixture_config import", "from fixture_preview_config import"
        )
    )
    (project / "fixture_preview_config.py").write_text(
        (project / "fixture_config.py")
        .read_text()
        .replace(
            "app_id='fixture-app'",
            "app_id='fixture-preview', bootstrap_env_prefix='FIXTURE_PREVIEW'",
        )
        .replace("command_name='fixture-app'", "command_name='fixture-preview'")
    )
    (project / ".gitignore").write_text(".venv/\n__pycache__/\n*.egg-info/\n")
    host, commands = _host(tmp_path / "host")
    host["PATH"] += os.pathsep + str(uv.parent) + os.pathsep + os.defpath
    run([str(uv), "lock"], environment=host, cwd=project)
    run(
        [str(uv), "sync", "--locked", "--no-default-groups"],
        environment=host,
        cwd=project,
    )
    for git_args in (
        ["init", "-qb", "main"],
        ["add", "."],
        ["-c", "commit.gpgsign=false", "commit", "-qm", "editable fixture"],
    ):
        run(["git", *git_args], environment=author, cwd=project)
    upstream = tmp_path / "upstream.git"
    run(
        ["git", "clone", "--bare", str(project), str(upstream)],
        environment=author,
        cwd=tmp_path,
    )
    run(
        ["git", "remote", "add", "origin", str(upstream)],
        environment=author,
        cwd=project,
    )
    run(["git", "fetch", "origin"], environment=author, cwd=project)
    run(
        ["git", "branch", "--set-upstream-to=origin/main"],
        environment=author,
        cwd=project,
    )
    prefix = project / ".venv"
    regular = "fixture-app"
    preview = "fixture-preview"
    product_order = (preview, regular) if preview_first else (regular, preview)
    help_output = run(
        [str(prefix / "bin" / regular), "app", "install", "--help"],
        environment=host,
        cwd=project,
    )
    assert "--preview" in help_output.stdout
    for product in product_order:
        direct = product == regular or preview_first
        executable = prefix / "bin" / (product if direct else regular)
        selection = [] if direct else ["-p"]
        run(
            [
                str(executable),
                "app",
                "install",
                "-e",
                *selection,
                "--yes",
                "--skip-setup",
                "--command-directory",
                str(commands),
            ],
            environment=host,
            cwd=project,
        )
    installations = {
        product: installation_directory(product, environment=host)
        for product in product_order
    }
    records = {
        product: _record(directory)
        for product, directory in installations.items()
    }
    for product in product_order:
        assert records[product]["status"] == "ready"
        assert records[product]["active_runtime"]["environment"] == str(prefix)
        assert _inspect(commands / product, host, tmp_path)["paths"] == {
            name: records[product]["placement"].get(f"{name}_dir")
            for name in ("config", "appdata", "cache", "state")
        }
    assert (
        records[regular]["placement"]["appdata_dir"]
        != records[preview]["placement"]["appdata_dir"]
    )
    blocked = run(
        [
            str(commands / product_order[0]),
            "app",
            "uninstall",
            "--remove-repository",
            "--yes",
        ],
        environment=host,
        cwd=tmp_path,
        check=False,
    )
    assert (
        blocked.returncode != 0
        and "still uses" in blocked.stdout + blocked.stderr
    )
    assert {
        product: _record(directory)
        for product, directory in installations.items()
    } == records
    if not preview_first:
        hooks = {
            product: Path(record["placement"]["config_dir"])
            / "native-hook.json"
            for product, record in records.items()
        }
        before = {product: hook.read_bytes() for product, hook in hooks.items()}
        updated = run(
            [str(commands / preview), "app", "update", "--yes"],
            environment=host,
            cwd=tmp_path,
        )
        assert updated.stdout.count("Dependencies synchronized.") == 1
        assert all(
            hook.read_bytes() != before[product]
            for product, hook in hooks.items()
        )
    removed, survivor = product_order
    run(
        [str(commands / removed), "app", "uninstall", "--yes"],
        environment=host,
        cwd=tmp_path,
    )
    assert not (commands / removed).exists()
    assert project.is_dir() and prefix.is_dir()
    assert _record(installations[survivor])["status"] == "ready"
    assert (
        _inspect(commands / survivor, host, tmp_path)["paths"]["appdata"]
        == records[survivor]["placement"]["appdata_dir"]
    )


def test_native_authoring_fails_closed_on_stale_source_and_binding(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    project_root, uv, _setup, checksums, spec, project = native_product
    original_checksums = checksums.read_bytes()
    original_lock = (project_root / "uv.lock").read_bytes()
    with pytest.raises(ValueError):
        build_native_distribution(
            spec,
            replace(
                project, source=replace(project.source, lock_digest="0" * 64)
            ),
            uv=uv,
            workspace=tmp_path / "stale-lock",
            environment=authoring_environment(),
            extras=("native-feature",),
        )
    assert checksums.read_bytes() == original_checksums
    assert (project_root / "uv.lock").read_bytes() == original_lock
    with pytest.raises(ValueError):
        build_native_distribution(
            replace(spec, metadata=replace(spec.metadata, version="9.0.0")),
            project,
            uv=uv,
            workspace=tmp_path / "stale-binding",
            environment=authoring_environment(),
            extras=("native-feature",),
        )
    assert checksums.read_bytes() == original_checksums


def test_native_artifacts_match_manifest_and_binding(
    native_product: NativeProduct,
) -> None:
    project_root, _, setup_a, checksums_a, spec, project = native_product
    checksums_b = project_root.parent / "fixture-b" / "dist" / "SHA256SUMS"
    fixture_root = project_root.parent
    assert not list(fixture_root.glob("native-build-*"))
    for name in ("native-build", "native-build-b"):
        reports = list((fixture_root / "reports" / name).glob("*/report.json"))
        assert {
            json.loads(report.read_text(encoding="utf-8"))["target"]
            for report in reports
        } == {"x86_64-unknown-linux-gnu", "x86_64-pc-windows-msvc"}
    expected_outputs = {
        f"{spec.metadata.identity.app_id}-setup-linux-x86_64",
        f"{spec.metadata.identity.app_id}-setup-windows-x86_64.exe",
    }
    for checksums in (checksums_a, checksums_b):
        manifest = {
            name: digest
            for digest, name in (
                line.split("  ", 1)
                for line in checksums.read_text(encoding="ascii").splitlines()
            )
        }
        assert set(manifest) == expected_outputs
        for name, expected_digest in manifest.items():
            with (checksums.parent / name).open("rb") as stream:
                assert (
                    hashlib.file_digest(stream, "sha256").hexdigest()
                    == expected_digest
                )
    with ZipFile(setup_a) as native_archive:
        binding = decode_native_binding(native_archive.read("binding.json"))
        assert binding.identity == spec.metadata.identity
        assert binding.source == project.source
        assert binding.selection.extras == ("native-feature",)


def test_windows_setup_links_the_bound_application_version(
    native_product: NativeProduct,
) -> None:
    llvm_readobj = shutil.which("llvm-readobj")
    if llvm_readobj is None:
        pytest.skip("llvm-readobj is unavailable for PE resource inspection")
    _, _, _, checksums, spec, _ = native_product
    setup = (
        checksums.parent
        / f"{spec.metadata.identity.app_id}-setup-windows-x86_64.exe"
    )
    resources = run(
        [llvm_readobj, "--coff-resources", str(setup)],
        environment=authoring_environment(),
        cwd=setup.parent,
    ).stdout
    assert "Type: VERSIONINFO (ID 16)" in resources
    with ZipFile(setup) as archive:
        binding = decode_native_binding(archive.read("binding.json"))
    assert binding.version == "1.0.0"
    content = setup.read_bytes()
    assert (
        struct.pack(
            "<8I", 0xFEEF04BD, 0x10000, 1 << 16, 400, 1 << 16, 400, 0x3F, 0
        )
        in content
    )
    assert content.count("1.0.0\0".encode("utf-16le")) >= 2


def test_native_managed_command_and_doctor_use_installed_runtime(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    project_root, _, setup_a, _, spec, project = native_product
    command_name = spec.metadata.command_name
    assert command_name is not None
    environment, command_directory = _host(tmp_path / "host")
    run(
        _install(setup_a, command_directory),
        environment=environment,
        cwd=tmp_path,
    )
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    first = _record(directory)
    slot_a = _active_slot(first)
    runtime_a = directory / "runtimes" / slot_a
    assert hashlib.sha256(
        (runtime_a / "project.zip").read_bytes()
    ).hexdigest() == (project.source.digest)
    assert (runtime_a / "project.zip").is_file()
    assert (runtime_a / "source" / "uv.lock").read_bytes() == (
        project_root / "uv.lock"
    ).read_bytes()
    initialize_event = json.loads(
        (
            Path(_record(directory)["placement"]["config_dir"])
            / "native-hook.json"
        ).read_text(encoding="utf-8")
    )
    assert initialize_event["operation_id"]
    assert initialize_event["generation_id"] == first["generation_id"]
    assert initialize_event["directory"] == str(directory)
    placement = first.get("placement")
    assert isinstance(placement, dict)
    manager = directory / command_name
    outside = tmp_path / "outside-checkout"
    outside.mkdir()
    conflicting = {
        **environment,
        "VIRTUAL_ENV": str(tmp_path / "unrelated-venv"),
        "PYTHONPATH": str(tmp_path / "unrelated-pythonpath"),
        "FIXTURE_SENTINEL": "captured-environment",
    }
    inspected = _inspect(manager, conflicting, outside)
    assert (
        run(
            [str(manager), "update-marker"],
            environment=conflicting,
            cwd=outside,
        ).stdout.strip()
        == "Original fixture version"
    )
    active_a = first["active_runtime"]
    assert inspected["marker"] == "committed-source"
    assert inspected["distribution"] == spec.metadata.identity.distribution
    assert inspected["version"] == active_a["version"] == "1.0.0"
    assert inspected["python_version"] == active_a["python_version"]
    assert Path(inspected["interpreter"]) == (
        runtime_a / ".venv" / "bin" / "python"
    )
    assert (
        Path(inspected["prefix"]).resolve() == (runtime_a / ".venv").resolve()
    )
    assert inspected["commands"] == [command_name]
    assert active_a["selection"]["extras"] == ["native-feature"]
    assert inspected["capabilities"] == {
        "config": True,
        "appdata": True,
        "cache": False,
        "state": False,
    }
    assert inspected["paths"] == {
        "config": placement["config_dir"],
        "appdata": placement["appdata_dir"],
        "cache": None,
        "state": None,
    }
    assert Path(inspected["cwd"]) == outside
    assert inspected["environment"] == "captured-environment"
    assert inspected["feature_version"] == "1.0.0"
    assert inspected["dev_version"] is None
    assert inspected["argv"] == ["inspect"]
    failed_command = run(
        [str(manager), "inspect", "--fail"],
        environment=conflicting,
        cwd=outside,
        check=False,
    )
    assert failed_command.returncode == 23, (
        failed_command.stdout + failed_command.stderr
    )

    healthy_doctor = run(
        [str(setup_a), "app", "doctor", "--json"],
        environment=environment,
        cwd=tmp_path,
    )
    doctor_json = json.loads(healthy_doctor.stdout)
    assert "details" not in doctor_json
    verbose_doctor = run(
        [str(setup_a), "app", "doctor", "--json", "--verbose"],
        environment=environment,
        cwd=tmp_path,
    )
    assert (
        json.loads(verbose_doctor.stdout)["details"]["host"]["application"]
        == "fixture"
    )
    failed_doctor = run(
        [str(setup_a), "app", "doctor", "--json"],
        environment={**environment, "FIXTURE_DOCTOR_FAILURE": "1"},
        cwd=tmp_path,
        check=False,
    )
    assert failed_doctor.returncode == 1
    assert failed_doctor.stderr == ""
    assert "controlled application diagnostic failure" in failed_doctor.stdout
    assert json.loads(failed_doctor.stdout)["status"] != "ok"


@pytest.mark.parametrize(
    "linked_temp_parent", [False, True], ids=["physical-temp", "linked-temp"]
)
def test_native_managed_repair_update_and_cleanup_lifecycle(
    tmp_path: Path,
    native_product: NativeProduct,
    linked_temp_parent: bool,
) -> None:
    project_root, _, setup_a, _, spec, _ = native_product
    command_name = spec.metadata.command_name
    assert command_name is not None
    setup_b = (
        project_root.parent
        / "fixture-b"
        / "dist"
        / f"{spec.metadata.identity.app_id}-setup-linux-x86_64"
    )
    assert setup_b.is_file()
    environment, command_directory = _host(tmp_path / "host")
    physical_temp = tmp_path / "physical-temp"
    physical_temp.mkdir()
    if linked_temp_parent:
        temporary_parent = tmp_path / "linked-temp"
        temporary_parent.symlink_to(physical_temp, target_is_directory=True)
    else:
        temporary_parent = physical_temp
    environment["TMPDIR"] = str(temporary_parent)
    installer = _install(setup_a, command_directory)
    run(installer, environment=environment, cwd=tmp_path)
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    first = _record(directory)
    runtime_a = directory / "runtimes" / _active_slot(first)
    config_directory = Path(first["placement"]["config_dir"])
    resource_sentinel = config_directory / "user-sentinel.txt"
    resource_sentinel.write_text("retain me", encoding="utf-8")

    manager = directory / command_name
    outside = tmp_path / "outside-checkout"
    outside.mkdir()
    conflicting = {
        **environment,
        "VIRTUAL_ENV": str(tmp_path / "unrelated-venv"),
        "PYTHONPATH": str(tmp_path / "unrelated-pythonpath"),
        "FIXTURE_SENTINEL": "captured-environment",
    }
    before_tampering = (directory / "installation.json").read_bytes()
    tampered_setup = tmp_path / "tampered-setup"
    shutil.copy2(setup_a, tampered_setup)
    with tampered_setup.open("r+b") as stream:
        stream.seek(-1, os.SEEK_END)
        original_byte = stream.read(1)
        stream.seek(-1, os.SEEK_END)
        stream.write(bytes((original_byte[0] ^ 1,)))
    rejected = run(
        _install(tampered_setup, command_directory),
        environment=environment,
        cwd=outside,
        check=False,
    )
    assert rejected.returncode != 0
    assert (directory / "installation.json").read_bytes() == before_tampering
    assert resource_sentinel.read_text(encoding="utf-8") == "retain me"

    # > A missing managed venv is recovered from the retained authenticated archive.
    shutil.rmtree(runtime_a / ".venv")
    unavailable = run(
        [str(setup_a), "app", "doctor", "--json"],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert unavailable.returncode != 0
    assert unavailable.stderr == ""
    unavailable_report = json.loads(unavailable.stdout)
    assert unavailable_report["status"] != "ok"
    assert any(
        check["name"] == "runtime_health"
        and "app recover-runtime" in check["message"]
        for check in unavailable_report["checks"]
    )
    authority = directory / "installation.json"
    before_recovery = authority.read_bytes()
    recovery_help = run(
        [str(setup_a), "app", "recover-runtime", "--help"],
        environment=environment,
        cwd=tmp_path,
    )
    assert "recover-runtime" in recovery_help.stdout
    assert "--yes" in recovery_help.stdout
    unconfirmed_recovery = run(
        [str(setup_a), "app", "recover-runtime"],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert unconfirmed_recovery.returncode != 0
    assert "--yes" in unconfirmed_recovery.stderr
    assert authority.read_bytes() == before_recovery
    repair = run(
        [str(setup_a), "app", "recover-runtime", "--yes"],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert repair.returncode == 0, repair.stdout + repair.stderr
    assert _inspect(manager, conflicting, outside)["version"] == "1.0.0"
    repaired = _record(directory)
    slot_a = _active_slot(repaired)
    runtime_a = directory / "runtimes" / slot_a
    config_environment = conflicting.copy()
    config_environment.pop("NATIVE_LABEL", None)
    run(
        [str(manager), "config", "setup", "--yes"],
        environment=config_environment,
        cwd=outside,
    )
    run(
        [
            str(manager),
            "config",
            "set",
            "native.label",
            "saved-a",
            "--scope",
            "user",
        ],
        environment=config_environment,
        cwd=outside,
    )

    marker = tmp_path / "active-child-ready"
    child = subprocess.Popen(
        [str(manager), "hold", str(marker)],
        env=conflicting,
        cwd=outside,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        assert child.stdout is not None and child.stdin is not None
        assert child.stdout.readline().strip() == "ready"
        child_identity = json.loads(marker.read_text(encoding="utf-8"))
        forwarding_pid = child_identity["forwarder"]
        assert isinstance(forwarding_pid, int)
        assert forwarding_pid not in {os.getpid(), child_identity["process"]}
        before_b_lock = (
            project_root.parent / "fixture-b" / "uv.lock"
        ).read_bytes()
        before_failure = _record(directory)
        before_slots = set((directory / "runtimes").iterdir())
        failed_update = run(
            _install(setup_b, command_directory),
            environment={**environment, "FIXTURE_FAIL_INITIALIZE": "1"},
            cwd=tmp_path,
            check=False,
        )
        assert failed_update.returncode != 0
        assert _record(directory) == before_failure
        assert set((directory / "runtimes").iterdir()) == before_slots
        assert resource_sentinel.read_text(encoding="utf-8") == "retain me"
        assert _inspect(manager, conflicting, outside)["version"] == "1.0.0"
        before_write = run(
            [str(manager), "config", "show"],
            environment=config_environment,
            cwd=outside,
        )
        assert "saved-a" in before_write.stdout
        run(
            [
                str(manager),
                "config",
                "set",
                "native.label",
                "live-a",
                "--scope",
                "user",
            ],
            environment=config_environment,
            cwd=outside,
        )
        after_write = run(
            [str(manager), "config", "show"],
            environment=config_environment,
            cwd=outside,
        )
        assert "live-a" in after_write.stdout
        # > The app child must protect its slot after its forwarding parent dies.
        os.kill(forwarding_pid, signal.SIGKILL)
        assert child.wait(timeout=30) != 0

        run(
            _install(setup_b, command_directory),
            environment=environment,
            cwd=tmp_path,
        )
        updated = _record(directory)
        slot_b = _active_slot(updated)
        assert slot_b != slot_a
        assert slot_a in updated.get("retiring_runtime_ids", [])
        assert (
            project_root.parent / "fixture-b" / "uv.lock"
        ).read_bytes() == before_b_lock
        after_b = _inspect(manager, conflicting, outside)
        assert (
            run(
                [str(manager), "update-marker"],
                environment=conflicting,
                cwd=outside,
            ).stdout.strip()
            == "Updated version! Uninstall me when finished!"
        )
        active_b = updated["active_runtime"]
        assert after_b["distribution"] == spec.metadata.identity.distribution
        assert after_b["version"] == active_b["version"] == "2.0.0"
        assert after_b["python_version"] == active_b["python_version"]
        assert Path(after_b["interpreter"]) == (
            directory / "runtimes" / slot_b / ".venv" / "bin" / "python"
        )
        assert (
            Path(after_b["prefix"]).resolve()
            == (directory / "runtimes" / slot_b / ".venv").resolve()
        )
        assert after_b["commands"] == [command_name]
        assert active_b["selection"]["extras"] == ["native-feature"]
        assert after_b["capabilities"] == {
            "config": True,
            "appdata": True,
            "cache": False,
            "state": False,
        }
        assert after_b["paths"]["config"] == str(config_directory)
        assert after_b["feature_version"] == "1.0.0"
        assert after_b["dev_version"] is None
        assert (directory / "runtimes" / slot_a).is_dir()
        child.stdin.write("continue\n")
        child.stdin.flush()
        running_old = json.loads(child.stdout.readline())
        assert running_old["version"] == "1.0.0"
        assert (
            Path(running_old["prefix"]).resolve()
            == (runtime_a / ".venv").resolve()
        )
        assert resource_sentinel.read_text(encoding="utf-8") == "retain me"
    finally:
        if child.stdin is not None:
            try:
                child.stdin.close()
            except BrokenPipeError:
                pass
            child.stdin = None
        try:
            child.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.communicate(timeout=30)
        if child.stdout is not None:
            child.stdout.close()
        if child.stderr is not None:
            child.stderr.close()
    run(
        _install(setup_b, command_directory),
        environment=environment,
        cwd=tmp_path,
    )
    after_child_exit = _record(directory)
    assert slot_a not in after_child_exit.get("retiring_runtime_ids", [])
    assert not (directory / "runtimes" / slot_a).exists()

    # * Exact provider inventory and explicit retained-data consent let purge
    # * remove only the provider's file while preserving unrelated user files.
    provider_file = config_directory / "provider-owned.json"
    unrelated_file = config_directory / "unrelated-user.json"
    provider_file.write_text('{"owned":true}', encoding="utf-8")
    unrelated_file.write_text("keep", encoding="utf-8")
    uninstall = [
        str(manager),
        "app",
        "uninstall",
        "--yes",
    ]
    no_consent = run(
        [
            str(manager),
            "app",
            "uninstall",
        ],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert no_consent.returncode != 0
    assert provider_file.is_file() and unrelated_file.is_file()
    before_cleanup = _record(directory)
    assert before_cleanup["status"] == "ready"
    assert before_cleanup["operation"] is None
    from apprc.distribution.runtime._leases import acquire_runtime_lease

    active = directory / "runtimes" / _active_slot(before_cleanup)
    with acquire_runtime_lease(active):
        busy = run(
            uninstall, environment=environment, cwd=tmp_path, check=False
        )
        assert "A managed runtime is busy." in busy.stderr
        assert "then retry uninstall" in busy.stderr
        assert active.is_dir()
        assert provider_file.is_file() and unrelated_file.is_file()
        blocked = _record(directory)["operation"]
        assert blocked["phase"] == "failed"
        assert blocked["steps"] == []

    cleanup_failure = run(
        uninstall,
        environment={**environment, "FIXTURE_FAIL_CLEANUP": "1"},
        cwd=tmp_path,
        check=False,
    )
    # * The caller acknowledges the handoff before exiting; cleanup runs only
    # * afterward. Captured stderr stays open until the finalizer exits, so run()
    # * returns after its durable failure is available, not just after readiness.
    assert cleanup_failure.returncode == 0, (
        cleanup_failure.stdout + cleanup_failure.stderr
    )
    reason = "Application data is in use. Close the application and retry."
    assert f"Uninstall failed: {reason}" in cleanup_failure.stderr
    assert provider_file.is_file() and unrelated_file.is_file()
    failed_record = _record(directory)
    assert failed_record.get("status") == "incomplete"
    assert failed_record["generation_id"] == before_cleanup["generation_id"]
    assert failed_record["active_runtime"] == before_cleanup["active_runtime"]
    failed_operation = failed_record["operation"]
    assert failed_operation["kind"] == "uninstall"
    assert failed_operation["phase"] == "failed"
    assert failed_operation["categories"] == ["appdata", "config"]
    assert failed_operation["diagnostic"]["code"] == "uninstall-incomplete"
    assert failed_operation["diagnostic"]["message"] == reason
    assert "provider_cleanup" not in failed_operation["steps"]
    assert "runtime_removed" not in failed_operation["steps"]
    assert "data_removed" not in failed_operation["steps"]
    assert manager.is_file()
    assert (command_directory / command_name).is_symlink()
    assert (
        directory / "runtimes" / _active_slot(before_cleanup) / ".venv"
    ).is_dir()
    hook_event = json.loads(
        (config_directory / "cleanup-hook.json").read_text(encoding="utf-8")
    )
    assert (
        hook_event["operation_id"] == failed_record["operation"]["operation_id"]
    )
    assert hook_event["generation_id"] == failed_record["generation_id"]
    assert hook_event["directory"] == str(directory)
    completed = run(
        uninstall, environment=environment, cwd=tmp_path, check=False
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not provider_file.exists()
    assert not unrelated_file.exists()
    assert not resource_sentinel.exists()


def test_native_uninstall_keep_config_retires_program_and_support(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    _, _, setup_a, _, spec, _ = native_product
    command_name = spec.metadata.command_name
    assert command_name is not None
    environment, commands = _host(tmp_path / "program-only")
    run(_install(setup_a, commands), environment=environment, cwd=tmp_path)
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    placement = _record(directory)["placement"]
    config_file = Path(placement["config_dir"]) / "user-settings.txt"
    config_file.write_text("keep config", encoding="utf-8")
    appdata = Path(placement["appdata_dir"])
    unknown_command = commands / "unrelated-command"
    unknown_command.write_text("preserve unrelated command", encoding="utf-8")
    unknown_installation_file = directory / "unrelated-file"
    unknown_installation_file.write_text(
        "preserve unrelated file", encoding="utf-8"
    )
    program_only = run(
        [str(setup_a), "app", "uninstall", "--keep-config", "--yes"],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert program_only.returncode == 0, (
        program_only.stdout + program_only.stderr
    )
    assert not (commands / command_name).exists()
    assert not directory.exists()
    assert config_file.read_text(encoding="utf-8") == "keep config"
    assert not appdata.exists()
    assert (
        unknown_command.read_text(encoding="utf-8")
        == "preserve unrelated command"
    )
    assert not unknown_installation_file.exists()


def test_native_editable_registration_and_uninstall_preserve_checkout(
    tmp_path: Path,
    native_product: NativeProduct,
    request: pytest.FixtureRequest,
) -> None:
    project_root, uv, _, _, spec, _ = native_product
    command_name = spec.metadata.command_name
    assert command_name is not None
    outside = tmp_path / "outside-checkout"
    outside.mkdir()

    # * Editable registration uses the developer's existing environment.
    # * Preserve its package baseline and restore the source after the test.
    editable_host, editable_commands = _host(tmp_path / "editable-host")
    editable_host["PATH"] += os.pathsep + str(uv.parent)
    run(
        [str(uv), "sync", "--locked", "--no-default-groups"],
        environment=editable_host,
        cwd=project_root,
    )
    baseline_packages = _package_metadata(project_root, editable_host)
    environment_root = project_root / ".venv"
    sentinel = environment_root / "user-sentinel.txt"
    sentinel.write_text("keep this environment", encoding="utf-8")
    original_source = (project_root / "fixture_app.py").read_bytes()
    request.addfinalizer(
        lambda: (project_root / "fixture_app.py").write_bytes(original_source)
    )
    editable_register = run(
        [
            str(uv),
            "run",
            "--locked",
            "--no-sync",
            "fixture-app",
            "app",
            "install",
            "-e",
            "--yes",
            "--command-directory",
            str(editable_commands),
        ],
        environment=editable_host,
        cwd=project_root,
        check=False,
    )
    assert editable_register.returncode == 0, (
        editable_register.stdout + editable_register.stderr
    )
    editable_directory = installation_directory(
        spec.metadata.identity.app_id, environment=editable_host
    )
    editable_record = _record(editable_directory)
    editable_runtime = editable_record.get("active_runtime")
    assert isinstance(editable_runtime, dict)
    assert editable_runtime.get("project") == str(project_root)
    assert editable_runtime.get("environment") == str(environment_root)
    assert environment_root.is_dir() and sentinel.read_text(
        encoding="utf-8"
    ) == ("keep this environment")
    assert _package_metadata(project_root, editable_host) == baseline_packages
    editable_command = editable_commands / command_name
    editable_outside = _inspect(editable_command, editable_host, outside)
    assert (
        Path(editable_outside["prefix"]).resolve() == environment_root.resolve()
    )
    assert Path(editable_outside["cwd"]) == outside
    changed_source = original_source.replace(
        b"'marker': 'committed-source'", b"'marker': 'editable-change'"
    )
    assert changed_source != original_source
    (project_root / "fixture_app.py").write_bytes(changed_source)
    assert _inspect(editable_command, editable_host, outside)["marker"] == (
        "editable-change"
    )
    refresh = run(
        [
            str(uv),
            "run",
            "--locked",
            "--no-sync",
            "fixture-app",
            "app",
            "install",
            "-e",
            "--yes",
            "--command-directory",
            str(editable_commands),
        ],
        environment=editable_host,
        cwd=project_root,
        check=False,
    )
    assert refresh.returncode == 0, refresh.stdout + refresh.stderr
    refreshed_record = _record(editable_directory)
    assert refreshed_record["generation_id"] == editable_record["generation_id"]
    assert (
        refreshed_record["active_runtime"] == editable_record["active_runtime"]
    )
    assert _package_metadata(project_root, editable_host) == baseline_packages
    unrelated_editable_command = editable_commands / "unrelated-command"
    unrelated_editable_command.write_text(
        "keep unrelated command", encoding="utf-8"
    )
    assert sentinel.read_text(encoding="utf-8") == "keep this environment"

    unregistered = run(
        [str(editable_command), "app", "uninstall", "--yes"],
        environment=editable_host,
        cwd=outside,
        check=False,
    )
    assert unregistered.returncode == 0, (
        unregistered.stdout + unregistered.stderr
    )
    assert not editable_command.exists() and not editable_command.is_symlink()
    assert (project_root / "fixture_app.py").read_bytes() == changed_source
    assert sentinel.read_text(encoding="utf-8") == "keep this environment"
    assert _package_metadata(project_root, editable_host) == baseline_packages
    assert (
        unrelated_editable_command.read_text(encoding="utf-8")
        == "keep unrelated command"
    )
    run(
        [
            str(environment_root / "bin" / command_name),
            "app",
            "install",
            "-e",
            "--yes",
            "--command-directory",
            str(editable_commands),
        ],
        environment=editable_host,
        cwd=project_root,
    )

    editable_config = Path(
        _record(editable_directory)["placement"]["config_dir"]
    )
    editable_provider = editable_config / "provider-owned.json"
    editable_unrelated = editable_config / "unrelated-user.json"
    editable_provider.write_text('{"owned":true}', encoding="utf-8")
    editable_unrelated.write_text("preserve", encoding="utf-8")
    editable_uninstall = run(
        [
            str(uv),
            "run",
            "--locked",
            "--no-sync",
            "fixture-app",
            "app",
            "uninstall",
            "--yes",
        ],
        environment=editable_host,
        cwd=project_root,
        check=False,
    )
    assert editable_uninstall.returncode == 0, (
        editable_uninstall.stdout + editable_uninstall.stderr
    )
    assert not editable_provider.exists()
    assert not editable_unrelated.exists()
    assert (project_root / "fixture_app.py").read_bytes() == changed_source
    assert environment_root.is_dir()
    assert sentinel.read_text(encoding="utf-8") == "keep this environment"
    assert _package_metadata(project_root, editable_host) == baseline_packages


def test_native_default_uninstall_runs_cleanup_and_removes_managed_data(
    tmp_path: Path,
    native_product: NativeProduct,
) -> None:
    _project_root, _uv, setup, _checksums, spec, _project = native_product
    environment, commands = _host(tmp_path / "host")
    run(_install(setup, commands), environment=environment, cwd=tmp_path)
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    record = _record(directory)
    appdata = Path(record["placement"]["appdata_dir"])
    provider = appdata / "provider-owned.json"
    unrelated = appdata / "unrelated-user.json"
    provider.write_text('{"owned":true}', encoding="utf-8")
    unrelated.write_text("keep unrelated data", encoding="utf-8")
    removal = run(
        [
            str(setup),
            "app",
            "uninstall",
            "--yes",
        ],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert removal.returncode == 0, removal.stdout + removal.stderr
    event = json.loads(
        (
            Path(environment["APPRC_FIXTURE_ROOT"]) / "cleanup-hook.json"
        ).read_text(encoding="utf-8")
    )
    assert event["generation_id"] == record["generation_id"]
    assert event["directory"] == str(directory)
    assert not provider.exists()
    assert not unrelated.exists()
    assert not (commands / str(spec.metadata.command_name)).exists()
    assert not tuple(Path(environment["TMPDIR"]).glob("apprc-uninstall-*"))


def test_native_uninstall_preserves_named_nested_data(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    _project_root, _uv, setup, _checksums, spec, _project = native_product
    environment, commands = _host(tmp_path / "host")
    run(_install(setup, commands), environment=environment, cwd=tmp_path)
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    appdata = Path(_record(directory)["placement"]["appdata_dir"])
    history = appdata / "paseo" / "history"
    history.mkdir(parents=True)
    transcript = history / "chat.jsonl"
    transcript.write_text("conversation")
    old_installation = history.parent / "generated"
    old_installation.mkdir()
    (old_installation / "state.json").write_text("old state")
    args = [str(setup), "app", "uninstall", "--keep", "conversations"]
    preview = run(
        [*args, "--dry-run", "--json"], environment=environment, cwd=tmp_path
    )
    assert str(history) in {
        entry["path"] for entry in json.loads(preview.stdout)["preserved"]
    }
    assert old_installation.is_dir()
    run([*args, "--yes"], environment=environment, cwd=tmp_path)
    assert not (directory / "installation.json").exists()
    assert transcript.read_text() == "conversation"
    assert not old_installation.exists()


def test_failed_editable_switch_restores_real_global_command_and_authority(
    tmp_path: Path,
    native_product: NativeProduct,
) -> None:
    from apprc.definition.installation import EditableCheckout
    from apprc.distribution.runtime import _manager
    from apprc.services.installation import InstallationManager

    project_a, uv, setup, _checksums, _spec, _project = native_product
    project_b = project_a.parent / "fixture-b"
    environment, commands = _host(tmp_path / "host")
    environment["PATH"] += os.pathsep + str(uv.parent)
    for project in (project_a, project_b):
        run(
            [str(uv), "sync", "--locked", "--no-default-groups"],
            environment=environment,
            cwd=project,
        )
    with ZipFile(setup) as archive:
        binding = decode_native_binding(archive.read("binding.json"))
    manager = InstallationManager(
        _manager._application(binding).schema, environment=environment
    )
    runtime_a = EditableCheckout(project_a, project_a / ".venv", binding.hooks)
    runtime_b = EditableCheckout(project_b, project_b / ".venv", binding.hooks)
    run(
        [
            str(runtime_a.environment / "bin" / binding.command_name),
            "app",
            "install",
            "-e",
            "--yes",
            "--skip-setup",
            "--command-directory",
            str(commands),
        ],
        environment=environment,
        cwd=project_a,
    )
    initial = manager.inspect().record
    assert initial is not None
    command = commands / binding.command_name
    old_target = os.readlink(command)

    activation = tmp_path / "activation-attempted"
    driver = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from apprc.definition.installation import EditableCheckout, InstallationError\n"
        "from apprc.distribution.runtime.installation import register_editable_application\n"
        "from fixture_config import APP_RC\n"
        "manager = APP_RC.installation(environment=dict(os.environ))\n"
        "record = manager.inspect().record\n"
        "assert record is not None and record.active_runtime is not None\n"
        "project, uv, command_directory, marker = map(Path, sys.argv[1:])\n"
        "runtime = EditableCheckout(project, Path(sys.prefix), record.active_runtime.hooks)\n"
        "def fail_activation(**kwargs):\n"
        " command = command_directory / record.command_name\n"
        " assert command.resolve() == Path(sys.prefix) / 'bin' / record.command_name\n"
        " marker.write_text('activation attempted', encoding='utf-8')\n"
        " raise InstallationError('controlled editable activation failure')\n"
        "manager.commit_install = fail_activation\n"
        "try:\n"
        " register_editable_application(manager, record.identity, runtime, record.placement, "
        "command_name=record.command_name, uv=uv, command_directory=command_directory, assume_yes=True)\n"
        "except InstallationError:\n"
        " raise SystemExit(23)\n"
        "raise SystemExit('activation failure was not injected')\n"
    )
    rejected = run(
        [
            str(runtime_b.environment / "bin" / "python"),
            "-I",
            "-c",
            driver,
            str(project_b),
            str(uv),
            str(commands),
            str(activation),
        ],
        environment=environment,
        cwd=project_b,
        check=False,
    )
    assert rejected.returncode == 23, rejected.stdout + rejected.stderr
    assert activation.read_text(encoding="utf-8") == "activation attempted"
    failed = manager.inspect().record
    assert failed == initial
    assert failed is not None and failed.active_runtime == runtime_a
    assert failed.operation is None
    assert os.readlink(command) == old_target
    observed = _inspect(command, environment, tmp_path)
    assert observed["version"] == "1.0.0"
    assert Path(observed["prefix"]).resolve() == runtime_a.environment.resolve()
    assert runtime_a.environment.is_dir() and runtime_b.environment.is_dir()


def test_real_workspace_member_registration_uses_project_hooks(
    tmp_path: Path,
    native_product: NativeProduct,
) -> None:
    source, uv, _setup, _checksums, spec, _project = native_product
    workspace = tmp_path / "virtual-workspace"
    member = workspace / "applications" / "selected-member"
    member.parent.mkdir(parents=True)
    shutil.copytree(
        source,
        member,
        ignore=shutil.ignore_patterns(".git", ".venv", ".cache", "dist"),
    )
    (workspace / "pyproject.toml").write_text(
        "[tool.uv.workspace]\nmembers = ['applications/*']\n",
        encoding="utf-8",
    )
    (member / "uv.lock").unlink()
    environment, commands = _host(tmp_path / "host")
    environment["PATH"] += os.pathsep + str(uv.parent)
    run(
        [str(uv), "lock", "--project", str(member)],
        environment=environment,
        cwd=workspace,
    )
    run(
        [
            str(uv),
            "sync",
            "--locked",
            "--no-default-groups",
            "--project",
            str(member),
            "--python",
            sys.executable,
        ],
        environment=environment,
        cwd=workspace,
    )
    environment_root = workspace / ".venv"
    original_environment = environment_root.stat().st_ino
    sentinel = environment_root / "developer-sentinel"
    sentinel.write_bytes(b"developer-owned environment")
    original_lock = (workspace / "uv.lock").read_bytes()
    command_name = spec.metadata.command_name
    assert command_name is not None
    member_command = environment_root / "bin" / command_name
    registration = run(
        [
            str(member_command),
            "app",
            "install",
            "-e",
            "--yes",
            "--skip-setup",
            "--command-directory",
            str(commands),
        ],
        environment=environment,
        cwd=workspace,
        check=False,
    )
    assert registration.returncode == 0, (
        registration.stdout + registration.stderr
    )
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    record = _record(directory)
    assert record["active_runtime"]["project"] == str(member)
    assert record["active_runtime"]["environment"] == str(environment_root)
    run(
        [
            str(member_command),
            "app",
            "install",
            "-e",
            "--yes",
            "--skip-setup",
            "--command-directory",
            str(commands),
        ],
        environment=environment,
        cwd=member,
    )
    refreshed = _record(directory)
    assert refreshed["active_runtime"] == record["active_runtime"]
    assert refreshed["generation_id"] == record["generation_id"]
    global_command = commands / command_name
    observed = _inspect(global_command, environment, tmp_path)
    assert Path(observed["prefix"]).resolve() == environment_root.resolve()
    assert environment_root.stat().st_ino == original_environment
    assert (workspace / "uv.lock").read_bytes() == original_lock
    config = Path(record["placement"]["config_dir"])
    provider = config / "provider-owned.json"
    unrelated = config / "unrelated-user.json"
    provider.write_text('{"owned":true}', encoding="utf-8")
    unrelated.write_text("preserve unknown config", encoding="utf-8")
    removal = run(
        [
            str(global_command),
            "app",
            "uninstall",
            "--yes",
        ],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert removal.returncode == 0, removal.stdout + removal.stderr
    assert not provider.exists()
    event = json.loads(
        (
            Path(environment["APPRC_FIXTURE_ROOT"]) / "cleanup-hook.json"
        ).read_text(encoding="utf-8")
    )
    assert event["generation_id"] == record["generation_id"]
    assert not unrelated.exists()
    assert sentinel.read_bytes() == b"developer-owned environment"
    assert member_command.is_file() and (member / "fixture_app.py").is_file()
    assert not global_command.exists() and not global_command.is_symlink()


def test_editable_repository_removal_survives_its_environment(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    from apprc.interfaces._terminal_console import color_environment

    project_root, uv, _setup, _checksums, spec, _project = native_product
    checkout = tmp_path / "disposable-checkout"
    run(
        ["git", "clone", "--no-hardlinks", str(project_root), str(checkout)],
        environment=authoring_environment(),
        cwd=tmp_path,
    )
    environment, commands = _host(tmp_path / "repository-host")
    environment["PATH"] += os.pathsep + str(uv.parent)
    run(
        [str(uv), "sync", "--locked", "--no-default-groups"],
        environment=environment,
        cwd=checkout,
    )
    run(
        [
            str(uv),
            "run",
            "--locked",
            "--no-sync",
            "fixture-app",
            "app",
            "install",
            "-e",
            "--yes",
            "--skip-setup",
            "--command-directory",
            str(commands),
        ],
        environment=environment,
        cwd=checkout,
    )
    (checkout / "untracked-work.txt").write_text(
        "explicitly selected local work"
    )
    external = tmp_path / "external-work"
    external.write_text("preserve")
    (checkout / "external-link").symlink_to(external)
    command = commands / str(spec.metadata.command_name)
    preview = run(
        [
            str(command),
            "app",
            "uninstall",
            "--remove-repository",
            "--dry-run",
            "--json",
        ],
        environment=environment,
        cwd=tmp_path,
    )
    assert any(
        entry["path"] == str(checkout) and entry["kind"] == "repository"
        for entry in json.loads(preview.stdout)["entries"]
    )
    assert checkout.is_dir()
    result_environment = color_environment(environment, True)
    result_environment.pop("NO_COLOR", None)
    removal = run(
        [str(command), "app", "uninstall", "--remove-repository", "--yes"],
        environment=result_environment,
        cwd=tmp_path,
        check=False,
    )
    assert removal.returncode == 0, removal.stdout + removal.stderr
    assert not checkout.exists(), removal.stderr
    assert not command.exists() and not command.is_symlink()
    assert external.read_text() == "preserve"
    assert "\x1b[32mRepository removed" in removal.stderr
    assert f"\x1b[36m{checkout}" in removal.stderr


@pytest.mark.parametrize(
    "preserve_sibling", [False, True], ids=["empty-parent", "unrelated-sibling"]
)
def test_editable_uninstall_removes_single_root_inside_preserved_repository(
    tmp_path: Path,
    native_product: NativeProduct,
    preserve_sibling: bool,
) -> None:
    source, uv, _setup, _checksums, spec, _project = native_product
    checkout = tmp_path / "editable-checkout"
    run(
        ["git", "clone", "--no-hardlinks", str(source), str(checkout)],
        environment=authoring_environment(),
        cwd=tmp_path,
    )
    environment, commands = _host(tmp_path / "single-root-host")
    environment["PATH"] += os.pathsep + str(uv.parent)
    root = checkout / ".app-state"
    environment.update(
        FIXTURE_APP_LAYOUT="single-root", FIXTURE_APP_ROOT=str(root)
    )
    run(
        [str(uv), "sync", "--locked", "--no-default-groups"],
        environment=environment,
        cwd=checkout,
    )
    development = checkout / ".venv"
    inode = development.stat().st_ino
    sentinel = development / "developer-sentinel"
    sentinel.write_text("preserve the editable environment")
    run(
        [
            str(uv),
            "run",
            "--locked",
            "--no-sync",
            "fixture-app",
            "app",
            "install",
            "-e",
            "--yes",
            "--skip-setup",
            "--command-directory",
            str(commands),
        ],
        environment=environment,
        cwd=checkout,
    )
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    record = _record(directory)
    assert record["placement"]["layout"] == {
        "mode": "single-root",
        "root": str(root),
    }
    resources = (root / "config", root / "appdata")
    for category, path in zip(("config", "appdata"), resources, strict=True):
        assert record["placement"][category + "_dir"] == str(path)
        (path / "application-created-data").write_text(
            "selected whole-directory payload"
        )
    sibling = root / "notes.txt"
    if preserve_sibling:
        sibling.write_text("unrelated sibling")
    command = commands / str(spec.metadata.command_name)
    preview = run(
        [str(command), "app", "uninstall", "--dry-run", "--json"],
        environment=environment,
        cwd=tmp_path,
    )
    payload = json.loads(preview.stdout)
    assert any(entry["path"] == str(checkout) for entry in payload["preserved"])
    assert all(path.is_dir() for path in resources) and development.is_dir()
    removal = run(
        [str(command), "app", "uninstall", "--yes"],
        environment=environment,
        cwd=tmp_path,
        check=False,
    )
    assert removal.returncode == 0, removal.stdout + removal.stderr
    assert all(not path.exists() for path in resources)
    if preserve_sibling:
        assert sibling.read_text() == "unrelated sibling"
        assert {path.name for path in root.iterdir()} == {"notes.txt"}
    else:
        assert not root.exists()
    assert (checkout / ".git").is_dir() and (
        checkout / "fixture_app.py"
    ).is_file()
    assert development.stat().st_ino == inode
    assert sentinel.read_text() == "preserve the editable environment"
    assert not command.exists() and not command.is_symlink()
    assert not (directory / "installation.json").exists()
    event = json.loads(
        (
            Path(environment["APPRC_FIXTURE_ROOT"]) / "cleanup-hook.json"
        ).read_text()
    )
    assert event["generation_id"] == record["generation_id"]


def test_native_preview_and_smoke_preserve_regular_installation(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    from apprc.distribution.metadata import read_distribution_spec
    from apprc.distribution.project import build_project_snapshot

    project_root, uv, legacy_setup, _, _, _ = native_product
    preview_project = tmp_path / "preview-project"
    shutil.copytree(
        project_root,
        preview_project,
        ignore=shutil.ignore_patterns(".git", ".venv", ".cache", "dist"),
    )
    metadata = preview_project / "pyproject.toml"
    metadata.write_text(
        metadata.read_text()
        .replace("version = '1.0.0'", "version = '2.0.0b1'", 1)
        .replace(
            "[project.scripts]\n",
            "[project.scripts]\nfixture-preview = 'fixture_preview:main'\n",
        )
        .replace("'fixture_config']", "'fixture_config', 'fixture_preview']")
        + "\n[tool.apprc.distribution.preview]\n"
        "app-id = 'fixture-preview'\n"
        "command-name = 'fixture-preview'\n"
        "apprc-reference = 'fixture_preview:APP_RC'\n"
        "bootstrap-env-prefix = 'FIXTURE_PREVIEW'\n"
        "default-for-beta-rc = true\n"
    )
    (preview_project / "fixture_preview.py").write_text(
        "import os, sys\n"
        "from pathlib import Path\n"
        "import apprc as rc\n"
        "APP_RC = rc.AppRC(app_id='fixture-preview', command_name='fixture-preview', "
        "paths=rc.Paths(config=True, appdata=True), bootstrap_env_prefix='FIXTURE_PREVIEW')\n"
        "def main():\n"
        " if sys.argv[1:] != ['--version']: raise SystemExit(3)\n"
        " if os.environ.get('FIXTURE_FAIL_PREVIEW_VERSION'):\n"
        "  bin_path = Path(os.environ['PATH'].split(os.pathsep)[1])\n"
        "  if bin_path.name.startswith('apprc-preview-smoke-'):\n"
        "   (bin_path / 'fixture-preview').unlink()\n"
        "  raise SystemExit(4)\n"
        " print('Preview entry point ran')\n"
    )
    author = {
        **authoring_environment(),
        "RELEASE_REPO_OLIS": "fixture/app",
        "RELEASE_PUBLIC": "false",
        "GIT_AUTHOR_NAME": "AppRC native fixture",
        "GIT_COMMITTER_NAME": "AppRC native fixture",
        "GIT_AUTHOR_EMAIL": "native-fixture@example.invalid",
        "GIT_COMMITTER_EMAIL": "native-fixture@example.invalid",
    }
    run([str(uv), "lock"], environment=author, cwd=preview_project)
    for command in (
        ["git", "init", "-q"],
        ["git", "add", "."],
        [
            "git",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "preview fixture",
        ],
    ):
        run(command, environment=author, cwd=preview_project)
    spec = read_distribution_spec(preview_project)
    snapshot = build_project_snapshot(
        spec, revision="HEAD", destination=tmp_path / "preview.zip"
    )
    product = build_native_distribution(
        spec,
        snapshot,
        uv=uv,
        workspace=tmp_path / "build",
        environment=author,
        extras=("native-feature",),
        targets=("x86_64-unknown-linux-gnu",),
    )
    setup = product.artifacts[0].path
    environment, commands = _host(tmp_path / "host")

    def invoke(command: Path, *args: str, **changes: str):
        return run(
            [str(command), *args],
            environment={**environment, **changes},
            cwd=tmp_path,
            check=False,
        )

    root = tmp_path / "regular-resources"
    installed = invoke(
        legacy_setup,
        "--app-root",
        str(root),
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    regular_dir = installation_directory("fixture-app", environment=environment)
    regular_authority = regular_dir / "installation.json"
    sentinel = root / "appdata" / "sentinel.txt"
    sentinel.write_bytes(b"personal data")
    regular_before = regular_authority.read_bytes()
    regular_command = commands / "fixture-app"
    regular_digest = hashlib.sha256(regular_command.read_bytes()).digest()

    overlapping = invoke(setup, "-s", XDG_CONFIG_HOME=str(root / "appdata"))
    assert overlapping.returncode != 0
    assert "overlaps a protected path" in overlapping.stderr
    preview_alias = commands / "fixture-p"
    preview_alias.write_text("unrelated command", encoding="utf-8")
    preview = invoke(
        setup,
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert " · Install" in preview.stdout
    assert "Preview alias was skipped" in preview.stderr
    assert preview_alias.read_text(encoding="utf-8") == "unrelated command"
    preview_alias.unlink()
    preview_command = commands / "fixture-preview"
    assert (
        "Preview entry point ran" in invoke(preview_command, "--version").stdout
    )
    preview_dir = installation_directory(
        "fixture-preview", environment=environment
    )
    preview_authority = preview_dir / "installation.json"
    assert _record(regular_dir)["active_runtime"]["version"] == "1.0.0"
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0b1"
    assert regular_authority.read_bytes() == regular_before

    setup_copy = tmp_path / regular_command.name
    shutil.copy2(setup, setup_copy)
    preview_before_copy = preview_authority.read_bytes()
    preview_launcher_digest = hashlib.sha256(
        preview_command.read_bytes()
    ).digest()
    rejected = invoke(setup_copy, "--yes", "--skip-setup")
    assert rejected.returncode == 2, rejected.stdout + rejected.stderr
    assert "original downloaded filename" in rejected.stderr
    assert preview_authority.read_bytes() == preview_before_copy
    assert (
        hashlib.sha256(preview_command.read_bytes()).digest()
        == preview_launcher_digest
    )
    assert regular_authority.read_bytes() == regular_before

    override = invoke(
        setup,
        "--app-root",
        str(root),
        "app",
        "install",
        "--yes",
        "--skip-setup",
    )
    assert override.returncode != 0
    assert "Preview uses fixed native application paths." in override.stderr
    assert preview_authority.read_bytes() == preview_before_copy
    assert regular_authority.read_bytes() == regular_before

    nested = invoke(
        setup,
        "app",
        "install",
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert nested.returncode == 0, nested.stdout + nested.stderr
    assert preview_authority.read_bytes() != preview_before_copy
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0b1"
    assert regular_authority.read_bytes() == regular_before
    assert (
        hashlib.sha256(regular_command.read_bytes()).digest() == regular_digest
    )
    assert sentinel.read_bytes() == b"personal data"

    original_preview = preview_authority.read_bytes()
    refused = invoke(setup, "-s")
    assert refused.returncode != 0
    assert "requires a fresh preview" in refused.stderr
    assert preview_authority.read_bytes() == original_preview

    repaired = invoke(preview_command, "app", "recover-runtime", "--yes")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    updated_preview = invoke(
        setup,
        "-p",
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert updated_preview.returncode == 0, (
        updated_preview.stdout + updated_preview.stderr
    )
    assert " · Reinstall" in updated_preview.stdout
    assert (
        "Preview entry point ran" in invoke(preview_alias, "--version").stdout
    )
    removed = invoke(preview_alias, "app", "uninstall", "--yes")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not preview_authority.exists()
    assert not os.path.lexists(preview_alias)

    updated = invoke(
        setup,
        "--regular",
        "app",
        "install",
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert updated.returncode == 0, updated.stdout + updated.stderr
    assert _record(regular_dir)["active_runtime"]["version"] == "2.0.0b1"
    assert not preview_authority.exists()
    regular_before = regular_authority.read_bytes()
    regular_digest = hashlib.sha256(regular_command.read_bytes()).digest()

    smoke = invoke(setup, "-p", "-s")
    assert smoke.returncode == 0, smoke.stdout + smoke.stderr
    assert "Preview entry point ran" in smoke.stdout
    assert "Preview smoke passed" in smoke.stdout
    assert not preview_authority.exists()
    failed = invoke(setup, "-s", FIXTURE_FAIL_PREVIEW_VERSION="1")
    assert failed.returncode != 0
    assert "could not report its version" in failed.stderr
    assert "cleanup is incomplete" not in failed.stderr
    assert not preview_authority.exists()
    assert not list(Path(environment["TMPDIR"]).glob("apprc-preview-smoke-*"))
    cleanup_failure = subprocess.run(
        [str(setup), "-s"],
        env={**environment, "FIXTURE_FAIL_CLEANUP": "1"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    reason = "Application data is in use. Close the application and retry."
    assert cleanup_failure.returncode != 0
    assert (
        f"Preview cleanup is incomplete at {preview_dir}. Uninstall failed: {reason}"
        in cleanup_failure.stderr
    )
    failed_uninstall = _record(preview_dir)["operation"]
    assert failed_uninstall["diagnostic"]["message"] == reason
    (recovery,) = Path(environment["TMPDIR"]).glob("apprc-dist-test-*")
    assert any(recovery.glob("apprc-uninstall-*/recovery"))
    retry = invoke(preview_dir / "fixture-preview", "app", "uninstall", "--yes")
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert not preview_authority.exists()
    assert regular_authority.read_bytes() == regular_before
    assert (
        hashlib.sha256(regular_command.read_bytes()).digest() == regular_digest
    )
    assert sentinel.read_bytes() == b"personal data"

    # > Retain the beta assets while preparing another release from a newer version.
    beta_release = tmp_path / "beta-release"
    shutil.copytree(setup.parent, beta_release)

    def build_release(version: str, label: str, project_metadata: str) -> Path:
        metadata.write_text(project_metadata)
        run([str(uv), "lock"], environment=author, cwd=preview_project)
        run(
            ["git", "add", "--", "pyproject.toml", "uv.lock"],
            environment=author,
            cwd=preview_project,
        )
        run(
            [
                "git",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                f"preview {version}",
            ],
            environment=author,
            cwd=preview_project,
        )
        spec = read_distribution_spec(preview_project)
        snapshot = build_project_snapshot(
            spec, revision="HEAD", destination=tmp_path / f"preview-{label}.zip"
        )
        product = build_native_distribution(
            spec,
            snapshot,
            uv=uv,
            workspace=tmp_path / f"build-{label}",
            environment=author,
            extras=("native-feature",),
            targets=("x86_64-unknown-linux-gnu",),
        )
        release = tmp_path / f"{label}-release"
        shutil.copytree(product.artifacts[0].path.parent, release)
        return release

    beta_metadata = metadata.read_text()
    rc_release = build_release(
        "2.0.0rc1",
        "rc",
        beta_metadata.replace("2.0.0b1", "2.0.0rc1", 1).replace(
            "default-for-beta-rc = true",
            "short-alias = false",
        ),
    )
    stable_release = build_release(
        "2.0.0", "stable", beta_metadata.replace("2.0.0b1", "2.0.0", 1)
    )
    gh = commands / "gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, shutil, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "tag = args[-1].rsplit('/', 1)[-1]\n"
        f"releases = {{'v2.0.0b1': {str(beta_release)!r}, 'v2.0.0rc1': {str(rc_release)!r}, "
        f"'v2.0.0': {str(stable_release)!r}}}\n"
        "def release(tag):\n"
        " return {'tag_name': tag, 'draft': False, 'prerelease': tag != 'v2.0.0'}\n"
        "if args[0] == 'api' and '--paginate' in args:\n"
        " tags = ['v2.0.0b1'] if os.environ.get('APPRC_FIXTURE_BETA_ONLY') else releases\n"
        " print(json.dumps([[release(tag) for tag in tags]]))\n"
        "elif args[0] == 'api':\n"
        " if tag not in releases:\n"
        "  print('HTTP/2.0 404 Not Found\\n\\n{}')\n"
        "  sys.exit(1)\n"
        " print('HTTP/2.0 200 OK\\n')\n"
        " print(json.dumps(release(tag)))\n"
        "else:\n"
        " assert args[:2] == ['release', 'download']\n"
        " destination = Path(args[args.index('--dir') + 1])\n"
        " for index, arg in enumerate(args):\n"
        "  if arg == '--pattern':\n"
        "   shutil.copyfile(Path(releases[tag]) / args[index + 1], destination / args[index + 1])\n",
        encoding="utf-8",
    )
    gh.chmod(0o700)
    missing = invoke(
        regular_command, "update", "--preview", "--version", "2.0.0rc1", "--yes"
    )
    assert missing.returncode != 0
    assert "Preview is not installed" in missing.stderr
    install_flags = (
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    installed = invoke(
        regular_command,
        "app",
        "install",
        "--preview",
        "--version",
        "2.0.0b1",
        *install_flags,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0b1"
    assert preview_alias.is_file()
    preview_data = Path(_record(preview_dir)["placement"]["appdata_dir"])
    preview_sentinel = preview_data / "preview-data.txt"
    preview_sentinel.write_text("preview data")
    preview_before_override = preview_authority.read_bytes()
    override = invoke(
        regular_command,
        "--app-root",
        str(root),
        "update",
        "--preview",
        "--version",
        "2.0.0rc1",
        "--yes",
    )
    assert override.returncode != 0
    assert "Preview uses fixed native application paths." in override.stderr
    assert preview_authority.read_bytes() == preview_before_override
    updated_alias = invoke(preview_alias, "update", "--yes")
    assert updated_alias.returncode == 0, (
        updated_alias.stdout + updated_alias.stderr
    )
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0rc1"
    assert preview_sentinel.read_text() == "preview data"
    # > Return to the beta through explicit Preview install to check both update routes.
    reset = invoke(
        regular_command,
        "app",
        "install",
        "--preview",
        "--version=v2.0.0b1",
        *install_flags,
    )
    assert reset.returncode == 0, reset.stdout + reset.stderr
    current = invoke(
        regular_command,
        "update",
        "--preview",
        "--yes",
        APPRC_FIXTURE_BETA_ONLY="1",
    )
    assert current.returncode == 0, current.stdout + current.stderr
    assert "Already up to date" in current.stdout
    manifest = beta_release / "SHA256SUMS"
    original_manifest = manifest.read_text(encoding="ascii")
    manifest.write_text("0" * 64 + original_manifest[64:], encoding="ascii")
    before_bad_checksum = preview_authority.read_bytes()
    invalid = invoke(
        regular_command,
        "update",
        "--preview",
        "--yes",
        APPRC_FIXTURE_BETA_ONLY="1",
    )
    assert invalid.returncode != 0
    assert "does not match its release checksum" in invalid.stderr
    assert preview_authority.read_bytes() == before_bad_checksum
    manifest.write_text(original_manifest, encoding="ascii")
    updated = invoke(regular_command, "update", "--preview", "--yes")
    assert updated.returncode == 0, updated.stdout + updated.stderr
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0rc1"
    assert not os.path.lexists(preview_alias)
    assert preview_sentinel.read_text() == "preview data"

    stable = invoke(
        regular_command, "update", "--preview", "--version", "v2.0.0", "--yes"
    )
    assert stable.returncode == 0, stable.stdout + stable.stderr
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0"
    assert preview_sentinel.read_text() == "preview data"
    no_newer = invoke(preview_alias, "update", "--yes")
    assert no_newer.returncode == 0, no_newer.stdout + no_newer.stderr
    assert "No newer Preview release is available" in no_newer.stdout

    down = invoke(
        regular_command,
        "app",
        "update",
        "--preview",
        "-v",
        "v2.0.0b1",
        "--yes",
    )
    assert down.returncode != 0
    assert "may be unable to open your existing Preview data" in down.stderr
    assert "allow-downgrade" in down.stderr
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0"
    replaced = invoke(
        regular_command,
        "app",
        "update",
        "--preview",
        "--version=v2.0.0b1",
        "--allow-downgrade",
        "--yes",
    )
    assert replaced.returncode == 0, replaced.stdout + replaced.stderr
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0b1"
    assert preview_sentinel.read_text() == "preview data"
    assert regular_authority.read_bytes() == regular_before
    assert (
        hashlib.sha256(regular_command.read_bytes()).digest() == regular_digest
    )
    assert sentinel.read_bytes() == b"personal data"

    preview_before_regular_update = preview_authority.read_bytes()
    regular_update = invoke(
        regular_command, "update", "--version", "2.0.0rc1", "--yes"
    )
    assert regular_update.returncode == 0, (
        regular_update.stdout + regular_update.stderr
    )
    assert _record(regular_dir)["active_runtime"]["version"] == "2.0.0rc1"
    assert preview_authority.read_bytes() == preview_before_regular_update
    assert sentinel.read_bytes() == b"personal data"

    # > The Regular launcher opts out, but the installed Preview still opts in.
    regular_after_update = regular_authority.read_bytes()
    cross_update = invoke(regular_command, "update", "--preview", "--yes")
    assert cross_update.returncode == 0, (
        cross_update.stdout + cross_update.stderr
    )
    assert _record(preview_dir)["active_runtime"]["version"] == "2.0.0rc1"
    assert preview_sentinel.read_text() == "preview data"
    assert regular_authority.read_bytes() == regular_after_update
    assert sentinel.read_bytes() == b"personal data"

    # > A legacy setup may choose a custom regular root after preview installs.
    environment, commands = _host(tmp_path / "reverse-host")
    preview_again = invoke(
        setup,
        "-p",
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    assert preview_again.returncode == 0, (
        preview_again.stdout + preview_again.stderr
    )
    preview_dir = installation_directory(
        "fixture-preview", environment=environment
    )
    preview_appdata = Path(_record(preview_dir)["placement"]["appdata_dir"])
    overlap = preview_appdata / "regular"
    regular_args = (
        "--app-root",
        str(overlap),
        "--yes",
        "--skip-setup",
        "--command-directory",
        str(commands),
    )
    new_setup = invoke(setup, "--regular", *regular_args)
    assert new_setup.returncode != 0
    assert "overlaps a protected path" in new_setup.stderr
    old_setup = invoke(legacy_setup, *regular_args)
    assert old_setup.returncode == 0, old_setup.stdout + old_setup.stderr
    legacy_sentinel = overlap / "appdata" / "keep.txt"
    legacy_sentinel.write_text("regular data")
    blocked = invoke(commands / "fixture-preview", "app", "uninstall", "--yes")
    assert blocked.returncode != 0
    assert "overlaps a protected path" in blocked.stderr
    assert legacy_sentinel.read_text() == "regular data"
    assert (preview_dir / "installation.json").exists()


def test_update_helper_stages_from_a_native_archive(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    _, _, setup, _, _, _ = native_product
    stage = tmp_path / "handoff"
    stage.mkdir()
    plan = stage / "update.json"
    plan.write_text('{"processes": []}', encoding="utf-8")
    code = (
        "from pathlib import Path; import sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "from apprc.distribution.runtime.update import _stage_windows_helper; "
        "print(_stage_windows_helper(Path(sys.argv[2])))"
    )
    script = run(
        [sys.executable, "-I", "-c", code, str(setup), str(stage)], cwd=tmp_path
    ).stdout.strip()

    result = subprocess.run(
        [sys.executable, "-I", script, str(plan)],
        cwd=tmp_path,
        input="",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.stdout == "APPRC-UPDATE-READY\n", result.stderr
    assert result.returncode == 1
    assert not stage.exists()


def test_installed_update_uses_verified_release_and_preserves_command(
    tmp_path: Path, native_product: NativeProduct
) -> None:
    project, _, original_setup, _, spec, _ = native_product
    release_assets = project.parent / "fixture-b" / "dist"
    environment, commands = _host(tmp_path / "host")
    gh = commands / "gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, shutil, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "assert args[0] == 'release' and args[args.index('--repo') + 1] == 'github.com/fixture/app'\n"
        "if args[1] == 'view':\n"
        "  print(json.dumps({'tagName': 'v2.0.0', 'isDraft': False, 'isPrerelease': False}))\n"
        "else:\n"
        "  assert args[1] == 'download' and args[-1] == 'v2.0.0'\n"
        "  destination = Path(args[args.index('--dir') + 1])\n"
        "  for index, arg in enumerate(args):\n"
        "    if arg == '--pattern':\n"
        f"      shutil.copyfile(Path({str(release_assets)!r}) / args[index + 1], destination / args[index + 1])\n",
        encoding="utf-8",
    )
    gh.chmod(0o700)
    run(
        _install(original_setup, commands),
        environment=environment,
        cwd=tmp_path,
    )
    command = commands / spec.metadata.identity.commands[0]
    directory = installation_directory(
        spec.metadata.identity.app_id, environment=environment
    )
    before = _record(directory)

    for separator in ([], ["--"]):
        refused = run(
            [str(original_setup), "app", *separator, "update", "--yes"],
            environment=environment,
            cwd=tmp_path,
            check=False,
        )
        assert refused.returncode != 0
        assert "installed application command" in refused.stderr
        assert _record(directory) == before

    result = run(
        [str(command), "update", "--yes"], environment=environment, cwd=tmp_path
    )
    assert "from 1.0.0 to 2.0.0" in result.stdout
    after = _record(directory)
    assert before["placement"] == after["placement"]
    assert before["active_runtime"]["version"] == "1.0.0"
    assert after["active_runtime"]["version"] == "2.0.0"
    assert command.exists()

    again = run(
        [str(command), "app", "update"], environment=environment, cwd=tmp_path
    )
    assert "Already up to date (2.0.0)" in again.stdout
    assert _record(directory) == after
