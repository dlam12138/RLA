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

fn check_candidate_path(path: &Path) -> Option<PathBuf> {
    if path.is_file() {
        return Some(path.to_path_buf());
    }
    #[cfg(target_os = "windows")]
    if path.extension().is_none() {
        for ext in ["exe", "cmd", "bat"] {
            let mut with_ext = path.as_os_str().to_os_string();
            with_ext.push(".");
            with_ext.push(ext);
            let p = PathBuf::from(with_ext);
            if p.is_file() {
                return Some(p);
            }
        }
    }
    None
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
}
