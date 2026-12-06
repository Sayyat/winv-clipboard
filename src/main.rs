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
