// Prevents an extra console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::Manager;

/// A thin shell around the existing web client.
///
/// Without `MWASA_APP_URL` the bundled copy of the frontend is shown (it needs `VITE_API_BASE` set at build
/// time to reach a backend). With `MWASA_APP_URL` the window navigates to that deployment, so cookies stay
/// same-origin inside the webview instead of being sent cross-site.
fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let target = std::env::var("MWASA_APP_URL").unwrap_or_default();
            if !target.is_empty() {
                if let Some(window) = app.get_webview_window("main") {
                    match target.parse() {
                        Ok(url) => {
                            window.navigate(url)?;
                        }
                        Err(_) => eprintln!("MWASA_APP_URL is not a valid URL: {target}"),
                    }
                }
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to start the MWASA AI desktop shell");
}
