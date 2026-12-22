//! Held-back test for the `float-pow-infinite-exponent` fix-bench case.
use std::process::Command;

#[test]
fn float_pow_infinite_exponent() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-float_pow_infinite_exponent-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"print(2.0 ** float("inf"))
print(0.5 ** float("-inf"))
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"inf
inf
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

