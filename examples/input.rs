//! Pipe-test guest: require acknowledgement of an empty discovery window.
use stashd_sdk::input::*;

struct Window;
impl Input for Window {
    fn can_resolve(&self, source: Source) -> bool {
        source.reference.as_deref() == Some("window")
    }
    fn resolve(&self, params: ResolveParams, host: &mut Host<'_, '_>) -> Result<ResolvedInput> {
        if let Some(url) = params.source.reference {
            host.get(url, 1024)?;
        }
        Ok(ResolvedInput {
            id: "window".into(),
            canonical_reference: None,
            estimated_item_count: Some(0),
            size_bytes: None,
            size_estimated: false,
            metadata: vec![],
        })
    }
    fn discover(&self, _: DiscoverParams, host: &mut Host<'_, '_>) -> Result<()> {
        host.commit(DiscoveryBatch {
            items: vec![],
            expectations: vec![],
            progress: DiscoveryProgress::Finished(DiscoveryFinish::Exhaustive(None)),
        })
    }
    fn acquire(&self, _: AcquireParams, _: &mut Host<'_, '_>) -> Result<AcquisitionResult> {
        Err(PluginError::Unsupported(PluginErrorDetail {
            message: "Empty window".into(),
            retryable: false,
        }))
    }
}
fn main() -> std::io::Result<()> {
    run(8192, Window)
}
