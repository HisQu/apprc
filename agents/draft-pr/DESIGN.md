# Design: cold-start friction fixes

## Goal

Let a coding agent with no prior AppRC knowledge take a uv application from
source to an installed, updatable and removable native setup using only the
AppRC documentation, and remove the runtime defects that the cold-start test
exposed.

## Evidence

A cold-start test on 2026-12-10 gave a fresh agent the `v0.40.0rc1` release
wheels, a checkout of that tag, and a small Gradio app that read its settings
from environment variables. The agent ran in a disposable Linux container.
It completed settings, CLI mounting, a Linux setup build, installation, update
and uninstall in about 65 tool calls. The setup build took 22 of those calls
and needed five source reads.

| Finding | Root cause |
| --- | --- |
| No copyable distribution backend | Guides describe composing builders but never show a complete `<app>_distr` module; How-To refers to a `just make-artifacts` recipe that a new app does not have. |
| Undocumented `[tool.apprc.distribution]` keys | `read_distribution_spec()` and most accepted keys are absent from References; an unknown key fails with `Unknown tool.apprc.distribution setting.` without naming it. |
| Hidden build prerequisites | The `apprc-core[distribution]` extra appears only in the changelog; `build_native_distribution` needs an absolute `uv` path and a nonexistent workspace. |
| Server survives stopping the installed command | `_forward` in `src/apprc/distribution/runtime/_manager.py` starts the runtime with `subprocess.Popen` and does not relay SIGTERM or SIGHUP, so the child is orphaned. |
| Setup `--help` omits setup options | `_manager.main` prints setup options only when a Preview is declared. |
| Misleading `config set` errors | Every failure uses `param_hint="--scope / KEY"`; the unavailable-scope message does not name `config setup`. |
| Real uninstall looks like the dry run | Removal runs in a handoff process after the command exits; on POSIX the command prints only the preview tree. |

## Decisions

- Add one distributable example application under `examples/` instead of
  reshaping the existing capability examples. It is the copyable backend the
  guides link to and the fixture for later lifecycle automation.
- Keep the disposable container out of the repository. Hosted CI runners
  supply fresh machines for lifecycle checks (Pass 2).
- Keep cold-start agent tests as a per-release-candidate procedure, not CI.
- Out of scope, filed as separate issues: Linux default command publication,
  the doctor warning after non-interactive setup, and the
  `bootstrap-env-prefix` default mismatch.
