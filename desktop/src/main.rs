// Local Image Studio in its own window: starts the studio's server (studio.py, beside this program in `studio`) on a free
// port, shows it in a WebView2 window, and ends it when the window closes. The server also ends by itself if this program
// ends any other way (`--parent`), and stops a render in progress then.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Server(Mutex<Option<Child>>);

const NO_WINDOW: u32 = 0x0800_0000;

/// The folder with studio.py: `studio` beside the program, or (while developing) the repository around
/// `desktop\target\<profile>`, found by going up from the program (not a path written in at build time).
fn studio_folder() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let beside = exe.parent()?.join("studio");
    if beside.join("studio.py").is_file() {
        return Some(beside);
    }
    exe.ancestors().skip(1).take(5).find(|folder| folder.join("studio.py").is_file()).map(PathBuf::from)
}

/// Python without a console: a copy in `python` beside the program first, then the installed one.
fn python() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut options = vec![exe.parent()?.join("python").join("pythonw.exe")];
    if let Some(local) = std::env::var_os("LOCALAPPDATA").map(PathBuf::from) {
        for version in ["314", "313", "312"] {
            for arch in ["-arm64", ""] {
                options.push(local.join("Programs").join("Python").join(format!("Python{version}{arch}")).join("pythonw.exe"));
            }
        }
    }
    options.into_iter().find(|path| path.is_file())
}

fn healthy(port: u16) -> bool {
    let Ok(mut stream) = TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_millis(300)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let request = format!("GET /api/health HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n");
    let mut answer = String::new();
    stream.write_all(request.as_bytes()).is_ok()
        && stream.read_to_string(&mut answer).is_ok()
        && answer.contains("local-image-studio")
}

fn start(app: &tauri::AppHandle) -> Result<u16, String> {
    let folder = studio_folder().ok_or("The studio's files are missing: put the `studio` folder beside this program.")?;
    let python = python().ok_or("Python was not found. Install Python 3.14 for ARM64 from python.org.")?;
    let port = TcpListener::bind("127.0.0.1:0").and_then(|l| l.local_addr()).map_err(|e| e.to_string())?.port();
    let child = Command::new(python)
        .arg(folder.join("studio.py"))
        .args(["--port", &port.to_string(), "--parent", &std::process::id().to_string()])
        .current_dir(&folder)
        .creation_flags(NO_WINDOW)
        .spawn()
        .map_err(|e| format!("The studio did not start: {e}"))?;
    *app.state::<Server>().0.lock().unwrap() = Some(child);
    let began = Instant::now();
    while began.elapsed() < Duration::from_secs(30) {
        if healthy(port) {
            return Ok(port);
        }
        if let Some(child) = app.state::<Server>().0.lock().unwrap().as_mut() {
            if let Ok(Some(status)) = child.try_wait() {
                return Err(format!("The studio stopped while starting ({status}). See studio.log in {}.", folder.display()));
            }
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    Err("The studio did not answer within 30 seconds.".into())
}

fn stop(app: &tauri::AppHandle) {
    if let Some(mut child) = app.state::<Server>().0.lock().unwrap().take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn main() {
    let app = tauri::Builder::default()
        // A second start shows the open window instead of a second studio (and a second copy of the models in memory).
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .manage(Server(Mutex::new(None)))
        .setup(|app| {
            // WebView2's own files (cache, cookies) in `webview` beside the program, so the app is one folder.
            let data = std::env::current_exe()?.parent().map(|dir| dir.join("webview")).unwrap_or_default();
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .data_directory(data)
                .title("Local Image Studio")
                .inner_size(1440.0, 940.0)
                .min_inner_size(720.0, 560.0)
                .maximized(true)
                .build()?;
            let handle = app.handle().clone();
            std::thread::spawn(move || match start(&handle) {
                Ok(port) => {
                    let url = format!("http://127.0.0.1:{port}/").parse().unwrap();
                    let _ = window.navigate(url);
                }
                Err(message) => {
                    let text = format!("{message:?}");
                    let _ = window.eval(&format!(
                        "const m = document.getElementById('msg'); m.textContent = {text}; m.className = 'error';"
                    ));
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Local Image Studio could not start");
    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            stop(handle);
        }
    });
}
