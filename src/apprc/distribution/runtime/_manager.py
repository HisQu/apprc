"""Native AppRC manager entrypoint shared by setup and installed executables."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import tomllib
import zipfile
from pathlib import Path, PurePosixPath
from collections.abc import Callable, Iterator, Sequence
from typing import cast
from uuid import UUID, uuid4
from apprc.definition.installation import (
    InstallationError,
    InstallationIdentity,
    InstallationInspection,
    InstallationPlacement,
    OwnedOutput,
    RuntimeSlot,
)
from apprc.distribution.models import (
    NativeBinding,
    preview_alias_name,
    read_native_bindings,
    read_preview_default,
)
from apprc.distribution.runtime._native_product import (
    check_other_product_paths,
    read_products,
)
from apprc.services.installation import InstallationManager


def _executable() -> Path:
    value = os.environ.get("PYAPP")
    if not value:
        raise RuntimeError("PyApp did not provide the executing manager path.")
    return Path(value).absolute()


def _read_products(
    *, include_project: bool = False
) -> tuple[NativeBinding, NativeBinding | None, bytes | None, bool, bool]:
    return read_products(
        _executable(),
        globals().get("_APPRC_ARCHIVE_SIZE"),
        globals().get("_APPRC_ARCHIVE_SHA256"),
        include_project=include_project,
    )


def _read_product(
    *,
    include_project: bool = False,
    identity: InstallationIdentity | None = None,
) -> tuple[NativeBinding, bytes | None]:
    regular, preview, project, _, _ = _read_products(
        include_project=include_project
    )
    if identity is None or identity == regular.identity:
        return regular, project
    if preview is not None and identity == preview.identity:
        return preview, project
    raise InstallationError("Saved identity is absent from the native product.")


def _application(binding: NativeBinding):
    from apprc import AppRC

    return AppRC(
        app_id=binding.identity.app_id,
        display_name=binding.display_name,
        paths=binding.capabilities.paths,
        layout=binding.layout,
        bootstrap_env_prefix=binding.bootstrap_env_prefix,
        command_name=binding.command_name,
        update_alias=binding.capabilities.update_alias,
    )


def _manager_uv() -> Path:
    """Resolve only the uv package and executable owned by this manager."""
    uv = importlib.import_module("uv")
    package_file = vars(uv).get("__file__")
    find_uv_bin = vars(uv).get("find_uv_bin")
    if not isinstance(package_file, str) or not callable(find_uv_bin):
        raise RuntimeError("The manager-owned uv package is unavailable.")
    executable_file = cast(Callable[[], object], find_uv_bin)()
    if not isinstance(executable_file, str):
        raise RuntimeError("The manager-owned uv executable is unavailable.")
    prefix = Path(sys.prefix).resolve(strict=True)
    package = Path(package_file).resolve(strict=True)
    executable = Path(executable_file).resolve(strict=True)
    if not package.is_relative_to(prefix) or not executable.is_relative_to(
        prefix
    ):
        raise RuntimeError("The manager-owned uv executable is unavailable.")
    return executable


def _setup_launch() -> dict[str, bool]:
    """Return the startup state supplied by the Windows Python loader."""
    state = globals().get("_APPRC_SETUP_LAUNCH")
    return cast(dict[str, bool], state) if isinstance(state, dict) else {}


def _install(
    binding: NativeBinding,
    manager: InstallationManager,
    executable: Path,
    args: tuple[str, ...],
    *,
    regular: NativeBinding | None = None,
    preview: NativeBinding | None = None,
    smoke: bool = False,
    publish_preview_alias: bool = False,
) -> int:
    """Render native setup progress and report its terminal outcome."""
    _setup_launch()["install"] = True
    from apprc.distribution.runtime._install_progress import (
        installation_progress,
    )
    from apprc.interfaces.cli._installation_output import (
        InstallationProgressOutput,
    )
    from apprc.interfaces.cli.installation_command import (
        _installation_error_message,
    )

    output = InstallationProgressOutput(None, binding.display_name, "managed")
    try:
        with installation_progress(output):
            if smoke:
                assert regular is not None
                _run_preview_smoke(binding, regular, manager, executable, args)
                from apprc.interfaces._terminal_console import cli_line

                cli_line(
                    None, "Preview smoke passed. The preview was uninstalled."
                )
                return 0
            next_step, _ = _install_managed(
                binding,
                manager,
                executable,
                args,
                regular=regular,
                preview=preview,
                publish_preview_alias=publish_preview_alias,
            )
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as error:
        if (
            os.name == "nt"
            and isinstance(error, PermissionError)
            and error.filename
        ):
            output.failed(
                error.strerror or "Access denied",
                path=error.filename,
                notes=tuple(getattr(error, "__notes__", ())),
            )
        else:
            output.failed(_installation_error_message(error))
        if os.name == "nt":
            from apprc.distribution.runtime._setup_terminal import (
                setup_diagnostic,
            )
            from apprc.interfaces._terminal_console import cli_line

            diagnostic = setup_diagnostic(
                output.stage or "Preparing Runtime", error
            )
            if diagnostic is not None:
                cli_line(
                    None, "Setup diagnostic log", path=diagnostic, error=True
                )
        return 1
    output.complete(next_step=next_step)
    return 0


def _install_managed(
    binding: NativeBinding,
    manager: InstallationManager,
    executable: Path,
    args: tuple[str, ...],
    *,
    regular: NativeBinding | None = None,
    preview: NativeBinding | None = None,
    smoke_command_directory: Path | None = None,
    publish_preview_alias: bool = False,
) -> tuple[str | None, InstallationInspection]:
    """Install the embedded project, offer optional setup, and return its hint."""
    import argparse
    import logging

    from apprc.distribution.runtime._install_progress import warn
    from apprc.definition.paths import Layout
    from apprc.definition.resolution import ResolveOptions
    from apprc.distribution.runtime.installation._commands import (
        uv_command_directory,
    )
    from apprc.distribution.runtime.installation._managed import (
        install_application,
    )
    from apprc.distribution.runtime.installation._transaction import (
        installation_maintenance_group,
        resolve_first_install_paths,
    )
    from apprc.interfaces.cli.context import CliRuntimeOptions

    from apprc.interfaces.cli.options import native_runtime_parser

    runtime_parser = native_runtime_parser()
    parser = argparse.ArgumentParser(add_help=False, parents=[runtime_parser])
    parser.add_argument("--command-directory", type=Path)
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--skip-setup", action="store_true")
    parser.add_argument("--start-menu", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--apprc-update-generation", type=UUID)
    parser.add_argument("--apprc-update-revision")
    options, extras = parser.parse_known_args(args)
    if extras:
        raise ValueError(
            "Native install received unsupported arguments: " + " ".join(extras)
        )

    generation, revision = (
        options.apprc_update_generation,
        options.apprc_update_revision,
    )
    if (generation is None) != (revision is None):
        raise InstallationError("Incomplete installation identity for update.")
    expected_update = (
        (generation, revision)
        if generation is not None and revision is not None
        else None
    )

    runtime_options, _ = runtime_parser.parse_known_args(sys.argv[1:])
    captured_options = CliRuntimeOptions.from_typer(
        env_files=runtime_options.env_file,
        env_file_overrides_os_environ=runtime_options.env_file_overrides_os_environ,
        load_dotenv_layers=not runtime_options.skip_dotenv_layers,
        workspace=runtime_options.workspace,
        layout=runtime_options.layout,
        app_root=runtime_options.app_root,
        log_level=runtime_options.log_level,
    )
    environment = dict(manager.environment)
    if regular is not None and (
        _preview_has_path_overrides(manager)
        or any(
            selectors.layout is not None
            or selectors.app_root is not None
            or selectors.env_file
            or selectors.workspace is not None
            for selectors in (options, runtime_options)
        )
    ):
        raise InstallationError("Preview uses fixed native application paths.")
    previous = manager.inspect().record
    if previous is not None and (
        previous.identity != binding.identity
        or previous.command_name != binding.command_name
    ):
        raise RuntimeError(
            "Saved installation belongs to another native product."
        )
    from apprc.definition.installation import EditableCheckout

    if (
        _setup_launch().get("dedicated", False)
        and not options.yes
        and previous is not None
        and previous.status == "ready"
        and previous.operation is None
        and isinstance(previous.active_runtime, EditableCheckout)
    ):
        from apprc.interfaces._terminal_console import cli_line
        from apprc.interfaces.cli._typer_utils import cli_confirm

        cli_line(
            None,
            "Existing editable checkout",
            path=previous.active_runtime.project,
        )
        if not cli_confirm(
            "Switch to a managed installation and keep the checkout files?",
            default=False,
        ):
            raise InstallationError(
                "Setup cancelled. The editable installation was kept."
            )
        options.yes = True
    clean_start = None
    if previous is not None:
        placement = previous.placement
    else:
        paths, clean_start = resolve_first_install_paths(
            manager,
            ResolveOptions(
                env_files=captured_options.env_files,
                env_file_overrides_os_environ=(
                    captured_options.env_file_overrides_os_environ
                ),
                load_dotenv_layers=captured_options.load_dotenv_layers,
                workspace=captured_options.workspace,
                layout=captured_options.layout or binding.layout,
            ),
            policy=binding.clean_start
            if smoke_command_directory is None
            else None,
            assume_yes=options.yes,
        )

        placement = InstallationPlacement.from_paths(
            paths, binding.capabilities.paths
        )

    if regular is not None and placement.layout != Layout.native():
        raise InstallationError("Preview uses fixed native application paths.")

    uv = _manager_uv()
    command_directory = options.command_directory
    if smoke_command_directory is not None:
        command_directory = smoke_command_directory
    elif (
        expected_update is None
        and regular is not None
        and os.name != "nt"
        and command_directory is None
    ):
        command_directory = uv_command_directory(uv, environment)
    _, project_bytes = _read_product(include_project=True)
    if project_bytes is None:
        raise RuntimeError("The embedded project snapshot is unavailable.")
    metadata_path = (
        PurePosixPath(binding.source.project_path) / "pyproject.toml"
    )
    try:
        with zipfile.ZipFile(io.BytesIO(project_bytes)) as snapshot:
            metadata = tomllib.loads(
                snapshot.read(metadata_path.as_posix()).decode("utf-8")
            )
    except (KeyError, zipfile.BadZipFile) as error:
        raise ValueError(
            "Cannot read the embedded project metadata."
        ) from error
    try:
        settings = metadata["tool"]["apprc"]["distribution"]
        hint = (
            settings["preview"]["install-next-step"]
            if regular is not None
            else settings["install-next-step"]
        )
    except (KeyError, TypeError):
        hint = None
    next_step = (hint.strip() or None) if isinstance(hint, str) else None

    other_product = regular or preview
    temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
    with tempfile.TemporaryDirectory(
        prefix="apprc-native-project-", dir=temp_parent
    ) as stage:
        project_archive = Path(stage) / "project.zip"
        project_archive.write_bytes(project_bytes)
        runtime = RuntimeSlot(
            uuid4(),
            binding.source,
            binding.selection,
            hooks=binding.hooks,
        )
        with installation_maintenance_group(binding.maintenance_group_name):
            inspection = install_application(
                manager,
                binding.identity,
                runtime,
                placement,
                command_name=binding.command_name,
                setup_version=binding.version,
                project_archive=project_archive,
                manager_executable=executable,
                uv=uv,
                command_directory=command_directory,
                assume_yes=options.yes or smoke_command_directory is not None,
                require_fresh=smoke_command_directory is not None,
                other_app_id=other_product.identity.app_id
                if other_product is not None
                else None,
                reserve_other_native_paths=preview is not None,
                expected_update=expected_update,
                clean_start=clean_start,
                preview_alias=preview_alias_name(binding.command_name, ())
                if regular is not None and smoke_command_directory is None
                else None,
                publish_preview_alias=publish_preview_alias,
            )

    if smoke_command_directory is not None:
        return None, inspection

    from apprc.distribution.runtime.installation._post_install import (
        confirm_desktop_shortcut,
        offer_configuration_setup,
        publish_optional_shortcuts,
    )
    from apprc.distribution.runtime._install_progress import installation_color
    from apprc.interfaces._terminal_console import color_environment

    inspection.require_usable()
    try:
        offer_configuration_setup(
            inspection,
            skip=options.skip_setup,
            config_group_name=binding.config_group_name,
            runtime_options=captured_options,
            environment=color_environment(
                environment, installation_color.get()
            ),
            raise_on_failure=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        warn(
            logging.getLogger(__name__),
            f"Configuration setup failed. Run `{binding.command_name} {binding.config_group_name} setup` to retry",
            error,
        )

    if previous is None and not options.desktop:
        options.desktop = confirm_desktop_shortcut(
            binding.identity, assume_yes=options.yes
        )
    if options.start_menu or options.desktop:
        try:
            publish_optional_shortcuts(
                manager,
                manager.directory
                / (binding.command_name + (".exe" if os.name == "nt" else "")),
                binding.identity,
                display_name=binding.display_name,
                start_menu=options.start_menu,
                desktop=options.desktop,
                launch_enabled=binding.launch_enabled,
            )
        except (OSError, ValueError) as error:
            warn(
                logging.getLogger(__name__),
                "Optional shortcuts were not updated",
                error,
            )
    return next_step, inspection


def _preview_has_path_overrides(manager: InstallationManager) -> bool:
    return any(
        manager.environment.get(key, "").strip()
        for key in (manager.spec.layout_env_key, manager.spec.root_env_key)
    )


def _run_preview_smoke(
    binding: NativeBinding,
    regular: NativeBinding,
    manager: InstallationManager,
    executable: Path,
    args: tuple[str, ...],
) -> None:
    from apprc.distribution.runtime._install_progress import report
    from apprc.distribution.runtime._uninstall_controller import (
        _recorded_manager_executable,
        run_checked_uninstall,
        verify_windows_registration,
    )
    from apprc.distribution.runtime.installation._commands import (
        command_filename,
    )
    from apprc.user_files.app_home.permissions import (
        set_windows_private_acl,
    )

    if any(arg not in {"--yes", "-y", "--skip-setup"} for arg in args):
        raise InstallationError(
            "Smoke uses automatic setup and accepts no placement or shortcut options."
        )
    command_dir = Path(
        tempfile.mkdtemp(
            prefix="apprc-preview-smoke-",
            dir=Path(tempfile.gettempdir()).resolve(strict=True),
        )
    )
    try:
        if os.name == "nt":
            set_windows_private_acl(command_dir)
        environment = dict(manager.environment)
        environment["PATH"] = (
            str(command_dir) + os.pathsep + environment.get("PATH", "")
        )
        manager = InstallationManager(manager.spec, environment=environment)
        _, installed = _install_managed(
            binding,
            manager,
            executable,
            (),
            regular=regular,
            smoke_command_directory=command_dir,
        )
        record = installed.record
        command = command_dir / command_filename(binding.command_name)
        if record is None:
            raise InstallationError(
                "Smoke did not reach an identifiable preview generation."
            )
        report_data: dict[str, object] = {}
        verification_error: Exception | None = None
        try:
            report("stage", "Verifying Preview Runtime")
            runtime = record.active_runtime
            if (
                installed.status != "ready"
                or record.identity != binding.identity
                or not isinstance(runtime, RuntimeSlot)
                or runtime.source != binding.source
                or runtime.version != binding.version
                or manager.inspect().snapshot != installed.snapshot
            ):
                raise InstallationError(
                    "Smoke did not install the expected preview runtime."
                )
            if not _owned_manager_invocation(command, manager, binding):
                raise InstallationError(
                    "Smoke command publication is missing or modified."
                )
            verify_windows_registration(
                manager, command, record, binding.maintenance_group_name
            )
            if (
                _forward(
                    binding,
                    manager,
                    ["--version"],
                    expected_revision=installed.revision,
                )
                != 0
            ):
                raise InstallationError(
                    "The preview runtime could not report its version."
                )
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.CalledProcessError,
        ) as error:
            verification_error = error
        finally:
            report("stage", "Removing Preview")
            try:
                stable = _recorded_manager_executable(record, manager.directory)
                if stable is None:
                    raise InstallationError(
                        "No authenticated preview executable is available for cleanup."
                    )
                removed = run_checked_uninstall(
                    stable,
                    binding.maintenance_group_name,
                    manager,
                    installed,
                    command,
                    (),
                    keep_config=False,
                    assume_yes=True,
                    root=command_dir,
                    environment=environment,
                    report=report_data,
                )
                if removed.status != "missing":
                    raise InstallationError(
                        "Smoke uninstall retained preview resources."
                    )
            except (
                OSError,
                ValueError,
                RuntimeError,
                subprocess.CalledProcessError,
            ) as error:
                recovery = report_data.get("uninstall_recovery")
                detail = (
                    f" Recovery files are under {recovery}." if recovery else ""
                )
                failure = InstallationError(
                    f"Preview cleanup is incomplete at {manager.directory}. {error}{detail}"
                )
                if verification_error is not None:
                    failure.add_note(
                        f"Preview verification also failed: {verification_error}"
                    )
                raise failure from error
        if verification_error is not None:
            raise verification_error
    finally:
        # > A failed handoff may still need the recorded published output.
        if not any(command_dir.iterdir()):
            command_dir.rmdir()


def _owned_manager_invocation(
    executable: Path, manager: InstallationManager, binding: NativeBinding
) -> bool:
    """Recognize the recorded stable manager or its exact global command copy."""
    record = manager.inspect().record
    if record is None:
        return False
    stable = manager.directory / (
        binding.command_name + (".exe" if os.name == "nt" else "")
    )
    try:
        executable_path = Path(os.path.abspath(executable))
        resolved_executable = executable.resolve(strict=True)
    except OSError:
        return False
    try:
        resolved_stable = stable.resolve(strict=True)
    except OSError:
        resolved_stable = None
    normalized_executable = os.path.normcase(str(executable_path))
    pending_outputs = (
        tuple(
            OwnedOutput("command", str(item.path), item.intended.digest)
            for item in record.operation.publication
        )
        if record.operation is not None
        else ()
    )
    for output in (*record.owned_outputs, *pending_outputs):
        if output.kind != "command" or output.digest is None:
            continue
        output_path = os.path.normcase(os.path.abspath(output.path))
        if (
            output_path == os.path.normcase(os.path.abspath(stable))
            and output_path == normalized_executable
            and resolved_stable is not None
            and resolved_executable == resolved_stable
        ):
            try:
                with stable.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                continue
            if digest == output.digest:
                return True
        if output_path != normalized_executable:
            continue
        if executable.is_symlink():
            if (
                os.name == "nt"
                or resolved_stable is None
                or resolved_executable != resolved_stable
            ):
                continue
            try:
                digest = hashlib.sha256(
                    os.fsencode(os.readlink(executable))
                ).hexdigest()
            except OSError:
                continue
        else:
            try:
                with executable.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                continue
        if digest == output.digest:
            return True
    return False


@contextlib.contextmanager
def _forwarded_termination_signals(
    process: subprocess.Popen[str] | subprocess.Popen[bytes],
) -> Iterator[None]:
    """Relay POSIX termination signals so the forwarded runtime is not orphaned.

    A signal sent to the installed command reaches this manager, not the
    application process it started. Relaying it lets the application shut
    down before the manager releases the runtime lease and returns its exit
    code. Windows has no equivalent signals; its console events already reach
    the whole process group.

    :param process: Forwarded application process that receives the signals.
    """
    if (
        os.name == "nt"
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return
    import signal

    def relay(signum: int, _frame: object) -> None:
        with contextlib.suppress(ProcessLookupError):
            process.send_signal(signum)

    previous: dict[int, Callable[..., object] | int | None] = {}
    try:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            # > Keep an inherited ignore, such as under nohup.
            if signal.getsignal(signum) is signal.SIG_IGN:
                continue
            previous[signum] = signal.signal(signum, relay)
        yield
    finally:
        for signum, handler in previous.items():
            # > None marks a handler installed outside Python.
            signal.signal(
                signum, signal.SIG_DFL if handler is None else handler
            )


def _exit_status(returncode: int) -> int:
    """Report a signal-terminated runtime the way a POSIX shell does.

    :param returncode: ``Popen.returncode``; negative when a signal ended it.
    :return: ``128 + signal`` for a signal, otherwise the return code.
    """
    return 128 - returncode if returncode < 0 else returncode


def _forward(
    binding: NativeBinding,
    manager: InstallationManager,
    args: list[str],
    *,
    expected_revision: str | None = None,
) -> int:
    """Forward one ordinary command after acquiring its runtime lease."""
    from apprc.distribution.runtime.backend import (
        runtime_command,
        runtime_environment,
    )
    from apprc.distribution.runtime._leases import (
        acquire_runtime_lease_locked,
    )
    from apprc.user_files.installation.coordination import installation_lock

    lease = None
    try:
        with installation_lock(manager.directory):
            inspection = manager.inspect()
            record = inspection.require_usable()
            if (
                record is None
                or record.active_runtime is None
                or record.identity != binding.identity
                or (
                    expected_revision is not None
                    and inspection.revision != expected_revision
                )
            ):
                raise RuntimeError(
                    "The application runtime is unavailable. "
                    f"Run `{binding.command_name} {binding.maintenance_group_name} doctor`."
                )
            runtime = record.active_runtime
            command = runtime_command(
                manager.directory, runtime, record.command_name
            )
            environment = runtime_environment(manager.environment)
            if isinstance(runtime, RuntimeSlot):
                prefix = (
                    manager.directory
                    / "runtimes"
                    / str(runtime.slot_id)
                    / ".venv"
                )
                lease = acquire_runtime_lease_locked(
                    manager.directory / "runtimes" / str(runtime.slot_id)
                )
            else:
                prefix = runtime.environment
            binary = prefix / ("Scripts" if os.name == "nt" else "bin")
            environment["VIRTUAL_ENV"] = str(prefix)
            environment["PATH"] = (
                str(binary) + os.pathsep + environment.get("PATH", "")
            )
            if lease is not None:
                environment = lease.environment(environment)
                spawn_options = lease.subprocess_options()
            else:
                environment.pop("_APPRC_RUNTIME_LEASE_HANDLE", None)
                spawn_options = {}
        with (
            subprocess.Popen(
                [str(command), *args],
                env=environment,
                **spawn_options,
            ) as process,
            _forwarded_termination_signals(process),
        ):
            try:
                return _exit_status(process.wait())
            except KeyboardInterrupt:
                # > Ctrl+C also reaches the foreground child. Give it time to
                #   finish cleanup before releasing the runtime lease.
                try:
                    return _exit_status(process.wait(timeout=10))
                except (KeyboardInterrupt, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait()
                    return 130
    finally:
        if lease is not None:
            lease.close()


def _preview_update_target(
    expected_regular: NativeBinding,
    expected_preview: NativeBinding | None,
    manager: InstallationManager,
) -> tuple[InstallationManager, NativeBinding, tuple[UUID, str], bool]:
    """Resolve a managed Preview and capture its verified revision and policy."""
    from apprc.distribution.runtime.installation._commands import (
        command_filename,
    )
    from apprc.distribution.runtime.installation._transaction import (
        require_update_record,
    )
    from apprc.user_files.app_home.locations import assert_no_links
    from apprc.user_files.installation.coordination import installation_lock

    if expected_preview is None:
        raise InstallationError(
            "This installation does not declare a preview product."
        )
    target = InstallationManager(
        _application(expected_preview).schema, environment=manager.environment
    )
    hint = (
        f"{expected_regular.command_name} {expected_regular.maintenance_group_name}"
        " install --preview --version VERSION"
    )
    if _preview_has_path_overrides(target):
        raise InstallationError("Preview uses fixed native application paths.")
    if target.inspect().status in {"missing", "removed-retained"}:
        raise InstallationError(f"Preview is not installed. Run `{hint}`.")
    with installation_lock(target.directory):
        inspection = target.inspect()
        record = inspection.require_usable()
        if record is None or record.status == "removed-retained":
            raise InstallationError(f"Preview is not installed. Run `{hint}`.")
        if inspection.revision is None:
            raise InstallationError(
                "Preview has no recorded installation revision."
            )
        expected = record.generation_id, inspection.revision
        require_update_record(inspection, expected)
        if not isinstance(record.active_runtime, RuntimeSlot) or (
            record.identity != expected_preview.identity
            or record.command_name != expected_preview.command_name
        ):
            raise InstallationError(
                "The saved preview does not match the managed product."
            )
        executable = target.directory / command_filename(record.command_name)
        assert_no_links(executable)
        if not _owned_manager_invocation(executable, target, expected_preview):
            raise InstallationError(
                "The recorded preview launcher could not be verified."
            )
        with zipfile.ZipFile(executable) as archive:
            regular, preview = read_native_bindings(archive)
            preview_default = read_preview_default(archive)
        if (
            regular.identity != expected_regular.identity
            or regular.command_name != expected_regular.command_name
            or preview is None
            or preview.identity != expected_preview.identity
            or preview.command_name != expected_preview.command_name
        ):
            raise InstallationError(
                "The recorded preview launcher belongs to a different product."
            )
    return target, preview, expected, preview_default


def _install_from_launcher(
    binding: NativeBinding,
    manager: InstallationManager,
    executable: Path,
    arguments: Sequence[str],
    regular: NativeBinding,
    preview: NativeBinding | None,
    *,
    publish_preview_alias: bool,
) -> int:
    """Handle released Preview selection in the native installer delegate."""
    version_options = ("--version", "-v")
    if not any(
        token.split("=", 1)[0] in version_options for token in arguments
    ):
        return _install(
            binding,
            manager,
            executable,
            tuple(arguments),
            regular=regular if binding is preview else None,
            preview=None if binding is preview else preview,
            publish_preview_alias=publish_preview_alias,
        )

    import argparse

    from apprc.distribution.runtime.update import install_preview_release
    from apprc.interfaces.cli._installation_output import (
        InstallationProgressOutput,
    )

    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--preview", "-p", action="store_true")
    parser.add_argument("--smoke", "-s", action="store_true")
    parser.add_argument(*version_options, required=True)
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--skip-setup", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--start-menu", action="store_true")
    parser.add_argument("--command-directory")
    options = parser.parse_args(arguments)
    output = InstallationProgressOutput(None, binding.display_name, "managed")
    try:
        if not options.preview or options.smoke:
            raise InstallationError(
                "Released setup selection requires --preview without --smoke."
            )
        if not _owned_manager_invocation(executable, manager, binding):
            raise InstallationError(
                "Run preview install through the installed application command."
            )
        if preview is None:
            raise InstallationError(
                "This installation does not declare a preview product."
            )
        target = InstallationManager(
            _application(preview).schema, environment=manager.environment
        )
        if _preview_has_path_overrides(target) or any(
            token.split("=", 1)[0]
            in {"--layout", "--app-root", "--env-file", "--workspace"}
            for token in sys.argv[1:]
        ):
            raise InstallationError(
                "Preview uses fixed native application paths."
            )
        setup_args = [
            flag
            for flag, selected in (
                ("--yes", options.yes),
                ("--skip-setup", options.skip_setup),
                ("--desktop", options.desktop),
                ("--start-menu", options.start_menu),
            )
            if selected
        ]
        if options.command_directory is not None:
            setup_args.extend(
                ("--command-directory", options.command_directory)
            )
        return install_preview_release(
            manager,
            target,
            preview,
            regular=regular,
            release_selector=options.version,
            arguments=setup_args,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        output.failed(str(error))
        return 1


def _standalone_preview_default(
    regular: NativeBinding, enabled: bool, arguments: list[str]
) -> bool:
    """Choose Preview for ordinary prerelease setup invocations."""
    if not enabled or any(
        token.split("=", 1)[0]
        in {"--apprc-update-generation", "--apprc-update-revision"}
        for token in arguments
    ):
        return False
    from packaging.version import Version

    prerelease = Version(regular.version).pre
    return prerelease is not None and prerelease[0] in {"b", "rc"}


def _print_setup_help(
    *, preview_available: bool, preview_default: bool
) -> None:
    """Show the options a recipient can pass to setup before the app's own help.

    :param preview_available: Whether the setup declares a Preview product.
    :param preview_default: Whether this beta or RC setup targets Preview.
    """
    print("Native setup options:")
    print(
        "  -y, --yes                    Install without confirmation prompts."
    )
    print(
        "      --command-directory DIR  Publish the command in DIR, an existing"
        " directory on PATH."
    )
    print("      --desktop                Create a desktop shortcut.")
    if os.name == "nt":
        print("      --start-menu             Create a Start menu shortcut.")
    print(
        "      --skip-setup             Skip the optional configuration offer"
        " after installing."
    )
    if preview_available:
        print("  -p, --preview                Install or update the preview.")
        print(
            "      --regular                Install or update the regular product."
        )
        if preview_default:
            print("  Beta and RC setup defaults to Preview.")
        print(
            "  -s, --smoke                  Install, check, and uninstall a fresh"
            " preview."
        )
    print()
    print("Commands available after installation:")


def main() -> int:
    """Dispatch manager-only handoff before loading product/application code."""
    argv = list(sys.argv[1:])
    if argv and argv[0].startswith("--apprc-"):
        _setup_launch()["dispatched"] = True
    regular, preview, _, preview_default, publish_preview_alias = (
        _read_products()
    )
    if argv and argv[0] == "--apprc-execute-handoff":
        if len(argv) != 2:
            raise ValueError("Native uninstall handoff arguments are invalid.")
        from apprc.distribution.runtime.uninstall_handoff import execute_handoff

        execute_handoff(
            Path(argv[1]),
            expected_identity=regular.identity,
            preview_identity=preview.identity if preview is not None else None,
        )
        return 0
    if argv and argv[0] == "--apprc-finalize-namespace":
        if len(argv) != 3:
            raise ValueError(
                "Native namespace-finalizer arguments are invalid."
            )
        from apprc.distribution.runtime.namespace_finalizer import (
            finalize_namespace,
        )

        finalize_namespace(
            Path(argv[1]),
            Path(argv[2]),
            expected_app_id=regular.identity.app_id,
            preview_app_id=preview.identity.app_id
            if preview is not None
            else None,
        )
        return 0

    executable = _executable()
    os.environ["_APPRC_NATIVE_MANAGER"] = "1"
    os.environ["_APPRC_NATIVE_EXECUTABLE"] = str(executable)
    from apprc.distribution.runtime.installation._commands import (
        command_filename,
    )

    _setup_launch()["dispatched"] = True
    environment = dict(os.environ)
    preview_commands = ()
    if preview is not None:
        alias = preview_alias_name(
            preview.command_name, regular.identity.commands
        )
        preview_commands = (
            (preview.command_name,)
            if alias is None
            else (
                preview.command_name,
                alias,
            )
        )
    preview_command = any(
        os.path.normcase(executable.name)
        == os.path.normcase(command_filename(name))
        for name in preview_commands
    )
    regular_command = os.path.normcase(executable.name) == os.path.normcase(
        command_filename(regular.command_name)
    )
    binding = preview if preview_command and preview is not None else regular
    application = _application(binding)
    manager = InstallationManager(application.schema, environment=environment)
    owned = _owned_manager_invocation(executable, manager, binding)
    if (regular_command or preview_command) and not owned:
        _setup_launch()["install"] = True
        print(
            "This executable has an installed command name but no matching "
            "installation authority. Run setup using its original downloaded filename.",
            file=sys.stderr,
        )
        return 2

    setup_flags = {"-p", "--preview", "-s", "--smoke"}
    explicit_regular = not owned and argv[:1] == ["--regular"]
    explicit_preview = not owned and bool(argv) and argv[0] in setup_flags
    if (
        not owned
        and "--regular" in argv
        and any(token in setup_flags for token in argv)
    ):
        _setup_launch()["install"] = True
        print(
            "--regular cannot be combined with --preview or --smoke.",
            file=sys.stderr,
        )
        return 2
    if explicit_regular:
        argv.pop(0)
    smoke = False
    if explicit_preview:
        if preview is None:
            _setup_launch()["install"] = True
            print(
                "This setup does not declare a preview product.",
                file=sys.stderr,
            )
            return 2
        while argv and argv[0] in setup_flags:
            smoke = argv.pop(0) in {"-s", "--smoke"} or smoke

    setup_help = not owned and argv in (["--help"], ["-h"])
    if setup_help:
        _print_setup_help(
            preview_available=preview is not None,
            preview_default=preview_default,
        )
    group = binding.maintenance_group_name
    core_actions = {
        "doctor",
        "paths",
        "recover-runtime",
        "uninstall",
        "migrate",
        "install",
        "update",
    }
    group_args = None
    value_options = {
        "--env-file",
        "--log-level",
        "--workspace",
        "--layout",
        "--app-root",
    }
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == group:
            index += 2 if argv[index + 1 : index + 2] == ["--"] else 1
            group_args = argv[index:]
            break
        if owned and token == "update" and binding.capabilities.update_alias:
            group_args = argv[index:]
            break
        if token == "--":
            break
        if token.startswith("-"):
            option = token.split("=", maxsplit=1)[0]
            index += 2 if option in value_options and "=" not in token else 1
            continue
        break

    if preview_command:
        if group_args is not None and group_args[:1] in (
            ["uninstall"],
            ["recover-runtime"],
        ):
            from apprc.user_files.installation.planning import resource_roots

            record = manager.inspect().record
            if record is not None:
                try:
                    check_other_product_paths(
                        (
                            manager.directory,
                            *(
                                path
                                for _, path in resource_roots(record.placement)
                            ),
                        ),
                        regular.identity.app_id,
                        environment,
                    )
                except InstallationError as error:
                    print(error, file=sys.stderr)
                    return 1
        if (
            _preview_has_path_overrides(manager)
            or any(
                token.split("=", 1)[0]
                in {"--layout", "--app-root", "--env-file", "--workspace"}
                for token in argv
            )
            or (group_args is not None and group_args[:1] == ["migrate"])
        ):
            print(
                "Preview uses fixed native application paths.", file=sys.stderr
            )
            return 2

    direct_setup = not setup_help and (
        explicit_preview
        or (
            group_args is None
            and (not argv or argv[0] not in {"--help", "-h", "--version"})
        )
    )
    if not owned and (direct_setup or (group_args or [])[:1] == ["install"]):
        if preview is not None and (
            explicit_preview
            or (
                not explicit_regular
                and _standalone_preview_default(regular, preview_default, argv)
            )
        ):
            binding = preview
            application = _application(binding)
            manager = InstallationManager(
                application.schema, environment=environment
            )
        if direct_setup:
            return _install(
                binding,
                manager,
                executable,
                tuple(argv),
                regular=regular if binding is preview else None,
                preview=None if binding is preview else preview,
                smoke=smoke,
                publish_preview_alias=publish_preview_alias,
            )

    if owned:
        if argv and argv[0] in {"--help", "-h", "--version"}:
            try:
                return _forward(binding, manager, argv)
            except (OSError, ValueError, RuntimeError):
                if argv == ["--version"]:
                    print(f"{binding.command_name} {binding.version}")
                    return 0
        elif group_args is None and argv:
            try:
                return _forward(binding, manager, argv)
            except (OSError, ValueError, RuntimeError) as error:
                print(
                    f"Application runtime is unavailable: {error}",
                    file=sys.stderr,
                )
                argv = ["--help"]
        elif group_args:
            if group_args[0] not in core_actions:
                try:
                    return _forward(binding, manager, argv)
                except (OSError, ValueError, RuntimeError) as error:
                    print(
                        f"Application runtime is unavailable: {error}",
                        file=sys.stderr,
                    )
                    argv = ["--help"]
        elif not argv:
            try:
                return _forward(binding, manager, argv)
            except (OSError, ValueError, RuntimeError) as error:
                print(
                    f"Application runtime is unavailable: {error}",
                    file=sys.stderr,
                )
                argv = ["--help"]
    elif argv == ["--version"]:
        record = manager.inspect().record
        if record is not None and record.active_runtime is not None:
            try:
                return _forward(binding, manager, argv)
            except (OSError, ValueError, RuntimeError):
                pass
        print(f"{binding.command_name} {binding.version}")
        return 0
    elif argv and argv[0] in {"--help", "-h"}:
        record = manager.inspect().record
        if record is not None and record.active_runtime is not None:
            try:
                return _forward(binding, manager, argv)
            except (OSError, ValueError, RuntimeError):
                pass

    import typer

    from apprc.interfaces.cli.mount import mount_app_cli
    from apprc.interfaces.cli._typer_utils import run_typer_app

    app = typer.Typer(no_args_is_help=True)
    mount_app_cli(
        app,
        application,
        maintenance_group_name=group,
        config_group_name=binding.config_group_name,
        installation_management=True,
        native_binding=binding,
        installer_entrypoint=lambda values: _install_from_launcher(
            binding,
            manager,
            executable,
            values,
            regular,
            preview,
            publish_preview_alias=publish_preview_alias,
        ),
    )
    from apprc.interfaces.cli.context import _authenticated_native_manager_scope

    try:
        with _authenticated_native_manager_scope(executable):
            run_typer_app(app, args=argv, prog_name=binding.command_name)
    except typer.Exit as exit_request:
        return exit_request.exit_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
