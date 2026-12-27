# First release checklist

Proposed crate `stashd-sdk` **0.1.0**, Git tag `v0.1.0`. This is the first
pre-1.0 guest library, not a version of the Plugin API. Its tested profile
is narrower than `stashd:plugin@0.20.0`. The matching `stashd-protocol` 0.1.0
version is an independent, exact registry dependency, not a joint release.
Publication is disabled and CI has no publishing job.

## Before enabling publication

- [ ] Review the supported public surface and failure semantics against the
  [acceptance sequence](README.md#acceptance-sequence). Record which obligations
  are exercised, host-only or still open. Explicitly approve a bounded release
  or defer it; do not imply full Input or four-world conformance.
- [ ] Confirm `stashd-sdk` name availability, owners, MIT notices, source and
  vector provenance, dependency licences and the package file list. Review
  the complete Git history for private inputs before any new distribution.
- [ ] Require passing `sdk` and `msrv` checks on the reviewed revision. Check
  `cargo tree --locked` for released `stashd-protocol =0.1.0` and no local
  dependencies. Inspect `cargo package --locked --list`, run `cargo package
  --locked` and exercise the tests and three peers from the extracted archive.
- [ ] Record the exact SDK, Core, provider and package pins for interoperability.
  The controlled channel run exercises receipt-preserving Resume, not Retry
  Missing, live availability or storage qualification. Revalidate affected
  paths if the implementation changes.
- [ ] In a separate reviewed release change, remove `publish = false` only
  with release approval. Repeat package verification and a publication dry run
  from a clean checkout. Check that `v0.1.0` would identify the reviewed main
  commit and matches `Cargo.toml`.

## Authorised release only

- [ ] Follow the [protocol crate release convention](https://github.com/Lost-and-Fonds/stashd-rust-protocol#releasing):
  bootstrap the first crates.io publication with narrowly scoped `publish-new`
  access, revoke it, verify the downloaded crate and a clean consumer, and
  record the exact revision, CI and limitations in the GitHub release.
- [ ] Configure Trusted Publishing for later releases using a reviewed workflow,
  the `crates-io` environment, matching main/tag guards and reusable CI before
  granting an identity token to the publishing job. Never store registry tokens
  in source or normal CI.
- [ ] Consumers can then switch from reviewed Git pins to the verified registry
  release in their own PRs. Do not retag existing packages or update workspace
  pins as a side effect of releasing this SDK.
