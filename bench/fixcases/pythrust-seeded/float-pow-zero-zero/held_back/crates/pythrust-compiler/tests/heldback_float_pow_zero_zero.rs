//! Held-back test for the `float-pow-zero-zero` fix-bench case.
use std::process::Command;

#[test]
fn float_pow_zero_zero() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-float_pow_zero_zero-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"print(0.0 ** 0.0)
print(0.0 ** 2.0)
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"1.0
0.0
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

