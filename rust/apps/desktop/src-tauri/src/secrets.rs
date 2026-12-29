use std::collections::BTreeMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use rla_domain::{ErrorCode, RlaError};
use serde::{Deserialize, Serialize};

use crate::diagnostics::SessionDiagnostics;

const VAULT_FILENAME: &str = "secrets.vault.json";

pub const ALLOWED_SLOTS: [&str; 5] = [
    "translator:deepseek",
    "translator:openai",
    "translator:deepl",
    "agent:custom",
    "agent:gateway",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SavedSecretsDto {
    pub cipher_label: String,
    pub secrets: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SecretSlotReceiptDto {
    pub slot: String,
    pub saved: bool,
    pub cipher_label: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct SecretVaultFile {
    #[serde(default = "default_version")]
    version: u32,
    #[serde(default)]
    entries: BTreeMap<String, String>,
}

fn default_version() -> u32 {
    1
}

pub fn cipher_label() -> &'static str {
    if cfg!(target_os = "windows") {
        "Windows DPAPI（本机当前用户加密）"
    } else {
        "本机用户隔离加密存储"
    }
}

fn validate_slot(slot: &str) -> Result<&'static str, RlaError> {
    let trimmed = slot.trim();
    ALLOWED_SLOTS
        .iter()
        .copied()
        .find(|allowed| *allowed == trimmed)
        .ok_or_else(|| {
            RlaError::new(
                ErrorCode::InvalidInput,
                format!("不支持的凭据槽位：{slot}"),
                "仅支持 translator:deepseek / translator:openai / translator:deepl / agent:custom / agent:gateway。",
            )
        })
}

fn vault_path(app_config_dir: &Path) -> PathBuf {
    app_config_dir.join(VAULT_FILENAME)
}

fn hex_encode(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

fn hex_decode(hex: &str) -> Result<Vec<u8>, RlaError> {
    let clean = hex.trim();
    if !clean.len().is_multiple_of(2) {
        return Err(RlaError::new(
            ErrorCode::StorageIntegrityError,
            "加密凭据密文长度无效",
            "请清除后重新保存该凭据。",
        ));
    }
    let mut out = Vec::with_capacity(clean.len() / 2);
    for i in (0..clean.len()).step_by(2) {
        let byte = u8::from_str_radix(&clean[i..i + 2], 16).map_err(|_| {
            RlaError::new(
                ErrorCode::StorageIntegrityError,
                "加密凭据包含非法十六进制字符",
                "请清除后重新保存该凭据。",
            )
        })?;
        out.push(byte);
    }
    Ok(out)
}

#[cfg(target_os = "windows")]
mod dpapi {
    use super::*;

    const CRYPTPROTECT_UI_FORBIDDEN: u32 = 0x01;
    const ENTROPY: &[u8] = b"rla-desktop-secret-vault-v1";

    #[repr(C)]
    struct DataBlob {
        cb_data: u32,
        pb_data: *mut u8,
    }

    #[link(name = "crypt32")]
    extern "system" {
        fn CryptProtectData(
            p_data_in: *const DataBlob,
            sz_data_descr: *const u16,
            p_optional_entropy: *const DataBlob,
            pv_reserved: *mut core::ffi::c_void,
            p_prompt_struct: *mut core::ffi::c_void,
            dw_flags: u32,
            p_data_out: *mut DataBlob,
        ) -> i32;
        fn CryptUnprotectData(
            p_data_in: *const DataBlob,
            ppsz_data_descr: *mut *mut u16,
            p_optional_entropy: *const DataBlob,
            pv_reserved: *mut core::ffi::c_void,
            p_prompt_struct: *mut core::ffi::c_void,
            dw_flags: u32,
            p_data_out: *mut DataBlob,
        ) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn LocalFree(hmem: *mut core::ffi::c_void) -> *mut core::ffi::c_void;
    }

    pub(super) fn protect(plain: &[u8], _app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
        let len_in = u32::try_from(plain.len()).map_err(|_| {
            RlaError::new(ErrorCode::InvalidInput, "API Key 过长", "请检查输入内容。")
        })?;
        let len_ent = u32::try_from(ENTROPY.len()).unwrap_or(0);
        let in_blob = DataBlob {
            cb_data: len_in,
            pb_data: plain.as_ptr().cast_mut(),
        };
        let ent_blob = DataBlob {
            cb_data: len_ent,
            pb_data: ENTROPY.as_ptr().cast_mut(),
        };
        let mut out_blob = DataBlob {
            cb_data: 0,
            pb_data: core::ptr::null_mut(),
        };
        let ok = unsafe {
            CryptProtectData(
                &in_blob,
                core::ptr::null(),
                &ent_blob,
                core::ptr::null_mut(),
                core::ptr::null_mut(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 || out_blob.pb_data.is_null() {
            return Err(RlaError::new(
                ErrorCode::IoError,
                "Windows DPAPI 加密 API Key 失败",
                "请确认当前 Windows 用户凭据服务正常。",
            ));
        }
        let slice = unsafe {
            core::slice::from_raw_parts(out_blob.pb_data, out_blob.cb_data as usize)
        };
        let copy = slice.to_vec();
        unsafe {
            LocalFree(out_blob.pb_data.cast());
        }
        Ok(copy)
    }

    pub(super) fn unprotect(cipher: &[u8], _app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
        let len_in = u32::try_from(cipher.len()).map_err(|_| {
            RlaError::new(
                ErrorCode::StorageIntegrityError,
                "加密凭据密文溢出",
                "请重新保存凭据。",
            )
        })?;
        let len_ent = u32::try_from(ENTROPY.len()).unwrap_or(0);
        let in_blob = DataBlob {
            cb_data: len_in,
            pb_data: cipher.as_ptr().cast_mut(),
        };
        let ent_blob = DataBlob {
            cb_data: len_ent,
            pb_data: ENTROPY.as_ptr().cast_mut(),
        };
        let mut out_blob = DataBlob {
            cb_data: 0,
            pb_data: core::ptr::null_mut(),
        };
        let ok = unsafe {
            CryptUnprotectData(
                &in_blob,
                core::ptr::null_mut(),
                &ent_blob,
                core::ptr::null_mut(),
                core::ptr::null_mut(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 || out_blob.pb_data.is_null() {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "Windows DPAPI 解密本地凭据失败",
                "若更换了系统用户或机器，请重新填写并保存 API Key。",
            ));
        }
        let slice = unsafe {
            core::slice::from_raw_parts(out_blob.pb_data, out_blob.cb_data as usize)
        };
        let copy = slice.to_vec();
        unsafe {
            LocalFree(out_blob.pb_data.cast());
        }
        Ok(copy)
    }
}

#[cfg(not(target_os = "windows"))]
mod unix_vault {
    use super::*;
    use rla_domain::compute_sha256_hex;
    use std::os::unix::fs::PermissionsExt;

    fn ensure_or_read_key(app_config_dir: &Path) -> Result<[u8; 32], RlaError> {
        let key_path = app_config_dir.join(".secrets.key");
        if key_path.exists() {
            let bytes = fs::read(&key_path).map_err(|e| {
                RlaError::new(ErrorCode::IoError, format!("读取密钥文件失败：{e}"), "检查配置目录权限。")
            })?;
            if bytes.len() == 32 {
                let mut arr = [0u8; 32];
                arr.copy_from_slice(&bytes);
                return Ok(arr);
            }
        }
        fs::create_dir_all(app_config_dir).map_err(|e| {
            RlaError::new(ErrorCode::IoError, format!("创建配置目录失败：{e}"), "检查写入权限。")
        })?;
        let seed = format!(
            "rla-vault-{}-{:?}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos(),
            app_config_dir
        );
        let hex = compute_sha256_hex(seed.as_bytes());
        let decoded = hex_decode(&hex)?;
        let mut arr = [0u8; 32];
        arr.copy_from_slice(&decoded[..32]);
        fs::write(&key_path, arr).map_err(|e| {
            RlaError::new(ErrorCode::IoError, format!("写入密钥文件失败：{e}"), "检查配置目录权限。")
        })?;
        let _ = fs::set_permissions(&key_path, fs::Permissions::from_mode(0o600));
        Ok(arr)
    }

    fn keystream(key: &[u8; 32], len: usize) -> Vec<u8> {
        let mut stream = Vec::with_capacity(len);
        let mut ctr = 0u64;
        while stream.len() < len {
            let mut input = Vec::with_capacity(40);
            input.extend_from_slice(key);
            input.extend_from_slice(&ctr.to_le_bytes());
            let hex = compute_sha256_hex(&input);
            if let Ok(block) = hex_decode(&hex) {
                stream.extend_from_slice(&block);
            } else {
                break;
            }
            ctr += 1;
        }
        stream.truncate(len);
        stream
    }

    pub(super) fn protect(plain: &[u8], app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
        let key = ensure_or_read_key(app_config_dir)?;
        let ks = keystream(&key, plain.len());
        Ok(plain.iter().zip(ks.iter()).map(|(a, b)| a ^ b).collect())
    }

    pub(super) fn unprotect(cipher: &[u8], app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
        let key = ensure_or_read_key(app_config_dir)?;
        let ks = keystream(&key, cipher.len());
        Ok(cipher.iter().zip(ks.iter()).map(|(a, b)| a ^ b).collect())
    }
}

fn protect_bytes(plain: &[u8], app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
    #[cfg(target_os = "windows")]
    {
        dpapi::protect(plain, app_config_dir)
    }
    #[cfg(not(target_os = "windows"))]
    {
        unix_vault::protect(plain, app_config_dir)
    }
}

fn unprotect_bytes(cipher: &[u8], app_config_dir: &Path) -> Result<Vec<u8>, RlaError> {
    #[cfg(target_os = "windows")]
    {
        dpapi::unprotect(cipher, app_config_dir)
    }
    #[cfg(not(target_os = "windows"))]
    {
        unix_vault::unprotect(cipher, app_config_dir)
    }
}

fn read_vault_file(app_config_dir: &Path) -> Result<SecretVaultFile, RlaError> {
    let path = vault_path(app_config_dir);
    if !path.exists() {
        return Ok(SecretVaultFile {
            version: 1,
            entries: BTreeMap::new(),
        });
    }
    let raw = fs::read_to_string(&path).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("读取加密凭据库失败：{e}"),
            "检查本地应用配置目录读取权限。",
        )
    })?;
    serde_json::from_str::<SecretVaultFile>(&raw).map_err(|e| {
        RlaError::new(
            ErrorCode::StorageIntegrityError,
            format!("解析加密凭据库 JSON 失败：{e}"),
            "可删除损坏的 secrets.vault.json 后重新保存 Key。",
        )
    })
}

fn write_vault_file_atomic(app_config_dir: &Path, vault: &SecretVaultFile) -> Result<(), RlaError> {
    fs::create_dir_all(app_config_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建本地应用配置目录失败：{e}"),
            "检查写入权限。",
        )
    })?;
    let path = vault_path(app_config_dir);
    let tmp = app_config_dir.join("secrets.vault.json.tmp");
    let json = serde_json::to_string_pretty(vault).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("序列化凭据库失败：{e}"),
            "请重试。",
        )
    })?;
    {
        let mut f = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&tmp)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("写入凭据临时文件失败：{e}"),
                    "检查磁盘空间和权限。",
                )
            })?;
        f.write_all(json.as_bytes()).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("写入凭据内容失败：{e}"),
                "检查磁盘空间。",
            )
        })?;
        let _ = f.sync_all();
    }
    #[cfg(not(target_os = "windows"))]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600));
    }
    if path.exists() {
        let _ = fs::remove_file(&path);
    }
    fs::rename(&tmp, &path).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        RlaError::new(
            ErrorCode::IoError,
            format!("保存加密凭据文件失败：{e}"),
            "检查配置目录权限。",
        )
    })?;
    Ok(())
}

pub fn load_all_secrets(app_config_dir: &Path) -> Result<SavedSecretsDto, RlaError> {
    let vault = read_vault_file(app_config_dir)?;
    let mut secrets = BTreeMap::new();
    for (slot, cipher_hex) in &vault.entries {
        if !ALLOWED_SLOTS.contains(&slot.as_str()) {
            continue;
        }
        match hex_decode(cipher_hex)
            .and_then(|bytes| unprotect_bytes(&bytes, app_config_dir))
            .and_then(|plain| {
                String::from_utf8(plain).map_err(|_| {
                    RlaError::new(
                        ErrorCode::StorageIntegrityError,
                        "凭据明文不是有效 UTF-8",
                        "请重新保存该 Key。",
                    )
                })
            }) {
            Ok(plain) if !plain.trim().is_empty() => {
                secrets.insert(slot.clone(), plain);
            }
            Ok(_) => {}
            Err(e) => {
                SessionDiagnostics::global().record(
                    "app",
                    "warn",
                    format!("跳过无法解密的本地凭据槽位 {slot}：{}", e.message),
                    None,
                );
            }
        }
    }
    Ok(SavedSecretsDto {
        cipher_label: cipher_label().to_string(),
        secrets,
    })
}

pub fn load_secret(app_config_dir: &Path, slot: &str) -> Result<Option<String>, RlaError> {
    let valid_slot = validate_slot(slot)?;
    let vault = read_vault_file(app_config_dir)?;
    let Some(cipher_hex) = vault.entries.get(valid_slot) else {
        return Ok(None);
    };
    let cipher = hex_decode(cipher_hex)?;
    let plain = unprotect_bytes(&cipher, app_config_dir)?;
    let s = String::from_utf8(plain).map_err(|_| {
        RlaError::new(
            ErrorCode::StorageIntegrityError,
            "凭据明文编码无效",
            "请重新保存该 API Key。",
        )
    })?;
    let trimmed = s.trim().to_string();
    if trimmed.is_empty() {
        Ok(None)
    } else {
        Ok(Some(trimmed))
    }
}

pub fn save_secret(
    app_config_dir: &Path,
    slot: &str,
    value: &str,
) -> Result<SecretSlotReceiptDto, RlaError> {
    let valid_slot = validate_slot(slot)?;
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return clear_secret(app_config_dir, valid_slot);
    }

    let mut vault = read_vault_file(app_config_dir)?;
    let protected = protect_bytes(trimmed.as_bytes(), app_config_dir)?;
    vault
        .entries
        .insert(valid_slot.to_string(), hex_encode(&protected));
    write_vault_file_atomic(app_config_dir, &vault)?;

    SessionDiagnostics::global().record(
        "app",
        "info",
        format!("已加密保存本地 API Key（槽位：{valid_slot}）"),
        Some(cipher_label()),
    );

    Ok(SecretSlotReceiptDto {
        slot: valid_slot.to_string(),
        saved: true,
        cipher_label: cipher_label().to_string(),
        message: format!("已使用 {} 加密保存，下次打开自动复用", cipher_label()),
    })
}

pub fn clear_secret(app_config_dir: &Path, slot: &str) -> Result<SecretSlotReceiptDto, RlaError> {
    let valid_slot = validate_slot(slot)?;
    let mut vault = read_vault_file(app_config_dir)?;
    vault.entries.remove(valid_slot);
    write_vault_file_atomic(app_config_dir, &vault)?;

    SessionDiagnostics::global().record(
        "app",
        "info",
        format!("已清除本地加密 API Key（槽位：{valid_slot}）"),
        None,
    );

    Ok(SecretSlotReceiptDto {
        slot: valid_slot.to_string(),
        saved: false,
        cipher_label: cipher_label().to_string(),
        message: "已清除本机保存的 API Key".to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn dpapi_vault_encrypts_at_rest_roundtrips_and_clears_slot() {
        let dir = TempDir::new().unwrap();
        let cfg = dir.path();
        let raw_secret = "sk-test-secret-1234567890";

        let receipt = save_secret(cfg, "translator:deepseek", raw_secret).unwrap();
        assert!(receipt.saved);

        let disk_text = fs::read_to_string(cfg.join(VAULT_FILENAME)).unwrap();
        assert!(
            !disk_text.contains(raw_secret),
            "plaintext secret must never appear in secrets.vault.json"
        );
        assert!(disk_text.contains("translator:deepseek"));

        let loaded_one = load_secret(cfg, "translator:deepseek").unwrap();
        assert_eq!(loaded_one.as_deref(), Some(raw_secret));

        let loaded_all = load_all_secrets(cfg).unwrap();
        assert_eq!(
            loaded_all.secrets.get("translator:deepseek").map(String::as_str),
            Some(raw_secret)
        );

        let cleared = clear_secret(cfg, "translator:deepseek").unwrap();
        assert!(!cleared.saved);
        assert_eq!(load_secret(cfg, "translator:deepseek").unwrap(), None);

        let invalid = save_secret(cfg, "unknown:slot", "abc").unwrap_err();
        assert_eq!(invalid.code, ErrorCode::InvalidInput);
    }
}
