//! Synchronous v0.20 Input lifecycle and a bounded subset of host capabilities.
//! Transport errors poison the session. A typed refusal is a lifecycle result.
use super::{Invocation, invalid, serve};
use serde::Serialize;
use serde_json::json;
use stashd_protocol::input_world::{http_host as http, io_host as host};
use stashd_protocol::rpc::{Borrowed, Call, Handle, Outcome, Resource};
use std::io;

pub use stashd_protocol::input_world::{
    input_host::*,
    input_plugin::*,
    io_host::{CredentialBinding, CredentialReference, PluginMetadata},
    plugin_types::PluginErrorDetail,
};
pub use stashd_protocol::rpc::DecimalU64;

pub type Result<T> = std::result::Result<T, PluginError>;

/// The probe has no host capabilities. Other operations have one scoped context.
pub trait Input {
    fn can_resolve(&self, source: Source) -> bool;
    fn resolve(&self, params: ResolveParams, host: &mut Host<'_, '_>) -> Result<ResolvedInput>;
    fn discover(&self, params: DiscoverParams, host: &mut Host<'_, '_>) -> Result<()>;
    fn acquire(&self, params: AcquireParams, host: &mut Host<'_, '_>) -> Result<AcquisitionResult>;
}

#[derive(Serialize)]
#[serde(untagged)]
enum Reply {
    Probe(bool),
    Resolve(ResolveReply),
    Discover(DiscoverReply),
    Acquire(AcquireReply),
}

fn outcome<T>(result: Result<T>) -> Outcome<T, PluginError> {
    match result {
        Ok(value) => Outcome::Ok(value),
        Err(error) => Outcome::Error(error),
    }
}

/// Negotiate once and serve only Input exports, including sequential invocations.
pub fn run(maximum: u32, plugin: impl Input) -> io::Result<()> {
    serve(maximum, |method, params, invocation| {
        let mut host = Host(invocation);
        if method == CanResolveParams::METHOD.as_str() {
            Ok(Reply::Probe(plugin.can_resolve(
                params.decode::<CanResolveParams>().map_err(invalid)?.source,
            )))
        } else if method == ResolveParams::METHOD.as_str() {
            Ok(Reply::Resolve(outcome(
                plugin.resolve(params.decode().map_err(invalid)?, &mut host),
            )))
        } else if method == DiscoverParams::METHOD.as_str() {
            Ok(Reply::Discover(outcome(
                plugin.discover(params.decode().map_err(invalid)?, &mut host),
            )))
        } else if method == AcquireParams::METHOD.as_str() {
            Ok(Reply::Acquire(outcome(
                plugin.acquire(params.decode().map_err(invalid)?, &mut host),
            )))
        } else {
            Err(invalid("unexpected Input method"))
        }
    })
}

fn detail(message: &str, retryable: bool) -> PluginErrorDetail {
    PluginErrorDetail {
        message: message.into(),
        retryable,
    }
}
fn failed(message: &str) -> PluginError {
    PluginError::Failed(detail(message, false))
}
fn channel(_: io::Error) -> PluginError {
    failed("Input session interrupted")
}

// Only reconstruct a borrowed wire position. Never duplicate an owned capability.
fn borrow<R: Resource>(handle: &Handle<R>) -> Borrowed<Handle<R>> {
    Borrowed(Handle::new(handle.id().to_owned()).expect("validated nonempty resource ID"))
}

/// Component to checkpoint. The key must already be declared by this producer.
pub struct Component {
    pub key: ComponentKey,
    pub media_type: String,
    pub metadata: Vec<PluginMetadata>,
    pub size: u64,
}

/// Invocation-local operations. Resources are never exposed to the next invocation.
pub struct Host<'a, 's>(&'a mut Invocation<'s>);
impl Host<'_, '_> {
    fn call<C: Call>(&mut self, params: C) -> Result<C::Reply> {
        self.0.call(params).map_err(channel)
    }
    fn require<T, E>(
        &mut self,
        params: impl Call<Reply = Outcome<T, E>>,
        message: &str,
    ) -> Result<T> {
        match self.call(params)? {
            Outcome::Ok(value) => Ok(value),
            Outcome::Error(_) => Err(failed(message)),
        }
    }
    fn release<R: Resource>(&mut self, resource: Handle<R>) -> Result<()> {
        self.0
            .exchange(
                "stashd:plugin/rpc.resource-drop",
                json!({"resource":resource}),
            )
            .map_err(channel)
    }
    /// Wait for the host's durable discovery acknowledgement.
    pub fn commit(&mut self, batch: DiscoveryBatch) -> Result<()> {
        self.require(
            CommitDiscoveryBatchParams { batch },
            "Discovery batch refused",
        )
    }
    /// Read one page of the host's immutable position snapshot.
    pub fn state(&mut self, cursor: Option<String>, maximum: u32) -> Result<AcquisitionPage> {
        self.require(
            AcquisitionStateParams { cursor, maximum },
            "Acquisition state unavailable",
        )
    }
    /// Confirm the saved basis before mutating a resumed scope.
    pub fn confirm(
        &mut self,
        capture_basis: String,
        compatibility: SourceCompatibility,
    ) -> Result<()> {
        self.require(
            ConfirmResumeParams {
                capture_basis,
                compatibility,
            },
            "Basis confirmation refused",
        )
    }
    /// Apply an atomic revision-checked declaration or seal.
    pub fn update(&mut self, update: ExpectationUpdate) -> Result<AcquisitionPosition> {
        self.require(
            UpdateExpectationsParams { update },
            "Expectation update refused",
        )
    }
    fn response(&mut self, url: String) -> Result<http::HttpResponse> {
        self.request(http::HttpRequest {
            method: "GET".into(),
            url,
            credential: None,
            headers: vec![],
            body: None,
        })
    }
    fn request(&mut self, request: http::HttpRequest) -> Result<http::HttpResponse> {
        let credential_bound = request.credential.is_some();
        let client = self.call(http::OpenHttpClientParams {})?;
        let reply = self.call(http::HttpClientRequestParams {
            receiver: borrow(&client),
            request,
        })?;
        self.release(client)?;
        match reply {
            Outcome::Ok(response) if response.status == 200 => Ok(response),
            Outcome::Ok(response) => {
                self.release(response.body)?;
                Err(PluginError::Unavailable(detail(
                    &format!("HTTP status {}", response.status),
                    response.status >= 500,
                )))
            }
            Outcome::Error(http::HttpError::RateLimited) => {
                Err(PluginError::RateLimited(detail("HTTP rate limited", true)))
            }
            Outcome::Error(http::HttpError::AuthenticationRejected) if credential_bound => Err(
                PluginError::Authentication(detail("HTTP authentication rejected", false)),
            ),
            Outcome::Error(http::HttpError::CredentialUnavailable) if credential_bound => Err(
                PluginError::CredentialUnavailable(detail("HTTP credential unavailable", false)),
            ),
            Outcome::Error(http::HttpError::Denied) if credential_bound => Err(
                PluginError::CredentialDenied(detail("HTTP credential denied", false)),
            ),
            Outcome::Error(http::HttpError::Denied) => Err(failed("HTTP grant denied")),
            // An interrupted body can be transient. A host-reported failure
            // (e.g. an unrepresentable header) isn't a transport outage.
            Outcome::Error(http::HttpError::Unavailable(_) | http::HttpError::BodyFailed(_)) => {
                Err(PluginError::Unavailable(detail(
                    "HTTP transfer failed",
                    true,
                )))
            }
            Outcome::Error(_) => Err(failed("HTTP request failed")),
        }
    }
    fn read(&mut self, stream: &host::ByteStream) -> Result<Option<Vec<u8>>> {
        self.require(
            host::ByteStreamReadParams {
                receiver: borrow(stream),
            },
            "Response stream failed",
        )
    }
    /// Read a bounded document through host mediation, never a guest socket.
    pub fn get(&mut self, url: String, maximum: usize) -> Result<Vec<u8>> {
        let body = self.response(url)?.body;
        self.document(body, maximum)
    }
    /// Read a bounded document using an opaque, explicitly bound credential.
    /// The host resolves the reference; the guest never materialises it.
    pub fn get_with_credential(
        &mut self,
        url: String,
        maximum: usize,
        credential: CredentialReference,
    ) -> Result<Vec<u8>> {
        let response = self.request(http::HttpRequest {
            method: "GET".into(),
            url,
            credential: Some(credential),
            headers: vec![],
            body: None,
        })?;
        self.document(response.body, maximum)
    }
    /// POST JSON via a host-owned temporary stream and read a bounded document.
    /// No cookies, credentials or redirects are requested. The host decides
    /// whether this invocation may stage bytes and contact the origin.
    pub fn post_json(
        &mut self,
        url: String,
        value: &serde_json::Value,
        maximum: usize,
    ) -> Result<Vec<u8>> {
        let bytes = serde_json::to_vec(value).map_err(|_| failed("Invalid JSON request"))?;
        let stream = self.temporary_stream(&bytes)?;
        let response = self.request(http::HttpRequest {
            method: "POST".into(),
            url,
            credential: None,
            headers: vec![http::HttpHeader {
                name: "content-type".into(),
                value: "application/json".into(),
            }],
            body: Some(stream),
        })?;
        self.document(response.body, maximum)
    }
    fn document(&mut self, body: host::ByteStream, maximum: usize) -> Result<Vec<u8>> {
        let mut bytes = Vec::new();
        while let Some(chunk) = self.read(&body)? {
            if chunk.is_empty() || chunk.len() > maximum - bytes.len() {
                self.release(body)?;
                return Err(failed("Invalid HTTP body length"));
            }
            bytes.extend(chunk);
        }
        self.release(body)?;
        Ok(bytes)
    }
    fn write(&mut self, writer: &host::StagedWriter, bytes: &[u8]) -> Result<()> {
        let limit = (self.0.session.send as usize - 2048) / 4;
        for chunk in bytes.chunks(limit.min(65536)) {
            self.require(
                host::StagedWriterWriteParams {
                    receiver: borrow(writer),
                    bytes: chunk.to_vec(),
                },
                "Writer refused bytes",
            )?;
        }
        Ok(())
    }
    fn finish(&mut self, writer: host::StagedWriter) -> Result<host::StagedArtifact> {
        let artifact = self.require(
            host::StagedWriterFinishParams {
                receiver: borrow(&writer),
            },
            "Writer finish failed",
        )?;
        self.release(writer)?;
        Ok(artifact)
    }
    fn temporary_stream(&mut self, input: &[u8]) -> Result<host::ByteStream> {
        let area = self.call(host::OpenStagingAreaParams {})?;
        let writer = self.require(
            host::StagingAreaCreateParams {
                receiver: borrow(&area),
                media_type: None,
                metadata: vec![],
            },
            "Temporary staging refused",
        )?;
        self.write(&writer, input)?;
        let artifact = self.finish(writer)?;
        let stream = self.require(
            host::OpenStagedArtifactParams {
                artifact,
                offset: DecimalU64(0),
                length: None,
            },
            "Temporary stream unavailable",
        )?;
        self.release(area)?;
        Ok(stream)
    }
    /// Run a host-approved filter with a temporary artifact on stdin. No shell,
    /// no stderr disclosure, no successful output before zero exit and end.
    pub fn filter(
        &mut self,
        name: &str,
        args: &[&str],
        input: &[u8],
        maximum: usize,
    ) -> Result<Vec<u8>> {
        self.filter_with_credentials(name, args, input, maximum, Vec::new())
    }
    /// Like [`Self::filter`], requesting explicit helper environment bindings.
    /// Rename only the requested lifecycle slots to host-approved environment
    /// names. The host resolves the opaque references, never the plugin.
    pub fn filter_with_credentials(
        &mut self,
        name: &str,
        args: &[&str],
        input: &[u8],
        maximum: usize,
        credentials: Vec<CredentialBinding>,
    ) -> Result<Vec<u8>> {
        let stream = self.temporary_stream(input)?;
        let helper = match self.call(host::StartHelperParams {
            name: name.into(),
            args: args.iter().map(|s| s.to_string()).collect(),
            input: Some(stream),
            output: None,
            credentials,
        })? {
            Outcome::Ok(helper) => helper,
            Outcome::Error(host::HelperError::CredentialDenied) => {
                return Err(PluginError::CredentialDenied(detail(
                    "Helper credential denied",
                    false,
                )));
            }
            Outcome::Error(host::HelperError::CredentialUnavailable) => {
                return Err(PluginError::CredentialUnavailable(detail(
                    "Helper credential unavailable",
                    false,
                )));
            }
            Outcome::Error(_) => return Err(failed("Helper launch refused")),
        };
        let mut output = Vec::new();
        let mut exited = false;
        let mut cancelled = false;
        loop {
            use host::{HelperEvent::*, HelperPollState::*, HelperTerminal};
            let event = self.call(host::HelperProcessNextEventParams {
                receiver: borrow(&helper),
                wait_ms: 250,
            })?;
            if event.invocation_cancel_requested && !cancelled {
                self.call(host::HelperProcessCancelParams {
                    receiver: borrow(&helper),
                })?;
                cancelled = true;
            }
            match event.state {
                End if exited => break,
                _ if exited => return Err(failed("Unexpected event after helper exit")),
                Pending => (),
                Event(Terminal(_)) if cancelled => exited = true,
                Event(Output(chunk)) => {
                    if !cancelled && chunk.channel == host::HelperOutputStream::Stdout {
                        if chunk.bytes.len() > maximum - output.len() {
                            return Err(failed("Helper output too large"));
                        }
                        output.extend(chunk.bytes);
                    }
                }
                Event(Terminal(HelperTerminal::Exited(exit)))
                    if exit.code == 0 && exit.output.is_none() =>
                {
                    exited = true
                }
                _ => return Err(failed("Helper did not complete successfully")),
            }
        }
        self.release(helper)?;
        if cancelled {
            return Err(failed("Invocation cancelled"));
        }
        Ok(output)
    }
    /// Checkpoint exact in-memory content. Finish alone never counts as acceptance.
    pub fn checkpoint(&mut self, component: Component, bytes: &[u8]) -> Result<CustodyReceipt> {
        self.capture(component, |host, writer| {
            host.write(&writer, bytes)?;
            Ok(writer)
        })
    }
    /// Checkpoint the output of a host-approved helper through an owned writer.
    /// Stdout is staged by the host; live stdout bytes and stderr are not exposed.
    pub fn checkpoint_helper(
        &mut self,
        component: Component,
        name: &str,
        args: &[&str],
        input: &[u8],
    ) -> Result<CustodyReceipt> {
        let size = component.size;
        self.capture(component, move |host, writer| {
            let writer_id = writer.id().to_owned();
            let stream = host.temporary_stream(input)?;
            let helper = host.require(
                host::StartHelperParams {
                    name: name.into(),
                    args: args.iter().map(|s| s.to_string()).collect(),
                    input: Some(stream),
                    output: Some(writer),
                    credentials: vec![],
                },
                "Helper launch refused",
            )?;
            let mut activity = 0;
            let mut terminal = None;
            let mut cancelled = false;
            let mut valid = true;
            loop {
                use host::{HelperEvent::*, HelperPollState::*};
                let event = host.call(host::HelperProcessNextEventParams {
                    receiver: borrow(&helper),
                    wait_ms: 250,
                })?;
                if event.invocation_cancel_requested && !cancelled {
                    host.call(host::HelperProcessCancelParams {
                        receiver: borrow(&helper),
                    })?;
                    cancelled = true;
                }
                // Drain even a rejected stream. Never include stderr or helper
                // details (which may contain temporary URLs) in the result.
                match event.state {
                    End => break,
                    _ if terminal.is_some() => return Err(failed("Event after helper terminal")),
                    Pending => (),
                    Event(Output(chunk)) => {
                        valid &= chunk.channel == host::HelperOutputStream::Stderr
                    }
                    Event(StdoutActivity(count)) => {
                        valid &= (activity..=size).contains(&count.0);
                        activity = count.0;
                    }
                    Event(Terminal(result)) => terminal = Some(result),
                }
            }
            host.release(helper)?;
            let Some(host::HelperTerminal::Exited(exit)) = terminal else {
                return Err(failed("Helper did not complete successfully"));
            };
            let returned = exit.output.ok_or_else(|| failed("Helper output missing"))?;
            if cancelled
                || !valid
                || activity != size
                || exit.code != 0
                || returned.id() != writer_id
            {
                host.release(returned)?;
                return Err(failed("Helper output rejected"));
            }
            Ok(returned)
        })
    }
    /// Stream a mediated response to reservation staging, checking the response
    /// headers and first bytes before any checkpoint is possible.
    pub fn checkpoint_get(
        &mut self,
        component: Component,
        url: String,
        validate: impl FnOnce(Option<&str>, &[u8]) -> bool,
    ) -> Result<CustodyReceipt> {
        self.capture(component, |host, writer| {
            let response = host.response(url)?;
            let media = response
                .headers
                .iter()
                .find(|h| h.name.eq_ignore_ascii_case("content-type"))
                .map(|h| h.value.as_str());
            let first = host
                .read(&response.body)?
                .ok_or_else(|| failed("Empty response"))?;
            if !validate(media, &first) {
                return Err(failed("Response content rejected"));
            }
            host.write(&writer, &first)?;
            while let Some(bytes) = host.read(&response.body)? {
                if bytes.is_empty() {
                    return Err(failed("Empty stream chunk"));
                }
                host.write(&writer, &bytes)?;
            }
            host.release(response.body)?;
            Ok(writer)
        })
    }
    fn capture(
        &mut self,
        component: Component,
        write: impl FnOnce(&mut Self, host::StagedWriter) -> Result<host::StagedWriter>,
    ) -> Result<CustodyReceipt> {
        let Component {
            key,
            metadata,
            media_type,
            size,
        } = component;
        // Keep the requested identity to validate both a replay and a fresh
        // acknowledgement. The generated argument record owns its strings.
        let request = ReserveParams {
            key: ComponentKey {
                asset_key: key.asset_key.clone(),
                component_key: key.component_key.clone(),
            },
        };
        let reserved = self.require(request, "Reservation refused")?;
        let receipt = match reserved {
            ReservationResult::AlreadyAccepted(receipt) => receipt,
            ReservationResult::Reserved(ReservedComponent {
                reservation,
                authorised_bytes,
            }) => {
                if size > authorised_bytes.0 {
                    self.require(
                        AcquisitionReservationExtendParams {
                            receiver: borrow(&reservation),
                            additional_bytes: DecimalU64(size - authorised_bytes.0),
                        },
                        "Reservation extension refused",
                    )?;
                }
                let writer = self.require(
                    AcquisitionReservationOpenWriterParams {
                        receiver: borrow(&reservation),
                        media_type: Some(media_type),
                        metadata,
                    },
                    "Reservation writer unavailable",
                )?;
                let writer = write(self, writer)?;
                let artifact = self.finish(writer)?;
                if artifact.size_bytes.0 != size {
                    return Err(failed("Unexpected artifact length"));
                }
                let receipt = self.require(
                    AcquisitionReservationCheckpointParams {
                        receiver: borrow(&reservation),
                        artifact,
                        continuation: ContinuationUpdate::Keep,
                    },
                    "Checkpoint refused",
                )?;
                self.release(reservation)?;
                receipt
            }
        };
        if receipt.key != key
            || receipt.size_bytes.0 != size
            || receipt.id.is_empty()
            || receipt.asset_id.is_empty()
            || receipt.sha512.len() != 128
            || !receipt.sha512.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return Err(failed("Unexpected custody receipt"));
        }
        Ok(receipt)
    }
}
