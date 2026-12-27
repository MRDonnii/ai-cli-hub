//! The Mac: pictures with its own tool, and the mouse and the keyboard as events like those of real ones.
//! Everything counts in points from the corner of the main screen, also when a screen has more pixels than that.

use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use core_foundation::base::{CFType, TCFType};
use core_foundation::boolean::CFBoolean;
use core_foundation::dictionary::{CFDictionary, CFDictionaryRef};
use core_foundation::runloop::{kCFRunLoopCommonModes, kCFRunLoopDefaultMode, CFRunLoop};
use core_foundation::string::CFString;
use core_graphics::display::CGDisplay;
use core_graphics::event::{
    CGEvent, CGEventFlags, CGEventTap, CGEventTapLocation, CGEventTapOptions, CGEventTapPlacement, CGEventType, CGMouseButton, CallbackResult, EventField, KeyCode,
    ScrollEventUnit,
};
use core_graphics::event_source::{CGEventSource, CGEventSourceStateID};
use core_graphics::geometry::CGPoint;
use image::RgbImage;

use super::core::{Button, Machine, Mouse};
use super::rules::{Area, Key, Mods, Target, Touch};

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGPreflightScreenCaptureAccess() -> bool;
    fn CGRequestScreenCaptureAccess() -> bool;
    fn CGSessionCopyCurrentDictionary() -> CFDictionaryRef;
}

#[link(name = "ApplicationServices", kind = "framework")]
extern "C" {
    fn AXIsProcessTrusted() -> u8;
    fn AXIsProcessTrustedWithOptions(options: CFDictionaryRef) -> u8;
}

#[link(name = "Carbon", kind = "framework")]
extern "C" {
    fn IsSecureEventInputEnabled() -> u8;
}

extern "C" {
    fn kill(pid: i32, signal: i32) -> i32;
}

pub struct This;

/// Asks macOS to put the app on its list, and shows the list.
pub fn open_permission(which: &str) {
    let page = if which == "screen" {
        // SAFETY: takes nothing. Only asks the first time.
        unsafe { CGRequestScreenCaptureAccess() };
        "Privacy_ScreenCapture"
    } else {
        let ask = CFDictionary::from_CFType_pairs(&[(CFString::new("AXTrustedCheckOptionPrompt").as_CFType(), CFBoolean::true_value().as_CFType())]);
        // SAFETY: the dictionary lives through the call.
        unsafe { AXIsProcessTrustedWithOptions(ask.as_concrete_TypeRef()) };
        "Privacy_Accessibility"
    };
    let _ = Command::new("/usr/bin/open").arg(format!("x-apple.systempreferences:com.apple.preference.security?{page}")).status();
}

/// From macOS 15 a window can no longer keep itself out of pictures.
pub fn sees_every_window() -> bool {
    static NEW: OnceLock<bool> = OnceLock::new();
    *NEW.get_or_init(|| said("/usr/bin/sw_vers", &["-productVersion"]).split('.').next().and_then(|v| v.parse::<u32>().ok()).is_none_or(|v| v >= 15))
}

fn said(program: &str, args: &[&str]) -> String {
    Command::new(program).args(args).stderr(Stdio::null()).output().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default()
}

fn source() -> Result<CGEventSource, String> {
    CGEventSource::new(CGEventSourceStateID::HIDSystemState).map_err(|()| "Musen og tastaturet kan ikke styres lige nu".into())
}

fn button_of(b: Button) -> (CGMouseButton, CGEventType, CGEventType, CGEventType) {
    match b {
        Button::Left => (CGMouseButton::Left, CGEventType::LeftMouseDown, CGEventType::LeftMouseUp, CGEventType::LeftMouseDragged),
        Button::Right => (CGMouseButton::Right, CGEventType::RightMouseDown, CGEventType::RightMouseUp, CGEventType::RightMouseDragged),
        Button::Middle => (CGMouseButton::Center, CGEventType::OtherMouseDown, CGEventType::OtherMouseUp, CGEventType::OtherMouseDragged),
    }
}

/// Where a key sits. The programs look at the character as well, which goes along, so other layouts also work.
fn code(key: Key) -> Option<u16> {
    const LETTERS: [u16; 26] = [0, 11, 8, 2, 14, 3, 5, 4, 34, 38, 40, 37, 46, 45, 31, 35, 12, 15, 1, 17, 32, 9, 13, 7, 16, 6];
    const DIGITS: [u16; 10] = [29, 18, 19, 20, 21, 23, 22, 26, 28, 25];
    const F: [u16; 12] = [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111];
    Some(match key {
        Key::Char(c @ 'a'..='z') => LETTERS[c as usize - 'a' as usize],
        Key::Char(c @ '0'..='9') => DIGITS[c as usize - '0' as usize],
        Key::Char(c) => match c {
            '-' => 27,
            '+' | '=' => 24,
            ',' => 43,
            '.' => 47,
            '/' => 44,
            '\'' | 'æ' => 39,
            ';' | 'ø' => 41,
            '[' | 'å' => 33,
            ']' => 30,
            '\\' => 42,
            '`' | '<' => 50,
            _ => return None,
        },
        Key::F(n) => F[usize::from(n) - 1],
        Key::Enter => KeyCode::RETURN,
        Key::Tab => KeyCode::TAB,
        Key::Escape => KeyCode::ESCAPE,
        Key::Space => KeyCode::SPACE,
        Key::Backspace => KeyCode::DELETE,
        Key::Delete => KeyCode::FORWARD_DELETE,
        Key::Up => KeyCode::UP_ARROW,
        Key::Down => KeyCode::DOWN_ARROW,
        Key::Left => KeyCode::LEFT_ARROW,
        Key::Right => KeyCode::RIGHT_ARROW,
        Key::Home => KeyCode::HOME,
        Key::End => KeyCode::END,
        Key::PageUp => KeyCode::PAGE_UP,
        Key::PageDown => KeyCode::PAGE_DOWN,
    })
}

fn tap(code: u16, flags: CGEventFlags, text: Option<&str>) -> Result<(), String> {
    for down in [true, false] {
        let event = CGEvent::new_keyboard_event(source()?, code, down).map_err(|()| "Tasten kunne ikke trykkes")?;
        // Always set, so a key the user happens to hold does not change what is written
        event.set_flags(flags);
        if let Some(text) = text {
            event.set_string(text);
        }
        event.post(CGEventTapLocation::HID);
    }
    Ok(())
}

impl Machine for This {
    fn name(&self) -> String {
        static NAME: OnceLock<String> = OnceLock::new();
        NAME.get_or_init(|| Some(said("/usr/sbin/scutil", &["--get", "ComputerName"])).filter(|n| !n.is_empty()).unwrap_or_else(|| "Mac".into())).clone()
    }

    fn platform(&self) -> &'static str {
        "macos"
    }

    fn missing(&self) -> Vec<&'static str> {
        // SAFETY: neither takes a pointer.
        let (screen, input) = unsafe { (CGPreflightScreenCaptureAccess(), AXIsProcessTrusted() != 0) };
        [(screen, "screen"), (input, "input")].into_iter().filter(|(has, _)| !has).map(|(_, what)| what).collect()
    }

    fn locked(&self) -> bool {
        // SAFETY: gives a dictionary we own, or nothing when nobody is logged in at the screen.
        let session = unsafe { CGSessionCopyCurrentDictionary() };
        if session.is_null() {
            return true;
        }
        let session: CFDictionary<CFString, CFType> = unsafe { CFDictionary::wrap_under_create_rule(session) };
        let is = |key: &str| session.find(CFString::new(key)).and_then(|v| v.downcast::<CFBoolean>()).map(bool::from);
        // The second one is false while another user has the screen
        is("CGSSessionScreenIsLocked") == Some(true) || is("kCGSSessionOnConsoleKey") == Some(false)
    }

    fn screens(&self) -> Result<Vec<Area>, String> {
        let main = CGDisplay::main().id;
        let mut ids = CGDisplay::active_displays().map_err(|_| "Skærmene kunne ikke findes")?;
        ids.sort_by_key(|id| *id != main);
        Ok(ids.into_iter().map(|id| CGDisplay::new(id).bounds()).map(|b| Area { x: b.origin.x, y: b.origin.y, w: b.size.width, h: b.size.height }).collect())
    }

    /// With the Mac's own tool, which also works when the older ways to do it are gone.
    fn grab(&self, area: Area) -> Result<RgbImage, String> {
        static N: AtomicU64 = AtomicU64::new(0);
        // The folder is the user's own, and the file is only there for a moment
        let file = std::env::temp_dir().join(format!("aihub-{}-{}.png", std::process::id(), N.fetch_add(1, Ordering::Relaxed)));
        let done = Command::new("/usr/sbin/screencapture").args(["-x", "-t", "png"])
            .arg(format!("-R{:.0},{:.0},{:.0},{:.0}", area.x, area.y, area.w, area.h)).arg(&file).stderr(Stdio::null()).status();
        let png = std::fs::read(&file);
        let _ = std::fs::remove_file(&file);
        match (done, png) {
            (Ok(s), Ok(png)) if s.success() => image::load_from_memory(&png).map(|i| i.to_rgb8()).map_err(|e| e.to_string()),
            _ => Err("Skærmen kunne ikke ses. Har programmet lov til Skærmoptagelse i Systemindstillinger?".into()),
        }
    }

    fn mouse(&self, what: Mouse) -> Result<(), String> {
        let send = |kind, x, y, button, clicks: u8| -> Result<(), String> {
            let event = CGEvent::new_mouse_event(source()?, kind, CGPoint::new(x, y), button).map_err(|()| "Musen kunne ikke flyttes")?;
            event.set_flags(CGEventFlags::CGEventFlagNull);
            if clicks > 0 {
                event.set_integer_value_field(EventField::MOUSE_EVENT_CLICK_STATE, i64::from(clicks));
            }
            event.post(CGEventTapLocation::HID);
            Ok(())
        };
        match what {
            Mouse::Move(x, y) => send(CGEventType::MouseMoved, x, y, CGMouseButton::Left, 0),
            Mouse::Down(x, y, b, n) => send(button_of(b).1, x, y, button_of(b).0, n),
            Mouse::Up(x, y, b, n) => send(button_of(b).2, x, y, button_of(b).0, n),
            Mouse::Drag(x, y, b) => send(button_of(b).3, x, y, button_of(b).0, 1),
            Mouse::Scroll(right, down) => {
                // Three lines, like a step on a wheel. The Mac counts upwards and to the left.
                let event = CGEvent::new_scroll_event(source()?, ScrollEventUnit::LINE, 2, -3 * down, -3 * right, 0).map_err(|()| "Der kunne ikke rulles")?;
                event.post(CGEventTapLocation::HID);
                Ok(())
            }
        }
    }

    fn write(&self, c: char) -> Result<(), String> {
        tap(if c == ' ' { KeyCode::SPACE } else { 0 }, CGEventFlags::CGEventFlagNull, Some(c.encode_utf8(&mut [0; 4])))
    }

    fn press(&self, mods: Mods, key: Key) -> Result<(), String> {
        if let (Key::Char(c), false) = (key, mods.ctrl || mods.alt || mods.meta || mods.shift) {
            return self.write(c);
        }
        let mut flags = CGEventFlags::CGEventFlagNull;
        for (on, flag) in [
            (mods.ctrl, CGEventFlags::CGEventFlagControl),
            (mods.alt, CGEventFlags::CGEventFlagAlternate),
            (mods.shift, CGEventFlags::CGEventFlagShift),
            (mods.meta, CGEventFlags::CGEventFlagCommand),
        ] {
            if on {
                flags |= flag;
            }
        }
        let code = code(key).ok_or("Tasten findes ikke på tastaturet")?;
        let text = match key {
            Key::Char(c) if !mods.ctrl && !mods.alt => Some(if mods.shift { c.to_uppercase().to_string() } else { c.to_string() }),
            _ => None,
        };
        tap(code, flags, text.as_deref())
    }

    /// macOS itself guards the keyboard while a password is written.
    fn in_password(&self) -> bool {
        // SAFETY: takes nothing.
        unsafe { IsSecureEventInputEnabled() != 0 }
    }

    fn open(&self, target: &Target) -> Result<(), String> {
        let mut open = Command::new("/usr/bin/open");
        match target {
            Target::Page(url) => open.arg(url),
            Target::Program(name) => open.args(["-a", name]),
        };
        match open.stderr(Stdio::null()).status() {
            Ok(s) if s.success() => Ok(()),
            _ => Err("Det kunne ikke åbnes. Er navnet rigtigt?".into()),
        }
    }

    fn shell(&self, command: &str) -> Command {
        use std::os::unix::process::CommandExt;
        let mut c = Command::new("/bin/zsh");
        c.args(["-lc", command]).process_group(0);
        if let Some(home) = std::env::var_os("HOME") {
            c.current_dir(home);
        }
        c
    }

    fn kill(&self, child: &mut Child) {
        // SAFETY: takes no pointer. The command is the leader of its own group, see `shell`, and has not been waited for.
        if let Some(pid) = i32::try_from(child.id()).ok().filter(|&p| p > 0) {
            unsafe { kill(-pid, 9) };
        }
    }

    fn watch(&self, tell: Sender<Touch>) -> Result<Box<dyn Send>, String> {
        let stop = Arc::new(AtomicBool::new(false));
        let (stopped, (ready, begun)) = (stop.clone(), channel());
        std::thread::spawn(move || {
            let own = i64::from(std::process::id());
            let events = vec![
                CGEventType::MouseMoved, CGEventType::LeftMouseDragged, CGEventType::RightMouseDragged, CGEventType::OtherMouseDragged,
                CGEventType::LeftMouseDown, CGEventType::RightMouseDown, CGEventType::OtherMouseDown, CGEventType::ScrollWheel, CGEventType::KeyDown,
            ];
            let made = CGEventTap::new(CGEventTapLocation::Session, CGEventTapPlacement::HeadInsertEventTap, CGEventTapOptions::ListenOnly, events, move |_, kind, event| {
                let own = event.get_integer_value_field(EventField::EVENT_SOURCE_UNIX_PROCESS_ID) == own;
                let touch = match kind {
                    CGEventType::MouseMoved | CGEventType::LeftMouseDragged | CGEventType::RightMouseDragged | CGEventType::OtherMouseDragged => {
                        let at = event.location();
                        Some(Touch::Moved { x: at.x, y: at.y, own })
                    }
                    CGEventType::TapDisabledByTimeout | CGEventType::TapDisabledByUserInput => None,
                    _ if own => None,
                    CGEventType::LeftMouseDown | CGEventType::RightMouseDown | CGEventType::OtherMouseDown => {
                        let at = event.location();
                        Some(Touch::Clicked { x: at.x, y: at.y })
                    }
                    CGEventType::KeyDown if event.get_integer_value_field(EventField::KEYBOARD_EVENT_KEYCODE) == i64::from(KeyCode::ESCAPE) => Some(Touch::Escape),
                    _ => Some(Touch::Pressed),
                };
                if let Some(touch) = touch {
                    let _ = tell.send(touch);
                }
                CallbackResult::Keep
            });
            let source = made.as_ref().ok().and_then(|t| t.mach_port().create_runloop_source(0).ok());
            let (Ok(tap), Some(source)) = (made, source) else {
                let _ = ready.send(false);
                return;
            };
            // SAFETY: names given by the system.
            let (all, normal) = unsafe { (kCFRunLoopCommonModes, kCFRunLoopDefaultMode) };
            CFRunLoop::get_current().add_source(&source, all);
            tap.enable();
            let _ = ready.send(true);
            while !stopped.load(Ordering::Relaxed) {
                CFRunLoop::run_in_mode(normal, Duration::from_millis(200), false);
                // macOS turns it off by itself if the Mac was too busy to listen
                tap.enable();
            }
        });
        if begun.recv_timeout(Duration::from_secs(5)) != Ok(true) {
            stop.store(true, Ordering::Relaxed);
            return Err("Der kan ikke lyttes efter Stop-tasten, og derfor styres computeren ikke. Har programmet lov til Tilgængelighed i Systemindstillinger?".into());
        }
        Ok(Box::new(Listening(stop)))
    }
}

struct Listening(Arc<AtomicBool>);

impl Drop for Listening {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Relaxed);
    }
}
