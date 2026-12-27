use std::io::{self, BufRead, Read, Write};

use serde::Serialize;
use serde_json::json;
use stashd_protocol::{
    collection_export_world::logging_host::LogParams,
    input_world::input_plugin::CanResolveParams,
    rpc::{self, Call, Frame, Outcome},
};

pub use stashd_protocol::{
    collection_export_world::{
        collection_export_plugin::{
            Collection, CollectionEntry, ExportCollectionParams, ExportedArtifact, OptionValue,
            PluginError, Setting,
        },
        plugin_types::PluginErrorDetail,
    },
    input_world::input_host::{OptionValue as InputOptionValue, Source, SourceValue},
    rpc::DecimalI64,
};

pub mod input;

const BOOTSTRAP: u32 = 4096;

fn invalid(reason: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, reason)
}

struct Session {
    input: io::StdinLock<'static>,
    output: io::StdoutLock<'static>,
    receive: u32,
    send: u32,
}

impl Session {
    fn read(&mut self) -> io::Result<Vec<u8>> {
        let mut header = [0; 4];
        self.input.read_exact(&mut header)?;
        let length = rpc::frame_length(header, self.receive).map_err(invalid)?;
        let mut payload = Vec::new();
        self.input
            .by_ref()
            .take(length as u64)
            .read_to_end(&mut payload)?;
        if payload.len() != length {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        Ok(payload)
    }

    fn write(&mut self, message: &impl Serialize) -> io::Result<()> {
        let bytes = serde_json::to_vec(message).map_err(invalid)?;
        let frame = rpc::encode_frame(&bytes, self.send).map_err(invalid)?;
        self.output.write_all(&frame)?;
        self.output.flush()
    }

    fn open(maximum: u32) -> io::Result<Self> {
        if maximum < BOOTSTRAP {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "receive maximum below 4096",
            ));
        }
        let mut session = Self {
            input: io::stdin().lock(),
            output: io::stdout().lock(),
            receive: BOOTSTRAP,
            send: BOOTSTRAP,
        };
        session.write(
            &json!({"protocol":1,"kind":"request","id":"plugin-hello","method":"hello",
            "params":{"min":1,"max":1,"max-frame-bytes":maximum}}),
        )?;
        let bytes = session.read()?;
        rpc::validate_json(&bytes).map_err(invalid)?;
        #[derive(serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Hello {
            protocol: u32,
            kind: String,
            id: String,
            result: std::collections::BTreeMap<String, u32>,
        }
        if bytes.iter().find(|byte| !byte.is_ascii_whitespace()) != Some(&b'{') {
            return Err(invalid("expected hello object"));
        }
        let reply: Hello = serde_json::from_slice(&bytes).map_err(invalid)?;
        let peer = *reply
            .result
            .get("max-frame-bytes")
            .filter(|size| **size >= BOOTSTRAP)
            .ok_or_else(|| invalid("invalid hello frame maximum"))?;
        if reply.protocol != 1
            || reply.kind != "response"
            || reply.id != "plugin-hello"
            || reply.result.len() != 4
            || ["protocol", "min", "max"]
                .iter()
                .any(|key| reply.result.get(*key) != Some(&1))
        {
            return Err(invalid("invalid hello response"));
        }
        session.receive = maximum;
        session.send = peer;
        Ok(session)
    }
}

pub struct Invocation<'a> {
    session: &'a mut Session,
    invocation: &'a str,
    request: &'a str,
    sequence: u64,
    failed: bool,
}

impl Invocation<'_> {
    pub fn log(&mut self, message: impl Into<String>) -> io::Result<()> {
        self.call(LogParams {
            message: message.into(),
        })
    }

    fn call<C: Call>(&mut self, params: C) -> io::Result<C::Reply> {
        self.exchange(C::METHOD.as_str(), params)
    }

    fn exchange<T: rpc::WireValue>(
        &mut self,
        method: &str,
        params: impl Serialize,
    ) -> io::Result<T> {
        if self.failed {
            return Err(invalid("session failed"));
        }
        self.failed = true;
        let id = loop {
            self.sequence = self
                .sequence
                .checked_add(1)
                .ok_or_else(|| invalid("callback IDs exhausted"))?;
            let candidate = format!("plugin-{}", self.sequence);
            if candidate != self.request {
                break candidate;
            }
        };
        self.session.write(
            &json!({"protocol":1,"kind":"request","id":id,"invocation":self.invocation,
            "method":method,"params":params}),
        )?;
        let bytes = self.session.read()?;
        let value = match rpc::decode_frame(&bytes).map_err(invalid)? {
            Frame::Response {
                id: echoed,
                invocation,
                result,
            } if echoed == id && invocation == self.invocation => {
                result.decode().map_err(invalid)?
            }
            _ => return Err(invalid("unmatched callback response")),
        };
        self.failed = false;
        Ok(value)
    }
}

#[derive(Serialize)]
struct Response<'a, T> {
    protocol: u8,
    kind: &'static str,
    id: &'a str,
    invocation: &'a str,
    result: T,
}

/// Drive one launched session: negotiate hello, then serve every lifecycle
/// request for exactly `C::METHOD` with a correlated response envelope.
///
/// Strict request validation, context initialization and the correlated
/// envelope write are shared; a handler error ends the session without a
/// synthetic reply. Malformed traffic is terminal.
fn run_lifecycle<C: Call>(
    maximum: u32,
    mut handle: impl FnMut(C, &mut Invocation<'_>) -> io::Result<C::Reply>,
) -> io::Result<()> {
    serve(maximum, |method, params, context| {
        if method != C::METHOD.as_str() {
            return Err(invalid("unexpected lifecycle method"));
        }
        handle(params.decode().map_err(invalid)?, context)
    })
}

fn serve<T: Serialize>(
    maximum: u32,
    mut dispatch: impl FnMut(&str, rpc::Payload<'_>, &mut Invocation<'_>) -> io::Result<T>,
) -> io::Result<()> {
    let mut session = Session::open(maximum)?;
    while !session.input.fill_buf()?.is_empty() {
        let bytes = session.read()?;
        let Frame::Request {
            id,
            invocation,
            method,
            params,
        } = rpc::decode_frame(&bytes).map_err(invalid)?
        else {
            return Err(invalid("expected lifecycle request"));
        };
        let mut context = Invocation {
            session: &mut session,
            invocation: &invocation,
            request: &id,
            sequence: 0,
            failed: false,
        };
        let result = dispatch(&method, params, &mut context)?;
        if context.failed {
            return Err(invalid("callback failed"));
        }
        session.write(&Response {
            protocol: 1,
            kind: "response",
            id: &id,
            invocation: &invocation,
            result,
        })?;
    }
    Ok(())
}

pub fn run_collection_export(
    maximum: u32,
    mut export: impl FnMut(
        ExportCollectionParams,
        &mut Invocation<'_>,
    ) -> io::Result<Result<ExportedArtifact, PluginError>>,
) -> io::Result<()> {
    run_lifecycle::<ExportCollectionParams>(maximum, |params, context| {
        let reply = export(params, context)?;
        match reply {
            Ok(artifact) => Ok(Outcome::Ok(artifact)),
            Err(PluginError::LimitExceeded(_)) => {
                Err(invalid("host-only Collection Export refusal"))
            }
            Err(error) => Ok(Outcome::Error(error)),
        }
    })
}

/// Run the Input capability probe over one launched session.
///
/// `can_resolve` receives the canonical [`Source`] — an optional reference and
/// plugin-defined typed [`SourceValue`]s — and answers a bare boolean: whether
/// this Input understands this source well enough for Core to route it here.
/// The decision MUST be cheap, deterministic for the same source and immutable
/// plugin configuration, and independent of mutable process-local state. It
/// MUST NOT resolve the source, call imported host capabilities, mutate host
/// or plugin state, or access credentials.
///
/// A `true` result means this Input understands the source, not that resolution
/// or remote availability is guaranteed. `false` is an ordinary response and
/// does not end the session. This runner accepts only `can-resolve` requests.
///
/// # Errors
///
/// A receive budget below 4096 bytes fails before I/O. Negotiation, transport,
/// or protocol errors end the session without a synthetic reply.
pub fn run_input_can_resolve(maximum: u32, can_resolve: impl Fn(Source) -> bool) -> io::Result<()> {
    run_lifecycle::<CanResolveParams>(maximum, |params, _| Ok(can_resolve(params.source)))
}
