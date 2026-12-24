//! Agents that see the screen and use the mouse and the keyboard, when the user allows it.
//!
//! `core` decides, `link` talks with the hub, `mac` and `win` do it. Here is what the user sees: a window with
//! the switch and the questions, and while an agent is in control a bar with Stop and an orange edge round the screens.
//! They are drawn by the app itself (`ui/styring.html`), never by the hub, so nobody else can say yes.

mod core;
mod link;
#[cfg(target_os = "macos")]
mod mac;
#[cfg(not(any(windows, target_os = "macos")))]
mod none;
mod picture;
mod rules;
#[cfg(windows)]
mod win;

use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
#[cfg(target_os = "macos")]
use tauri::LogicalPosition;
#[cfg(not(target_os = "macos"))]
use tauri::PhysicalPosition;
use tauri::webview::WebviewWindowBuilder;
use tauri::{AppHandle, LogicalSize, Manager, Monitor, Url, WebviewUrl, WebviewWindow, WindowEvent};

use self::core::{Answer, Core, Face, Question, State};
use self::link::Line;
#[cfg(target_os = "macos")]
use self::mac::This;
#[cfg(not(any(windows, target_os = "macos")))]
use self::none::This;
#[cfg(windows)]
use self::win::This;
use crate::{quick, update};

#[cfg(target_os = "macos")]
pub use self::picture::base64;

pub const TITLE: &str = "Lad agenter styre denne computer…";
const CARD: &str = "control";
const BAR: &str = "control-bar";
const EDGE: &str = "control-edge-";
const CARD_WIDTH: f64 = 440.0;
/// The same numbers as in `styring.html`: the pill, and how much of it at the right is the Stop button
const BAR_SIZE: (f64, f64) = (248.0, 46.0);
const STOP_WIDTH: f64 = 76.0;
/// How long the page takes to fade away
const FADE: Duration = Duration::from_millis(500);

pub struct Control {
    core: Arc<Core>,
    paint: Sender<()>,
    shown: Mutex<Shown>,
}

struct Shown {
    line: Line,
    /// The hub that may ask, or nothing while it is turned off
    hub: Option<String>,
    /// The user has the window with the switch open
    setup: bool,
    height: f64,
    /// The agent presses something, so the bar does not take it
    through_until: Option<Instant>,
}

static CONTROL: OnceLock<Control> = OnceLock::new();

fn shown() -> Option<MutexGuard<'static, Shown>> {
    CONTROL.get().map(|c| c.shown.lock().unwrap_or_else(|e| e.into_inner()))
}

fn paint() {
    if let Some(c) = CONTROL.get() {
        let _ = c.paint.send(());
    }
}

struct Windows(AppHandle);

impl Face for Windows {
    fn changed(&self) {
        paint();
    }

    fn is_stop(&self, x: f64, y: f64) -> bool {
        self.0.get_webview_window(BAR).is_some_and(|bar| on_stop(&bar, x, y))
    }

    fn make_way(&self, x: f64, y: f64) {
        let Some(bar) = self.0.get_webview_window(BAR) else {
            return;
        };
        if frame(&bar).is_some_and(|f| f.holds(x, y)) {
            if let Some(mut s) = shown() {
                s.through_until = Some(Instant::now() + Duration::from_millis(900));
            }
            let _ = bar.set_ignore_cursor_events(true);
        }
    }

    /// The windows ask to be left out themselves, see `ours`. Newer Macs do not listen, so there they are taken away for a moment.
    fn step_aside(&self, away: bool) {
        #[cfg(target_os = "macos")]
        if mac::sees_every_window() {
            for (label, win) in self.0.webview_windows() {
                if label == BAR || label.starts_with(EDGE) {
                    let _ = if away { win.hide() } else { win.show() };
                }
            }
            if away {
                std::thread::sleep(Duration::from_millis(90));
            }
        }
        #[cfg(not(target_os = "macos"))]
        let _ = away;
    }
}

pub fn start(app: &AppHandle) {
    let (signal, painted) = channel();
    let core = Arc::new(Core::new(Box::new(This), Box::new(Windows(app.clone()))));
    let shown_now = Shown { line: Line::Off, hub: chosen(app), setup: false, height: 260.0, through_until: None };
    if CONTROL.set(Control { core: core.clone(), paint: signal, shown: Mutex::new(shown_now) }).is_err() {
        return;
    }
    let painter = app.clone();
    std::thread::spawn(move || loop {
        // While the switch is shown it follows what the user does in the settings of the Mac
        let look = shown().is_some_and(|s| s.setup);
        match painted.recv_timeout(Duration::from_secs(if look { 1 } else { 3600 })) {
            Err(RecvTimeoutError::Disconnected) => return,
            _ => while painted.try_recv().is_ok() {},
        }
        draw(&painter);
    });
    let app = app.clone();
    std::thread::spawn(move || {
        link::keep(
            &core,
            || shown().and_then(|s| s.hub.clone()),
            |url| login(&app, url),
            |line| {
                let new = shown().is_some_and(|mut s| std::mem::replace(&mut s.line, line) != line);
                if new {
                    crate::panel::app_changed(&app);
                    paint();
                }
            },
        );
    });
}

fn chosen(app: &AppHandle) -> Option<String> {
    let conf = crate::load_config(app);
    (conf.control && !conf.server_url.is_empty()).then_some(conf.server_url)
}

/// The window is logged in with a cookie. Through Tailscale it has none and needs none.
fn login(app: &AppHandle, url: &str) -> String {
    let (Some(win), Ok(url)) = (app.get_webview_window("main"), Url::parse(url)) else {
        return String::new();
    };
    win.cookies_for_url(url).unwrap_or_default().iter().map(|c| format!("{}={}", c.name(), c.value())).collect::<Vec<_>>().join("; ")
}

/// Also when another hub is chosen
pub fn settings_changed(app: &AppHandle) {
    let hub = chosen(app);
    if let Some(mut s) = shown() {
        s.hub = hub;
    }
    paint();
    crate::panel::app_changed(app);
}

/// For the panel at the icon: "off", "lost", "refused", "idle", "asking", "active" or "paused"
pub fn word(_app: &AppHandle) -> &'static str {
    let Some((on, line)) = shown().map(|s| (s.hub.is_some(), s.line)) else {
        return "off";
    };
    match line {
        _ if !on => "off",
        Line::On => CONTROL.get().map_or("off", |c| c.core.view().state.word()),
        Line::Refused => "refused",
        Line::Off | Line::Lost => "lost",
    }
}

/// The window with the switch.
pub fn open(_app: &AppHandle) {
    if let Some(mut s) = shown() {
        s.setup = true;
    }
    paint();
}

fn set(app: &AppHandle, on: bool) {
    let mut conf = crate::load_config(app);
    conf.control = on;
    let _ = crate::save_config(app, &conf);
    settings_changed(app);
}

// --- Drawing. Only on the painter's thread, so nothing overtakes anything. ---

fn draw(app: &AppHandle) {
    let Some(c) = CONTROL.get() else {
        return;
    };
    let view = c.core.view();
    let on = matches!(view.state, State::Active | State::Paused);
    let bar = app.get_webview_window(BAR);
    if on && bar.is_none() {
        // Never without the sign and the way to stop it
        if !begin(app) {
            c.core.end();
            return;
        }
    } else if let (false, Some(bar)) = (on, bar) {
        for win in signs(app) {
            let _ = win.eval("window.__leave?.()");
        }
        std::thread::sleep(FADE);
        // Another conversation may have been let in just now, and then the bar is built anew
        let _ = bar.destroy();
        for win in signs(app) {
            let _ = win.destroy();
        }
        if c.core.view().state != State::Idle {
            paint();
        }
    }
    for win in signs(app) {
        let _ = win.eval(format!("window.__draw?.({})", json!({ "paused": view.state == State::Paused })));
    }

    let (setup, hub, line) = shown().map_or((false, false, Line::Off), |s| (s.setup, s.hub.is_some(), s.line));
    let page = match &view.question {
        Some((id, what)) => {
            let (kind, text) = match what {
                Question::Start => ("start", ""),
                Question::Command(c) => ("command", c.as_str()),
                Question::Confirm(t) => ("confirm", t.as_str()),
            };
            json!({ "kind": kind, "id": id, "title": view.title, "text": text })
        }
        None if setup => {
            let line = match line {
                Line::On => "on",
                Line::Refused => "refused",
                Line::Off | Line::Lost => "lost",
            };
            let known = !crate::load_config(app).server_url.is_empty();
            json!({ "kind": "setup", "on": hub, "line": line, "known": known, "missing": c.core.machine().missing(), "active": on, "title": view.title })
        }
        None => Value::Null,
    };
    card(app, &page);
}

/// The bar and the edges
fn signs(app: &AppHandle) -> Vec<WebviewWindow> {
    app.webview_windows().into_iter().filter(|(label, _)| label == BAR || label.starts_with(EDGE)).map(|(_, win)| win).collect()
}

/// The parts all these windows share. They are never in a picture of the screen.
fn ours<'a>(app: &'a AppHandle, label: &str, part: &str) -> WebviewWindowBuilder<'a, tauri::Wry, AppHandle> {
    let nav_app = app.clone();
    WebviewWindowBuilder::new(app, label, WebviewUrl::App("styring.html".into()))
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
        .on_navigation(move |url| allow_navigation(&nav_app, url))
}

fn begin(app: &AppHandle) -> bool {
    let screens = app.available_monitors().unwrap_or_default();
    for (i, screen) in screens.iter().enumerate() {
        // Only decoration, so a missing one stops nothing
        if let Ok(edge) = ours(app, &format!("{EDGE}{i}"), "edge").focused(false).focusable(false).build() {
            #[cfg(windows)]
            let _ = edge.remove_menu();
            let _ = edge.set_ignore_cursor_events(true);
            let mut size = screen.size().to_logical::<f64>(screen.scale_factor());
            // Windows puts the taskbar away behind a window that fills the whole screen
            if cfg!(windows) {
                size.height -= 1.0;
            }
            put(&edge, screen, false, (size.width, size.height), |_| (0.0, 0.0));
            let _ = edge.show();
        }
    }
    let Ok(bar) = ours(app, BAR, "bar").inner_size(BAR_SIZE.0, BAR_SIZE.1).focused(false).focusable(false).build() else {
        return false;
    };
    #[cfg(windows)]
    let _ = bar.remove_menu();
    let _ = bar.set_ignore_cursor_events(true);
    if let Some(screen) = app.primary_monitor().ok().flatten().or_else(|| screens.into_iter().next()) {
        put(&bar, &screen, true, BAR_SIZE, |room| ((room.0 - BAR_SIZE.0) / 2.0, 8.0));
    }
    let ok = bar.show().is_ok();
    follow_mouse(app);
    ok
}

/// The bar only takes the mouse on its Stop button. Everywhere else the click goes to what lies behind.
fn follow_mouse(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || {
        let mut takes = false;
        while let Some(bar) = app.get_webview_window(BAR) {
            let through = shown().is_some_and(|s| s.through_until.is_some_and(|t| t > Instant::now()));
            let over = !through && quick::mouse(&app).is_some_and(|(x, y)| on_stop(&bar, x, y));
            // Also after `make_way`, which has turned it off without telling
            if over != takes || through {
                takes = over;
                let _ = bar.set_ignore_cursor_events(!over);
            }
            std::thread::sleep(Duration::from_millis(40));
        }
    });
}

fn on_stop(bar: &WebviewWindow, x: f64, y: f64) -> bool {
    frame(bar).is_some_and(|f| f.holds(x, y) && x >= f.x + f.w * (1.0 - STOP_WIDTH / BAR_SIZE.0))
}

/// In the units of the mouse: points on macOS, pixels elsewhere.
fn frame(win: &WebviewWindow) -> Option<rules::Area> {
    let (at, size) = (win.outer_position().ok()?, win.outer_size().ok()?);
    let scale = if cfg!(target_os = "macos") { win.scale_factor().ok()? } else { 1.0 };
    Some(rules::Area { x: f64::from(at.x) / scale, y: f64::from(at.y) / scale, w: f64::from(size.width) / scale, h: f64::from(size.height) / scale })
}

/// `at` gives the corner inside the screen, or inside what the menu bar and the taskbar leave, from its size. All in logical pixels.
fn put(win: &WebviewWindow, screen: &Monitor, free: bool, size: (f64, f64), at: impl Fn((f64, f64)) -> (f64, f64)) {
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

fn card(app: &AppHandle, page: &Value) {
    let win = app.get_webview_window(CARD);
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
            let Ok(win) = ours(app, CARD, "card").inner_size(CARD_WIDTH, 260.0).build() else {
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
    let height = shown().map_or(260.0, |s| s.height);
    let at_mouse = quick::mouse(app).and_then(|(x, y)| app.monitor_from_point(x, y).ok().flatten());
    let screen = win.is_visible().unwrap_or(false).then(|| win.current_monitor().ok().flatten()).flatten().or(at_mouse).or_else(|| app.primary_monitor().ok().flatten());
    if let Some(screen) = screen {
        put(&win, &screen, true, (CARD_WIDTH, height), |room| ((room.0 - CARD_WIDTH) / 2.0, ((room.1 - height) / 3.0).max(0.0)));
    }
    if !win.is_visible().unwrap_or(false) {
        let _ = win.show();
        let _ = win.set_focus();
    }
}

/// Closed without an answer, which is a no
fn close() {
    let Some(c) = CONTROL.get() else {
        return;
    };
    match c.core.view().question {
        Some((id, _)) => c.core.answer(id, Answer::No),
        None => {
            if let Some(mut s) = shown() {
                s.setup = false;
            }
        }
    }
    paint();
}

/// Returns false for our own address, so the webview stays where it is. These windows never show anything but the app's own page.
fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    if url.host_str() != Some(update::HOST) {
        return matches!((url.scheme(), url.host_str()), ("tauri", _) | ("http" | "https", Some("tauri.localhost")));
    }
    let (app, path) = (app.clone(), url.path().trim_start_matches("/control/").to_string());
    std::thread::spawn(move || act(&app, &path));
    false
}

fn act(app: &AppHandle, action: &str) {
    let Some(c) = CONTROL.get() else {
        return;
    };
    let (what, rest) = action.split_once('/').unwrap_or((action, ""));
    match what {
        "ready" => paint(),
        "stop" => c.core.end(),
        "close" => close(),
        "on" => set(app, true),
        "off" => {
            c.core.end();
            set(app, false);
        }
        #[cfg(target_os = "macos")]
        "permission" if matches!(rest, "screen" | "input") => mac::open_permission(rest),
        "yes" | "no" | "all" => {
            if let Ok(id) = rest.parse() {
                c.core.answer(id, match what {
                    "yes" => Answer::Yes,
                    "all" => Answer::AllCommands,
                    _ => Answer::No,
                });
            }
        }
        "height" => {
            if let (Ok(h), Some(mut s)) = (rest.parse::<u32>(), shown()) {
                s.height = f64::from(h.clamp(120, 700));
            }
            paint();
        }
        _ => {}
    }
}
