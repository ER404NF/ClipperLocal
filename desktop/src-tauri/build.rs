// The screens are served by the engine on 127.0.0.1, which Tauri treats as a remote page: it refuses every command that
// isn't listed here and granted in capabilities/default.json.
const COMMANDS: &[&str] = &["engine_info", "restart_engine", "open_browser", "switch_tab", "active_tab", "tab_home",
                            "reveal_file", "open_external"];

fn main() {
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)))
        .expect("tauri build failed");
}
