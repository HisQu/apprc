# Design for editable Preview registration

A checkout can expose Regular and Preview from the same existing environment. AppRC selects the declared product before resolving paths and preserves its own command, hooks, resource placement, and installation record. The Regular installer can forward the editable Preview request through the checkout's Preview entry point.

Updates serialize checkout and environment mutations. One synchronization refreshes the applicable registrations against their saved revisions. A failed refresh identifies the affected product and gives its retry command. Ordinary removal preserves the shared checkout. Explicit repository removal checks sibling use before staging and again in the finalizer.

Acceptance exercises both registration orders, separate runtime paths, shared update, independent removal, and refusal to delete a checkout that another registration still uses. Managed Preview and smoke keep their native setup routes.
