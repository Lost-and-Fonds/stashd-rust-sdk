# Stashd Rust SDK

Independent MIT guest library, in development. Targets `stashd:plugin@0.20.0` over native RPC v1 only. Supports Collection Export and a bounded Input profile, not the full Input world or full SDK conformance. No Core, PHP, workspace checkout, database or service is needed for SDK tests.

## Using the bounded 0.1.0 profile

Check [crates.io](https://crates.io/crates/stashd-sdk/0.1.0) for availability.
For the exact first release, use:

```toml
[dependencies]
stashd-sdk = "=0.1.0"
```

See the [release checklist](RELEASE.md) for scope and verification. The
pre-release interoperability run used source revision `1832051`.

**After 0.1.0:** the Input extensions described below (`post_json`,
`checkpoint_helper`, `filter_with_credentials` and `get_with_credential`)
are in [Git revision `6684478`](https://github.com/Lost-and-Fonds/stashd-rust-sdk/commit/6684478222dfab3b8061a9574a19ab7db0a886de),
not in the registry release. Pin a reviewed revision and commit the consumer's
lockfile when using them. They use the existing v0.20 wire contract; a host
must still grant each capability. No secrets belong in references or options.

The SDK uses the [released Rust protocol crate](https://github.com/Lost-and-Fonds/stashd-rust-protocol/releases/tag/v0.1.0)
from crates.io. `rust-toolchain.toml` pins development tools; the SDK targets
Rust 1.85 or later. The pipe peers require Python 3. No Rust code in the SDK
selects a host, manages a Vault or fetches a provider directly.

The local YouTube `native/tests/channel.py` run at provider `5b79036` and
Core `0f44675` exercised the pinned guest in an installed package through
Discovery, acquisition, offline helper selection, mediated HTTPS and Resume
with the original receipt after worker death. Only upstream responses were
synthetic. This was not a live download, deployment qualification or a test
of every import. The sequence below describes the wider verification plan,
not a list of completed gates.

## Boundaries

- The [Plugin API release](https://github.com/Lost-and-Fonds/plugin-api/tree/b33c7d9cc9ec0c7cd609aff2900c3652f379d323) owns WIT, schemas, normative prose and vectors. The registry release `stashd-protocol` 0.1.0 owns the Rust declarations for all four worlds, method identities, WIT encodings, raw JSON validation, lifecycle decoding and frame sizing. Do not regenerate bindings or maintain a second method catalogue here.
- The SDK owns the guest endpoint. Use blocking stdio, one hello per launch, one active invocation, one outstanding callback. Keep bootstrap and outbound envelope construction private: the released crate does not negotiate hello or run a session. Validate the 4096-byte bootstrap separately from each direction's advertised payload maximum. Never put diagnostics on stdout. Idle EOF after negotiation is clean; malformed traffic or interrupted calls end the session without a synthetic WIT reply. A valid typed refusal does not poison the channel.
- Authors implement world-specific operations, not a frame router. Reuse canonical data where it is suitable for authors; keep JSON, correlation and future ownership bookkeeping out of handlers. A capability is valid only for its invocation. A descriptor is not authority. Transfer owned handles by move, borrow only for the call, and never infer finish, adoption or custody from drop or a lost reply.
- The host selects and validates the exact package contract, world and artifact before launch. Hello negotiates transport only. Grants, sandboxing, deadlines, persistence, retries, publication and custody are host decisions. Provider behaviour belongs to plugins. No fallback to a legacy contract.

## Acceptance sequence

Each gate requires an independent host exercising a real guest through pipes. Compare decoded JSON and framing against the release, not another consumer of the Rust codec. Exercise fresh launches, sequential reuse, typed refusals and fatal channel failures. Keep host-only assertions distinct from guest evidence.

1. **Session and Collection Export.** Use `export-collection` because it has inline arguments, one inline artifact and only logging as a callable import. Prove hello, exact byte boundaries in both directions, malformed and truncated input, wrong world, duplicate members, correlated logging, interrupted replies and process reuse. Reject guest `limit-exceeded`; transport overflow emits no oversized frame. A callback failure must remain fatal even if a handler ignores it.
2. **Package and capability foundations.** Launch a packaged example from its root with no flags or inherited configuration. Check package contract and artifact vectors separately from runtime tests. Exercise logging, progress, HTTP, byte streams, staging areas, writers and helpers where imported. Check ranges, sticky EOF, explicit release, stale/wrong handles, accepted failure transfers, lost replies and helper terminal ordering. Use RPC, audit and helper vectors; distinguish scripted decoding from the real 1 GiB/3600 s slow-consumer witness.
3. **Input.** Test `can-resolve`, `resolve`, `discover`, `acquire`, credential access, acknowledged batches, coverage and opaque continuations. Map acquisition wire cases and traces to state paging, basis confirmation, expectations, reservations, checkpoint receipts, recovery and Retry Missing. Replace a guest after lost acknowledgement; do not claim guest durability.
4. **Broadcast.** Test `publish` and `operation`, bounded collection reads through EOF, Asset grants, reporter batches and final status. Reject premature success, invalid transfers and accesses outside the invocation.
5. **Enrichment.** Test credentialless `capabilities` and revision-bound `enrich`, configuration refusals, granted Asset reads, facets, provenance and derived outputs. Reject stale selections and ungranted access.
6. **Release review.** Reconcile every export, import, resource and refusal against WIT and schemas. Map every vector to a witnessed exchange, host-only obligation or documented gap. Verify a clean standalone build and public API, licences and package contents. Separately run packaged Input against Rust Core (Discovery, progressive acquisition, Resume, Retry Missing, recovery and helpers). Core's Input profile is not a conformance oracle for other worlds or an SDK limit.

## Running the peer tests

`run_collection_export` takes the guest receive budget in bytes and a handler. Use the outer `std::io::Result` for terminal session errors (including `context.log(...)?`) and the inner `Result` for an artifact or typed refusal. Return the runner's result from `main`; never retry on the same pipes. `examples/collection_export.rs` is a test guest with deliberate failure modes, not a packaged plugin.

```sh
cargo test --locked
cargo build --locked --examples
python3 tests/peer.py target/debug/examples/collection_export
python3 tests/input_peer.py target/debug/examples/input_can_resolve
python3 tests/lifecycle_peer.py target/debug/examples/input
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
```

`run_input_can_resolve` takes the same receive budget and a `Fn(Source) -> bool`. The handler receives the canonical optional reference and typed values, without credentials or host capabilities. It must make a cheap, deterministic, local routing decision; `true` means the plugin understands the source, not that it is available. `false` is a normal response and leaves the process reusable; malformed or unsupported calls end the session. `examples/input_can_resolve.rs` is a probe-only test guest, not a complete Input plugin. For the full lifecycle dispatcher implement `input::Input` and call `input::run`. `input::Host` keeps wire handles private. Its bounded profile supports anonymous GET and JSON POST (`Host::post_json` stages a temporary body and transfers the stream to the host), discovery acknowledgement, acquisition-state paging, confirmation, expectations, exact in-memory or streamed HTTP checkpoints and a host-approved stdin/stdout filter. `Host::filter_with_credentials` accepts explicitly selected `CredentialBinding` values: rename a granted slot to the host-approved helper environment name and pass its opaque reference, never a secret. Credential denial and unavailability are distinct non-retryable lifecycle errors. Ordinary filters and writer helpers request no bindings. `Host::checkpoint_helper` transfers a reservation writer and temporary input stream to a host-approved helper. It requires monotonic activity, successful exit, return of the original writer, exact size and a verified receipt. It never returns helper diagnostics or materialises media in the guest. The helper's command, credentials policy, sandbox and network permissions remain host decisions. A new reservation is not implicit acceptance: the SDK checks the finished length, explicitly checkpoints and waits for the receipt. A malformed or lost reply ends the session, even if a handler catches the error. Reconcile via state on the next invocation. Explicit resource cleanup covers successful operations; the host reclaims invocation resources on failure. This convenience profile maps most typed host refusals to non-retryable lifecycle failures; it does not offer general credential handling, arbitrary streaming or full conformance. The independent lifecycle peer checks dispatch, batch refusal, acknowledgement and correlation. The separate packaged provider acceptance is needed to exercise real acquisition.

For discovery, `Host::get_with_credential` performs a bounded mediated GET with an opaque `CredentialReference`; it never materialises credentials in the guest. Explicitly bound credential denial and unavailability map to distinct non-retryable lifecycle errors, while anonymous GET and POST remain credential-free.

The Python standard-library peers are separate checks from `cargo test`. They do not link the SDK, protocol crate or Core. Once registry dependencies are cached, the Cargo commands can run offline.

## Fixture provenance

`tests/vectors/rpc-v1-vectors.json` is unmodified from `protocol/rpc-v1-vectors.json` at Plugin API v0.20.0, revision `b33c7d9cc9ec0c7cd609aff2900c3652f379d323`, SHA-256 `756048c41fa7bd19437dff84c7087648ba2c59f13ed31aaf3d4a9dc137721f99`. Copyright (c) 2026 Hazel Fidecaro, [MIT](LICENSE). Inclusion does not imply execution of every vector.
