//! Held-back test for the `float-to-int-limit` fix-bench case.
use std::process::Command;

#[test]
fn float_to_int_limit() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-float_to_int_limit-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"print(int(-9223372036854775808.0))
print(int(9223372036854775808.0))
print("unreachable")
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert!(!out.status.success(), "the overflow must stop the program");
    assert!(
        String::from_utf8_lossy(&out.stderr).contains("OverflowError"),
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"-9223372036854775808
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

