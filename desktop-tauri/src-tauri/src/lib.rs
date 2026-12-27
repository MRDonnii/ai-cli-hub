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
use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::webview::{PageLoadEvent, WebviewWindowBuilder};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewWindow, WindowEvent, Wry};

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
struct SavedHub {
    name: String,
    url: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
struct HubConfig {
    server_url: String,
    /// Saved hubs so the user can switch quickly (e.g. LAN and Tailscale)
    hubs: Vec<SavedHub>,
    /// Agents on this hub may ask to control the computer
    control: bool,
    /// Agents on this hub may ask for something that is plugged in
    usb: bool,
}

impl Default for HubConfig {
    fn default() -> Self {
        HubConfig { server_url: String::new(), hubs: Vec::new(), control: false, usb: true }
    }
}

#[derive(Debug, Clone, Serialize)]
struct HubListState {
    active: String,
    hubs: Vec<SavedHub>,
}

struct HubSubmenu {
    sub: Submenu<Wry>,
    checks: Vec<CheckMenuItem<Wry>>,
    extras: Vec<MenuItem<Wry>>,
    seps: Vec<PredefinedMenuItem<Wry>>,
}

static HUB_MENUS: Mutex<Vec<HubSubmenu>> = Mutex::new(Vec::new());

fn app_url(path: &str) -> String {
    let path = path.trim_start_matches('/');
    #[cfg(windows)]
    {
        format!("http://tauri.localhost/{path}")
    }
    #[cfg(not(windows))]
    {
        format!("tauri://localhost/{path}")
    }
}

fn normalize_hub_url(url: &str) -> Result<String, String> {
    let clean = url.trim().trim_end_matches('/').to_string();
    if !clean.starts_with("http://") && !clean.starts_with("https://") {
        return Err("URL skal starte med http:// eller https://".to_string());
    }
    Url::parse(&clean).map_err(|e| format!("Ugyldig URL: {e}"))?;
    Ok(clean)
}

fn default_hub_name(url: &str) -> String {
    Url::parse(url)
        .ok()
        .and_then(|u| u.host_str().map(str::to_string))
        .filter(|h| !h.is_empty())
        .unwrap_or_else(|| url.to_string())
}

fn effective_hubs(cfg: &HubConfig) -> Vec<SavedHub> {
    let mut list = cfg.hubs.clone();
    if !cfg.server_url.is_empty() && !list.iter().any(|h| h.url == cfg.server_url) {
        list.insert(0, SavedHub { name: default_hub_name(&cfg.server_url), url: cfg.server_url.clone() });
    }
    list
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
    let normalized = if let Some(rest) = url.strip_prefix("wss://") {
        format!("https://{rest}")
    } else if let Some(rest) = url.strip_prefix("ws://") {
        format!("http://{rest}")
    } else {
        url.to_string()
    };
    let (Some(win), Ok(url)) = (app.get_webview_window("main"), Url::parse(&normalized)) else {
        return String::new();
    };
    win.cookies_for_url(url).unwrap_or_default().iter().map(|c| format!("{}={}", c.name(), c.value())).collect::<Vec<_>>().join("; ")
}

pub(crate) fn register_hub_menu(app: &AppHandle, sub: Submenu<Wry>) {
    HUB_MENUS.lock().unwrap_or_else(|e| e.into_inner()).push(HubSubmenu {
        sub,
        checks: Vec::new(),
        extras: Vec::new(),
        seps: Vec::new(),
    });
    refresh_hub_menus(app);
}

fn refresh_hub_menus(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        let cfg = load_config(&handle);
        let hubs = effective_hubs(&cfg);
        let mut menus = HUB_MENUS.lock().unwrap_or_else(|e| e.into_inner());
        for entry in menus.iter_mut() {
            for item in entry.checks.drain(..) {
                let _ = entry.sub.remove(&item);
            }
            for item in entry.extras.drain(..) {
                let _ = entry.sub.remove(&item);
            }
            for item in entry.seps.drain(..) {
                let _ = entry.sub.remove(&item);
            }
            if hubs.is_empty() {
                if let Ok(empty) = MenuItem::with_id(&handle, "hub_none", "Ingen gemte hubs", false, None::<&str>) {
                    if entry.sub.append(&empty).is_ok() {
                        entry.extras.push(empty);
                    }
                }
            } else {
                for (idx, hub) in hubs.iter().enumerate() {
                    let label = if hub.name.is_empty() || hub.name == hub.url {
                        hub.url.clone()
                    } else {
                        format!("{} ({})", hub.name, hub.url)
                    };
                    if let Ok(item) = CheckMenuItem::with_id(&handle, format!("hub_switch_{idx}"), label, true, hub.url == cfg.server_url, None::<&str>) {
                        if entry.sub.append(&item).is_ok() {
                            entry.checks.push(item);
                        }
                    }
                }
            }
            if let Ok(sep) = PredefinedMenuItem::separator(&handle) {
                if entry.sub.append(&sep).is_ok() {
                    entry.seps.push(sep);
                }
            }
            if let Ok(manage) = MenuItem::with_id(&handle, "change_server", "Administrer hubs…", true, None::<&str>) {
                if entry.sub.append(&manage).is_ok() {
                    entry.extras.push(manage);
                }
            }
        }
    });
}

fn switch_to_hub(app: &AppHandle, clean: &str) -> Result<(), String> {
    let parsed = Url::parse(clean).map_err(|e| format!("Ugyldig URL: {e}"))?;
    let mut cfg = load_config(app);
    // The yes to being asked was for the old hub
    let control = cfg.control && cfg.server_url == clean;
    if !cfg.server_url.is_empty() && !cfg.hubs.iter().any(|h| h.url == cfg.server_url) {
        cfg.hubs.push(SavedHub { name: default_hub_name(&cfg.server_url), url: cfg.server_url.clone() });
    }
    if !cfg.hubs.iter().any(|h| h.url == clean) {
        cfg.hubs.push(SavedHub { name: default_hub_name(clean), url: clean.to_string() });
    }
    cfg.server_url = clean.to_string();
    cfg.control = control;
    save_config(app, &cfg)?;
    control::settings_changed(app);
    usb::settings_changed(app);
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.navigate(parsed);
    }
    quick::load(app);
    panel::load(app);
    refresh_hub_menus(app);
    Ok(())
}

fn tcp_reachable(url: &str) -> bool {
    let Ok(parsed) = Url::parse(url) else {
        return false;
    };
    let Some(host) = parsed.host_str() else {
        return false;
    };
    let Some(port) = parsed.port_or_known_default() else {
        return false;
    };
    let host = host.trim_matches(['[', ']']);
    let Ok(addrs) = (host, port).to_socket_addrs() else {
        return false;
    };
    addrs.into_iter().any(|addr| TcpStream::connect_timeout(&addr, Duration::from_millis(2500)).is_ok())
}

fn startup_hub_probe(app: &AppHandle) {
    std::thread::sleep(Duration::from_millis(400));
    let cfg = load_config(app);
    if cfg.server_url.is_empty() {
        return;
    }
    let hubs = effective_hubs(&cfg);
    if hubs.len() < 2 || tcp_reachable(&cfg.server_url) {
        return;
    }
    for hub in hubs {
        if hub.url == cfg.server_url {
            continue;
        }
        if tcp_reachable(&hub.url) {
            let editing = app
                .get_webview_window("main")
                .and_then(|w| w.url().ok())
                .is_some_and(|u| u.query() == Some("edit=1"));
            if !editing && load_config(app).server_url == cfg.server_url {
                let _ = switch_to_hub(app, &hub.url);
            }
            return;
        }
    }
}

#[tauri::command]
fn get_server_url(app: AppHandle) -> String {
    load_config(&app).server_url
}

#[tauri::command]
fn set_server_url(app: AppHandle, url: String) -> Result<(), String> {
    let clean = normalize_hub_url(&url)?;
    switch_to_hub(&app, &clean)
}

#[tauri::command]
fn get_hubs(app: AppHandle) -> HubListState {
    let cfg = load_config(&app);
    HubListState { active: cfg.server_url.clone(), hubs: effective_hubs(&cfg) }
}

#[tauri::command]
fn save_hub(app: AppHandle, url: String, name: Option<String>, activate: Option<bool>) -> Result<HubListState, String> {
    let clean = normalize_hub_url(&url)?;
    let label = name
        .map(|n| n.trim().to_string())
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| default_hub_name(&clean));
    let mut cfg = load_config(&app);
    if !cfg.server_url.is_empty() && !cfg.hubs.iter().any(|h| h.url == cfg.server_url) {
        cfg.hubs.push(SavedHub { name: default_hub_name(&cfg.server_url), url: cfg.server_url.clone() });
    }
    if let Some(existing) = cfg.hubs.iter_mut().find(|h| h.url == clean) {
        existing.name = label;
    } else {
        cfg.hubs.push(SavedHub { name: label, url: clean.clone() });
    }
    save_config(&app, &cfg)?;
    if activate.unwrap_or(true) {
        switch_to_hub(&app, &clean)?;
    } else {
        refresh_hub_menus(&app);
    }
    Ok(get_hubs(app))
}

#[tauri::command]
fn remove_hub(app: AppHandle, url: String) -> Result<HubListState, String> {
    let clean = url.trim().trim_end_matches('/').to_string();
    let mut cfg = load_config(&app);
    cfg.hubs.retain(|h| h.url != clean);
    if cfg.server_url == clean {
        cfg.server_url = cfg.hubs.first().map(|h| h.url.clone()).unwrap_or_default();
        cfg.control = false;
        save_config(&app, &cfg)?;
        control::settings_changed(&app);
        usb::settings_changed(&app);
        if let Some(win) = app.get_webview_window("main") {
            let target = if cfg.server_url.is_empty() { app_url("index.html?edit=1") } else { cfg.server_url.clone() };
            if let Ok(parsed) = Url::parse(&target) {
                let _ = win.navigate(parsed);
            }
        }
        quick::load(&app);
        panel::load(&app);
    } else {
        save_config(&app, &cfg)?;
    }
    refresh_hub_menus(&app);
    Ok(get_hubs(app))
}

#[tauri::command]
fn switch_hub(app: AppHandle, url: String) -> Result<(), String> {
    let clean = normalize_hub_url(&url)?;
    switch_to_hub(&app, &clean)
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
        .invoke_handler(tauri::generate_handler![get_server_url, set_server_url, get_hubs, save_hub, remove_hub, switch_hub])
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

            // Native menu med Hurtigt spørgsmål (Cmd/Ctrl+Shift+Space), Skift hub, Skift Server (Cmd+,) og Genindlæs (Cmd+R)
            let quick_ask = MenuItem::with_id(handle, "quick_ask", "Hurtigt spørgsmål", true, Some("CmdOrCtrl+Shift+Space"))?;
            let switch_hub_menu = Submenu::with_items(handle, "Skift hub", true, &[])?;
            register_hub_menu(handle, switch_hub_menu.clone());
            let change_srv = MenuItem::with_id(handle, "change_server", "Skift server-URL…", true, Some("CmdOrCtrl+,"))?;
            let reload_pg = MenuItem::with_id(handle, "reload_page", "Genindlæs", true, Some("CmdOrCtrl+R"))?;
            let agents = MenuItem::with_id(handle, "control", control::TITLE, true, None::<&str>)?;
            let server_menu = Submenu::with_items(
                handle,
                "Server",
                true,
                &[
                    &quick_ask,
                    &PredefinedMenuItem::separator(handle)?,
                    &switch_hub_menu,
                    &change_srv,
                    &reload_pg,
                    &PredefinedMenuItem::separator(handle)?,
                    &agents,
                ],
            )?;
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
                if let Some(rest) = ev.id().as_ref().strip_prefix("hub_switch_") {
                    if let Ok(idx) = rest.parse::<usize>() {
                        let app = app_h.clone();
                        std::thread::spawn(move || {
                            let hubs = effective_hubs(&load_config(&app));
                            if let Some(hub) = hubs.get(idx) {
                                if hub.url == load_config(&app).server_url {
                                    // Already there: only put the check mark back, without reloading the page
                                    refresh_hub_menus(&app);
                                } else {
                                    let _ = switch_to_hub(&app, &hub.url);
                                }
                            }
                            quick::show_main(&app);
                        });
                    }
                    return;
                }
                if let Some(win) = app_h.get_webview_window("main") {
                    match ev.id().as_ref() {
                        "change_server" => {
                            // Chosen by the clock, the window may be closed
                            quick::show_main(app_h);
                            let target = app_url("index.html?edit=1");
                            if let Ok(parsed) = Url::parse(&target) {
                                let _ = win.navigate(parsed);
                            } else {
                                let _ = win.eval(format!("window.location.href = {}", serde_json::json!(target)));
                            }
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
                let probe_app = handle.clone();
                std::thread::spawn(move || startup_hub_probe(&probe_app));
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

#[cfg(test)]
mod tests {
    use super::{app_url, default_hub_name, effective_hubs, normalize_hub_url, HubConfig, SavedHub};

    #[test]
    fn app_url_matches_platform() {
        let u = app_url("index.html?edit=1");
        if cfg!(windows) {
            assert_eq!(u, "http://tauri.localhost/index.html?edit=1");
        } else {
            assert_eq!(u, "tauri://localhost/index.html?edit=1");
        }
    }

    #[test]
    fn normalizes_and_lists_hubs() {
        assert_eq!(normalize_hub_url(" https://hub.example.com/ ").as_deref(), Ok("https://hub.example.com"));
        assert!(normalize_hub_url("ftp://hub.example.com").is_err());
        assert_eq!(default_hub_name("https://hub.example.com:8560"), "hub.example.com");

        let cfg = HubConfig {
            server_url: "http://192.168.1.50:8560".into(),
            hubs: vec![SavedHub { name: "Tailscale".into(), url: "https://hub.example.ts.net".into() }],
            ..HubConfig::default()
        };
        let list = effective_hubs(&cfg);
        assert_eq!(list.len(), 2);
        assert_eq!(list[0].url, "http://192.168.1.50:8560");
    }
}
