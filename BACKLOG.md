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
2. [Deferred](#deferred)
   1. [P3 / E1 \[Tooling\] - *macOS installation validation is deferred*](#issue-49)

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
