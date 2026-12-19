use std::path::{Path, PathBuf};
use std::process::Command;

pub fn split_command_line(input: &str) -> Vec<String> {
    let mut args = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut in_token = false;
    let mut chars = input.chars().peekable();

    while let Some(ch) = chars.next() {
        match quote {
            Some(q) => {
                if ch == '\\' && chars.peek() == Some(&q) {
                    if let Some(next_ch) = chars.next() {
                        current.push(next_ch);
                    }
                } else if ch == q {
                    quote = None;
                } else {
                    current.push(ch);
                }
            }
            None => {
                if ch == '"' || ch == '\'' {
                    quote = Some(ch);
                    in_token = true;
                } else if ch.is_whitespace() {
                    if in_token {
                        args.push(std::mem::take(&mut current));
                        in_token = false;
                    }
                } else {
                    current.push(ch);
                    in_token = true;
                }
            }
        }
    }
    if in_token {
        args.push(current);
    }
    args
}

#[cfg(target_os = "windows")]
fn is_pe_executable(path: &Path) -> bool {
    use std::io::Read;
    let Ok(mut f) = std::fs::File::open(path) else {
        return false;
    };
    let mut magic = [0u8; 2];
    f.read_exact(&mut magic).is_ok() && magic == *b"MZ"
}

fn check_candidate_path(path: &Path) -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        let ext_lower = path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase());

        if ext_lower.is_none() {
            // Prefer native Windows executables and .cmd/.bat launchers over extensionless npm POSIX shims
            for ext in ["exe", "com", "cmd", "bat"] {
                let mut with_ext = path.as_os_str().to_os_string();
                with_ext.push(".");
                with_ext.push(ext);
                let p = PathBuf::from(with_ext);
                if p.is_file() {
                    return Some(p);
                }
            }
            if path.is_file() && is_pe_executable(path) {
                return Some(path.to_path_buf());
            }
            return None;
        }

        if matches!(ext_lower.as_deref(), Some("ps1" | "sh")) {
            let stem_path = path.with_extension("");
            for ext in ["exe", "com", "cmd", "bat"] {
                let cand = stem_path.with_extension(ext);
                if cand.is_file() {
                    return Some(cand);
                }
            }
            return None;
        }

        if path.is_file() {
            return Some(path.to_path_buf());
        }
        None
    }
    #[cfg(not(target_os = "windows"))]
    {
        if path.is_file() {
            Some(path.to_path_buf())
        } else {
            None
        }
    }
}

pub fn resolve_executable(program: &str) -> Option<PathBuf> {
    let trimmed = program.trim();
    if trimmed.is_empty() {
        return None;
    }
    let direct = Path::new(trimmed);
    if trimmed.contains('\\') || trimmed.contains('/') {
        return check_candidate_path(direct);
    }
    let path_var = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path_var) {
        let candidate = dir.join(trimmed);
        if let Some(found) = check_candidate_path(&candidate) {
            return Some(found);
        }
    }
    None
}

pub fn build_background_command(resolved: &Path, args: &[String]) -> Command {
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let is_batch = resolved
            .extension()
            .and_then(|s| s.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("cmd") || ext.eq_ignore_ascii_case("bat"));
        let mut cmd = if is_batch {
            let mut c = Command::new("cmd.exe");
            c.arg("/D").arg("/C").arg(resolved);
            c.args(args);
            c
        } else {
            let mut c = Command::new(resolved);
            c.args(args);
            c
        };
        cmd.creation_flags(CREATE_NO_WINDOW);
        cmd
    }
    #[cfg(not(target_os = "windows"))]
    {
        let mut cmd = Command::new(resolved);
        cmd.args(args);
        cmd
    }
}

fn normalize_single_proxy_endpoint(raw: &str, default_scheme: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return None;
    }
    let lower = trimmed.to_ascii_lowercase();
    if lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("socks4://")
        || lower.starts_with("socks5://")
        || lower.starts_with("socks5h://")
    {
        Some(trimmed.to_string())
    } else {
        Some(format!("{default_scheme}://{trimmed}"))
    }
}

pub fn parse_windows_proxy_server(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    if trimmed.contains('=') {
        let mut https_ep = None;
        let mut http_ep = None;
        let mut socks_ep = None;
        for part in trimmed.split(';') {
            let Some((proto, addr)) = part.split_once('=') else {
                continue;
            };
            let p_low = proto.trim().to_ascii_lowercase();
            if p_low == "https" {
                https_ep = normalize_single_proxy_endpoint(addr, "http");
            } else if p_low == "http" {
                http_ep = normalize_single_proxy_endpoint(addr, "http");
            } else if p_low.starts_with("socks") {
                socks_ep = normalize_single_proxy_endpoint(addr, "socks5h");
            }
        }
        return https_ep.or(http_ep).or(socks_ep);
    }
    normalize_single_proxy_endpoint(trimmed, "http")
}

#[cfg(any(not(target_os = "windows"), test))]
pub fn collect_unix_descendant_pids(ps_output: &str, root_pid: u32) -> Vec<u32> {
    let mut children_by_ppid: std::collections::HashMap<u32, Vec<u32>> =
        std::collections::HashMap::new();
    for line in ps_output.lines() {
        let mut parts = line.split_whitespace();
        let (Some(pid_s), Some(ppid_s)) = (parts.next(), parts.next()) else {
            continue;
        };
        if let (Ok(pid), Ok(ppid)) = (pid_s.parse::<u32>(), ppid_s.parse::<u32>()) {
            if pid > 0 && pid != ppid {
                children_by_ppid.entry(ppid).or_default().push(pid);
            }
        }
    }

    // BFS from root_pid (cycle-safe), then reverse so descendants are terminated bottom-up
    let mut visited = std::collections::HashSet::new();
    let mut queue = std::collections::VecDeque::new();
    let mut descendants = Vec::new();
    visited.insert(root_pid);
    queue.push_back(root_pid);

    while let Some(parent) = queue.pop_front() {
        if let Some(children) = children_by_ppid.get(&parent) {
            for &child in children {
                if visited.insert(child) {
                    descendants.push(child);
                    queue.push_back(child);
                }
            }
        }
    }
    descendants.reverse();
    descendants
}

pub fn terminate_process_tree(pid: u32) {
    if pid == 0 {
        return;
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Stdio;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let pid_str = pid.to_string();
        let _ = Command::new("taskkill.exe")
            .args(["/PID", &pid_str, "/T", "/F"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .output();
    }
    #[cfg(not(target_os = "windows"))]
    {
        use std::process::Stdio;
        use std::time::Duration;
        let kill_bin = resolve_executable("kill");
        if let (Some(ps_bin), Some(kill_path)) = (resolve_executable("ps"), kill_bin.as_ref()) {
            let ps_out = build_background_command(
                &ps_bin,
                &["-eo".to_string(), "pid=,ppid=".to_string()],
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .output()
            .ok();
            let mut targets = ps_out
                .map(|o| {
                    let txt = String::from_utf8_lossy(&o.stdout);
                    collect_unix_descendant_pids(&txt, pid)
                })
                .unwrap_or_default();
            targets.push(pid);

            let mut term_args = vec!["-TERM".to_string()];
            term_args.extend(targets.iter().map(|p| p.to_string()));
            let _ = build_background_command(kill_path, &term_args)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();

            std::thread::sleep(Duration::from_millis(60));

            let mut kill_args = vec!["-KILL".to_string()];
            kill_args.extend(targets.iter().map(|p| p.to_string()));
            let _ = build_background_command(kill_path, &kill_args)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
        } else {
            if let Some(pkill_bin) = resolve_executable("pkill") {
                let _ = build_background_command(
                    &pkill_bin,
                    &["-KILL".to_string(), "-P".to_string(), pid.to_string()],
                )
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
            }
            if let Some(kill_path) = kill_bin.as_ref() {
                let _ = build_background_command(
                    kill_path,
                    &["-KILL".to_string(), pid.to_string()],
                )
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
            }
        }
    }
}

#[cfg(any(target_os = "macos", test))]
pub fn parse_macos_scutil_proxy(raw: &str) -> Option<String> {
    let mut map = std::collections::HashMap::new();
    for line in raw.lines() {
        let Some((k, v)) = line.split_once(':') else {
            continue;
        };
        let key = k.trim();
        let val = v.trim();
        if !key.is_empty() && !val.is_empty() {
            map.insert(key, val);
        }
    }
    let build = |enable_key: &str, host_key: &str, port_key: &str, scheme: &str| {
        if map.get(enable_key).copied() != Some("1") {
            return None;
        }
        let host = map.get(host_key).copied()?.trim();
        if host.is_empty() {
            return None;
        }
        let port = map.get(port_key).copied().map(str::trim).unwrap_or("");
        let endpoint = if !port.is_empty() && port.chars().all(|c| c.is_ascii_digit()) {
            format!("{host}:{port}")
        } else {
            host.to_string()
        };
        normalize_single_proxy_endpoint(&endpoint, scheme)
    };
    build("HTTPSEnable", "HTTPSProxy", "HTTPSPort", "http")
        .or_else(|| build("HTTPEnable", "HTTPProxy", "HTTPPort", "http"))
        .or_else(|| build("SOCKSEnable", "SOCKSProxy", "SOCKSPort", "socks5h"))
}

#[cfg(any(target_os = "linux", test))]
pub fn parse_gsettings_proxy(
    mode: &str,
    https_host: &str,
    https_port: &str,
    http_host: &str,
    http_port: &str,
    socks_host: &str,
    socks_port: &str,
) -> Option<String> {
    let clean_mode = mode.trim().trim_matches('\'').trim_matches('"');
    if !clean_mode.eq_ignore_ascii_case("manual") {
        return None;
    }
    let build = |raw_host: &str, raw_port: &str, scheme: &str| {
        let host = raw_host.trim().trim_matches('\'').trim_matches('"');
        if host.is_empty() {
            return None;
        }
        let port = raw_port.trim().trim_matches('\'').trim_matches('"');
        let endpoint = if !port.is_empty()
            && port != "0"
            && port.chars().all(|c| c.is_ascii_digit())
        {
            format!("{host}:{port}")
        } else {
            host.to_string()
        };
        normalize_single_proxy_endpoint(&endpoint, scheme)
    };
    build(https_host, https_port, "http")
        .or_else(|| build(http_host, http_port, "http"))
        .or_else(|| build(socks_host, socks_port, "socks5h"))
}

pub fn detect_system_proxy() -> Option<String> {
    for key in [
        "HTTPS_PROXY",
        "https_proxy",
        "ALL_PROXY",
        "all_proxy",
        "HTTP_PROXY",
        "http_proxy",
    ] {
        if let Ok(val) = std::env::var(key) {
            if let Some(clean) = parse_windows_proxy_endpoint_or_raw(&val) {
                return Some(clean);
            }
        }
    }

    #[cfg(target_os = "windows")]
    {
        use std::process::Stdio;
        let reg = resolve_executable("reg")?;
        let out = build_background_command(
            &reg,
            &[
                "query".to_string(),
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings".to_string(),
            ],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .ok()?;
        if !out.status.success() {
            return None;
        }
        let text = String::from_utf8_lossy(&out.stdout);
        let mut enabled = false;
        let mut server_val: Option<String> = None;
        for line in text.lines() {
            let trimmed = line.trim();
            if trimmed.starts_with("ProxyEnable") {
                enabled = trimmed
                    .split_whitespace()
                    .last()
                    .is_some_and(|v| v == "0x1" || v == "1");
            } else if let Some(rest) = trimmed.strip_prefix("ProxyServer") {
                if let Some((_, val)) = rest.split_once("REG_SZ") {
                    server_val = Some(val.trim().to_string());
                }
            }
        }
        if enabled {
            if let Some(raw_srv) = server_val {
                return parse_windows_proxy_server(&raw_srv);
            }
        }
    }

    #[cfg(target_os = "macos")]
    {
        use std::process::Stdio;
        let scutil = resolve_executable("scutil")?;
        let out = build_background_command(&scutil, &["--proxy".to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .output()
            .ok()?;
        if out.status.success() {
            let text = String::from_utf8_lossy(&out.stdout);
            return parse_macos_scutil_proxy(&text);
        }
    }

    #[cfg(target_os = "linux")]
    {
        use std::process::Stdio;
        let gsettings = resolve_executable("gsettings")?;
        let read_key = |schema: &str, key: &str| -> String {
            build_background_command(
                &gsettings,
                &["get".to_string(), schema.to_string(), key.to_string()],
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .output()
            .ok()
            .filter(|o| o.status.success())
            .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
            .unwrap_or_default()
        };
        let mode = read_key("org.gnome.system.proxy", "mode");
        if mode.trim().trim_matches('\'').eq_ignore_ascii_case("manual") {
            return parse_gsettings_proxy(
                &mode,
                &read_key("org.gnome.system.proxy.https", "host"),
                &read_key("org.gnome.system.proxy.https", "port"),
                &read_key("org.gnome.system.proxy.http", "host"),
                &read_key("org.gnome.system.proxy.http", "port"),
                &read_key("org.gnome.system.proxy.socks", "host"),
                &read_key("org.gnome.system.proxy.socks", "port"),
            );
        }
    }

    None
}

fn parse_windows_proxy_endpoint_or_raw(val: &str) -> Option<String> {
    parse_windows_proxy_server(val)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn split_command_line_preserves_windows_paths_and_quotes() {
        let args = split_command_line(r#""C:\Program Files\Agent\dsh.exe" --profile acp --cwd 'E:\Research Papers'"#);
        assert_eq!(
            args,
            vec![
                r"C:\Program Files\Agent\dsh.exe",
                "--profile",
                "acp",
                "--cwd",
                r"E:\Research Papers",
            ]
        );
    }

    #[test]
    fn windows_resolution_prefers_cmd_over_extensionless_npm_shim() {
        let dir = tempfile::TempDir::new().unwrap();
        let shim = dir.path().join("dsh");
        let cmd = dir.path().join("dsh.cmd");
        std::fs::write(&shim, "#!/bin/sh\necho shim\n").unwrap();
        std::fs::write(&cmd, "@echo off\r\n").unwrap();

        let resolved = check_candidate_path(&shim).unwrap();
        if cfg!(target_os = "windows") {
            assert_eq!(resolved, cmd);
        } else {
            assert_eq!(resolved, shim);
        }
    }

    #[test]
    fn parse_windows_proxy_server_handles_bare_url_and_per_protocol_formats() {
        assert_eq!(
            parse_windows_proxy_server("127.0.0.1:10808").as_deref(),
            Some("http://127.0.0.1:10808")
        );
        assert_eq!(
            parse_windows_proxy_server("http://127.0.0.1:7890").as_deref(),
            Some("http://127.0.0.1:7890")
        );
        assert_eq!(
            parse_windows_proxy_server("http=127.0.0.1:7890;https=127.0.0.1:7891;socks=127.0.0.1:1080").as_deref(),
            Some("http://127.0.0.1:7891")
        );
        assert_eq!(
            parse_windows_proxy_server("socks=127.0.0.1:1080").as_deref(),
            Some("socks5h://127.0.0.1:1080")
        );
        assert_eq!(parse_windows_proxy_server(""), None);
    }

    #[test]
    fn collect_unix_descendant_pids_orders_bottom_up_and_handles_cycles() {
        let ps_out = "\
  100     1\n\
  101   100\n\
  102   100\n\
  201   101\n\
  202   201\n\
  300   999\n\
  400   401\n\
  401   400\n";
        let desc = collect_unix_descendant_pids(ps_out, 100);
        assert!(!desc.contains(&100));
        assert!(!desc.contains(&300));
        assert!(!desc.contains(&400));
        assert_eq!(desc.len(), 4);
        // Deepest child 202 must come before 201 and 101
        let pos = |p: u32| desc.iter().position(|&x| x == p).unwrap();
        assert!(pos(202) < pos(201));
        assert!(pos(201) < pos(101));
        assert!(desc.contains(&102));
    }

    #[test]
    fn parse_macos_scutil_proxy_prefers_https_then_http_then_socks() {
        let sample = "\
<dictionary> {\n\
  ExceptionsList : <array> {\n\
    0 : *.local\n\
  }\n\
  HTTPEnable : 1\n\
  HTTPPort : 7890\n\
  HTTPProxy : 127.0.0.1\n\
  HTTPSEnable : 1\n\
  HTTPSPort : 7891\n\
  HTTPSProxy : 127.0.0.1\n\
  SOCKSEnable : 1\n\
  SOCKSPort : 7892\n\
  SOCKSProxy : 127.0.0.1\n\
}\n";
        assert_eq!(
            parse_macos_scutil_proxy(sample).as_deref(),
            Some("http://127.0.0.1:7891")
        );
        let socks_only = "HTTPEnable : 0\nHTTPSEnable : 0\nSOCKSEnable : 1\nSOCKSProxy : 127.0.0.1\nSOCKSPort : 1080\n";
        assert_eq!(
            parse_macos_scutil_proxy(socks_only).as_deref(),
            Some("socks5h://127.0.0.1:1080")
        );
        assert_eq!(parse_macos_scutil_proxy("HTTPEnable : 0\n"), None);
    }

    #[test]
    fn parse_gsettings_proxy_respects_mode_and_priority() {
        assert_eq!(
            parse_gsettings_proxy("'none'", "'127.0.0.1'", "7890", "", "0", "", "0"),
            None
        );
        assert_eq!(
            parse_gsettings_proxy(
                "'manual'",
                "'127.0.0.1'",
                "7891",
                "'127.0.0.1'",
                "7890",
                "'127.0.0.1'",
                "1080"
            )
            .as_deref(),
            Some("http://127.0.0.1:7891")
        );
        assert_eq!(
            parse_gsettings_proxy("'manual'", "''", "0", "''", "0", "'127.0.0.1'", "1080").as_deref(),
            Some("socks5h://127.0.0.1:1080")
        );
    }
}
