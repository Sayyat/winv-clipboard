use std::process::ExitCode;
fn main() -> ExitCode {
    // Called only for the installer's daemon child, before GTK starts threads.
    // A separate session survives the terminal/installer that launched it.
    if std::env::var_os("WINV_DETACH").is_some()
        && let Err(error) = rustix::process::setsid()
    {
        eprintln!("WinV: cannot detach background service: {error}");
        return ExitCode::FAILURE;
    }
    let arguments: Vec<String> = std::env::args().collect();
    if arguments.iter().any(|arg| arg == "--help" || arg == "-h") {
        println!(
            "WinV Clipboard\n\n  --toggle       Toggle the panel at the configured default tab\n  --emoji        Toggle Emoji directly\n  --tab NAME     Toggle a visible tab (recent, emoji, kaomoji, symbol, clipboard)\n  --settings     Open Settings\n  --background   Run the clipboard service\n  --status       Print service status as JSON\n  --quit         Stop the service\n  --install      Install for the current user\n  --rollback     Restore the launchers saved before Rust migration\n  --version      Print the version"
        );
        return ExitCode::SUCCESS;
    }
    let result = if arguments.iter().any(|a| a == "--version") {
        println!("WinV Clipboard {} (Rust)", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    } else if arguments.iter().any(|a| a == "--install") {
        winv_clipboard::install::install()
    } else if arguments.iter().any(|a| a == "--rollback") {
        winv_clipboard::install::rollback()
    } else {
        return winv_clipboard::app::run(&arguments).into();
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("WinV: {error:#}");
            ExitCode::FAILURE
        }
    }
}
