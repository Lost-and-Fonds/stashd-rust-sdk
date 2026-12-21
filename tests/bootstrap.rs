use stashd_sdk::run_collection_export;
use std::io::ErrorKind;

#[test]
fn invalid_local_budget_fails_before_any_io() {
    for maximum in [0, 4095] {
        let error = run_collection_export(maximum, |_, _| unreachable!()).unwrap_err();
        assert_eq!(error.kind(), ErrorKind::InvalidInput);
    }
}
