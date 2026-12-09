# Design: compatible native setup metadata

## Goal

Allow an installed beta updater to inspect a newer native setup while retaining opted-in first-install recovery.

## Design

Keep the original binding shape readable by older updaters. Store clean-start policy in separately verified setup metadata, reconstruct it for current consumers, and continue reading setups with inline policy. Reject inconsistent or malformed metadata. Preserve product identity, archive verification, saved installation authority, and first-install consent.

## Acceptance

An old beta decoder accepts both product bindings. Current setup readers retain the policy, verify malformed or conflicting data, and support previous inline archives. The isolated native consumer exercises update and first-install recovery. PersoDB adopts the reviewed revision separately.
