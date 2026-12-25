//! Agents that use something the user has plugged into this computer: an ESP32, a drive, a dongle.
//!
//! `core` decides, `link` talks with the hub, `port` and `files` do the work, `mac` and `win` find what is there. Here is
//! what the user sees: a window that asks and shows what is plugged in while it happens, and the choice in the menus.
//! The window is drawn by the app itself (`ui/usb.html`), never by the hub, so nobody else can say yes.

mod core;
mod files;
mod link;
#[cfg(target_os = "macos")]
mod mac;
#[cfg(not(any(windows, target_os = "macos")))]
mod none;
mod port;
#[cfg(unix)]
mod posix;
mod reset;
mod rules;
#[cfg(all(test, unix))]
mod tests;
#[cfg(windows)]
mod win;

use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};

use serde_json::{json, Value};
use tauri::menu::{CheckMenuItem, IsMenuItem, Menu, MenuItem, Submenu};
use tauri::{AppHandle, Url, Wry};

use self::core::{Core, Face, Times, View};
use self::link::Link;
#[cfg(target_os = "macos")]
use self::mac::This;
#[cfg(not(any(windows, target_os = "macos")))]
use self::none::This;
#[cfg(windows)]
use self::win::This;
use crate::link::{keep, Line};
use crate::{card, control};

const TITLE: &str = "Lad agenter bruge USB på denne computer";
const PAGE: &str = "usb.html";
const CARD: &str = "usb";
/// The two choices in the menus
pub const SWITCH: &str = "usb";
pub const STOP: &str = "usb_stop";

struct Usb {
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
}

static USB: OnceLock<Usb> = OnceLock::new();
static MENUS: Mutex<Vec<InMenu>> = Mutex::new(Vec::new());

fn shown() -> Option<MutexGuard<'static, Shown>> {
    USB.get().map(|u| u.shown.lock().unwrap_or_else(|e| e.into_inner()))
}

fn paint() {
    if let Some(u) = USB.get() {
        let _ = u.paint.send(());
    }
}

struct Window;

impl Face for Window {
    fn changed(&self) {
        paint();
    }
}

pub fn start(app: &AppHandle) {
    let (signal, painted) = channel();
    let core = Core::start(Arc::new(This), Box::new(Window), Times::default());
    let shown_now = Shown { line: Line::Off, hub: chosen(app), setup: false, height: 300.0 };
    if USB.set(Usb { core: core.clone(), paint: signal, shown: Mutex::new(shown_now) }).is_err() {
        return;
    }
    let painter = app.clone();
    std::thread::spawn(move || {
        let mut told = "";
        while painted.recv().is_ok() {
            while painted.try_recv().is_ok() {}
            draw(&painter, &mut told);
        }
    });
    paint();
    let app = app.clone();
    std::thread::spawn(move || {
        keep(
            &Link(core),
            || shown().and_then(|s| s.hub.clone()),
            |url| crate::login(&app, url),
            |line| {
                if shown().is_some_and(|mut s| std::mem::replace(&mut s.line, line) != line) {
                    paint();
                }
            },
        );
    });
}

fn chosen(app: &AppHandle) -> Option<String> {
    let conf = crate::load_config(app);
    (conf.usb && !conf.server_url.is_empty()).then_some(conf.server_url)
}

/// Also when another hub is chosen
pub fn settings_changed(app: &AppHandle) {
    let hub = chosen(app);
    let other = shown().is_some_and(|mut s| std::mem::replace(&mut s.hub, hub.clone()) != hub);
    if let Some(u) = USB.get().filter(|_| other) {
        // What the user said yes to was for the hub from before
        u.core.off();
    }
    paint();
}

fn set(app: &AppHandle, on: bool) {
    let mut conf = crate::load_config(app);
    conf.usb = on;
    let _ = crate::save_config(app, &conf);
    settings_changed(app);
}

/// For the panel at the icon: "off", "lost", "refused", "idle", "asking" or "active"
pub fn word() -> &'static str {
    let (Some((on, line)), Some(u)) = (shown().map(|s| (s.hub.is_some(), s.line)), USB.get()) else {
        return "off";
    };
    let view = u.core.view();
    match line {
        _ if !on => "off",
        // Also while the line is away for a moment, so it can be stopped
        _ if !view.uses.is_empty() => "active",
        Line::On if view.question.is_some() => "asking",
        Line::On => "idle",
        Line::Refused => "refused",
        Line::Off | Line::Lost => "lost",
    }
}

/// The window with the switch.
pub fn open() {
    if let Some(mut s) = shown() {
        s.setup = true;
    }
    paint();
}

/// Not on the caller's thread, because it waits for the port to be closed.
pub fn stop() {
    if let Some(u) = USB.get() {
        std::thread::spawn(|| u.core.stop());
    }
}

// --- The menus ---

#[derive(Clone)]
pub enum Place {
    Bar(Submenu<Wry>),
    Tray(Menu<Wry>),
}

impl Place {
    fn append(&self, item: &dyn IsMenuItem<Wry>) -> tauri::Result<()> {
        match self {
            Place::Bar(m) => m.append(item),
            Place::Tray(m) => m.append(item),
        }
    }

    fn insert(&self, item: &dyn IsMenuItem<Wry>, at: usize) -> tauri::Result<()> {
        match self {
            Place::Bar(m) => m.insert(item, at),
            Place::Tray(m) => m.insert(item, at),
        }
    }

    fn remove(&self, item: &dyn IsMenuItem<Wry>) -> tauri::Result<()> {
        match self {
            Place::Bar(m) => m.remove(item),
            Place::Tray(m) => m.remove(item),
        }
    }

    fn after_the_switch(&self) -> tauri::Result<usize> {
        let items = match self {
            Place::Bar(m) => m.items(),
            Place::Tray(m) => m.items(),
        }?;
        Ok(items.iter().position(|i| i.id().as_ref() == SWITCH).map_or(items.len(), |i| i + 1))
    }
}

struct InMenu {
    place: Place,
    switch: CheckMenuItem<Wry>,
    /// Only in the menu while something is in use
    stop: MenuItem<Wry>,
    stoppable: bool,
}

/// Puts the choice at the end of a menu.
pub fn add_to(app: &AppHandle, place: Place) -> tauri::Result<()> {
    let switch = CheckMenuItem::with_id(app, SWITCH, TITLE, true, crate::load_config(app).usb, None::<&str>)?;
    let stop = MenuItem::with_id(app, STOP, "Stop", true, None::<&str>)?;
    place.append(&switch)?;
    MENUS.lock().unwrap_or_else(|e| e.into_inner()).push(InMenu { place, switch, stop, stoppable: false });
    Ok(())
}

/// A choice in one of them.
pub fn chosen_in_menu(app: &AppHandle, id: &str) {
    if id == STOP {
        return stop();
    }
    // As in `stop`
    let app = app.clone();
    std::thread::spawn(move || set(&app, !crate::load_config(&app).usb));
}

fn draw_menus(on: bool, view: &View) {
    let text = match view.uses.as_slice() {
        [] => None,
        [one] => Some(format!("Stop brug af {}", one.name)),
        more => Some(format!("Stop brug af {} USB-enheder", more.len())),
    };
    for m in MENUS.lock().unwrap_or_else(|e| e.into_inner()).iter_mut() {
        // Clicked, the mark changes by itself, so it is always set
        let _ = m.switch.set_checked(on);
        if let Some(text) = &text {
            let _ = m.stop.set_text(text);
        }
        if m.stoppable != text.is_some() {
            let done = if m.stoppable { m.place.remove(&m.stop) } else { m.place.after_the_switch().and_then(|at| m.place.insert(&m.stop, at)) };
            if done.is_ok() {
                m.stoppable = !m.stoppable;
            }
        }
    }
}

// --- Drawing. Only on the painter's thread, so nothing overtakes anything. ---

fn draw(app: &AppHandle, told: &mut &'static str) {
    let Some(u) = USB.get() else {
        return;
    };
    let view = u.core.view();
    let (setup, hub, line, height) = shown().map_or((false, None, Line::Off, 300.0), |s| (s.setup, s.hub.clone(), s.line, s.height));
    let page = page(&view, setup, hub.as_deref(), line, !crate::load_config(app).server_url.is_empty());
    // Another agent may have the mouse right now, and it is not the one to answer
    control::hands_off(view.question.is_some());
    card::show(app, CARD, PAGE, &page, height, allow_navigation, close);
    draw_menus(hub.is_some() || crate::load_config(app).usb, &view);
    let now = word();
    if std::mem::replace(told, now) != now {
        crate::panel::app_changed(app);
    }
}

fn page(view: &View, setup: bool, hub: Option<&str>, line: Line, known: bool) -> Value {
    if let Some(q) = &view.question {
        let rows: Vec<Value> = q.rows.iter().map(|r| json!({ "key": r.key, "kind": r.kind.word(), "name": r.name, "about": r.about, "new": r.new, "taken": r.taken })).collect();
        let hub = hub.and_then(|h| Url::parse(h).ok()).and_then(|u| u.host_str().map(str::to_string)).unwrap_or_default();
        return json!({ "kind": "ask", "id": q.id, "title": q.title, "wish": q.wish, "want": q.want.map(|k| k.word()), "hub": hub, "rows": rows });
    }
    if !setup {
        return Value::Null;
    }
    let line = match line {
        Line::On => "on",
        Line::Refused => "refused",
        Line::Off | Line::Lost => "lost",
    };
    let uses: Vec<Value> = view.uses.iter().map(|u| json!({ "name": u.name, "title": u.title, "present": u.present })).collect();
    json!({ "kind": "setup", "on": hub.is_some(), "line": line, "known": known, "uses": uses })
}

/// Closed without an answer, which is a no
fn close() {
    let Some(u) = USB.get() else {
        return;
    };
    match u.core.view().question {
        Some(q) => u.core.answer(q.id, None),
        None => {
            if let Some(mut s) = shown() {
                s.setup = false;
            }
        }
    }
    paint();
}

fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    card::heard(app, url, "/usb/", act)
}

fn act(app: &AppHandle, action: &str) {
    let Some(u) = USB.get() else {
        return;
    };
    let mut words = action.split('/');
    let (what, numbers) = (words.next().unwrap_or(""), words.map(|n| n.parse::<u64>().ok()).collect::<Vec<_>>());
    match (what, numbers.as_slice()) {
        ("ready", _) => paint(),
        ("close", _) => close(),
        ("stop", _) => stop(),
        ("on", _) => set(app, true),
        ("off", _) => set(app, false),
        ("yes", [Some(id), Some(key)]) => u.core.answer(*id, u32::try_from(*key).ok()),
        ("no", [Some(id)]) => u.core.answer(*id, None),
        ("height", [Some(h)]) => {
            if let Some(mut s) = shown() {
                s.height = h.clamp(&120, &700).to_owned() as f64;
            }
            paint();
        }
        _ => {}
    }
}
