"""Clean-start inventory consent, replay, and activation recovery."""

import hashlib
from pathlib import Path
import sys

import pytest

import apprc as rc
from apprc.definition.installation import (
    CleanStartPlan,
    InstallPlan,
    OperationContext,
)
from apprc.distribution.runtime.installation._resources import (
    capture_resource_snapshot,
)
from apprc.distribution.runtime.installation._transaction import (
    checkpoint,
    checkpoint_activation,
    commit_activation,
    recover_installation_failure,
    resolve_first_install_paths,
)
from apprc.services.installation import InstallationManager
from apprc.user_files.app_home.layouts import resolve_app_paths
from apprc.user_files.app_home.ownership import ensure_owned_path
from apprc.user_files.installation.conflicts import (
    CleanStartInventoryChanged,
    inspect_clean_start,
    stage_clean_start,
)
from apprc.user_files.installation.validation import (
    check_native_appdata_container,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="Linux native layout"
)


@pytest.fixture
def legacy(tmp_path: Path) -> InstallationManager:
    app = rc.AppRC(app_id="fixture", paths=rc.Paths(appdata=True))
    manager = app.installation(environment={"HOME": str(tmp_path)})
    root = manager.directory.parent
    (root / "storage").mkdir(parents=True)
    (root / "storage" / "results.sqlite").write_bytes(b"synthetic data")
    (root / "apprc.toml").write_bytes(b"synthetic configuration")
    (root / "apprc.user.env").write_bytes(b"synthetic settings")
    return manager


def inspect_legacy(
    manager: InstallationManager,
    policy: rc.CleanStartPolicy = rc.CleanStartPolicy(),
) -> CleanStartPlan:
    with pytest.raises(rc.NativeAppdataConflict) as blocked:
        check_native_appdata_container(
            manager.directory.parent, app_id=manager.spec.app_id
        )
    return inspect_clean_start(blocked.value, policy)


def _plan(
    manager: InstallationManager, clean_start: CleanStartPlan
) -> InstallPlan:
    paths = resolve_app_paths(
        manager.spec,
        rc.ResolveOptions(),
        manager.environment,
        clean_start=clean_start,
    )
    return manager.plan_install(
        rc.InstallationIdentity(
            "fixture", "fixture", "fixture", None, ("fixture",)
        ),
        rc.EditableCheckout(
            clean_start.container.parent / "project",
            clean_start.container.parent / "project" / ".venv",
        ),
        rc.InstallationPlacement.from_paths(paths, manager.spec.paths),
        clean_start=clean_start,
    )


@pytest.mark.parametrize("mode", ["decline", "unattended", "yes"])
def test_clean_start_requires_separate_interactive_consent(
    legacy, monkeypatch, capsys, mode
):
    from apprc.interfaces.cli import _typer_utils

    answers = []

    def decline(prompt, **kwargs):
        answers.append(prompt)
        assert "Backup destination" in capsys.readouterr().out
        return False

    monkeypatch.setattr(_typer_utils, "cli_confirm", decline)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: mode != "unattended")
    with pytest.raises(rc.InstallationError, match="declined|interactively"):
        resolve_first_install_paths(
            legacy,
            rc.ResolveOptions(),
            policy=rc.CleanStartPolicy(),
            assume_yes=mode == "yes",
        )
    assert len(answers) == (1 if mode == "decline" else 0)
    assert (
        legacy.directory.parent / "storage" / "results.sqlite"
    ).read_bytes() == b"synthetic data"
    assert not legacy.directory.exists()


def test_changed_nested_inventory_requires_new_consent(legacy):
    plan = _plan(legacy, inspect_legacy(legacy))
    (legacy.directory.parent / "storage" / "results.sqlite").write_bytes(
        b"edited synthetic data"
    )
    with pytest.raises(rc.InstallationError, match="entry changed"):
        legacy.begin_operation(plan)
    assert legacy.inspect().status == "missing"
    assert plan.clean_start is not None and not plan.clean_start.backup.exists()


def test_nested_link_blocks_the_backup(legacy, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside the inventory")
    (legacy.directory.parent / "storage" / "outside").symlink_to(outside)
    with pytest.raises(rc.InstallationError, match="Unsafe clean-start entry"):
        inspect_legacy(legacy)
    assert outside.read_bytes() == b"outside the inventory"


def test_interrupted_move_resumes_exact_backup_before_activation(legacy):
    clean_start = inspect_legacy(legacy)
    plan = _plan(legacy, clean_start)
    legacy.begin_operation(plan)
    clean_start.backup.mkdir(mode=0o700)
    (clean_start.container / "apprc.toml").rename(
        clean_start.backup / "apprc.toml"
    )
    resumed = legacy.plan_resume()
    assert resumed.clean_start == clean_start
    stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    assert {item.name for item in clean_start.backup.iterdir()} == {
        "apprc.toml",
        "apprc.user.env",
        "storage",
    }
    assert not (clean_start.container / "appdata").exists()


def test_activation_failure_restores_legacy_backup_before_authority(legacy):
    clean_start = inspect_legacy(legacy)
    plan = _plan(legacy, clean_start)
    prior = legacy.inspect()
    resources = capture_resource_snapshot(plan.target.placement)
    legacy.begin_operation(plan)
    stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    failure = OSError("controlled activation error")
    assert (
        recover_installation_failure(
            legacy,
            plan,
            prior,
            failure,
            resources=resources,
            activation_started=True,
        )
        is None
    )
    assert legacy.inspect().status == "missing"
    assert not clean_start.backup.exists()
    assert (
        clean_start.container / "storage" / "results.sqlite"
    ).read_bytes() == b"synthetic data"


@pytest.mark.parametrize("discard", [False, True])
def test_only_separately_confirmed_generated_files_are_removed(
    legacy, monkeypatch, discard
):
    from apprc.interfaces.cli import _typer_utils

    container = legacy.directory.parent
    generated = b"regenerable fixture"
    (container / "generated.txt").write_bytes(generated)
    (container / "ambiguous.txt").write_bytes(b"unrecognized fixture")
    digest = hashlib.sha256(generated).hexdigest()
    policy = rc.CleanStartPolicy(
        (
            rc.DisposableInstallFile("generated.txt", digest),
            rc.DisposableInstallFile("ambiguous.txt", digest),
        )
    )
    answers = iter((True, discard))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(
        _typer_utils, "cli_confirm", lambda *a, **k: next(answers)
    )
    _, clean_start = resolve_first_install_paths(
        legacy, rc.ResolveOptions(), policy=policy, assume_yes=False
    )
    assert clean_start is not None
    plan = _plan(legacy, clean_start)
    pending = legacy.begin_operation(plan)
    assert pending.record is not None and pending.record.operation is not None
    stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    assert (clean_start.backup / "generated.txt").read_bytes() == generated
    revision = pending.revision
    assert revision is not None
    runtime = plan.target.runtime
    for step in (
        rc.OperationStep.RUNTIME_PREPARED,
        rc.OperationStep.RUNTIME_VALIDATED,
        rc.OperationStep.RESOURCES_READY,
    ):
        revision = checkpoint(
            legacy,
            plan.operation_id,
            revision,
            step,
            runtime if step is rc.OperationStep.RUNTIME_VALIDATED else None,
        )
    revision = checkpoint_activation(legacy, plan.operation_id, revision)
    assert (clean_start.backup / "generated.txt").read_bytes() == generated
    result = commit_activation(
        legacy,
        operation_id=plan.operation_id,
        revision=revision,
        observed=runtime,
        outputs=[],
        command=container / "fixture",
        version="1.0.0",
        clean_start=clean_start,
    )
    assert result.status == "ready"
    assert (clean_start.backup / "generated.txt").exists() is not discard
    assert (
        clean_start.backup / "ambiguous.txt"
    ).read_bytes() == b"unrecognized fixture"
    assert (
        clean_start.backup / "storage" / "results.sqlite"
    ).read_bytes() == b"synthetic data"


def test_changed_inventory_after_interruption_reopens_review(legacy):
    clean_start = inspect_legacy(legacy)
    plan = _plan(legacy, clean_start)
    legacy.begin_operation(plan)
    clean_start.backup.mkdir(mode=0o700)
    moved = clean_start.container / "apprc.toml"
    moved.rename(clean_start.backup / moved.name)
    changed = clean_start.container / "apprc.user.env"
    changed.write_text("updated after interruption")
    pending = legacy.inspect()
    resumed = legacy.plan_resume()
    with pytest.raises(CleanStartInventoryChanged) as stale:
        stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    recover_installation_failure(
        legacy,
        resumed,
        pending,
        stale.value,
        resources=capture_resource_snapshot(resumed.target.placement),
        activation_started=False,
    )
    assert legacy.inspect().status == "missing"
    assert moved.read_bytes() == b"synthetic configuration"
    assert changed.read_text() == "updated after interruption"
    assert not clean_start.backup.exists()
    review = inspect_legacy(legacy)
    assert review.entries != clean_start.entries
    assert legacy.begin_operation(_plan(legacy, review)).status == "provisional"


@pytest.mark.parametrize(
    "name",
    [
        "apprc.toml",
        "apprc.user.env",
        "apprc.defaults.env",
        "apprc.workspace.env",
    ],
)
def test_configuration_cannot_be_declared_disposable(name):
    with pytest.raises(rc.InstallationError, match="Invalid disposable"):
        rc.DisposableInstallFile(name, "a" * 64)


def test_stale_resume_keeps_authority_after_resource_initialization(legacy):
    clean_start = inspect_legacy(legacy)
    plan = _plan(legacy, clean_start)
    pending = legacy.begin_operation(plan)
    assert pending.revision is not None
    stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    revision = checkpoint(
        legacy,
        plan.operation_id,
        pending.revision,
        rc.OperationStep.RUNTIME_PREPARED,
    )
    checkpoint(
        legacy,
        plan.operation_id,
        revision,
        rc.OperationStep.RUNTIME_VALIDATED,
        plan.target.runtime,
    )
    context = OperationContext(
        legacy.directory,
        plan.operation_id,
        plan.generation_id,
        plan.target.placement,
    )
    paths = resolve_app_paths(
        legacy.spec,
        rc.ResolveOptions(),
        legacy.environment,
        operation_context=context,
    )
    appdata = ensure_owned_path(legacy.spec, paths, "appdata", context=context)
    generated = appdata / "partial.sqlite"
    generated.write_bytes(b"data written before the process was interrupted")
    (clean_start.container / "unexpected.txt").write_text("new legacy data")
    prior = legacy.inspect()
    resumed = legacy.plan_resume()
    with pytest.raises(CleanStartInventoryChanged) as stale:
        stage_clean_start(clean_start, app_id=legacy.spec.app_id)
    with pytest.raises(
        rc.InstallationError,
        match="prior attempt may have initialized resources",
    ):
        recover_installation_failure(
            legacy,
            resumed,
            prior,
            stale.value,
            resources=capture_resource_snapshot(resumed.target.placement),
            activation_started=False,
        )
    result = legacy.inspect()
    assert result.status == "incomplete"
    assert result.record is not None and result.record.operation is not None
    assert result.record.operation.clean_start == clean_start
    assert (
        generated.read_bytes()
        == b"data written before the process was interrupted"
    )
    assert (
        clean_start.backup / "apprc.toml"
    ).read_bytes() == b"synthetic configuration"
