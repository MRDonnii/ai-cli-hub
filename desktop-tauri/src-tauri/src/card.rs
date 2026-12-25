//! The app's own small windows. They show pages that come with the app and never one from the hub, so nobody else can
//! answer in them, and they are not in pictures of the screen.

use serde_json::{json, Value};
use tauri::webview::WebviewWindowBuilder;
#[cfg(target_os = "macos")]
use tauri::LogicalPosition;
#[cfg(not(target_os = "macos"))]
use tauri::PhysicalPosition;
use tauri::{AppHandle, LogicalSize, Manager, Monitor, Url, WebviewUrl, WebviewWindow, WindowEvent};

use crate::{quick, update};

const WIDTH: f64 = 440.0;

/// `part` is what the page is to be, and `may_go` is `heard` with what listens to it.
pub fn window<'a>(app: &'a AppHandle, label: &str, file: &str, part: &str, may_go: fn(&AppHandle, &Url) -> bool) -> WebviewWindowBuilder<'a, tauri::Wry, AppHandle> {
    let nav_app = app.clone();
    WebviewWindowBuilder::new(app, label, WebviewUrl::App(file.into()))
        .initialization_script(format!("window.__part = {}", json!(part)))
        .title("AI CLI Hub")
        .visible(false)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .visible_on_all_workspaces(true)
        .skip_taskbar(true)
        .content_protected(true)
        .accept_first_mouse(true)
        .on_navigation(move |url| may_go(&nav_app, url))
}

/// Whether a page may go to this address. These windows never show anything but the app's own pages. What a page says
/// to the app goes to `act`, and there the webview stays where it is.
pub fn heard(app: &AppHandle, url: &Url, to: &str, act: fn(&AppHandle, &str)) -> bool {
    if url.host_str() != Some(update::HOST) {
        return matches!((url.scheme(), url.host_str()), ("tauri", _) | ("http" | "https", Some("tauri.localhost")));
    }
    if let Some(what) = url.path().strip_prefix(to) {
        let (app, what) = (app.clone(), what.to_string());
        std::thread::spawn(move || act(&app, &what));
    }
    false
}

/// `at` gives the corner inside the screen, or inside what the menu bar and the taskbar leave, from its size. All in logical pixels.
pub fn put(win: &WebviewWindow, screen: &Monitor, free: bool, size: (f64, f64), at: impl Fn((f64, f64)) -> (f64, f64)) {
    let scale = screen.scale_factor();
    let (corner, room) = if free { (screen.work_area().position, screen.work_area().size) } else { (*screen.position(), *screen.size()) };
    let room = room.to_logical::<f64>(scale);
    let (x, y) = at((room.width, room.height));
    // In points on macOS, see `quick::place`
    #[cfg(target_os = "macos")]
    let spot = {
        let corner = corner.to_logical::<f64>(scale);
        LogicalPosition::new(corner.x + x, corner.y + y)
    };
    #[cfg(not(target_os = "macos"))]
    let spot = PhysicalPosition::new(corner.x + (x * scale).round() as i32, corner.y + (y * scale).round() as i32);
    // Moved first, because the new screen may have another scale
    let _ = win.set_position(spot);
    let _ = win.set_size(LogicalSize::new(size.0, size.1));
    let _ = win.set_position(spot);
}

/// Shows `page` in a card a little above the middle of the screen, or puts the card away when there is nothing to show.
pub fn show(app: &AppHandle, label: &str, file: &str, page: &Value, height: f64, may_go: fn(&AppHandle, &Url) -> bool, close: fn()) {
    let win = app.get_webview_window(label);
    if page.is_null() {
        if let Some(win) = win {
            let _ = win.hide();
            let _ = win.eval("window.__draw?.(null)");
        }
        return;
    }
    let win = match win {
        Some(win) => win,
        None => {
            let Ok(win) = window(app, label, file, "card", may_go).inner_size(WIDTH, 260.0).build() else {
                return;
            };
            #[cfg(windows)]
            let _ = win.remove_menu();
            win.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    close();
                }
            });
            win
        }
    };
    let _ = win.eval(format!("window.__draw?.({page})"));
    let at_mouse = quick::mouse(app).and_then(|(x, y)| app.monitor_from_point(x, y).ok().flatten());
    let visible = win.is_visible().unwrap_or(false);
    let screen = visible.then(|| win.current_monitor().ok().flatten()).flatten().or(at_mouse).or_else(|| app.primary_monitor().ok().flatten());
    if let Some(screen) = screen {
        put(&win, &screen, true, (WIDTH, height), |room| ((room.0 - WIDTH) / 2.0, ((room.1 - height) / 3.0).max(0.0)));
    }
    if !visible {
        let _ = win.show();
        let _ = win.set_focus();
    }
}
