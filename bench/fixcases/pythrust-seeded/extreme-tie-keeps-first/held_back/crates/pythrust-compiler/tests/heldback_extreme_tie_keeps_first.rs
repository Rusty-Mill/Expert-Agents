//! Held-back test for the `extreme-tie-keeps-first` fix-bench case.
use std::process::Command;

#[test]
fn extreme_tie_keeps_first() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-extreme_tie_keeps_first-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"print(min(0.0, -0.0))
print(min(-0.0, 0.0))
print(max(0.0, -0.0))
print(max(-0.0, 0.0))
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"0.0
-0.0
0.0
-0.0
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

