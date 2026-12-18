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
}
