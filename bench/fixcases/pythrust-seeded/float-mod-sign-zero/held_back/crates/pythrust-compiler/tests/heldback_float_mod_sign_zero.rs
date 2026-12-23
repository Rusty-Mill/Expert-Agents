//! Held-back test for the `float-mod-sign-zero` fix-bench case.
use std::process::Command;

#[test]
fn float_mod_sign_zero() {
    let dir = std::env::temp_dir().join(format!("pythrust-heldback-float_mod_sign_zero-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("input.pyr");
    std::fs::write(&path, r####"print(4.0 % -2.0)
print(-4.0 % 2.0)
print(0.0 % -3.0)
"####).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_pythrust")).arg("run").arg(&path).output().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        r####"-0.0
0.0
-0.0
"####,
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

