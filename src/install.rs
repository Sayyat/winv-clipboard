//! Installation copies one executable. Python is used only by explicit rollback
//! when migrating an existing Python installation.
use anyhow::{Context, Result, bail};
use gio::prelude::*;
use serde::{Deserialize, Serialize};
use std::{
    fs,
    os::unix::fs::{OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::Duration,
};
#[derive(Serialize, Deserialize)]
struct SavedFile {
    path: PathBuf,
    bytes: Option<Vec<u8>>,
    mode: u32,
}
#[derive(Serialize, Deserialize)]
struct Backup {
    files: Vec<SavedFile>,
    command: Option<String>,
    #[serde(default)]
    binding: Option<String>,
    #[serde(default)]
    name: Option<String>,
    #[serde(default)]
    shortcuts: Option<crate::shortcuts::GnomeSnapshot>,
    paths: Vec<String>,
}
fn config() -> PathBuf {
    std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".config"))
}
fn home() -> PathBuf {
    PathBuf::from(std::env::var_os("HOME").expect("HOME is set"))
}
fn paths() -> (PathBuf, PathBuf, PathBuf) {
    let bin = std::env::var_os("WINV_BIN_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".local/bin"));
    let data = crate::data_directory().parent().unwrap().to_owned();
    (
        bin.join("winv-clipboard"),
        config().join("autostart/winv-clipboard.desktop"),
        data.join("applications/winv-clipboard.desktop"),
    )
}
fn atomic(path: &Path, bytes: &[u8], mode: u32) -> Result<()> {
    fs::create_dir_all(path.parent().context("No parent directory")?)?;
    let temporary = path.with_extension(format!("tmp-{}", std::process::id()));
    let mut file = fs::OpenOptions::new()
        .create(true)
        .truncate(true)
        .write(true)
        .mode(mode)
        .open(&temporary)?;
    use std::io::Write;
    file.write_all(bytes)?;
    file.sync_all()?;
    fs::set_permissions(&temporary, fs::Permissions::from_mode(mode))?;
    fs::rename(temporary, path)?;
    Ok(())
}
fn settings() -> Option<(gio::Settings, gio::Settings)> {
    crate::shortcuts::gnome_settings()
}

fn shell_quote(value: &str) -> String {
    format!("'{}'", value.replace('\'', "'\\''"))
}
fn desktop_quote(path: &Path) -> String {
    format!(
        "\"{}\"",
        path.to_string_lossy()
            .replace('\\', "\\\\")
            .replace('"', "\\\"")
            .replace('`', "\\`")
            .replace('$', "\\$")
            .replace('%', "%%")
    )
}
fn stop(binary: &Path) -> Result<()> {
    let output = Command::new(binary).arg("--quit").output()?;
    if !output.status.success() {
        bail!(
            "Could not stop the current clipboard service: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    }
    // GApplication releases its session bus name during shutdown.
    thread::sleep(Duration::from_millis(400));
    Ok(())
}
fn start(binary: &Path) -> Result<()> {
    let directory = crate::data_directory();
    let log = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .open(directory.join("rust-service.log"))?;
    let mut command = Command::new(binary);
    command
        .arg("--background")
        .stdin(Stdio::null())
        .stdout(log.try_clone()?)
        .stderr(log);
    if std::env::var_os("GSK_RENDERER").is_none() {
        command.env("GSK_RENDERER", "cairo");
    }
    command.env("WINV_DETACH", "1");
    let mut child = command.spawn()?;
    for _ in 0..30 {
        thread::sleep(Duration::from_millis(100));
        if let Some(status) = child.try_wait()? {
            bail!("Rust service exited: {status}; see rust-service.log");
        }
        let output = Command::new(binary).arg("--status").output()?;
        if output.status.success()
            && let Ok(value) = serde_json::from_slice::<serde_json::Value>(&output.stdout)
            && value["engine"] == "rust"
        {
            return Ok(());
        }
    }
    let _ = child.kill();
    bail!("Rust service did not become ready")
}
pub fn install() -> Result<()> {
    let directory = crate::data_directory();
    fs::create_dir_all(&directory)?;
    fs::set_permissions(&directory, fs::Permissions::from_mode(0o700))?;
    let (launcher, autostart, desktop) = paths();
    let backup_path = directory.join("rust-migration.json");
    if !backup_path.exists() {
        let files = [&launcher, &autostart, &desktop]
            .into_iter()
            .map(|path| SavedFile {
                path: path.clone(),
                bytes: fs::read(path).ok(),
                mode: fs::metadata(path)
                    .map(|m| m.permissions().mode() & 0o777)
                    .unwrap_or(0o644),
            })
            .collect();
        let (command, original_binding, name, paths) = settings()
            .map(|(media, binding)| {
                (
                    Some(binding.string("command").to_string()),
                    Some(binding.string("binding").to_string()),
                    Some(binding.string("name").to_string()),
                    media
                        .strv("custom-keybindings")
                        .iter()
                        .map(ToString::to_string)
                        .collect(),
                )
            })
            .unwrap_or_default();
        atomic(
            &backup_path,
            &serde_json::to_vec_pretty(&Backup {
                files,
                command,
                binding: original_binding,
                name,
                shortcuts: crate::shortcuts::GnomeSnapshot::read().ok(),
                paths,
            })?,
            0o600,
        )?;
    }
    let binary = directory.join("bin/winv-clipboard");
    let executable = std::env::current_exe()?;
    if executable != binary {
        atomic(&binary, &fs::read(executable)?, 0o755)?;
    }
    let output = Command::new(&binary).arg("--version").output()?;
    if !output.status.success() {
        bail!("Staged executable did not start");
    }
    configure_code()?;
    stop(&binary)?;
    if let Err(error) = start(&binary) {
        let _ = restore_files();
        if directory.join("app.py").exists() {
            let _ = Command::new("setsid")
                .arg("/usr/bin/python3")
                .arg(directory.join("app.py"))
                .arg("--background")
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn();
        }
        return Err(error.context("Migration failed; previous launchers restored"));
    }
    let launcher_text = format!(
        "#!/bin/sh\n# WinV Clipboard native Rust launcher\nexport GSK_RENDERER=\"${{GSK_RENDERER:-cairo}}\"\nexec {} \"$@\"\n",
        shell_quote(&binary.to_string_lossy())
    );
    atomic(&launcher, launcher_text.as_bytes(), 0o755)?;
    for (path, background) in [(&autostart, true), (&desktop, false)] {
        let entry = format!(
            "[Desktop Entry]\nType=Application\nName=WinV Clipboard\nComment=Offline emoji, kaomoji, symbols and clipboard history\nExec={}{}\nIcon=edit-paste\nTerminal=false\nCategories=Utility;\nX-GNOME-Autostart-enabled=true\n",
            desktop_quote(&launcher),
            if background {
                " --background"
            } else {
                " --toggle"
            }
        );
        atomic(path, entry.as_bytes(), 0o644)?;
    }
    let preferences =
        crate::preferences::Preferences::load(&crate::preferences::Preferences::path())
            .unwrap_or_default();
    match crate::shortcuts::install_gnome(&preferences, &launcher) {
        Ok(true) => {
            if let Err(error) = install_shell_extension() {
                eprintln!("GNOME Shell helper extension setup skipped: {error}");
            }
        }
        Ok(false) => println!("Global shortcuts are handled by the X11 service."),
        Err(error) => {
            eprintln!("Shortcut setup: {error}. Open Settings to choose another shortcut.")
        }
    }
    println!(
        "Installed WinV Clipboard {} (Rust). History preserved. Rollback: {} --rollback",
        env!("CARGO_PKG_VERSION"),
        binary.display()
    );
    Ok(())
}
fn install_shell_extension() -> Result<()> {
    let dir = crate::data_directory()
        .parent()
        .context("No data parent directory")?
        .join("gnome-shell/extensions/winv-clipboard@sayat");
    atomic(
        &dir.join("metadata.json"),
        include_bytes!("../shell_extension/winv-clipboard@sayat/metadata.json"),
        0o644,
    )?;
    atomic(
        &dir.join("extension.js"),
        include_bytes!("../shell_extension/winv-clipboard@sayat/extension.js"),
        0o644,
    )?;
    // Enable via gnome-extensions and persist in org.gnome.shell enabled-extensions
    // so GNOME Shell loads the extension automatically on the next login.
    if std::env::var_os("WAYLAND_DISPLAY").is_some() {
        let _ = Command::new("gnome-extensions")
            .args(["enable", "winv-clipboard@sayat"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
        if let Some(source) = gio::SettingsSchemaSource::default()
            && source.lookup("org.gnome.shell", true).is_some()
        {
            let shell = gio::Settings::new("org.gnome.shell");
            let mut enabled: Vec<String> = shell
                .strv("enabled-extensions")
                .iter()
                .map(ToString::to_string)
                .collect();
            if !enabled.iter().any(|uuid| uuid == "winv-clipboard@sayat") {
                enabled.push("winv-clipboard@sayat".into());
                let refs: Vec<&str> = enabled.iter().map(String::as_str).collect();
                let _ = shell.set_strv("enabled-extensions", refs);
                gio::Settings::sync();
            }
        }
    }
    Ok(())
}
fn restore_files() -> Result<Backup> {
    let backup: Backup = serde_json::from_slice(&fs::read(
        crate::data_directory().join("rust-migration.json"),
    )?)?;
    for file in &backup.files {
        if let Some(bytes) = &file.bytes {
            atomic(&file.path, bytes, file.mode)?;
        } else if file.path.exists() {
            fs::remove_file(&file.path)?;
        }
    }
    if let Some(shortcuts) = &backup.shortcuts {
        shortcuts.restore()?;
    } else if let Some((media, binding)) = settings() {
        media.set_strv("custom-keybindings", backup.paths.as_slice())?;
        if let Some(command) = &backup.command {
            binding.set_string("command", command)?;
            binding.set_string("binding", backup.binding.as_deref().unwrap_or("<Super>v"))?;
            binding.set_string("name", backup.name.as_deref().unwrap_or("WinV Clipboard"))?;
        }
        gio::Settings::sync();
    }
    Ok(backup)
}
pub fn rollback() -> Result<()> {
    let directory = crate::data_directory();
    // Validate backup before stopping the service.
    let _: Backup = serde_json::from_slice(
        &fs::read(directory.join("rust-migration.json")).context("No Rust migration backup")?,
    )?;
    stop(&std::env::current_exe()?)?;
    restore_files()?;
    if directory.join("app.py").exists() {
        Command::new("setsid")
            .arg("/usr/bin/python3")
            .arg(directory.join("app.py"))
            .arg("--background")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()?;
    }
    println!("Previous launchers restored; clipboard history preserved.");
    Ok(())
}

/// Append a binding without rewriting the user's JSONC comments or rules.
fn append_rule(content: &str, marker: &str, rule: &str) -> Result<String> {
    if content.contains(marker) {
        return Ok(content.into());
    }
    let bytes = content.as_bytes();
    let mut state = 0;
    let mut escape = false;
    let mut depth = 0;
    let mut last = b'[';
    let mut index = 0;
    while index < bytes.len() {
        let ch = bytes[index];
        let next = bytes.get(index + 1).copied().unwrap_or(0);
        match state {
            1 => {
                if escape {
                    escape = false;
                } else if ch == b'\\' {
                    escape = true;
                } else if ch == b'"' {
                    state = 0;
                }
            }
            2 => {
                if ch == b'\n' {
                    state = 0;
                }
            }
            3 => {
                if ch == b'*' && next == b'/' {
                    state = 0;
                    index += 1;
                }
            }
            _ => {
                if ch == b'/' && next == b'/' {
                    state = 2;
                    index += 1;
                } else if ch == b'/' && next == b'*' {
                    state = 3;
                    index += 1;
                } else if ch == b'"' {
                    state = 1;
                    last = ch;
                } else if ch == b'[' || ch == b'{' {
                    depth += 1;
                    last = ch;
                } else if ch == b']' || ch == b'}' {
                    depth -= 1;
                    if depth == 0 && ch == b']' {
                        let separator = if last == b'[' || last == b',' {
                            ""
                        } else {
                            ","
                        };
                        return Ok(format!(
                            "{}{separator}\n  {marker}\n  {rule}\n{}",
                            &content[..index],
                            &content[index..]
                        ));
                    }
                    last = ch;
                } else if !ch.is_ascii_whitespace() {
                    last = ch;
                }
            }
        }
        index += 1;
    }
    bail!("VS Code keybindings must be a JSONC array")
}
fn configure_code() -> Result<()> {
    let profile = config().join("Code/User");
    if !profile.is_dir() {
        return Ok(());
    }
    let path = profile.join("keybindings.json");
    let original = fs::read_to_string(&path).unwrap_or_else(|_| "[]\n".into());
    let mut content = original.clone();
    for (marker, rule) in [
        (
            "// WinV Clipboard: paste CLIPBOARD in the integrated terminal",
            r#"{"key":"ctrl+v","command":"workbench.action.terminal.paste","when":"terminalFocus"}"#,
        ),
        (
            "// WinV Clipboard: emoji gap only in the integrated terminal",
            r#"{"key":"ctrl+alt+shift+f12","command":"runCommands","args":{"commands":["winvClipboard.pasteTerminalEmoji"]},"when":"terminalFocus"}"#,
        ),
        (
            "// WinV Clipboard: unmodified emoji paste outside the terminal",
            r#"{"key":"ctrl+alt+shift+f12","command":"editor.action.clipboardPasteAction","when":"!terminalFocus"}"#,
        ),
    ] {
        content = append_rule(&content, marker, rule)?;
    }
    let directory = crate::data_directory();
    if content != original {
        let backup = directory.join("vscode-keybindings.before-rust.jsonc");
        if !backup.exists() {
            atomic(&backup, original.as_bytes(), 0o600)?;
        }
        atomic(&path, content.as_bytes(), 0o600)?;
    }
    if directory.join("code-helper-ready").exists() {
        return Ok(());
    }
    let vsix = directory.join("winv-code-helper.vsix");
    atomic(&vsix, include_bytes!("../assets/code-helper.vsix"), 0o600)?;
    match Command::new("code")
        .args(["--install-extension"])
        .arg(&vsix)
        .arg("--force")
        .output()
    {
        Ok(output) if output.status.success() => {
            atomic(&directory.join("code-helper-ready"), b"0.2.2\n", 0o600)?
        }
        _ => eprintln!(
            "VS Code helper was not installed. Install {} manually for terminal emoji spacing.",
            vsix.display()
        ),
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn jsonc_preserved_and_idempotent() -> Result<()> {
        let source = "// ] comment\n[ {\"key\": \"a]\"} /* ] */ ]\n";
        let updated = append_rule(source, "// WinV test", r#"{"key":"b"}"#)?;
        assert!(updated.contains("/* ] */ ,"));
        assert!(updated.ends_with("]\n"));
        assert_eq!(append_rule(&updated, "// WinV test", "{}")?, updated);
        assert!(append_rule("{}", "// x", "{}").is_err());
        Ok(())
    }
}
