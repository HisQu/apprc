# AppRC uninstall retention

## Goal

Let product authors offer explicit uninstall retention choices for owned user
data. LTCook is the first consumer and will offer to keep native conversation
history across a fresh reinstall.

## Design

An optional installation hook returns named choices with a prompt and exact
paths within recorded resource roots. Interactive uninstall offers the choices.
Repeatable `--keep ID` supplies the same choices to dry runs and unattended
uninstalls. Configuration remains an independent choice. AppRC previews and
journals the resolved inventory before removal. A retry uses the saved choices
and inventory.

AppRC validates ownership and containment and removes siblings around selected
paths. It retires installation authority after approved removal. An application
continues to own the semantics of its retained data and its initialization.

LTCook will retain the native history, Paseo records, and referenced managed
worktrees needed to reopen compatible chats. It will recreate runtime ownership
and coordination state. Unreadable history must leave a usable installation
and remain available. Existing corrupt runtime ownership, active Pass recovery,
and signed pasted-text recovery are separate work.

## Acceptance

The ordinary installed and editable management routes support the same
selection and preview. Verify explicit consent, default removal, overlapping
and unowned targets, nested retention, and interrupted uninstall. LTCook
verifies the fresh-install round trip with its existing disposable system test.
