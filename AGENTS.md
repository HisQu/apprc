# Repository conventions

## Repo routing
- Warn me if the paths below appear outdated.
- Read [CONTRIBUTING.md](CONTRIBUTING.md) before repository work and follow its links to the relevant [Development](docs/Development.md) procedures.
- GitHub Issues keep durable work and its details, `BACKLOG.md` orders planned Passes, `agents/draft-pr/TODO.md` holds the active Pass's checklist, and `CHANGELOG.md` records notable delivered changes. `CONTRIBUTING.md` owns the shared rules for maintaining these records.
- Use the installed Modes guide for Goal, Design, Plan, and Task records.
- Reuse existing helpers and utilities before adding new helper functions.
- Before changing CLI composition, facades, or help, follow [lightweight CLI startup](docs/Development.md#lightweight-cli-startup). Check transitive parent-package imports; declarations must not load editors, prompt engines, or host business implementations. Verify with a fresh-process help test before publishing.
- For an app that opts into a no-argument launch, follow the [application-owned default action](docs/Development.md#choose-a-default-action-for-an-installed-command) convention.
- For editable installation paths, follow the [checkout registration contract](docs/How-To-User-Guides.md#install-from-a-checkout). Distinguish filesystem identity from path spelling, preserve Windows UNC authorities, retain ownership/link safeguards, and include expected/actual paths in errors. Add guidance once at the CLI boundary.
- For legacy native Linux entries that block a first installation, follow the
  [clean-start installer policy](docs/Development.md#clean-start-installer-policy)
  for inventory, consent, backup, and recovery.
- For installation failure recovery, reuse recorded publication before-images, revision-checked authority transitions, and existing runtime/resource locks. Capture state before mutation, restore authority last, and distinguish a committed activation from cleanup failure. Application callbacks own database compatibility and external effects; installer rollback must not claim to undo them.
- Check these modules first:
  - `apprc.utils`
- If a helper is broadly reusable, place it in the appropriate shared module.
- Read `BACKLOG.md` and linked issues before starting, assess related work, and follow the current execution order while allowing independent Tasks within an authorized Pass to continue.
- Follow the shared [Pass workflow](CONTRIBUTING.md#pass-workflow) for preparation, the draft PR, and delivery.

## Project rules
- Keep install wizard prompts, completion text, verification commands, and next steps current whenever CLI commands, configuration, or installation behavior changes. Verify suggested commands against the mounted CLI; AppRC owns shared wizard/help text, and the host app owns its supplied next step. Follow the developer policy in [Development](docs/Development.md#lightweight-cli-startup).
- Do not duplicate helpers or re-implement existing utilities without checking first.
- Import `apprc`-owned utility helpers through the facade: `import apprc.utils as ut`.
- Follow the shared [terminal output and color policy](docs/Development.md#terminal-output-and-color)
  for progress, status, paths, and completion messages.
- AppRC production code must use stdlib `logging`; semantic logging helpers
  live outside this repository.
- For facade `__init__.py` files, prefer clean batch re-export imports plus file-level `# ruff: noqa: F401`; do not use redundant `symbol as symbol` aliases solely to satisfy Ruff.
- Update `README.md` and docs when a change affects usage,
  setup, CLI behavior, public APIs, environment variables, user-visible
  workflows, or release-relevant behavior. Follow the changelog rules in
  [CONTRIBUTING.md](CONTRIBUTING.md#changelog) for notable delivered changes.
- Add minimal `__main__` demo code only when it improves discoverability or manual testing.
- If a test needs a lighter setup, add or reuse a dedicated test helper instead of widening production code to `Any`.
- If a boundary is truly dynamic, model that boundary explicitly; do not probe strict domain objects defensively.
- Update `BACKLOG.md` when you find a new issue that is real, actionable, and out of scope for the current change. Do not modify it when there is nothing useful to add.

## Blocking user-input policy

- When invoking `request_user_input`, never set or pass `autoResolutionMs`.
- Treat every question as blocking and wait indefinitely for my explicit response.
- Never infer, choose, submit, or continue based on a presumed answer.
- If my answer is required, do not continue until I explicitly provide it.

## Documentation
- Read and follow [Documentation rules](docs/README.md#documentation-rules) before editing documentation.
- Keep component names and document labels fixed; use inline links to exact explanations, guides, references, and examples.

## Verification

- Manual native Windows validation continues. macOS validation is deferred.
  See [native verification](docs/Development.md#verify-on-windows).
- Review the diff for duplicate helpers, naming drift, unnecessary abstractions, and regressions.
- Run the project’s relevant lint, type-check, and test commands before considering the task done.
