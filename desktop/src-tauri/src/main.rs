// GTA Clipper desktop shell.
// - starts the local Python engine (video processing + AI agent) and stops it on exit
// - opens per-account browser windows, each with its own separate login profile
// - small OS helpers (show file in folder, open link in the normal browser)
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, OpenOptions};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{Manager, RunEvent, State, WebviewUrl, WebviewWindowBuilder};

const ENGINE_PORT: u16 = 8765;

struct AppState {
    root: Option<PathBuf>,
    engine: Mutex<Option<Child>>,
}

/// Finds the repo folder (the one containing app/server.py).
fn find_root() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("GTA_CLIPPER_ROOT") {
        return Some(PathBuf::from(p));
    }
    let mut starts = Vec::new();
    if let Ok(c) = std::env::current_dir() {
        starts.push(c);
    }
    if let Ok(e) = std::env::current_exe() {
        starts.push(e);
    }
    for s in starts {
        for dir in s.ancestors() {
            if dir.join("app").join("server.py").exists() {
                return Some(dir.to_path_buf());
            }
        }
    }
    None
}

fn python_path(root: &Path) -> PathBuf {
    let venv = if cfg!(windows) {
        root.join(".venv").join("Scripts").join("python.exe")
    } else {
        root.join(".venv").join("bin").join("python")
    };
    if venv.exists() {
        venv
    } else if cfg!(windows) {
        PathBuf::from("python")
    } else {
        PathBuf::from("python3")
    }
}

fn engine_running() -> bool {
    let addr: SocketAddr = ([127, 0, 0, 1], ENGINE_PORT).into();
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

fn start_engine(root: &Path) -> Option<Child> {
    if engine_running() {
        return None; // already started (e.g. from a terminal)
    }
    let data = root.join("data");
    let _ = fs::create_dir_all(&data);
    let log = OpenOptions::new().create(true).append(true).open(data.join("engine.log")).ok();
    let mut cmd = Command::new(python_path(root));
    cmd.args(["-m", "app.server", "--no-browser"]).current_dir(root);
    match log.and_then(|l| l.try_clone().ok().map(|c| (l, c))) {
        Some((out, err)) => {
            cmd.stdout(Stdio::from(out)).stderr(Stdio::from(err));
        }
        None => {
            cmd.stdout(Stdio::null()).stderr(Stdio::null());
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW: no console popping up
    }
    cmd.spawn().ok()
}

fn sanitize(s: &str) -> String {
    s.chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .collect()
}

#[cfg(target_os = "macos")]
fn store_id(key: &str) -> [u8; 16] {
    // Stable 16-byte id per account (FNV-1a, two rounds) -> separate WebKit data store.
    let mut out = [0u8; 16];
    for half in 0..2u64 {
        let mut h: u64 = 0xcbf2_9ce4_8422_2325 ^ half;
        for b in key.bytes() {
            h ^= b as u64;
            h = h.wrapping_mul(0x0100_0000_01b3);
        }
        out[(half as usize) * 8..(half as usize) * 8 + 8].copy_from_slice(&h.to_le_bytes());
    }
    out
}

fn user_agent() -> Option<&'static str> {
    // Plain desktop-browser user agents: some sites refuse logins from "embedded" browsers.
    if cfg!(windows) {
        Some("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36 Edg/142.0.0.0")
    } else if cfg!(target_os = "macos") {
        Some("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Safari/605.1.15")
    } else {
        None
    }
}

#[derive(serde::Serialize)]
struct EngineInfo {
    root: Option<String>,
    port: u16,
    running: bool,
}

#[tauri::command]
fn engine_info(state: State<AppState>) -> EngineInfo {
    EngineInfo {
        root: state.root.as_ref().map(|r| r.display().to_string()),
        port: ENGINE_PORT,
        running: engine_running(),
    }
}

#[tauri::command]
fn restart_engine(state: State<AppState>) -> Result<(), String> {
    let root = state.root.clone().ok_or("repo folder not found")?;
    let mut guard = state.engine.lock().map_err(|e| e.to_string())?;
    if let Some(mut c) = guard.take() {
        let _ = c.kill();
        let _ = c.wait();
    }
    std::thread::sleep(Duration::from_millis(500));
    *guard = start_engine(&root);
    Ok(())
}

/// Opens (or focuses) a browser window for one account. Each account key gets its
/// own cookie/login storage, so several Gmail/Instagram/TikTok logins can live side by side.
#[tauri::command]
fn open_account_browser(
    app: tauri::AppHandle,
    state: State<AppState>,
    key: String,
    title: String,
    url: String,
) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("only web links can be opened".into());
    }
    let parsed: tauri::Url = url.parse().map_err(|e| format!("bad url: {e}"))?;
    let label = format!("acct-{}", sanitize(&key));
    if let Some(w) = app.get_webview_window(&label) {
        let _ = w.navigate(parsed);
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
        return Ok(());
    }
    let root = state.root.clone().unwrap_or_else(|| PathBuf::from("."));
    let profile = root.join("data").join("profiles").join(sanitize(&key));
    fs::create_dir_all(&profile).map_err(|e| e.to_string())?;

    let mut b = WebviewWindowBuilder::new(&app, &label, WebviewUrl::External(parsed))
        .title(title)
        .inner_size(1240.0, 880.0)
        .data_directory(profile);
    if let Some(ua) = user_agent() {
        b = b.user_agent(ua);
    }
    #[cfg(target_os = "macos")]
    {
        b = b.data_store_identifier(store_id(&key));
    }
    b.build().map_err(|e| e.to_string())?;
    Ok(())
}

/// Shows a file in Explorer / Finder / the file manager (for drag-and-drop uploads).
#[tauri::command]
fn reveal_file(path: String) -> Result<(), String> {
    let p = PathBuf::from(&path);
    if !p.exists() {
        return Err(format!("{path} doesn't exist"));
    }
    let res = if cfg!(windows) {
        Command::new("explorer").arg(format!("/select,{}", p.display())).spawn()
    } else if cfg!(target_os = "macos") {
        Command::new("open").arg("-R").arg(&p).spawn()
    } else {
        Command::new("xdg-open").arg(p.parent().unwrap_or(&p)).spawn()
    };
    res.map(|_| ()).map_err(|e| e.to_string())
}

/// Opens a link in the user's normal browser (fallback when a site blocks the built-in one).
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("only web links can be opened".into());
    }
    let res = if cfg!(windows) {
        Command::new("rundll32").args(["url.dll,FileProtocolHandler", &url]).spawn()
    } else if cfg!(target_os = "macos") {
        Command::new("open").arg(&url).spawn()
    } else {
        Command::new("xdg-open").arg(&url).spawn()
    };
    res.map(|_| ()).map_err(|e| e.to_string())
}

fn main() {
    let root = find_root();
    let child = root.as_deref().and_then(start_engine);

    let app = tauri::Builder::default()
        .manage(AppState { root, engine: Mutex::new(child) })
        .invoke_handler(tauri::generate_handler![
            engine_info,
            restart_engine,
            open_account_browser,
            reveal_file,
            open_external
        ])
        .build(tauri::generate_context!())
        .expect("failed to start GTA Clipper");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            let state = handle.state::<AppState>();
            let child = state.engine.lock().ok().and_then(|mut g| g.take());
            if let Some(mut c) = child {
                let _ = c.kill();
                let _ = c.wait();
            }
        }
    });
}
