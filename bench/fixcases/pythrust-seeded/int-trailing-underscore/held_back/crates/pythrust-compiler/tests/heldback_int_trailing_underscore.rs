//! Held-back test for the `int-trailing-underscore` fix-bench case.
use std::process::Command;

#[test]
fn int_trailing_underscore() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-int_trailing_underscore-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"try:
    print(int("12_"))
except ValueError:
    print("bad")
print(int("1_000"))
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"bad
1000
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

