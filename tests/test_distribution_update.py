"""Update selection, Git safety, and release verification."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest
from packaging.version import Version

from apprc import AppRC
from apprc.definition.installation import EditableCheckout, OwnedOutput
from apprc.distribution import _release_assets
from apprc.distribution.models import (
    AppCapabilities,
    GitHubReleaseSource,
    NativeBinding,
)
from apprc.distribution.runtime import update
from apprc.distribution.runtime._update_handoff import (
    EditableUpdateRetryError,
    UpdateWork,
)
from apprc.distribution.runtime.installation import require_update_record
from apprc.services.installation import InstallationManager
from apprc.user_files.installation.coordination import (
    installation_lock,
    write_record,
)
from tests.support_installation import installation_record, managed_installation


@pytest.mark.parametrize("valid", [True, False])
@pytest.mark.parametrize("release_tag", [None, "preview/v2.0rc1"])
def test_release_download_uses_one_tag_and_checks_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    valid: bool,
    release_tag: str | None,
) -> None:
    repository = "author/app"
    slug = "preview%2Fv2.0rc1" if release_tag else "v2.0"
    lookup = f"tags/{slug}" if release_tag else "latest"
    base = f"https://github.com/{repository}/releases/download/{slug}"
    setup = "app-setup-linux-x86_64"
    artifact = b"candidate executable"
    digest = hashlib.sha256(artifact if valid else b"different").hexdigest()
    responses = {
        f"https://api.github.com/repos/{repository}/releases/{lookup}": json.dumps(
            {
                "tag_name": release_tag or "v2.0",
                "draft": False,
                "prerelease": release_tag is not None,
            }
        ).encode(),
        f"{base}/{setup}": artifact,
        f"{base}/SHA256SUMS": f"{digest}  {setup}\n".encode(),
    }
    monkeypatch.setattr(
        _release_assets,
        "urlopen",
        lambda request, **_kwargs: BytesIO(responses.pop(request.full_url)),
    )

    def download() -> _release_assets.DownloadedReleaseSetup:
        return _release_assets.download_release_setup(
            GitHubReleaseSource(repository, True),
            app_id="app",
            target="x86_64-unknown-linux-gnu",
            directory=tmp_path,
            environment={},
            selector=release_tag,
        )

    if valid:
        result = download()
        assert result.path.read_bytes() == artifact
        assert result.digest == digest
        assert result.tag == (release_tag or "v2.0")
    else:
        with pytest.raises(ValueError, match="release checksum"):
            download()
    assert responses == {}


@pytest.mark.parametrize(
    ("release_tag", "metadata"),
    [
        ("v2.0rc1", None),
        ("v2.0rc1", {"tag_name": "v2.0rc1", "draft": True, "prerelease": True}),
        (
            "v2.0rc1",
            {"tag_name": "V2.0rc1", "draft": False, "prerelease": True},
        ),
        (
            "v2.0rc1",
            {"tag_name": "v2.0rc1", "draft": False, "prerelease": "yes"},
        ),
        ("v2.0rc1", {"draft": False, "prerelease": True}),
        (None, {"tag_name": "v2.0rc1", "draft": False, "prerelease": True}),
    ],
)
def test_public_release_requires_matching_published_metadata_before_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    release_tag: str | None,
    metadata: dict[str, object] | None,
) -> None:
    requests: list[str] = []

    def open_release(request: Request, **_kwargs: object) -> BytesIO:
        requests.append(request.full_url)
        if metadata is None:
            raise URLError("release not found")
        return BytesIO(json.dumps(metadata).encode())

    monkeypatch.setattr(_release_assets, "urlopen", open_release)
    repository = "author/app"

    with pytest.raises(ValueError, match=repository) as failure:
        _release_assets.download_release_setup(
            GitHubReleaseSource(repository, True),
            app_id="app",
            target="x86_64-unknown-linux-gnu",
            directory=tmp_path,
            environment={},
            selector=release_tag,
        )

    lookup = f"tags/{release_tag}" if release_tag is not None else "latest"
    assert requests == [
        f"https://api.github.com/repos/{repository}/releases/{lookup}"
    ]
    if release_tag is not None:
        assert release_tag in str(failure.value)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("release_tag", ["", " \t", ".", ".."])
def test_release_download_rejects_invalid_selector_before_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_tag: str
) -> None:
    monkeypatch.setattr(
        _release_assets,
        "urlopen",
        lambda *_args, **_kwargs: pytest.fail("unexpected release request"),
    )
    with pytest.raises(ValueError, match="--version requires"):
        _release_assets.download_release_setup(
            GitHubReleaseSource("author/app", True),
            app_id="app",
            target="x86_64-unknown-linux-gnu",
            directory=tmp_path,
            environment={},
            selector=release_tag,
        )


def test_release_download_reports_unencodable_tag_with_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _release_assets,
        "urlopen",
        lambda *_args, **_kwargs: pytest.fail("unexpected release request"),
    )
    tag = "invalid-\udcff"
    with pytest.raises(ValueError, match="author/app") as failure:
        _release_assets.download_release_setup(
            GitHubReleaseSource("author/app", True),
            app_id="app",
            target="x86_64-unknown-linux-gnu",
            directory=tmp_path,
            environment={},
            selector=tag,
        )
    assert repr(tag) in str(failure.value)


@pytest.mark.parametrize(
    ("release_tag", "outcome"),
    [
        (None, "published"),
        ("-v2.0rc1", "published"),
        ("preview/v2.0rc1", "published"),
        ("-v2.0rc1", "draft"),
        ("-v2.0rc1", "missing"),
        ("-v2.0rc1", "forbidden"),
        ("-v2.0rc1", "missing-setup"),
        ("-v2.0rc1", "missing-manifest"),
    ],
)
def test_private_release_download_uses_exact_tag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    release_tag: str | None,
    outcome: str,
) -> None:
    repository = "author/private-app"
    tag = release_tag or "v2.0"
    environment = {"PATH": "fixture"}
    setup = tmp_path / "app-setup-windows-x86_64.exe"
    manifest = tmp_path / "SHA256SUMS"
    artifact = b"candidate executable"
    digest = hashlib.sha256(artifact).hexdigest()
    calls: list[list[str]] = []
    monkeypatch.setattr(
        _release_assets.shutil, "which", lambda *_a, **_kw: "gh"
    )

    def run(
        args: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        assert kwargs["env"] == environment
        if args[1] == "api":
            status = {"missing": 404, "forbidden": 403}.get(outcome, 200)
            body = json.dumps(
                {
                    "tag_name": tag,
                    "draft": outcome == "draft",
                    "prerelease": True,
                }
            ).encode()
            return subprocess.CompletedProcess(
                args,
                int(status != 200),
                stdout=f"HTTP/2.0 {status}\r\n\r\n".encode() + body,
            )
        if args[2] == "view":
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps(
                    {
                        "tagName": tag,
                        "isDraft": outcome == "draft",
                        "isPrerelease": release_tag is not None,
                    }
                ).encode(),
            )
        if outcome != "missing-setup":
            setup.write_bytes(artifact)
        if outcome != "missing-manifest":
            manifest.write_text(f"{digest}  {setup.name}\n", encoding="ascii")
        return subprocess.CompletedProcess(args, 0, stdout=b"")

    monkeypatch.setattr(_release_assets.subprocess, "run", run)

    def download() -> _release_assets.DownloadedReleaseSetup:
        return _release_assets.download_release_setup(
            GitHubReleaseSource(repository, False),
            app_id="app",
            target="x86_64-pc-windows-msvc",
            directory=tmp_path,
            environment=environment,
            selector=release_tag,
        )

    expected_calls = [
        [
            "gh",
            "release",
            "view",
            "--repo",
            f"github.com/{repository}",
            "--json",
            "tagName,isDraft,isPrerelease",
        ]
        if release_tag is None
        else [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--include",
            f"repos/{repository}/releases/tags/{tag.replace('/', '%2F')}",
        ]
    ]
    if outcome not in {"draft", "missing", "forbidden"}:
        expected_calls.append(
            [
                "gh",
                "release",
                "download",
                "--repo",
                f"github.com/{repository}",
                "--pattern",
                setup.name,
                "--pattern",
                manifest.name,
                "--dir",
                str(tmp_path),
                "--",
                tag,
            ]
        )
    if outcome == "published":
        assert download() == (setup, digest, tag, None, None)
        assert setup.read_bytes() == artifact
    else:
        with pytest.raises(ValueError, match=repository) as failure:
            download()
        assert tag in str(failure.value)
        if outcome in {"missing", "forbidden"}:
            assert "gh auth status" in str(failure.value)
        if outcome in {"draft", "missing", "forbidden"}:
            assert not list(tmp_path.iterdir())
        else:
            assert setup.name in str(failure.value)
            assert manifest.name in str(failure.value)
    assert calls == expected_calls


@pytest.mark.parametrize(
    ("requested", "published_tags", "winner", "expected", "lookup_status"),
    [
        (
            "2.0.0rc1",
            ("v2.0.0rc1", "v2.0.0-rc.1"),
            "v2.0.0rc1",
            "2.0.0rc1",
            404,
        ),
        ("v2.0.0rc1", ("v2.0.0-rc.1",), "v2.0.0-rc.1", "2.0.0rc1", 404),
        ("2.0.0-rc.1", ("2.0.0-rc.1",), "2.0.0-rc.1", "", 404),
        (
            "v2.0.0-rc.1",
            ("v2.0.0rc1", "v2.0.0-rc.1"),
            "v2.0.0-rc.1",
            "",
            404,
        ),
        ("v2.0.0-rc.1", ("2.0.0rc1",), "2.0.0rc1", "2.0.0rc1", 404),
        ("2.0.0.301", ("v2.0.0rc1",), "v2.0.0rc1", "2.0.0rc1", 404),
        ("v2.0.0.400", ("v2.0",), "v2.0", "2.0.0", 404),
        ("2.0.0.301", ("v2.0.0.301",), "v2.0.0.301", "2.0.0.301", 404),
        (
            "2.0.0.301",
            ("v2.0.0rc1", "v2.0.0.301"),
            None,
            "matches releases",
            404,
        ),
        (
            "v2.0.0.301",
            ("v2.0.0rc1", "v2.0.0.301"),
            "v2.0.0.301",
            "",
            404,
        ),
        ("2.0.0", (), None, "No published release", 404),
        ("2.0.0", ("v2.0.0",), None, "at tag", 403),
    ],
)
@pytest.mark.parametrize("public", [True, False])
def test_release_version_resolves_before_downloading_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    requested: str,
    published_tags: tuple[str, ...],
    winner: str | None,
    expected: str,
    lookup_status: int,
    public: bool,
) -> None:
    setup_name = "app-setup-linux-x86_64"
    digest = hashlib.sha256(b"setup").hexdigest()
    assets = {
        setup_name: b"setup",
        "SHA256SUMS": f"{digest}  {setup_name}\n".encode(),
    }
    downloaded: list[str] = []
    looked_up: list[str] = []

    def metadata(tag: str) -> bytes:
        return json.dumps(
            {
                "tag_name": tag,
                "draft": False,
                "prerelease": "-" in tag or "rc" in tag,
            }
        ).encode()

    def open_release(request: Request, **_kwargs: object) -> BytesIO:
        if "/releases/tags/" in request.full_url:
            tag = request.full_url.rsplit("/", 1)[-1]
            looked_up.append(tag)
            if tag not in published_tags:
                raise HTTPError(
                    request.full_url,
                    lookup_status,
                    "unavailable",
                    Message(),
                    None,
                )
            return BytesIO(metadata(tag))
        _, tag, asset = request.full_url.rsplit("/", 2)
        downloaded.append(tag)
        return BytesIO(assets[asset])

    def run(
        arguments: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        tag = arguments[-1].rsplit("/", 1)[-1]
        if arguments[1] == "api":
            looked_up.append(tag)
            if tag not in published_tags:
                return subprocess.CompletedProcess(
                    arguments,
                    1,
                    stdout=f"HTTP/2.0 {lookup_status}\n\n{{}}".encode(),
                )
            return subprocess.CompletedProcess(
                arguments, 0, stdout=b"HTTP/2.0 200 OK\n\n" + metadata(tag)
            )
        assert arguments[1:3] == ["release", "download"]
        downloaded.append(tag)
        for name, contents in assets.items():
            (tmp_path / name).write_bytes(contents)
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(_release_assets, "urlopen", open_release)
    monkeypatch.setattr(
        _release_assets.shutil, "which", lambda *_a, **_kw: "gh"
    )
    monkeypatch.setattr(_release_assets.subprocess, "run", run)

    def download() -> _release_assets.DownloadedReleaseSetup:
        return _release_assets.download_release_setup(
            GitHubReleaseSource("author/app", public),
            app_id="app",
            target="x86_64-unknown-linux-gnu",
            directory=tmp_path,
            environment={},
            selector=requested,
        )

    if winner is None:
        with pytest.raises(ValueError, match=expected) as failure:
            download()
        if lookup_status == 403:
            assert looked_up == [requested]
        elif published_tags:
            assert all(tag in str(failure.value) for tag in published_tags)
            assert "exact tags to --version" in str(failure.value)
        assert not downloaded
    else:
        selected = download()
        assert selected.tag == winner
        assert selected.version == (Version(expected) if expected else None)
        assert selected.windows_version == {
            ("2.0.0.301", "v2.0.0rc1"): (2, 0, 0, 301),
            ("v2.0.0.400", "v2.0"): (2, 0, 0, 400),
        }.get((requested, winner))
        assert selected.path.read_bytes() == b"setup"
        assert downloaded and set(downloaded) == {winner}
        if winner == requested:
            assert looked_up == [winner]
    assert looked_up[0] == requested
    assert len(looked_up) == len(set(looked_up))


@pytest.mark.parametrize("public", [True, False])
@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        ("valid", "v2.0.0rc2"),
        ("next-target", "v2.1.0b1"),
        ("empty", None),
        ("invalid", None),
        ("unavailable", None),
    ],
)
def test_preview_release_selection_follows_published_versions(
    monkeypatch: pytest.MonkeyPatch,
    public: bool,
    outcome: str,
    expected: str | None,
) -> None:
    def release(
        tag: str, *, draft: bool = False, prerelease: bool = True
    ) -> dict[str, object]:
        return {"tag_name": tag, "draft": draft, "prerelease": prerelease}

    pages: list[list[dict[str, object]]] = [
        [
            release("v19.0.0", prerelease=False),
            release("v12.0.0rc1", draft=True),
            release("v11.0.0b1", prerelease=False),
            release("v10.0.0a9"),
            release("v9.0.0-rc.1"),
            release("v2.0.0b10"),
        ],
        [release("v2.0.0rc2"), release("v2.0.0b2"), release("v2.0.0rc1")],
    ]
    if outcome == "next-target":
        pages[0].append(release("v2.1.0b1"))
    elif outcome == "empty":
        pages = [[]]
    elif outcome == "invalid":
        pages[1].append({"tag_name": "v5.0.0rc1", "draft": "false"})

    class Response(BytesIO):
        def __init__(self, data: bytes, *, has_next: bool) -> None:
            super().__init__(data)
            self.headers = Message()
            if has_next:
                self.headers["Link"] = (
                    '<https://api.github.com/repos/author/app/releases?page=2>; rel="next", '
                    '<https://api.github.com/repos/author/app/releases?page=2>; rel="last"'
                )

    requested: list[str] = []

    def open_page(request: Request, *, timeout: int) -> Response:
        requested.append(request.full_url)
        page = len(requested)
        if outcome == "unavailable" and page == 2:
            raise URLError("unavailable")
        return Response(
            json.dumps(pages[page - 1]).encode(), has_next=page < len(pages)
        )

    def run(
        args: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert args == [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--paginate",
            "--slurp",
            "repos/author/app/releases?per_page=100",
        ]
        if outcome == "unavailable":
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(
            args, 0, stdout=json.dumps(pages).encode()
        )

    monkeypatch.setattr(_release_assets, "urlopen", open_page)
    monkeypatch.setattr(
        _release_assets.shutil, "which", lambda *_a, **_kw: "gh"
    )
    monkeypatch.setattr(_release_assets.subprocess, "run", run)
    source = GitHubReleaseSource("author/app", public)

    if outcome in {"invalid", "unavailable"}:
        with pytest.raises(ValueError, match="Could not list Preview releases"):
            _release_assets.select_preview_release(source, {})
    else:
        result = _release_assets.select_preview_release(source, {})
        assert result == (
            None if expected is None else (expected, Version(expected))
        )
    if public:
        assert requested == [
            f"https://api.github.com/repos/author/app/releases?per_page=100&page={page}"
            for page in range(1, len(pages) + 1)
        ]


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize(
    (
        "version",
        "changed",
        "release_selector",
        "resolved",
        "error",
    ),
    [
        ("1.0", False, None, None, ""),
        ("1.0", True, None, None, "bump the version"),
        ("0.9", False, None, None, "older than installed"),
        ("2.0", True, None, None, ""),
        ("0.9rc1", False, "older/v0.9rc1", None, "older than installed"),
        ("0.9", False, "v0.9", None, "older than installed"),
        ("2.0", True, "v2.0", None, ""),
        ("2.0rc1", True, "preview/v2.0rc1", None, ""),
        ("2.0.0rc1", True, "2.0.0.301", "2.0.0rc1", ""),
        (
            "2.0.0.0rc1",
            True,
            "2.0.0.301",
            "2.0.0rc1",
            "expected 2.0.0rc1",
        ),
        ("2.0.0rc2", True, "2.0.0rc1", "2.0.0rc1", "expected 2.0.0rc1"),
        ("0.9rc1", False, "0.9rc1", "0.9rc1", "older than installed"),
    ],
)
def test_managed_update_compares_verified_binding_to_active_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    changed: bool,
    release_selector: str | None,
    resolved: str | None,
    error: str,
    preview: bool,
) -> None:
    directory, runtime = managed_installation(tmp_path)
    manager = InstallationManager(
        AppRC(app_id="handoff-app").schema, directory=directory
    )
    record = manager.inspect().require_usable()
    assert record is not None
    binding = NativeBinding(
        record.identity,
        record.command_name,
        "App",
        "1.0",
        runtime.source,
        runtime.selection,
        AppCapabilities(),
        record.placement.layout,
        "TEST",
        release_source=GitHubReleaseSource("author/app", True),
    )
    candidate = replace(
        binding,
        version=version,
        source=replace(runtime.source, commit="a" * 40)
        if changed
        else runtime.source,
    )
    regular = replace(
        candidate, identity=replace(candidate.identity, app_id="regular-app")
    )
    if (
        preview
        and release_selector is not None
        and error == "older than installed"
    ):
        error = ""
    setup = tmp_path / "setup"
    setup.touch()
    selections: list[str | None] = []
    tag = (
        release_selector
        if release_selector is not None and resolved is None
        else f"v{resolved or version}"
    )

    def download(
        *_args: object,
        selector: str | None = None,
        **_kwargs: object,
    ) -> _release_assets.DownloadedReleaseSetup:
        selections.append(selector)
        return _release_assets.DownloadedReleaseSetup(
            setup,
            "digest",
            tag,
            Version(resolved) if resolved else None,
            (2, 0, 0, 301) if selector == "2.0.0.301" else None,
        )

    monkeypatch.setattr(update, "download_release_setup", download)
    monkeypatch.setattr(
        update,
        "_inspect_native_products",
        lambda *_args, **_kwargs: (
            (regular, candidate) if preview else (candidate, None)
        ),
    )
    monkeypatch.setattr(update.platform, "machine", lambda: "x86_64")
    confirmed: list[str] = []
    applied: list[UpdateWork] = []
    monkeypatch.setattr(
        update, "run_update", lambda work, _env: applied.append(work) or 0
    )
    monkeypatch.setattr(
        update,
        "_hand_off_windows",
        lambda _stage, work, *_args: applied.append(work),
    )

    def perform() -> int:
        return update.update_application(
            manager,
            binding=binding,
            regular_app_id=regular.identity.app_id
            if preview
            else record.identity.app_id,
            maintenance_group="app",
            confirm=confirmed.append,
            release_selector=release_selector,
            confirm_downgrade=confirmed.append if preview else None,
        )

    if error:
        with pytest.raises(ValueError, match=error):
            perform()
    else:
        assert perform() == 0
    assert selections == [release_selector]
    assert bool(confirmed) is (not error and version != runtime.version)
    assert bool(applied) == bool(confirmed)
    if confirmed:
        assert f"from {runtime.version} to {version}" in confirmed[0]
        if release_selector is not None:
            assert tag in confirmed[0]
        if Version(version) < Version("1.0"):
            assert confirmed[0].startswith("Downgrade ")
            assert "existing Preview data" in confirmed[0]
    if applied:
        assert ("--preview" in applied[0]["command"]) is preview
        assert "--apprc-update-revision" in applied[0]["command"]
        assert applied[0]["command"][0] == str(setup)


def _git(cwd: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *arguments],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


@pytest.mark.skipif(
    sys.platform != "linux", reason="Isolates a POSIX editable subprocess flow"
)
@pytest.mark.parametrize(
    "outcome",
    [
        "success",
        "shared",
        "shared-registration",
        "dirty",
        "ignored",
        "diverged",
        "prepare",
        "prepare-current",
        "prepare-failure",
        "prepare-invalid",
        "prepare-declined",
        "sync",
        "registration",
        "tag",
        "version",
    ],
)
def test_editable_update_uses_saved_checkout_and_reports_partial_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "-q", "-b", "main")
    for key, value in (
        ("user.name", "Update Test"),
        ("user.email", "test@example.invalid"),
    ):
        _git(upstream, "config", key, value)
    # > An editable project can be a subdirectory of the Git checkout.
    prepares_assets = outcome.startswith("prepare")
    project_path = Path("nested project") if prepares_assets else Path(".")
    project = upstream / project_path
    project.mkdir(exist_ok=True)
    metadata = project / "pyproject.toml"
    metadata.write_text(
        '[project]\nname = "coordination-fixture"\nversion = "1.0"\n'
    )
    (upstream / ".gitignore").write_text(".venv/\nasset.txt\n")
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-qm", "base")
    clone = tmp_path / "checkout's project"
    _git(tmp_path, "clone", "-q", str(upstream), str(clone))
    checkout = clone / project_path
    start = _git(checkout, "rev-parse", "HEAD")
    metadata.write_text(metadata.read_text().replace("1.0", "2.0"))
    prepare = [sys.executable, "prepare.py", "fresh runtime asset"]
    asset = checkout / "asset.txt"
    if prepares_assets:
        declaration = json.dumps(
            "python prepare.py" if outcome == "prepare-invalid" else prepare
        )
        metadata.write_text(
            f"{metadata.read_text()}\n[tool.apprc.editable-update]\nprepare = {declaration}\n"
        )
        script = project / "prepare.py"
        script.write_text(
            "import os, sys\n"
            "from pathlib import Path\n"
            "environment = Path(os.environ['UV_PROJECT_ENVIRONMENT'])\n"
            "if (environment / 'build-blocked').exists():\n"
            "    sys.exit(17)\n"
            "Path('asset.txt').write_text(sys.argv[1])\n"
        )
        _git(upstream, "add", str(script))
        asset.write_text("stale asset")
    if outcome == "ignored":
        (checkout / ".git" / "info" / "exclude").write_text("local.env\n")
        (checkout / "local.env").write_text("local configuration")
        (upstream / "local.env").write_text("upstream configuration")
        _git(upstream, "add", "local.env")
    _git(upstream, "commit", "-qam", "version bump")
    end = _git(upstream, "rev-parse", "HEAD")
    if outcome == "prepare-current":
        _git(checkout, "pull", "--ff-only")
    if outcome == "dirty":
        (checkout / "local").touch()
    elif outcome == "diverged":
        _git(
            checkout,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "local",
        )
        start = _git(checkout, "rev-parse", "HEAD")

    prefix = checkout / ".venv"
    prefix.mkdir()
    build_blocker = prefix / "build-blocked"
    if outcome == "prepare-failure":
        build_blocker.touch()
    command_dir = tmp_path / "global command's bin"
    command_dir.mkdir()
    base = installation_record()
    shared = outcome.startswith("shared")
    peer_command = "coordination-preview"
    peer = peer_command if shared else None
    record = replace(
        base,
        status="ready",
        active_runtime=EditableCheckout(checkout, prefix, sibling_app_id=peer),
        owned_outputs=(
            OwnedOutput(
                "command", str(command_dir / base.command_name), "0" * 64
            ),
        ),
    )
    manager = InstallationManager(
        AppRC(app_id=record.identity.app_id).schema,
        directory=(
            tmp_path / base.identity.app_id / "installation"
            if shared
            else tmp_path / "installation"
        ),
        environment={
            **os.environ,
            "GIT_WORK_TREE": str(upstream),
            "UV_PROJECT_ENVIRONMENT": str(tmp_path / "other"),
            "UV_ALL_EXTRAS": "true",
        },
    )
    with installation_lock(manager.directory):
        write_record(manager.directory, record, expected_revision=None)

    if shared:
        peer_directory = tmp_path / peer_command / "installation"
        peer_record = replace(
            installation_record(),
            status="ready",
            command_name=peer_command,
            identity=replace(
                record.identity, app_id=peer_command, commands=(peer_command,)
            ),
            active_runtime=EditableCheckout(
                checkout, prefix, sibling_app_id=record.identity.app_id
            ),
            owned_outputs=(
                OwnedOutput(
                    "command", str(command_dir / peer_command), "0" * 64
                ),
            ),
        )
        with installation_lock(peer_directory):
            write_record(peer_directory, peer_record, expected_revision=None)
    original = cast(
        Callable[..., subprocess.CompletedProcess[str]], subprocess.run
    )
    calls: list[tuple[list[str], dict[str, object]]] = []
    fail_registration = outcome == "registration"

    def run(arguments: Sequence[str], **kwargs: object):
        command = list(arguments)
        if outcome in {"tag", "version"}:
            pytest.fail(f"editable release selection launched {command[0]}")
        if command[0] == str(prefix / "bin" / "python"):
            return subprocess.CompletedProcess(command, 0)
        if prepares_assets and command == prepare:
            assert confirmed
            assert _git(checkout, "rev-parse", "HEAD") == end
            calls.append((command, kwargs))
            return original(arguments, **kwargs)
        if command[0] in {
            sys.executable,
            str(prefix / "bin" / record.command_name),
            str(prefix / "bin" / peer_command),
        }:
            if prepares_assets:
                assert asset.read_text() == prepare[-1]
            calls.append((command, kwargs))
            code = (
                1
                if (
                    command[0] == sys.executable
                    and outcome == "sync"
                    or command[0] != sys.executable
                    and fail_registration
                    or command[0] == str(prefix / "bin" / peer_command)
                    and outcome == "shared-registration"
                )
                else 0
            )
            if code and kwargs.get("check"):
                raise subprocess.CalledProcessError(code, command)
            return subprocess.CompletedProcess(command, code)
        return original(arguments, **kwargs)

    monkeypatch.setattr(
        update,
        "_tool",
        lambda name, _env: (
            sys.executable if name == "uv" else shutil.which(name)
        ),
    )
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.chdir(tmp_path)
    confirmed: list[str] = []

    def confirm(message: str) -> None:
        confirmed.append(message)
        if outcome == "prepare-declined":
            raise InterruptedError("update declined")

    def perform() -> int:
        return update.update_application(
            manager,
            binding=None,
            regular_app_id=None,
            maintenance_group="app",
            confirm=confirm,
            release_selector={"tag": "v2.0", "version": "2.0"}.get(outcome),
        )

    if outcome in {"tag", "version"}:
        with pytest.raises(
            ValueError, match="--version requires a managed"
        ) as failure:
            perform()
        assert "upstream branch" in str(failure.value)
        assert not confirmed
        return

    if outcome == "ignored":
        with pytest.raises(subprocess.CalledProcessError):
            perform()
        assert confirmed and not calls
        assert _git(checkout, "rev-parse", "HEAD") == start
        assert (checkout / "local.env").read_text() == "local configuration"
        return

    if outcome in {"prepare-declined", "prepare-invalid"}:
        if outcome == "prepare-declined":
            with pytest.raises(InterruptedError, match="update declined"):
                perform()
            assert json.dumps(prepare) in confirmed[0]
        else:
            with pytest.raises(ValueError, match=r"editable-update\.prepare"):
                perform()
            assert not confirmed
        assert not calls
        assert _git(checkout, "rev-parse", "HEAD") == start
        assert asset.read_text() == "stale asset"
        return

    if outcome == "prepare-failure":
        with pytest.raises(
            EditableUpdateRetryError,
            match="Application asset preparation failed",
        ) as failure:
            perform()
        assert "run the update again" in str(failure.value)
        assert "17" in str(failure.value)
        assert [command for command, _ in calls] == [prepare]
        assert _git(checkout, "rev-parse", "HEAD") == end
        assert asset.read_text() == "stale asset"
        build_blocker.unlink()
        calls.clear()
        confirmed.clear()

    if outcome in {"dirty", "diverged", "sync"}:
        expected = {
            "dirty": "dirty",
            "diverged": "fast-forward",
            "sync": "Dependency sync failed",
        }[outcome]
        error_type = (
            EditableUpdateRetryError if outcome == "sync" else ValueError
        )
        with pytest.raises(error_type, match=expected) as failure:
            perform()
        if outcome == "sync":
            assert shlex.split(str(failure.value).splitlines()[-1]) == [
                f"UV_PROJECT_ENVIRONMENT={prefix}",
                sys.executable,
                "sync",
                "--locked",
            ]
    else:
        assert perform() == int(
            outcome in {"registration", "shared-registration"}
        )

    if outcome in {"dirty", "diverged"}:
        assert not calls and not confirmed
        assert _git(checkout, "rev-parse", "HEAD") == start
    else:
        assert confirmed
        assert _git(checkout, "rev-parse", "HEAD") == end
        if prepares_assets:
            assert "Prepare application assets" in confirmed[0]
            assert json.dumps(prepare) in confirmed[0]
            if outcome != "prepare":
                assert "checkout is current" in confirmed[0]
            prep_command, prep_options = calls.pop(0)
            assert prep_command == prepare
            assert prep_options["cwd"] == checkout
        else:
            assert "Prepare application assets" not in confirmed[0]
        assert calls[0][0] == [sys.executable, "sync", "--locked"]
        assert calls[0][1]["cwd"] == checkout
        assert isinstance(env := calls[0][1]["env"], dict)
        assert env["UV_PROJECT_ENVIRONMENT"] == str(prefix)
        assert "UV_ALL_EXTRAS" not in env and "GIT_WORK_TREE" not in env
        count = 3 if shared else 1 if outcome == "sync" else 2
        assert len(calls) == count
        if count == 2:
            assert str(command_dir) in calls[1][0]
        if shared:
            assert peer_command in confirmed[0]
            assert [Path(command[0]).name for command, _ in calls[1:]] == [
                record.command_name,
                peer_command,
            ]
            assert all(
                command[-2:] == ["--apprc-update-head", end]
                for command, _ in calls[1:]
            )
            if outcome == "shared-registration":
                recovery = capsys.readouterr().err
                assert f"{peer_command} registration needs retrying" in recovery
                assert (
                    f"{record.command_name} registration needs retrying"
                    not in recovery
                )
        if outcome == "registration":
            recovery = capsys.readouterr().err.splitlines()
            assert any("retry registration" in line for line in recovery[:-1])
            assert shlex.split(recovery[-1]) == calls[1][0][:-6]
            fail_registration = False
            calls.clear()
            confirmed.clear()
            assert perform() == 0
            assert _git(checkout, "rev-parse", "HEAD") == end
            assert confirmed
            assert calls[-1][0][0] == str(prefix / "bin" / record.command_name)
            assert "--apprc-update-revision" in calls[-1][0]


def test_expected_update_rejects_a_stale_record(tmp_path: Path) -> None:
    directory, _ = managed_installation(tmp_path)
    manager = InstallationManager(
        AppRC(app_id="handoff-app").schema, directory=directory
    )
    inspection = manager.inspect()
    record = inspection.require_usable()
    assert record is not None and inspection.revision is not None
    with pytest.raises(ValueError, match="installation changed"):
        require_update_record(inspection, (record.generation_id, "0" * 64))

    with pytest.raises(ValueError, match="installation changed"):
        update.update_application(
            manager,
            binding=None,
            regular_app_id=None,
            maintenance_group="app",
            confirm=lambda _: pytest.fail("A stale target must not prompt."),
            expected_target=(record.generation_id, "0" * 64),
        )


@pytest.mark.parametrize("acknowledge", [False, True])
def test_handoff_opens_all_waiters_before_applying_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    acknowledge: bool,
) -> None:
    from io import StringIO

    from apprc.distribution.runtime import _update_handoff

    stage = tmp_path / "handoff"
    stage.mkdir()
    plan = stage / "update.json"
    plan.write_text(
        json.dumps(
            {"processes": [[10, "launcher"], [20, "native"]], "work": {}}
        )
    )
    events: list[str] = []

    def open_waiter(_pid: int, token: str) -> str:
        events.append(f"open {token}")
        return token

    monkeypatch.setattr(_update_handoff, "_open_process_waiter", open_waiter)
    monkeypatch.setattr(
        _update_handoff,
        "_wait_open_process",
        lambda token: events.append(f"wait {token}"),
    )
    monkeypatch.setattr(
        _update_handoff,
        "run_update",
        lambda *_args, **_kwargs: events.append("apply") or 0,
    )
    monkeypatch.setattr(sys, "stdin", StringIO("EXIT\n" if acknowledge else ""))
    monkeypatch.setattr(sys, "stdout", StringIO())
    assert _update_handoff._main(plan) == int(not acknowledge)
    after_ready = (
        ["wait launcher", "wait native", "apply"] if acknowledge else []
    )
    assert events == ["open launcher", "open native", *after_ready]
    assert not stage.exists()
