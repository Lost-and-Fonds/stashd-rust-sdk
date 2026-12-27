# Releasing stashd-sdk

## Scope of 0.1.0

The approved initial release is `stashd-sdk` **0.1.0**, tag `v0.1.0`. It is a
pre-1.0 authoring library for a subset of `stashd:plugin@0.20.0` over RPC v1.
It depends on **released** `stashd-protocol =0.1.0`, not on a workspace,
generator or host. The SDK and wire contract are versioned independently.

| Boundary | Evidence and limits |
|---|---|
| Guest endpoint | Independent stdio peers exercise hello and framing, correlation, process reuse, typed refusals, terminal failures, Collection Export with logging and Input dispatch. Host installation, authority, limits and sandboxing are not SDK responsibilities. |
| Input | The packaged fixture exercises anonymous HTTP, helper selection, discovery acknowledgement, expectations, staged components, checkpoint receipts and compatible Resume. A lost callback response ends a session; the host owns durability and the guest reconciles on the next invocation. |
| Outside this claim | No general credentials, transferred helper writers, complete Retry Missing proof, Broadcast or Enrichment authoring, full vector coverage or four-world conformance. The [acceptance sequence](README.md#acceptance-sequence) is the broader plan, not a completed certification. |

Pre-release interoperability pins: SDK `18320514b994c2d86eddb262f4454db8379a1ced`,
Core `0f4467588027d38acec80023db3a3f2c9eb2c0f7`, YouTube
`5b790365e0dbf618e0c73b6317ef1e9130390089`, installed package
`83e8c512907c174e8ae00f88067cea1d3f58fe7b1488c8588c94c7fbc0ca9fbe`.
The SDK runtime source is unchanged. This loopback proof is neither evidence
for a rebuilt provider binary nor live compatibility or storage qualification.

## Gates for each release

Record results against the actual Git revision, not a moving branch. Do not
publish or create a release if any pre-publication gate fails.

1. Confirm scope, owner, crate name, version, MIT licence, [attribution](NOTICE.md),
   dependency licences and vector origin. Review the diff and history for private
   inputs. Check `cargo tree --locked` for the intended registry dependency.
2. Require green `sdk` and `msrv` jobs on the reviewed main revision. Inspect
   `cargo package --locked --list` and verify `cargo package --locked`. Run the
   tests and all three peers from the extracted archive as in `ci.yml`.
3. From a clean checkout run `cargo publish --locked --registry crates-io --dry-run`.
   Check that the intended `v<version>` tag matches the manifest and points to
   that exact revision. Verify the published checksum, owner and fresh registry
   consumer before recommending adoption. Record CI, pins and limitations in
   the GitHub release. Never move an existing release tag.

## Bootstrap versus subsequent releases

For **0.1.0 only**, use Cargo's credential provider with `publish-new` access
for the initial publication. Revoke temporary access after use. Verify the
registry before creating the GitHub release. The publishing job skips `v0.1.0`
to avoid a duplicate upload.

For later releases, configure crates.io Settings → Trusted Publishing → GitHub:
owner `Lost-and-Fonds`, repository `stashd-rust-sdk`, workflow `release.yml`,
environment `crates-io`. Keep that GitHub environment restricted to `v*` tags.
The published-release workflow repeats CI, verifies main and the tag and
exchanges an OIDC identity for temporary upload access. Only the publish job
receives `id-token: write`. Do not configure a long-lived registry secret.
