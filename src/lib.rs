pub mod app;
pub mod catalog;
pub mod history;
pub mod install;
pub mod model;
pub mod preferences;
pub mod settings_ui;
pub mod shell_bridge;
pub mod shortcuts;
pub mod wayland;
pub mod x11;

pub fn data_directory() -> std::path::PathBuf {
    std::env::var_os("XDG_DATA_HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            std::path::PathBuf::from(std::env::var_os("HOME").expect("HOME is set"))
                .join(".local/share")
        })
        .join("winv-clipboard")
}
