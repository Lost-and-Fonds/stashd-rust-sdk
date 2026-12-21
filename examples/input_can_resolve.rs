use stashd_sdk::{DecimalI64, InputOptionValue, Source, SourceValue, run_input_can_resolve};

/// The one discovered reference this Input understands, verbatim.
const REFERENCE: &str = "opaque:réf";

/// The exactly configured, ordered source-value list this Input understands:
/// `enabled: true`, `count: i64::MIN`, `label: "café"`.
fn configured_values() -> Vec<SourceValue> {
    vec![
        SourceValue {
            key: "enabled".into(),
            value: InputOptionValue::Boolean(true),
        },
        SourceValue {
            key: "count".into(),
            value: InputOptionValue::Number(DecimalI64(i64::MIN)),
        },
        SourceValue {
            key: "label".into(),
            value: InputOptionValue::Text("café".into()),
        },
    ]
}

/// Accept only the two fixture sources; everything else is declined.
fn accepts(source: &Source) -> bool {
    if source.reference.as_deref() == Some(REFERENCE) && source.values.is_empty() {
        return true;
    }
    source.reference.is_none() && source.values == configured_values()
}

fn main() -> std::io::Result<()> {
    run_input_can_resolve(8192, |source| accepts(&source))
}
