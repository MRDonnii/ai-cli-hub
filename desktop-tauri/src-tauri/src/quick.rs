//! The quick question bar: an icon in the menu bar (macOS) or by the clock (Windows) that opens a
//! small window where a question or a picture can be sent without opening the whole app.
//!
//! The bar is a page on the hub (`/hurtig`). Like the main page it gets no access to Tauri commands
//! and can only navigate to `https://aihub-app.invalid/quick/<action>`, which never leaves the app.

use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::json;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::WebviewWindowBuilder;
#[cfg(target_os = "macos")]
use tauri::LogicalPosition;
#[cfg(not(target_os = "macos"))]
use tauri::PhysicalPosition;
use tauri::{AppHandle, LogicalSize, Manager, Url, WebviewUrl, WebviewWindow, WindowEvent};

use crate::{panel, update};

pub const TRAY: &str = "main";
const LABEL: &str = "quick";
const WIDTH: f64 = 800.0;
const HEIGHT: f64 = 420.0;
/// A click on the icon first takes the focus from the bar, which closes it. The same click must not open it again.
pub const SAME_CLICK: Duration = Duration::from_millis(400);
/// Windows reports a double click as two clicks. The second must not close what the first opened.
pub const DOUBLE_CLICK: Duration = Duration::from_millis(500);
#[cfg(target_os = "macos")]
const MENU_BAR_ICON: Image<'_> = tauri::include_image!("./tray/mac.png");

#[derive(Default)]
pub struct Quick(Mutex<Inner>);

#[derive(Default)]
struct Inner {
    /// The page has said that it runs. An older hub has no such page, and an unreachable one shows nothing.
    ready: bool,
    /// The main window has shown a page from the hub.
    main_loaded: bool,
    shown_at: Option<Instant>,
    hidden_at: Option<Instant>,
    /// A picture of the screen is being taken.
    shooting: bool,
    /// The user chose to quit. Otherwise the computer may be shutting down.
    quitting: bool,
}

fn state(app: &AppHandle) -> MutexGuard<'_, Inner> {
    let quick: &Quick = app.state::<Quick>().inner();
    quick.0.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn start(app: &AppHandle) -> tauri::Result<()> {
    let ask = MenuItem::with_id(app, "quick_ask", "Nyt spørgsmål", true, None::<&str>)?;
    let open = MenuItem::with_id(app, "quick_main", "Åbn AI CLI Hub", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quick_quit", "Afslut", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&ask, &open, &PredefinedMenuItem::separator(app)?, &quit])?;
    let mut tray = TrayIconBuilder::with_id(TRAY)
        .tooltip("AI CLI Hub")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            let TrayIconEvent::Click { button, button_state, rect, .. } = event else {
                return;
            };
            if !panel::click(tray.app_handle(), button, button_state, &rect)
                && (button, button_state) == (MouseButton::Left, MouseButtonState::Up)
            {
                toggle(tray.app_handle());
            }
        });
    #[cfg(target_os = "macos")]
    {
        tray = tray.icon_templated(MENU_BAR_ICON);
    }
    #[cfg(not(target_os = "macos"))]
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(Image::new_owned(icon.rgba().to_vec(), icon.width(), icon.height()));
    }
    tray.build(app)?;
    let app = app.clone();
    std::thread::spawn(move || {
        // The computer may start before its network or the hub, so this goes on until the page answers.
        let mut pause = 5;
        loop {
            if !state(&app).ready {
                make(&app);
            }
            panel::keep_trying(&app);
            std::thread::sleep(Duration::from_secs(pause));
            pause = (pause * 2).min(60);
        }
    });
    Ok(())
}

pub fn main_loaded(app: &AppHandle, url: &Url) {
    if url.scheme().starts_with("http") && url.host_str() != Some("tauri.localhost") {
        state(app).main_loaded = true;
    }
}

/// The hub answers now. If the main window tried too early, it is still white and gets another go.
fn ready(app: &AppHandle) {
    let white = {
        let mut s = state(app);
        s.ready = true;
        !std::mem::replace(&mut s.main_loaded, true)
    };
    let (Some(win), Some(mut home)) = (app.get_webview_window("main"), address(app)) else {
        return;
    };
    let typing = win.url().is_ok_and(|u| u.query() == Some("edit=1"));
    if white && !typing {
        home.set_path("/");
        let _ = win.navigate(home);
    }
}

/// Menu choices arrive in one place for the whole app.
pub fn menu(app: &AppHandle, id: &str) -> bool {
    match id {
        "quick_ask" => show(app),
        "quick_main" => show_main(app),
        "quick_quit" => {
            state(app).quitting = true;
            app.exit(0);
        }
        _ => return false,
    }
    true
}

/// An update is not started while Windows shuts down. There the app is only quit from its own menus.
pub fn may_install(app: &AppHandle) -> bool {
    !cfg!(windows) || state(app).quitting
}

fn address(app: &AppHandle) -> Option<Url> {
    page(app, "hurtig")
}

/// A page on the chosen hub.
pub fn page(app: &AppHandle, name: &str) -> Option<Url> {
    let server = crate::load_config(app).server_url;
    Url::parse(&format!("{}/{name}", server.trim_end_matches('/'))).ok()
}

/// Loads the page out of sight, so the bar is there at the first click. Also used when the address of the hub changes.
/// Never on the caller's thread: a window made inside a command or a menu click hangs the app on Windows.
pub fn load(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || make(&app));
}

fn make(app: &AppHandle) {
    state(app).ready = false;
    let Some(url) = address(app) else {
        return;
    };
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.navigate(url);
        return;
    }
    let nav_app = app.clone();
    let built = crate::links::attach(WebviewWindowBuilder::new(app, LABEL, WebviewUrl::External(url)), app, LABEL)
        .title("Hurtigt spørgsmål")
        .inner_size(WIDTH, HEIGHT)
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
        .accept_first_mouse(true)
        // Otherwise the page never hears about files dropped on it.
        .disable_drag_drop_handler()
        .initialization_script(update::page_script(app))
        .on_navigation(move |url| allow_navigation(&nav_app, url))
        .build();
    if let Ok(win) = built {
        // It would inherit the menu of the app, which also makes it taller than asked.
        #[cfg(windows)]
        let _ = win.remove_menu();
        let app = app.clone();
        win.on_window_event(move |event| match event {
            // The page decides: it stays when something is written, so one can fetch text or a picture from another window.
            WindowEvent::Focused(false) => call(&app, "left()"),
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                hide(&app);
            }
            _ => {}
        });
    }
}

fn call(app: &AppHandle, what: &str) {
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.eval(format!("window.__quick?.{what}"));
    }
}

fn toggle(app: &AppHandle) {
    let open = app.get_webview_window(LABEL).is_some_and(|w| w.is_visible().unwrap_or(false));
    let (just_opened, just_closed) = {
        let s = state(app);
        (s.shown_at.is_some_and(|t| t.elapsed() < DOUBLE_CLICK), s.hidden_at.is_some_and(|t| t.elapsed() < SAME_CLICK))
    };
    if open {
        if !just_opened {
            hide(app);
        }
    } else if !just_closed {
        show(app);
    }
}

fn show(app: &AppHandle) {
    let ready = {
        let mut s = state(app);
        // Asked for while a picture was being taken: the picture was given up.
        s.shooting = false;
        s.shown_at = Some(Instant::now());
        s.ready
    };
    let win = app.get_webview_window(LABEL).filter(|_| ready);
    let Some(win) = win else {
        // No hub chosen, no connection or an older hub: the main window tells more. The bar gets another try.
        load(app);
        show_main(app);
        return;
    };
    panel::hide(app);
    place(app, &win);
    let _ = win.show();
    let _ = win.set_focus();
    call(app, "shown()");
}

fn hide(app: &AppHandle) {
    state(app).hidden_at = Some(Instant::now());
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.hide();
    }
}

/// The panel takes its place.
pub fn close(app: &AppHandle) {
    if app.get_webview_window(LABEL).is_some_and(|w| w.is_visible().unwrap_or(false)) {
        hide(app);
    }
}

/// Where the mouse is, in the units `monitor_from_point` wants: points on macOS, pixels elsewhere.
pub fn mouse(app: &AppHandle) -> Option<(f64, f64)> {
    let at = app.cursor_position().ok()?;
    let scale = if cfg!(target_os = "macos") { app.primary_monitor().ok()??.scale_factor() } else { 1.0 };
    Some((at.x / scale, at.y / scale))
}

/// At the bottom of the screen the mouse is on, just above the Dock or the taskbar.
fn place(app: &AppHandle, win: &WebviewWindow) {
    let at_mouse = mouse(app).and_then(|(x, y)| app.monitor_from_point(x, y).ok().flatten());
    let Some(screen) = at_mouse.or_else(|| app.primary_monitor().ok().flatten()) else {
        return;
    };
    let (area, scale) = (screen.work_area(), screen.scale_factor());
    let room = area.size.to_logical::<f64>(scale);
    let size = LogicalSize::new(WIDTH.min(room.width), HEIGHT.min(room.height));
    // Moved first, because the new screen may have another scale.
    let put = || {
        // In points on macOS, because pixels would be converted with the scale of the screen the window is leaving.
        #[cfg(target_os = "macos")]
        let spot = {
            let corner = area.position.to_logical::<f64>(scale);
            LogicalPosition::new(corner.x + (room.width - size.width) / 2.0, corner.y + room.height - size.height)
        };
        #[cfg(not(target_os = "macos"))]
        let spot = PhysicalPosition::new(
            area.position.x + (area.size.width as i32 - (size.width * scale) as i32) / 2,
            area.position.y + area.size.height as i32 - (size.height * scale) as i32,
        );
        let _ = win.set_position(spot);
    };
    put();
    let _ = win.set_size(size);
    put();
}

pub fn show_main(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

/// Returns false for our own address, so the webview stays where it is.
fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    if url.host_str() != Some(update::HOST) {
        return true;
    }
    let (app, action) = (app.clone(), url.path().trim_start_matches("/quick/").to_string());
    std::thread::spawn(move || match action.as_str() {
        "ready" => ready(&app),
        "hide" => hide(&app),
        "shot" => shot(&app),
        _ => {
            if let Some(chat) = action.strip_prefix("open/") {
                open_chat(&app, chat);
            }
        }
    });
    false
}

/// Shows the conversation in the main window.
fn open_chat(app: &AppHandle, chat: &str) {
    if chat.is_empty() || !chat.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_') {
        return;
    }
    hide(app);
    let (Some(win), Some(mut home)) = (app.get_webview_window("main"), address(app)) else {
        return;
    };
    home.set_path("/");
    home.set_query(Some(&format!("samtale={chat}")));
    // The main window may be a guest at another hub, or on the page where the address is typed.
    if win.url().is_ok_and(|u| u.origin() == home.origin()) {
        let _ = win.eval(format!(
            "window.__openWhenReady ? window.__openWhenReady({}) : location.assign({})",
            json!(chat),
            json!(home.as_str())
        ));
    } else {
        let _ = win.navigate(home);
    }
    show_main(app);
}

fn shot(app: &AppHandle) {
    if std::mem::replace(&mut state(app).shooting, true) {
        return;
    }
    hide(app);
    std::thread::sleep(Duration::from_millis(250));
    let then = take_picture(app);
    // Opened again by the user in the meantime
    if !state(app).shooting && then.is_none() {
        return;
    }
    show(app);
    if let Some(then) = then {
        call(app, &then);
    }
}

/// The Mac's own tool: drag a frame, or press space for a whole window. macOS itself asks for permission the first time.
#[cfg(target_os = "macos")]
fn take_picture(app: &AppHandle) -> Option<String> {
    let file = app.path().app_cache_dir().ok()?.join(format!("shot-{}.png", std::process::id()));
    let _ = std::fs::create_dir_all(file.parent()?);
    let _ = std::process::Command::new("/usr/sbin/screencapture").args(["-i", "-x"]).arg(&file).status();
    let picture = std::fs::read(&file).ok();
    let _ = std::fs::remove_file(&file);
    Some(format!("image('{}')", base64(&picture?)))
}

/// Windows' own tool puts the picture on the clipboard. The bar comes back when it is there, or when one gives up.
#[cfg(windows)]
fn take_picture(app: &AppHandle) -> Option<String> {
    #[link(name = "user32")]
    extern "system" {
        fn GetClipboardSequenceNumber() -> u32;
        fn GetAsyncKeyState(key: i32) -> i16;
    }
    const ESCAPE: i32 = 0x1B;
    // Safety: neither call takes a pointer.
    let count = || unsafe { GetClipboardSequenceNumber() };
    let before = count();
    tauri_plugin_opener::open_url("ms-screenclip:", None::<&str>).ok()?;
    // Whether Escape has been pressed since the last look. The first look forgets what came before.
    let escape = || unsafe { GetAsyncKeyState(ESCAPE) } != 0;
    escape();
    let start = Instant::now();
    while start.elapsed() < Duration::from_secs(60) {
        std::thread::sleep(Duration::from_millis(50));
        if count() != before {
            return Some("say('Tryk Ctrl+V for at sætte skærmbilledet ind')".into());
        }
        if escape() || !state(app).shooting {
            return None;
        }
    }
    // Given up long ago: do not take the focus from what the user is doing now.
    state(app).shooting = false;
    None
}

#[cfg(not(any(target_os = "macos", windows)))]
fn take_picture(_app: &AppHandle) -> Option<String> {
    None
}

#[cfg(any(target_os = "macos", test))]
fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for part in bytes.chunks(3) {
        let n = part.iter().fold(0u32, |n, b| n << 8 | u32::from(*b)) << (8 * (3 - part.len()));
        for i in 0..4 {
            out.push(if i <= part.len() { LETTERS[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' });
        }
    }
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn base64_matches_the_standard() {
        for (from, to) in [("", ""), ("f", "Zg=="), ("fo", "Zm8="), ("foo", "Zm9v"), ("foob", "Zm9vYg=="), ("\u{f8}l", "w7hs")] {
            assert_eq!(super::base64(from.as_bytes()), to);
        }
    }
}
