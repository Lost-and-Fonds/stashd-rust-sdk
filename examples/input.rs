//! Pipe-test guest: require acknowledgement of an empty discovery window.
use stashd_sdk::input::*;

struct Window;
impl Input for Window {
    fn can_resolve(&self, source: Source) -> bool {
        source.reference.as_deref() == Some("window")
    }
    fn resolve(&self, params: ResolveParams, host: &mut Host<'_, '_>) -> Result<ResolvedInput> {
        if let Some(url) = params.source.reference {
            if url == "https://feed.invalid/query" {
                host.post_json(url, &serde_json::json!({"page": 1}), 1024)?;
            } else {
                host.get(url, 1024)?;
            }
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
    fn discover(&self, params: DiscoverParams, host: &mut Host<'_, '_>) -> Result<()> {
        if let Some(binding) = params.credentials.into_iter().next() {
            host.get_with_credential(
                "https://feed.invalid/discovery".into(),
                1024,
                binding.reference,
            )?;
        }
        host.commit(DiscoveryBatch {
            items: vec![],
            expectations: vec![],
            progress: DiscoveryProgress::Finished(DiscoveryFinish::Exhaustive(None)),
        })
    }
    fn acquire(&self, params: AcquireParams, host: &mut Host<'_, '_>) -> Result<AcquisitionResult> {
        // The pipe peer pre-declares a sealed three-byte component.
        let component = Component {
            key: ComponentKey {
                asset_key: "book".into(),
                component_key: "page-1".into(),
            },
            media_type: "text/plain".into(),
            metadata: vec![],
            size: 3,
        };
        if params.item.id == "session" {
            let output = host.filter_with_credentials(
                "tool",
                &["extract"],
                b"abc",
                64,
                params.options.credentials,
            )?;
            host.checkpoint(component, &output)?;
        } else if params.item.id == "helper" {
            host.checkpoint_helper(component, "identity", &[], b"abc")?;
        } else {
            host.checkpoint(component, b"abc")?;
        }
        Ok(AcquisitionResult {
            scope_revision: params.request.position.scope_revision,
            outcome: ScopeCoverage::Complete,
        })
    }
}
fn main() -> std::io::Result<()> {
    run(8192, Window)
}
