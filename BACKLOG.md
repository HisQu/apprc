# Backlog

Treat this as the concise organization of issue-backed planned Passes in their current execution order.
See [Contributing](CONTRIBUTING.md#issues-and-backlog) for issue and backlog rules and formats.


<br>

<br>

---

<br>

## Table Of Contents

1. [Backlog](#backlog)
   1. [Table Of Contents](#table-of-contents)
2. [Distribution follow-ups](#distribution-follow-ups)
   1. [P2 / E2 \[Bug risk\] - *Distribution bootstrap prefix defaults to APPRC*](#issue-80)
   2. [P3 / E2 \[Question\] - *Linux setup does not publish the command on PATH*](#issue-81)
   3. [P3 / E3 \[Question\] - *Doctor warns after a non-interactive setup*](#issue-82)
3. [Deferred](#deferred)
   1. [P3 / E1 \[Tooling\] - *macOS installation validation is deferred*](#issue-49)

<br>

---

<br>

# Distribution follow-ups

<a id="issue-80"></a>

## P2 / E2 [Bug risk] - *Distribution bootstrap prefix defaults to APPRC*

- **Problem:** Without an explicit `bootstrap-env-prefix`, setup and the
  installed manager read `APPRC_ROOT` and `APPRC_LAYOUT` while the application
  reads keys derived from its `app_id`.
- **Expected outcome:** One source of truth for the prefix, or a build-time
  error when the spec and the `AppRC` declaration disagree.
- **Issue:** https://github.com/HisQu/apprc/issues/80

<a id="issue-81"></a>

## P3 / E2 [Question] - *Linux setup does not publish the command on PATH*

- **Problem:** Windows setup publishes the command on PATH by default; Linux
  setup needs `--command-directory`, so default installs require the full path.
- **Expected outcome:** Decide whether Linux publishes to the shared user bin
  by default or keeps the opt-in and says so after setup.
- **Issue:** https://github.com/HisQu/apprc/issues/81

<a id="issue-82"></a>

## P3 / E3 [Question] - *Doctor warns after a non-interactive setup*

- **Problem:** A fresh non-interactive install reports a doctor warning for an
  uninitialized user dotenv although no setting is required.
- **Expected outcome:** Doctor, setup and the docs agree on whether this state
  is a warning, a note, or initialized by setup.
- **Issue:** https://github.com/HisQu/apprc/issues/82

<br>

---

<br>

# Deferred

<a id="p2--e1-tooling---windows-and-macos-installation-ci-fails"></a>

<a id="p3--e1-tooling---windows-and-macos-installation-validation-is-deferred"></a>

<a id="issue-49"></a>

## P3 / E1 [Tooling] - *macOS installation validation is deferred*

- **Problem:** Native macOS installation and UI behavior still need validation.
  Earlier Windows findings are historical evidence, and manual Windows
  verification continues separately.
- **Expected outcome:** Run the relevant install, uninstall, permissions, and
  UI checks on macOS and distinguish product failures from test assumptions.
- **Issue:** https://github.com/HisQu/apprc/issues/49
- **Revisit when:** A suitable macOS environment and the artifacts are
  available.

<a id="p3--e3-bug-risk---verify-managed-desktop-shortcuts-on-windows"></a>

The related Windows shortcut investigation remains deferred.

- **Problem:** A native install displayed a path resembling temporary shortcut
  staging.
- **Expected outcome:** Establish whether the path survives and confirm the
  finished shortcut launches the stable command.
- **Issue:** https://github.com/HisQu/apprc/issues/31
- **Revisit when:** A native Windows reproduction can inspect the final
  shortcut and check cleanup.
