mod update;

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::webview::{PageLoadEvent, WebviewWindowBuilder};
use tauri::{AppHandle, Manager, RunEvent, Url};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct HubConfig {
    server_url: String,
}

fn config_path(app: &AppHandle) -> Option<PathBuf> {
    let dir = app.path().app_config_dir().ok()?;
    let _ = fs::create_dir_all(&dir);
    Some(dir.join("config.json"))
}

fn load_config(app: &AppHandle) -> HubConfig {
    let Some(p) = config_path(app) else {
        return HubConfig::default();
    };
    fs::read_to_string(p)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

fn save_config(app: &AppHandle, cfg: &HubConfig) -> Result<(), String> {
    let p = config_path(app).ok_or_else(|| "Kunne ikke finde config-mappe".to_string())?;
    let txt = serde_json::to_string_pretty(cfg).map_err(|e| e.to_string())?;
    fs::write(p, txt).map_err(|e| e.to_string())
}

#[tauri::command]
fn get_server_url(app: AppHandle) -> String {
    load_config(&app).server_url
}

#[tauri::command]
fn set_server_url(app: AppHandle, url: String) -> Result<(), String> {
    let clean = url.trim().trim_end_matches('/').to_string();
    if !clean.starts_with("http://") && !clean.starts_with("https://") {
        return Err("URL skal starte med http:// eller https://".to_string());
    }
    let parsed = Url::parse(&clean).map_err(|e| format!("Ugyldig URL: {e}"))?;
    save_config(&app, &HubConfig { server_url: clean })?;
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.navigate(parsed);
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(update::plugin())
        .manage(update::Updates::default())
        .invoke_handler(tauri::generate_handler![get_server_url, set_server_url])
        .setup(|app| {
            let handle = app.handle();

            // Vinduet laves her og ikke fra tauri.conf.json, så appen kan høre svarene fra opdateringsboksen.
            let conf = app.config().app.windows[0].clone();
            let nav_app = handle.clone();
            WebviewWindowBuilder::from_config(handle, &conf)?
                .initialization_script(update::page_script(handle))
                .on_navigation(move |url| update::allow_navigation(&nav_app, url))
                .on_page_load(|win, load| {
                    if load.event() == PageLoadEvent::Finished {
                        update::page_loaded(win.app_handle());
                    }
                })
                .build()?;

            // Native menu med Skift Server (Cmd+,) og Genindlæs (Cmd+R)
            let change_srv = MenuItem::with_id(handle, "change_server", "Skift server-URL…", true, Some("CmdOrCtrl+,"))?;
            let reload_pg = MenuItem::with_id(handle, "reload_page", "Genindlæs", true, Some("CmdOrCtrl+R"))?;
            let server_menu = Submenu::with_items(handle, "Server", true, &[&change_srv, &reload_pg])?;

            let edit_menu = Submenu::with_items(
                handle,
                "Rediger",
                true,
                &[
                    &PredefinedMenuItem::undo(handle, None)?,
                    &PredefinedMenuItem::redo(handle, None)?,
                    &PredefinedMenuItem::separator(handle)?,
                    &PredefinedMenuItem::cut(handle, None)?,
                    &PredefinedMenuItem::copy(handle, None)?,
                    &PredefinedMenuItem::paste(handle, None)?,
                    &PredefinedMenuItem::select_all(handle, None)?,
                ],
            )?;

            let search = MenuItem::with_id(handle, "check_update", "Søg efter opdatering…", true, None::<&str>)?;
            let app_menu = Submenu::with_items(
                handle,
                "AI CLI Hub",
                true,
                &[
                    &PredefinedMenuItem::about(handle, Some("Om AI CLI Hub"), None)?,
                    &search,
                    &PredefinedMenuItem::separator(handle)?,
                    &PredefinedMenuItem::hide(handle, None)?,
                    &PredefinedMenuItem::hide_others(handle, None)?,
                    &PredefinedMenuItem::show_all(handle, None)?,
                    &PredefinedMenuItem::separator(handle)?,
                    &PredefinedMenuItem::quit(handle, Some("Afslut AI CLI Hub"))?,
                ],
            )?;

            let win_menu = Submenu::with_items(
                handle,
                "Vindue",
                true,
                &[
                    &PredefinedMenuItem::minimize(handle, None)?,
                    &PredefinedMenuItem::maximize(handle, None)?,
                    &PredefinedMenuItem::fullscreen(handle, None)?,
                    &PredefinedMenuItem::close_window(handle, None)?,
                ],
            )?;

            let menu = Menu::with_items(handle, &[&app_menu, &server_menu, &edit_menu, &win_menu])?;
            app.set_menu(menu)?;

            app.on_menu_event(|app_h, ev| {
                if ev.id().as_ref() == "check_update" {
                    update::check(app_h, true);
                    return;
                }
                if let Some(win) = app_h.get_webview_window("main") {
                    match ev.id().as_ref() {
                        "change_server" => {
                            let _ = win.eval("window.location.href = 'tauri://localhost/index.html?edit=1'");
                        }
                        "reload_page" => {
                            let _ = win.eval("window.location.reload()");
                        }
                        _ => {}
                    }
                }
            });

            // Hvis brugeren allerede har gemt en server-URL, åbn den direkte
            let cfg = load_config(handle);
            if !cfg.server_url.is_empty() {
                if let Ok(parsed) = Url::parse(&cfg.server_url) {
                    if let Some(win) = app.get_webview_window("main") {
                        let _ = win.navigate(parsed);
                    }
                }
            }

            update::start(handle);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Fejl ved opstart af AI CLI Hub Desktop")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                update::install_on_exit(app);
            }
        });
}
