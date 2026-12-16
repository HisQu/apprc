# Contributing to AppRC

## Table of Contents

1. [Contributing to AppRC](#contributing-to-apprc)
   1. [Table of Contents](#table-of-contents)
2. [Quick start](#quick-start)
3. [Pass workflow](#pass-workflow)
4. [Issues and backlog](#issues-and-backlog)
5. [Changelog](#changelog)

## Quick start

1. Read [AGENTS.md](AGENTS.md) and this guide before repository work.
2. Follow [Development](docs/Development.md) for environment setup and the
   technical procedure relevant to your change.
3. Check [GitHub Issues](https://github.com/HisQu/apprc/issues) and
   [BACKLOG.md](BACKLOG.md) for related work. Update the records connected to
   your contribution and link resolving or partial work from its pull request.

## Pass workflow

Follow the installed `agent-workflow` skill for Pass-Preparation, review, and
delivery. Use `agents/draft-pr/` for the working Goal, Design, Plan, and Tasks.
Commit an initial Design snapshot when opening the draft PR and publish the
managed documents and Pass report through the PR. Keep working `GOAL.md`,
`PLAN.md`, and `TODO.md` out of routine staging. The Goal records the
objective and stopping conditions. The approved Plan records implementation
scope. Remove tracked preparation documents
before final review and verification. Use `agents/tmp/` for disposable work.

## Issues and backlog

### Issue authoring

Read the target repository's [Work item form](.github/ISSUE_TEMPLATE/work-item.yml) before
publishing. For CLI, API, and BugHunter submissions, use its field labels as
Markdown headings in order. Supply concrete evidence and preserve useful
technical details and prior decisions below the required fields.

```markdown
### Problem

[What happens today, under what circumstances, and why does it matter?]

### Expected outcome

[What observable behavior, result, or decision would resolve this issue?]

### Evidence

[Give a concrete example, reproduction, observation, or source link.]
```

Fold Context into Problem and Observed while into Evidence. Keep Area and
Suggested next step where useful. Use **Blocked on** for the specific change
and link that block delivery. Use **Revisit when** for a deferred item's
observable trigger.

### Dependency triage

Use `Deferred` for repository-owned work deliberately postponed. Use
`waiting-on-upstream` for a committed integration blocked by a specific
dependency change. Keep that issue open with the blocker link and condition
for resuming. Keep it outside planned Passes and the ready view. During each
dependency upgrade, review both [Waiting on upstream](https://github.com/HisQu/apprc/issues?q=is%3Aissue%20is%3Aopen%20label%3Awaiting-on-upstream) and the
dependency-upgrade checklist. Record what cleared and what still blocks progress.

For a capability to watch, record the problem, expected outcome, evidence,
reopening condition, issue link, and last-check date and dependency revision in
the upgrade checklist. Verify the record and add its link to the original
issue before closing the issue as not planned.

[Ready](https://github.com/HisQu/apprc/issues?q=is%3Aissue%20is%3Aopen%20label%3Aaccepted%20-label%3ADeferred%20-label%3Awaiting-on-upstream%20-label%3A%22needs%20info%22) · [Waiting on upstream](https://github.com/HisQu/apprc/issues?q=is%3Aissue%20is%3Aopen%20label%3Awaiting-on-upstream)

### Backlog entry

```markdown
<a id="issue-NUMBER"></a>

## PRIORITY / EFFORT [TYPE] - _Short problem title_

- **Problem:** [What happens today and why it matters.]
- **Expected outcome:** [What would change, or what question would the investigation answer?]
- **Issue:** https://github.com/HisQu/apprc/issues/NUMBER
```

Use one or two plain sentences for each of the first two fields. Put full
evidence and implementation discussion in the issue. For Deferred entries,
append `- **Revisit when:**` with an observable event, threshold, or decision.
Preserve existing headings, classifications, Pass order, and published anchors.

> [!CAUTION]
> This is git-tracked: Never record secrets, absolute paths, credentials, private host data, or speculative security claims. Use only repository-relative paths for source files. Use complete URLs for GitHub Issues.


> [!IMPORTANT]
> 
> ## Rules
> GitHub Issues own durable work, evidence, discussion, and resolution. `BACKLOG.md` organizes issue-backed planned Passes in their current execution order. `agents/draft-pr/TODO.md` is the active Pass's operational checklist.
> 1) Keep the BACKLOG header and Table of Contents. Link every actionable entry to its GitHub Issue and keep each entry concise.
> 1) Order planned Passes and their entries by the current execution order. Reorder them when dependencies or blockers change. Independent Tasks within an authorized Pass may continue while another Task is blocked.
> 1) Create an issue for genuine, actionable work. Search all open and closed issues first, and reuse a matching issue only when it covers the same outstanding scope. Do not create another issue just because a task stalled. Record blockers on the existing issue; create a separate issue only for separate actionable work.
> 1) Reference related issues in both records when they represent related work. Keep the references bidirectional and use complete issue URLs in `BACKLOG.md`.
> 1) Keep `accepted`, `needs info`, and `Deferred` independent. `accepted` identifies work in the user's focus and does not mean all information is available. `needs info` identifies a specific unanswered question that blocks the next step. `Deferred` identifies work deliberately held for later. Accepted work may also need information or be deferred. Remove `needs info` when the required information is supplied. Promote Deferred work only when it is deliberately scheduled.
> 1) Keep `Deferred` in a final section after the planned Passes. Do not treat a `needs info` label as a reason to defer work automatically.
> 1) When GitHub Actions is unavailable, apply the required workflow labels through `gh` or the GitHub API.
> 1) Keep the existing **Types**, **Priorities**, and **Effort** definitions below. Use the classification labels below when triaging an issue.
> 1) If an issue is fully resolved, use a closing reference such as `Closes #123` in the pull request to `main` and remove the completed backlog entry in the same change. Add a `CHANGELOG.md` entry only when the change has a notable user- or contributor-facing effect. For a partial fix, use an ordinary reference such as `Refs #123` and keep the unresolved issue and backlog scope open.
> 1) Schedule a reopened issue only after a fresh scheduling decision in `BACKLOG.md`.
> 1) Every agent maintains the issue, backlog, TODO, and changelog records related to its work. Reconcile them while discovering, organizing, working, deferring, and completing work.
> 1) Record any pending GitHub write, its source evidence, and its current outcome in the active `TODO.md`. Before retiring the TODO, transfer unfinished GitHub operations through the existing unfinished-work handoff. If a GitHub write fails, keep a local pending-publication record with the evidence and report the synchronization as unfinished. Do not claim that it succeeded or discard the only copy of the finding.
> 1) **Types:**
>       - **Bug**: Confirmed defect.
>       - **Feature**: New functionality.
>       - **Bug risk**: Potential defect with concrete evidence, not yet confirmed.
>       - **Code smell**: Implementation, architectural, maintainability or clarity issue that is not currently a defect.
>       - **Docs drift**: Documentation is stale, incomplete, or inconsistent.
>       - **Tooling**: Issue with build, test, lint, type-check, and general slowdown of developer workflow.
>       - **Security**: Evidence-backed security risk. Use Question for uncertainty.
>       - **Question**: Design, behavior, or ownership uncertainty needing investigation & maybe decision.
> 
> 1) **Priorities:**
>       - **P1**: Should be handled ASAP.
>       - **P2**: Should be handled before next release or milestone.
>       - **P3**: Useful cleanup for a later focused pass.
> 1) **Effort:** **E1** needs several Passes. **E2** needs one Pass of its own. **E3** is small and clear and joins a related Pass. The [pantry's glossary](https://github.com/markur4/ltcook-pantry/blob/main/docs/Explanations.md#issues-and-pull-requests) says how to choose.
> 1) Use the [backlog entry format](#backlog-entry).



<br>

---

<br>

### Classification

GitHub issue labels own Priority, Effort, and Type. At triage, assign exactly
one label in each of the following categories. Incoming reports can await
classification, including issues that already have `accepted`. Keep issue titles
concise and put evidence in the issue body.

| Category | Labels |
| --- | --- |
| Priority | `priority/P1`, `priority/P2`, `priority/P3` |
| Effort | `effort/E1`, `effort/E2`, `effort/E3` |
| Type | `type/bug`, `type/bug-risk`, `type/feature`, `type/code-smell`, `type/docs-drift`, `type/tooling`, `type/security`, `type/question` |

When reclassifying, read the current labels, add the intended classification,
and remove only the superseded labels in those categories. Confirm the result
and preserve unrelated labels. Use the confirmed values in the backlog heading
and TOC. Keep the entry anchored at `#issue-<number>` and retain published
anchors when changing headings would break existing links. Backlog placement
determines scheduling. Record incomplete writes in the active TODO and carry
them into the existing unfinished-work handoff if still pending.

## Changelog

Follow the rules below when editing [CHANGELOG.md](CHANGELOG.md).

> [!IMPORTANT]
> ## Rules
> 1. Follow [Keep a Changelog 2.0.0](https://keepachangelog.com/en/2.0.0/) and [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).
> 2. Keep stable sections and the current cumulative section for each in-progress target. Git tags preserve earlier preview snapshots.
> 3. Use `## [X.Y.Z] - YYYY-MM-DD (b1)` or `## [X.Y.Z] - YYYY-MM-DD (rc1)` for a preview. Update the date and stage in the same heading as the target progresses. For stable, use `## [X.Y.Z] - YYYY-MM-DD`. Append `[YANKED]` only for a yanked release. Keep all six categories under [Unreleased] and omit empty categories from released sections.
> 4. Include only curated changes with a notable effect on users or contributors. Exclude routine internal refactors, test-only work, and other changes without a user- or contributor-facing effect; resolving an issue alone does not require an entry.
> 5. File entries under their actual category. Start every breaking entry with **Breaking:** 💥 under that category, identify affected users, and include migration guidance when possible.
> 6. Use the emoji mapping informed by [Gitmoji](https://github.com/carloscuesta/gitmoji) and [conventional-changelog-emoji](https://github.com/favoloso/conventional-changelog-emoji): ✨ Added, 🛠️ Changed, 🗑️ Deprecated, 🔥 Removed, 🐛 Fixed, and 🔒 Security.
> 7. Keep one cumulative section per target version. Describe the changes that ship since the previous stable release, including earlier preview changes still present in the current build. Each GitHub Release gets a snapshot of that section. Keep only the latest published beta download.
> 8. Use 🐛 Fixed only for defects in previously released behavior; describe new features under ✨ Added.
> 9. List [Unreleased] and stable major/minor `X.Y.0` releases in the TOC. Place version reference definitions immediately after the TOC. [Unreleased] compares the latest existing release tag with HEAD. For cumulative sections, compare the previous stable tag with the current tagged build. Use only existing tags.
>
> Local presentation exceptions: retain the project header, this policy link, TOC, and `<br>` / `---` layout; use emoji-prefixed category headings and the inline 💥 breaking marker; keep all six category headings under [Unreleased] even when empty; list only [Unreleased] and stable `X.Y.0` releases in the TOC; place reference definitions immediately after the TOC instead of at the bottom.
