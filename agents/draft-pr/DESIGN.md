# Design · Resolve native setup targets before installation

Standalone setup selects one product before installation. Publisher-enabled
beta and RC installers select Preview for both direct launch and the standalone
maintenance install action. A leading `--regular` selects Regular. Conflicting
selectors and unowned executables named like installed launchers fail before
either installation changes.

Launcher classification uses the existing recorded command ownership checks.
Keep the verified version-selection and revision-checked update handoffs.
Retain existing stable and opt-out defaults and the installation transaction.

The maintained Linux fixture must show that Preview preserves the Regular
installation record, launcher, runtime, and data. A copy using the installed
command name must preserve both products. Native Windows verification follows
the documented disposable-profile procedure and records the two registry keys
separately. This change uses the existing bindings and needs no migration.
