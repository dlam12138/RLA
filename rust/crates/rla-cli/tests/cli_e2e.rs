use std::fs;
use std::process::Command;

use serde_json::Value;
use tempfile::TempDir;

fn cli_bin() -> &'static str {
    env!("CARGO_BIN_EXE_rla-cli")
}

#[test]
fn cli_full_m1_e2e_init_doctor_search_organize_undo_export_and_jsonl_logs() {
    let temp = TempDir::new().unwrap();
    let ws = temp.path().join("workbench");

    // 1. init
    let out = Command::new(cli_bin())
        .args(["init", "--workspace"])
        .arg(&ws)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "init failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let init_json: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(init_json["paper_count"], 8);

    // 2. doctor
    let doc_out = Command::new(cli_bin())
        .args(["doctor", "--workspace"])
        .arg(&ws)
        .output()
        .unwrap();
    assert!(doc_out.status.success());
    let doc_json: Value = serde_json::from_slice(&doc_out.stdout).unwrap();
    assert_eq!(doc_json["schema_version"], 1);
    assert_eq!(doc_json["integrity_ok"], true);
    assert_eq!(doc_json["paper_count"], 8);

    // 3. search inbox before organize
    let s_out = Command::new(cli_bin())
        .args(["search", "--workspace"])
        .arg(&ws)
        .args(["--query", "$in:inbox"])
        .output()
        .unwrap();
    assert!(s_out.status.success());
    let inbox_before: Vec<Value> = serde_json::from_slice(&s_out.stdout).unwrap();
    assert_eq!(inbox_before.len(), 3);

    // 4. organize-inbox --apply
    let org_out = Command::new(cli_bin())
        .args(["organize-inbox", "--workspace"])
        .arg(&ws)
        .arg("--apply")
        .output()
        .unwrap();
    assert!(org_out.status.success());
    let org_json: Value = serde_json::from_slice(&org_out.stdout).unwrap();
    let op_id = org_json["receipts"][0]["op_id"].as_str().unwrap().to_string();

    // Inbox is now empty
    let s_after = Command::new(cli_bin())
        .args(["search", "--workspace"])
        .arg(&ws)
        .args(["--query", "$in:inbox"])
        .output()
        .unwrap();
    let inbox_after: Vec<Value> = serde_json::from_slice(&s_after.stdout).unwrap();
    assert_eq!(inbox_after.len(), 0);

    // 5. history & undo
    let hist_out = Command::new(cli_bin())
        .args(["history", "--workspace"])
        .arg(&ws)
        .output()
        .unwrap();
    assert!(hist_out.status.success());
    let hist: Vec<Value> = serde_json::from_slice(&hist_out.stdout).unwrap();
    assert_eq!(hist.len(), 1);

    let undo_out = Command::new(cli_bin())
        .args(["undo", "--workspace"])
        .arg(&ws)
        .args(["--op-id", &op_id])
        .output()
        .unwrap();
    assert!(undo_out.status.success());

    // Inbox restored back to 3 papers
    let s_restored = Command::new(cli_bin())
        .args(["search", "--workspace"])
        .arg(&ws)
        .args(["--query", "$in:inbox"])
        .output()
        .unwrap();
    let inbox_restored: Vec<Value> = serde_json::from_slice(&s_restored.stdout).unwrap();
    assert_eq!(inbox_restored.len(), 3);

    // 6. exclusive export Markdown & HTML, then refuse overwrite
    let md_path = temp.path().join("exported.md");
    let exp_md = Command::new(cli_bin())
        .args(["export", "--workspace"])
        .arg(&ws)
        .args(["--format", "markdown", "--ownership", "merged", "--output"])
        .arg(&md_path)
        .output()
        .unwrap();
    assert!(exp_md.status.success());
    let md_body = fs::read_to_string(&md_path).unwrap();
    assert!(md_body.contains("Ni-N4"));
    assert!(md_body.contains("核心启发"));

    let html_path = temp.path().join("exported.html");
    let exp_html = Command::new(cli_bin())
        .args(["export", "--workspace"])
        .arg(&ws)
        .args(["--format", "html", "--output"])
        .arg(&html_path)
        .output()
        .unwrap();
    assert!(exp_html.status.success());
    assert!(fs::read_to_string(&html_path).unwrap().contains("@media print"));

    // Repeat export to existing file MUST fail closed (exit 1)
    let exp_dup = Command::new(cli_bin())
        .args(["export", "--workspace"])
        .arg(&ws)
        .args(["--format", "markdown", "--output"])
        .arg(&md_path)
        .output()
        .unwrap();
    assert_eq!(exp_dup.status.code(), Some(1));

    // 7. Verify structured JSONL logs were written
    let log_text = fs::read_to_string(ws.join("logs").join("rla.jsonl")).unwrap();
    let log_lines: Vec<&str> = log_text.lines().filter(|l| !l.trim().is_empty()).collect();
    assert!(!log_lines.is_empty(), "expected structured JSONL log lines");
    for line in log_lines {
        let parsed: Value = serde_json::from_str(line).expect("each log line must be valid JSON");
        assert!(parsed.get("fields").is_some());
    }
}
