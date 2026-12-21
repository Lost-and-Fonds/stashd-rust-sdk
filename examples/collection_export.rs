use stashd_sdk::{ExportedArtifact, PluginError, PluginErrorDetail, run_collection_export};

fn main() -> std::io::Result<()> {
    run_collection_export(8192, |request, context| {
        let detail = PluginErrorDetail {
            message: "unsupported exporter".into(),
            retryable: false,
        };
        match request.exporter.as_str() {
            "demo" => context.log("demo")?,
            "twice" => {
                context.log("first")?;
                context.log("second")?;
            }
            "ignore" => {
                let _ = context.log("ignored");
            }
            "reserved" => return Ok(Err(PluginError::LimitExceeded(detail))),
            _ => return Ok(Err(PluginError::Unsupported(detail))),
        }
        Ok(Ok(ExportedArtifact {
            filename: "out".into(),
            media_type: "text/plain".into(),
            contents: request.collection.title.unwrap_or_default().into_bytes(),
        }))
    })
}
