#[cfg(target_os = "macos")]
mod bundle;
mod card;
mod control;
mod link;
mod links;
mod panel;
mod quick;
mod update;
mod usb;

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::webview::{PageLoadEvent, WebviewWindowBuilder};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewWindow, WindowEvent};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
struct HubConfig {
    server_url: String,
    /// Agents on this hub may ask to control the computer
    control: bool,
    /// Agents on this hub may ask for something that is plugged in
    usb: bool,
}

impl Default for HubConfig {
    fn default() -> Self {
        HubConfig { server_url: String::new(), control: false, usb: true }
    }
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

/// The window is logged in with a cookie. Through Tailscale it has none and needs none.
fn login(app: &AppHandle, url: &str) -> String {
    let (Some(win), Ok(url)) = (app.get_webview_window("main"), Url::parse(url)) else {
        return String::new();
    };
    win.cookies_for_url(url).unwrap_or_default().iter().map(|c| format!("{}={}", c.name(), c.value())).collect::<Vec<_>>().join("; ")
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
    let before = load_config(&app);
    // The yes to being asked was for the old hub
    let control = before.control && before.server_url == clean;
    save_config(&app, &HubConfig { server_url: clean, control, usb: before.usb })?;
    control::settings_changed(&app);
    usb::settings_changed(&app);
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.navigate(parsed);
    }
    quick::load(&app);
    panel::load(&app);
    Ok(())
}

/// Closing the window leaves the app in the menu bar or by the clock, so the quick question bar is still there.
fn put_away(win: &WebviewWindow) {
    if !win.is_fullscreen().unwrap_or(false) {
        let _ = win.hide();
        return;
    }
    // macOS shows an empty black screen when a full-screen window is hidden, so it leaves full screen first.
    let win = win.clone();
    std::thread::spawn(move || {
        let _ = win.set_fullscreen(false);
        std::thread::sleep(std::time::Duration::from_millis(900));
        let _ = win.hide();
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default();
    // Started again while it waits by the clock: show the one that runs. macOS does this by itself.
    #[cfg(windows)]
    let builder = builder.plugin(tauri_plugin_single_instance::init(|app, _, _| quick::show_main(app)));
    builder
        // Otherwise Windows does not tell `control` about the keyboard while a window of the app is in front, and then Esc would not stop an agent.
        .device_event_filter(tauri::DeviceEventFilter::Always)
        .plugin(update::plugin())
        .manage(update::Updates::default())
        .manage(quick::Quick::default())
        .manage(links::Links::default())
        .manage(panel::Panel::default())
        .invoke_handler(tauri::generate_handler![get_server_url, set_server_url])
        .setup(|app| {
            let handle = app.handle();

            // Vinduet laves her og ikke fra tauri.conf.json, så appen kan høre svarene fra opdateringsboksen.
            let conf = app.config().app.windows[0].clone();
            let nav_app = handle.clone();
            let main = links::attach(WebviewWindowBuilder::from_config(handle, &conf)?, handle, "main")
                .initialization_script(update::page_script(handle))
                .on_navigation(move |url| update::allow_navigation(&nav_app, url))
                .on_page_load(|win, load| {
                    if load.event() == PageLoadEvent::Finished {
                        quick::main_loaded(win.app_handle(), load.url());
                        panel::main_loaded(win.app_handle(), load.url());
                        update::page_loaded(win.app_handle());
                    }
                })
                .build()?;
            let closing = main.clone();
            main.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    put_away(&closing);
                }
            });

            // Native menu med Skift Server (Cmd+,) og Genindlæs (Cmd+R)
            let change_srv = MenuItem::with_id(handle, "change_server", "Skift server-URL…", true, Some("CmdOrCtrl+,"))?;
            let reload_pg = MenuItem::with_id(handle, "reload_page", "Genindlæs", true, Some("CmdOrCtrl+R"))?;
            let agents = MenuItem::with_id(handle, "control", control::TITLE, true, None::<&str>)?;
            let server_menu = Submenu::with_items(handle, "Server", true, &[&change_srv, &reload_pg, &PredefinedMenuItem::separator(handle)?, &agents])?;
            usb::add_to(handle, usb::Place::Bar(server_menu.clone()))?;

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
            // macOS has its own way to quit. On Windows the app must know that the user asked.
            #[cfg(target_os = "macos")]
            let quit = PredefinedMenuItem::quit(handle, Some("Afslut AI CLI Hub"))?;
            #[cfg(not(target_os = "macos"))]
            let quit = MenuItem::with_id(handle, "quick_quit", "Afslut AI CLI Hub", true, None::<&str>)?;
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
                    &quit,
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
                // What these do is shown in the main window, which may be closed
                if matches!(ev.id().as_ref(), "check_update" | "change_server" | "reload_page") {
                    quick::show_main(app_h);
                }
                if ev.id().as_ref() == "check_update" {
                    update::check(app_h, true);
                    return;
                }
                if quick::menu(app_h, ev.id().as_ref()) {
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

            // The app works without its icon, so a failure here must not stop it.
            if let Err(e) = quick::start(handle) {
                eprintln!("Ikonet kunne ikke laves: {e}");
            }
            control::start(handle);
            usb::start(handle);
            update::start(handle);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Fejl ved opstart af AI CLI Hub Desktop")
        .run(|app, event| match event {
            RunEvent::Exit => update::install_on_exit(app),
            #[cfg(target_os = "macos")]
            RunEvent::Reopen { .. } => quick::show_main(app),
            _ => {}
        });
}
