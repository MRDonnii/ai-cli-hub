//! The small panel at the icon: a right click shows the usage of the accounts and whether there are updates.
//!
//! The panel is a page on the hub (`/bakke`). Like the quick question bar it gets no access to Tauri commands
//! and can only navigate to `https://aihub-app.invalid/panel/<action>`, which never leaves the app.
//! Until the page has said that it runs, a right click shows the native menu, so the app can always be quit.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use tauri::tray::{MouseButton, MouseButtonState};
use tauri::webview::{PageLoadEvent, WebviewWindowBuilder};
#[cfg(target_os = "macos")]
use tauri::LogicalPosition;
#[cfg(not(target_os = "macos"))]
use tauri::PhysicalPosition;
use tauri::{AppHandle, LogicalSize, Manager, Monitor, Rect, Url, WebviewUrl, WebviewWindow, WindowEvent};

use crate::{quick, update};

const LABEL: &str = "panel";
const WIDTH: f64 = 372.0;
const FIRST_HEIGHT: u32 = 420;
/// A page that has not answered for this long is dead: macOS may have ended it to save memory.
const ANSWER_WITHIN: Duration = Duration::from_secs(3);

#[derive(Default)]
pub struct Panel(Mutex<Inner>);

#[derive(Default)]
struct Inner {
    /// The page has said that it runs. An older hub has no such page.
    ready: bool,
    /// What the page has asked for, in logical pixels.
    height: Option<u32>,
    /// Where the icon was at the click, in the units of `quick::mouse`.
    icon: Option<Frame>,
    shown_at: Option<Instant>,
    hidden_at: Option<Instant>,
    /// The left button went down with Control held, which is a right click on a Mac.
    control: bool,
    /// The main window is on its way to the hub and is to show the updates there.
    to_updates: bool,
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Frame {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

fn state(app: &AppHandle) -> MutexGuard<'_, Inner> {
    let panel: &Panel = app.state::<Panel>().inner();
    panel.0.lock().unwrap_or_else(|e| e.into_inner())
}

/// Loads the page out of sight. Never on the caller's thread, see `quick::load`.
pub fn load(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || make(&app));
}

/// Called now and then, also because the hub may have been updated and have the page now.
pub fn keep_trying(app: &AppHandle) {
    if !state(app).ready {
        make(app);
    }
}

fn make(app: &AppHandle) {
    set_ready(app, false);
    let Some(url) = quick::page(app, "bakke") else {
        return;
    };
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.navigate(url);
        return;
    }
    let nav_app = app.clone();
    let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::External(url))
        .title("AI CLI Hub")
        .inner_size(WIDTH, f64::from(FIRST_HEIGHT))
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
        .initialization_script(update::page_script(app))
        .on_navigation(move |url| allow_navigation(&nav_app, url))
        // Another page has taken over, perhaps an error page. If it is ours, it says so itself.
        .on_page_load(|win, load| {
            if load.event() == PageLoadEvent::Started {
                set_ready(win.app_handle(), false);
            }
        })
        .build();
    if let Ok(win) = built {
        // It would inherit the menu of the app, which also makes it taller than asked.
        #[cfg(windows)]
        let _ = win.remove_menu();
        let app = app.clone();
        win.on_window_event(move |event| match event {
            // Not left to the page, which may be busy or gone.
            WindowEvent::Focused(false) => {
                call(&app, "left()");
                hide(&app);
            }
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                hide(&app);
            }
            _ => {}
        });
    }
}

/// The native menu is there exactly when the page is not.
fn set_ready(app: &AppHandle, ready: bool) {
    state(app).ready = ready;
    let handle = app.clone();
    // Read again on the main thread, so the last change wins whichever thread it came from.
    let _ = app.run_on_main_thread(move || {
        let ready = state(&handle).ready;
        if let Some(tray) = handle.tray_by_id(quick::TRAY) {
            let _ = tray.set_show_menu_on_right_click(!ready);
        }
    });
}

fn call(app: &AppHandle, what: &str) {
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.eval(format!("window.__panel?.{what}"));
    }
}

/// The state of the app's own update has changed.
pub fn app_changed(app: &AppHandle) {
    call(app, &format!("app({})", update::app_state(app)));
}

/// A click on the icon. Returns true for a right click, which is no business of the quick question bar.
pub fn click(app: &AppHandle, button: MouseButton, step: MouseButtonState, icon: &Rect) -> bool {
    let (right, ready) = {
        let mut s = state(app);
        if (button, step) == (MouseButton::Left, MouseButtonState::Down) {
            s.control = control_held();
        }
        (button == MouseButton::Right || (button == MouseButton::Left && s.control), s.ready)
    };
    // Otherwise the native menu opens by itself.
    if right && ready && step == MouseButtonState::Up {
        toggle(app, icon);
    }
    right
}

#[cfg(target_os = "macos")]
fn control_held() -> bool {
    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGEventSourceFlagsState(source: i32) -> u64;
    }
    const WHOLE_SESSION: i32 = 0;
    const CONTROL: u64 = 0x4_0000;
    // Safety: takes no pointer.
    unsafe { CGEventSourceFlagsState(WHOLE_SESSION) & CONTROL != 0 }
}

#[cfg(not(target_os = "macos"))]
fn control_held() -> bool {
    false
}

pub fn visible(app: &AppHandle) -> bool {
    app.get_webview_window(LABEL).is_some_and(|w| w.is_visible().unwrap_or(false))
}

fn toggle(app: &AppHandle, icon: &Rect) {
    let (just_opened, just_closed) = {
        let s = state(app);
        (
            s.shown_at.is_some_and(|t| t.elapsed() < quick::DOUBLE_CLICK),
            s.hidden_at.is_some_and(|t| t.elapsed() < quick::SAME_CLICK),
        )
    };
    if visible(app) {
        if !just_opened {
            hide(app);
        }
    } else if just_closed {
        let_go(app);
    } else {
        show(app, icon);
    }
}

fn show(app: &AppHandle, icon: &Rect) {
    let Some(win) = app.get_webview_window(LABEL) else {
        return;
    };
    quick::close(app);
    let icon = at_mouse(app, icon);
    {
        let mut s = state(app);
        s.icon = icon;
        s.shown_at = Some(Instant::now());
    }
    place(app, &win);
    let _ = win.show();
    // Windows may wait with the new scale until the window is seen.
    #[cfg(windows)]
    place(app, &win);
    let _ = win.set_focus();
    #[cfg(windows)]
    watch_focus(app);

    let alive = Arc::new(AtomicBool::new(false));
    let answer = alive.clone();
    let _ = win.eval_with_callback(
        format!("window.__panel?.shown({}), Boolean(window.__panel)", update::app_state(app)),
        move |reply| answer.store(reply == "true", Ordering::Relaxed),
    );
    let app = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(ANSWER_WITHIN);
        if !alive.load(Ordering::Relaxed) {
            hide(&app);
            make(&app);
        }
    });
}

pub fn hide(app: &AppHandle) {
    if !visible(app) {
        return;
    }
    state(app).hidden_at = Some(Instant::now());
    if let Some(win) = app.get_webview_window(LABEL) {
        let _ = win.hide();
    }
    let_go(app);
}

/// macOS keeps the icon marked from the right click until told otherwise.
fn let_go(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    if let Some(tray) = app.tray_by_id(quick::TRAY) {
        let _ = tray.with_inner_tray_icon(|icon| {
            // Safety: the argument is an empty proof of being on the main thread, which is where this runs.
            if let Some(button) = icon.ns_status_item().and_then(|item| item.button(unsafe { std::mem::zeroed() })) {
                button.highlight(false);
            }
        });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

/// Tauri only hears that the page loses the focus, so a panel that never got it would stay for ever.
#[cfg(windows)]
fn watch_focus(app: &AppHandle) {
    #[link(name = "user32")]
    extern "system" {
        fn GetForegroundWindow() -> isize;
    }
    let app = app.clone();
    std::thread::spawn(move || {
        let mut had = false;
        loop {
            std::thread::sleep(Duration::from_millis(250));
            let Some(win) = app.get_webview_window(LABEL).filter(|_| visible(&app)) else {
                return;
            };
            // Safety: takes no pointer.
            let has = win.hwnd().is_ok_and(|own| own.0 as isize == unsafe { GetForegroundWindow() });
            if had && !has {
                hide(&app);
                return;
            }
            if !has {
                let _ = win.set_focus();
            }
            had |= has;
        }
    });
}

/// The frame of the icon in the units of `quick::mouse`: points on macOS, pixels elsewhere.
fn at_mouse(app: &AppHandle, icon: &Rect) -> Option<Frame> {
    let (x, y) = quick::mouse(app)?;
    // The icon is given in pixels of the screen it was clicked on, which is the one with the mouse.
    let scale = if cfg!(target_os = "macos") { screen_at(app, x, y)?.scale_factor() } else { 1.0 };
    let (corner, size) = (icon.position.to_physical::<f64>(scale), icon.size.to_physical::<f64>(scale));
    let frame = Frame { x: corner.x / scale, y: corner.y / scale, w: size.width / scale, h: size.height / scale };
    let inside = (frame.x..=frame.x + frame.w).contains(&x) && (frame.y..=frame.y + frame.h).contains(&y);
    // With several menu bars or taskbars the system may tell about the icon on another one.
    Some(if inside { frame } else { Frame { x, y, w: 0.0, h: 0.0 } })
}

fn screen_at(app: &AppHandle, x: f64, y: f64) -> Option<Monitor> {
    app.monitor_from_point(x, y).ok().flatten().or_else(|| app.primary_monitor().ok().flatten())
}

/// At the icon. Used again when the page changes its height, because on Windows the bottom edge stays put.
fn place(app: &AppHandle, win: &WebviewWindow) {
    let (icon, height) = {
        let s = state(app);
        (s.icon, f64::from(s.height.unwrap_or(FIRST_HEIGHT)))
    };
    let Some(icon) = icon else {
        return;
    };
    let Some(screen) = screen_at(app, icon.x + icon.w / 2.0, icon.y + icon.h / 2.0) else {
        return;
    };
    let (area, scale) = (screen.work_area(), screen.scale_factor());
    // How many of the units above there are to a logical pixel, and to a pixel of the screen.
    let (unit, per_pixel) = if cfg!(target_os = "macos") { (1.0, 1.0 / scale) } else { (scale, 1.0) };
    let area = Frame {
        x: f64::from(area.position.x) * per_pixel,
        y: f64::from(area.position.y) * per_pixel,
        w: f64::from(area.size.width) * per_pixel,
        h: f64::from(area.size.height) * per_pixel,
    };
    let (w, h) = ((WIDTH * unit).min(area.w), (height * unit).min(area.h));
    let (x, y) = spot(icon, area, w, h);
    #[cfg(target_os = "macos")]
    let corner = LogicalPosition::new(x, y);
    #[cfg(not(target_os = "macos"))]
    let corner = PhysicalPosition::new(x.round() as i32, y.round() as i32);
    // Moved first, because the new screen may have another scale.
    let _ = win.set_position(corner);
    let _ = win.set_size(LogicalSize::new(w / unit, h / unit));
    let _ = win.set_position(corner);
}

/// Centred on the icon and above it, or below when there is no room above, as in the menu bar of a Mac.
/// Then pushed inside the area, which leaves out the taskbar, so at a side it ends up beside the taskbar.
fn spot(icon: Frame, area: Frame, w: f64, h: f64) -> (f64, f64) {
    let above = icon.y - h;
    let y = if above >= area.y { above } else { icon.y + icon.h };
    let x = icon.x + (icon.w - w) / 2.0;
    (x.min(area.x + area.w - w).max(area.x), y.min(area.y + area.h - h).max(area.y))
}

/// Returns false for our own address, so the webview stays where it is.
fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    if url.host_str() != Some(update::HOST) {
        return true;
    }
    let (app, path) = (app.clone(), url.path().to_string());
    std::thread::spawn(move || {
        if let Some(action) = path.strip_prefix("/panel/").filter(|_| shows_our_page(&app)) {
            act(&app, action);
        }
    });
    false
}

/// The window may have been sent on to a sign-in page or the like, which has no say here.
fn shows_our_page(app: &AppHandle) -> bool {
    let (Some(win), Some(page)) = (app.get_webview_window(LABEL), quick::page(app, "bakke")) else {
        return false;
    };
    win.url().is_ok_and(|now| now.host_str() == page.host_str() && now.path() == page.path())
}

fn act(app: &AppHandle, action: &str) {
    match action {
        "hide" => hide(app),
        "ask" => {
            hide(app);
            quick::menu(app, "quick_ask");
        }
        "main" => {
            hide(app);
            quick::show_main(app);
        }
        "settings" => {
            hide(app);
            open_updates(app);
        }
        "control" => {
            hide(app);
            crate::control::open(app);
        }
        "usb" => {
            hide(app);
            crate::usb::open();
        }
        "usb-stop" => crate::usb::stop(),
        "quit" => {
            quick::menu(app, "quick_quit");
        }
        "app-check" => update::check_for_panel(app),
        "app-install" => update::install_for_panel(app),
        "app-download" => update::download(app),
        _ => {
            if let Some(height) = action.strip_prefix("ready/").and_then(height) {
                resize(app, height);
                set_ready(app, true);
            } else if let Some(height) = action.strip_prefix("height/").and_then(height) {
                resize(app, height);
            }
        }
    }
}

fn height(text: &str) -> Option<u32> {
    text.parse::<u32>().ok().map(|h| h.clamp(120, 760))
}

fn resize(app: &AppHandle, height: u32) {
    // The lock is let go before anything that waits for the main thread, which may be waiting for the lock.
    let before = state(app).height.replace(height);
    if before == Some(height) || !visible(app) {
        return;
    }
    if let Some(win) = app.get_webview_window(LABEL) {
        place(app, &win);
    }
}

/// The page about updates in the settings of the hub, shown in the main window.
fn open_updates(app: &AppHandle) {
    let (Some(win), Some(home)) = (app.get_webview_window("main"), quick::page(app, "")) else {
        return;
    };
    // The main window may be a guest at another hub, or on the page where the address is typed.
    if win.url().is_ok_and(|u| same_hub(&u, &home)) {
        show_updates(&win);
    } else {
        state(app).to_updates = true;
        let _ = win.navigate(home);
    }
    quick::show_main(app);
}

pub fn main_loaded(app: &AppHandle, url: &Url) {
    let at_home = quick::page(app, "").is_some_and(|home| same_hub(&home, url));
    if at_home && std::mem::take(&mut state(app).to_updates) {
        if let Some(win) = app.get_webview_window("main") {
            show_updates(&win);
        }
    }
}

/// The hub may send an http address on to https, which is another scheme and port but the same hub.
fn same_hub(a: &Url, b: &Url) -> bool {
    a.host_str() == b.host_str() && (a.scheme() != b.scheme() || a.port_or_known_default() == b.port_or_known_default())
}

/// The page may still be starting, so it is given some seconds. Without a login nothing happens.
fn show_updates(win: &WebviewWindow) {
    let _ = win.eval(
        "(function go(n) { if (window.__me && window.__ui?.open) window.__ui.open('updates'); else if (n) setTimeout(go, 200, n - 1); })(50)",
    );
}

#[cfg(test)]
mod tests {
    use super::{height, same_hub, spot, Frame, Url};

    fn f(x: f64, y: f64, w: f64, h: f64) -> Frame {
        Frame { x, y, w, h }
    }

    #[test]
    fn the_panel_stays_at_the_icon_and_inside_the_screen() {
        // macOS: under the menu bar, pushed in from the right edge, and on a second screen to the left
        assert_eq!(spot(f(1000.0, 0.0, 30.0, 24.0), f(0.0, 25.0, 1440.0, 800.0), 372.0, 400.0), (829.0, 25.0));
        assert_eq!(spot(f(1400.0, 0.0, 30.0, 24.0), f(0.0, 25.0, 1440.0, 800.0), 372.0, 400.0), (1068.0, 25.0));
        assert_eq!(spot(f(-500.0, 200.0, 30.0, 24.0), f(-1920.0, 225.0, 1920.0, 1000.0), 372.0, 400.0), (-671.0, 225.0));
        // Windows at 150 %: taskbar at the bottom, at the top, to the left and to the right
        let (w, h) = (558.0, 600.0);
        assert_eq!(spot(f(2200.0, 1380.0, 36.0, 48.0), f(0.0, 0.0, 2560.0, 1368.0), w, h), (1939.0, 768.0));
        assert_eq!(spot(f(2200.0, 12.0, 36.0, 48.0), f(0.0, 72.0, 2560.0, 1368.0), w, h), (1939.0, 72.0));
        assert_eq!(spot(f(12.0, 1300.0, 36.0, 48.0), f(72.0, 0.0, 2488.0, 1440.0), w, h), (72.0, 700.0));
        assert_eq!(spot(f(2510.0, 1300.0, 36.0, 48.0), f(0.0, 0.0, 2488.0, 1440.0), w, h), (1930.0, 700.0));
        // In the flyout with hidden icons, which is inside the area
        assert_eq!(spot(f(2200.0, 1290.0, 48.0, 48.0), f(0.0, 0.0, 2560.0, 1368.0), w, h), (1945.0, 690.0));
        // As tall as the whole area
        assert_eq!(spot(f(2200.0, 1300.0, 48.0, 48.0), f(0.0, 0.0, 2560.0, 1368.0), w, 1368.0), (1945.0, 0.0));
    }

    #[test]
    fn a_hub_that_moves_to_https_is_the_same_hub() {
        let same = |a: &str, b: &str| same_hub(&Url::parse(a).unwrap(), &Url::parse(b).unwrap());
        assert!(same("http://hub.example.com/", "https://hub.example.com/login"));
        assert!(same("http://hub.example.com:8560/", "https://hub.example.com/"));
        assert!(!same("http://hub.example.com:8560/", "http://hub.example.com:8561/"));
        assert!(!same("https://hub.example.com/", "https://other.example.com/"));
    }

    #[test]
    fn only_a_sensible_height_is_used() {
        assert_eq!(height("300"), Some(300));
        assert_eq!((height("0"), height("99999")), (Some(120), Some(760)));
        assert_eq!((height("-5"), height("3.5"), height(""), height("9999999999")), (None, None, None, None));
    }
}
