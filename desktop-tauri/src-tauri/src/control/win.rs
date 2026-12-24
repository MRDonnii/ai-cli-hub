//! Windows. Everything counts in pixels across all screens, because the app itself is not scaled.

use std::cell::RefCell;
use std::mem::size_of;
use std::os::windows::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{channel, Sender};
use std::time::Duration;

use image::RgbImage;
use windows::core::{w, BOOL, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, EnumDisplayMonitors, GetDC, GetDIBits, GetMonitorInfoW, ReleaseDC, SelectObject, BITMAPINFO,
    BITMAPINFOHEADER, CAPTUREBLT, DIB_RGB_COLORS, HDC, HMONITOR, MONITORINFO, SRCCOPY,
};
use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED};
use windows::Win32::System::RemoteDesktop::{WTSFreeMemory, WTSQuerySessionInformationW, WTSSessionInfoEx, WTSINFOEXW, WTS_CURRENT_SESSION};
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::Accessibility::{CUIAutomation, IUIAutomation};
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, GetSystemMetrics, PostThreadMessageW, SetWindowsHookExW, UnhookWindowsHookEx, KBDLLHOOKSTRUCT, MSG, MSLLHOOKSTRUCT, SM_CXVIRTUALSCREEN,
    SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SW_SHOWNORMAL, WH_KEYBOARD_LL, WH_MOUSE_LL, WM_KEYDOWN, WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_MOUSEMOVE, WM_QUIT, WM_RBUTTONDOWN, WM_SYSKEYDOWN,
};

use super::core::{Button, Machine, Mouse};
use super::picture::base64;
use super::rules::{of_65536, Area, Key, Mods, Target, Touch};

/// Goes along with everything this app does, so it can be told from the user.
const OURS: usize = 0x4149_4855;
const NO_WINDOW: u32 = 0x0800_0000;

pub struct This;

fn send(inputs: &[INPUT]) -> Result<(), String> {
    // SAFETY: the list is ours and has the size that is given.
    if unsafe { SendInput(inputs, size_of::<INPUT>() as i32) } as usize == inputs.len() {
        Ok(())
    } else {
        Err("Windows tog ikke imod det. Måske er et program, der kører som administrator, forrest".into())
    }
}

fn mouse(dx: i32, dy: i32, data: i32, flags: MOUSE_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_MOUSE, Anonymous: INPUT_0 { mi: MOUSEINPUT { dx, dy, mouseData: data as u32, dwFlags: flags, time: 0, dwExtraInfo: OURS } } }
}

fn to(x: f64, y: f64) -> INPUT {
    // SAFETY: takes no pointer.
    let m = |what| unsafe { GetSystemMetrics(what) };
    let (left, top, wide, high) = (m(SM_XVIRTUALSCREEN), m(SM_YVIRTUALSCREEN), m(SM_CXVIRTUALSCREEN).max(1), m(SM_CYVIRTUALSCREEN).max(1));
    mouse(of_65536(x, left, wide), of_65536(y, top, high), 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
}

fn key(vk: VIRTUAL_KEY, scan: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: vk, wScan: scan, dwFlags: flags, time: 0, dwExtraInfo: OURS } } }
}

fn stroke(vk: VIRTUAL_KEY, up: bool) -> INPUT {
    let far = matches!(vk, VK_UP | VK_DOWN | VK_LEFT | VK_RIGHT | VK_HOME | VK_END | VK_PRIOR | VK_NEXT | VK_DELETE | VK_LWIN);
    // SAFETY: takes no pointer.
    let scan = unsafe { MapVirtualKeyW(u32::from(vk.0), MAPVK_VK_TO_VSC) } as u16;
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if far {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    key(vk, scan, flags)
}

fn powershell(script: &str) -> Command {
    let wide: Vec<u8> = script.encode_utf16().flat_map(u16::to_le_bytes).collect();
    let mut c = Command::new("powershell.exe");
    // As one word, so nothing in it can be taken for something else on the way
    c.args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", &base64(&wide)]).creation_flags(NO_WINDOW);
    if let Some(home) = std::env::var_os("USERPROFILE") {
        c.current_dir(home);
    }
    c
}

impl Machine for This {
    fn name(&self) -> String {
        std::env::var("COMPUTERNAME").unwrap_or_else(|_| "Windows".into())
    }

    fn platform(&self) -> &'static str {
        "windows"
    }

    fn missing(&self) -> Vec<&'static str> {
        vec![]
    }

    fn locked(&self) -> bool {
        const LOCKED: i32 = 0;
        let (mut data, mut size) = (PWSTR::null(), 0);
        // SAFETY: Windows gives a block of memory with the asked for structure, which is read before it is given back.
        unsafe {
            if WTSQuerySessionInformationW(None, WTS_CURRENT_SESSION, WTSSessionInfoEx, &mut data, &mut size).is_err() || data.is_null() {
                return false;
            }
            let info = data.0.cast::<WTSINFOEXW>();
            let locked = size as usize >= size_of::<WTSINFOEXW>() && (*info).Level == 1 && (*info).Data.WTSInfoExLevel1.SessionFlags == LOCKED;
            WTSFreeMemory(data.0.cast());
            locked
        }
    }

    fn screens(&self) -> Result<Vec<Area>, String> {
        unsafe extern "system" fn each(monitor: HMONITOR, _: HDC, _: *mut RECT, list: LPARAM) -> BOOL {
            let mut info = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
            // SAFETY: `list` is the vector below, which lives until all screens have been told about.
            unsafe {
                if GetMonitorInfoW(monitor, &mut info).as_bool() {
                    let r = info.rcMonitor;
                    let area = Area { x: f64::from(r.left), y: f64::from(r.top), w: f64::from(r.right - r.left), h: f64::from(r.bottom - r.top) };
                    (*(list.0 as *mut Vec<(bool, Area)>)).push((info.dwFlags & 1 == 1, area));
                }
            }
            true.into()
        }
        let mut found: Vec<(bool, Area)> = Vec::new();
        // SAFETY: see above.
        let _ = unsafe { EnumDisplayMonitors(None, None, Some(each), LPARAM(&raw mut found as isize)) };
        if found.is_empty() {
            return Err("Der blev ikke fundet nogen skærm".into());
        }
        found.sort_by_key(|(main, _)| !main);
        Ok(found.into_iter().map(|(_, area)| area).collect())
    }

    fn grab(&self, area: Area) -> Result<RgbImage, String> {
        let (x, y, w, h) = (area.x as i32, area.y as i32, area.w as i32, area.h as i32);
        let mut pixels = vec![0u8; w as usize * h as usize * 4];
        // SAFETY: everything that is made here is given back, and the buffer has room for 4 bytes per pixel.
        let lines = unsafe {
            let screen = GetDC(None);
            let copy = CreateCompatibleDC(Some(screen));
            let bitmap = CreateCompatibleBitmap(screen, w, h);
            let before = SelectObject(copy, bitmap.into());
            let done = BitBlt(copy, 0, 0, w, h, Some(screen), x, y, SRCCOPY | CAPTUREBLT);
            SelectObject(copy, before);
            let mut info = BITMAPINFO {
                // A negative height means from the top
                bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: w, biHeight: -h, biPlanes: 1, biBitCount: 32, ..Default::default() },
                ..Default::default()
            };
            let lines = if done.is_ok() { GetDIBits(copy, bitmap, 0, h as u32, Some(pixels.as_mut_ptr().cast()), &mut info, DIB_RGB_COLORS) } else { 0 };
            let _ = DeleteObject(bitmap.into());
            let _ = DeleteDC(copy);
            ReleaseDC(None, screen);
            lines
        };
        if lines != h {
            return Err("Skærmen kunne ikke ses lige nu. Måske viser Windows et spørgsmål, som kun brugeren kan svare på".into());
        }
        let rgb = pixels.chunks_exact(4).flat_map(|p| [p[2], p[1], p[0]]).collect();
        RgbImage::from_raw(w as u32, h as u32, rgb).ok_or_else(|| "Billedet har forkert størrelse".into())
    }

    fn mouse(&self, what: Mouse) -> Result<(), String> {
        let press = |b| match b {
            Button::Left => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            Button::Right => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            Button::Middle => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        };
        match what {
            Mouse::Move(x, y) | Mouse::Drag(x, y, _) => send(&[to(x, y)]),
            // Moved in the same breath, so nothing can come in between. Windows itself counts double clicks.
            Mouse::Down(x, y, b, _) => send(&[to(x, y), mouse(0, 0, 0, press(b).0)]),
            Mouse::Up(x, y, b, _) => send(&[to(x, y), mouse(0, 0, 0, press(b).1)]),
            Mouse::Scroll(right, 0) => send(&[mouse(0, 0, 120 * right, MOUSEEVENTF_HWHEEL)]),
            Mouse::Scroll(_, down) => send(&[mouse(0, 0, -120 * down, MOUSEEVENTF_WHEEL)]),
        }
    }

    /// Each character as it is, whatever keyboard is chosen.
    fn write(&self, c: char) -> Result<(), String> {
        let list: Vec<INPUT> = c.encode_utf16(&mut [0; 2]).iter()
            .flat_map(|unit| [KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP].map(|flags| key(VIRTUAL_KEY(0), *unit, flags))).collect();
        send(&list)
    }

    fn press(&self, mut mods: Mods, what: Key) -> Result<(), String> {
        let vk = match what {
            Key::Char(c) if mods == Mods::default() => return self.write(c),
            Key::Char(c) => {
                let mut unit = [0; 2];
                // SAFETY: takes no pointer.
                let found = unsafe { VkKeyScanW(c.encode_utf16(&mut unit)[0]) };
                if found == -1 {
                    return Err("Tasten findes ikke på tastaturet".into());
                }
                // + and the like may need Shift on this keyboard
                mods.shift |= found & 0x100 != 0;
                mods.ctrl |= found & 0x200 != 0;
                mods.alt |= found & 0x400 != 0;
                VIRTUAL_KEY((found & 0xff) as u16)
            }
            Key::F(n) => VIRTUAL_KEY(VK_F1.0 + u16::from(n) - 1),
            Key::Enter => VK_RETURN,
            Key::Tab => VK_TAB,
            Key::Escape => VK_ESCAPE,
            Key::Space => VK_SPACE,
            Key::Backspace => VK_BACK,
            Key::Delete => VK_DELETE,
            Key::Up => VK_UP,
            Key::Down => VK_DOWN,
            Key::Left => VK_LEFT,
            Key::Right => VK_RIGHT,
            Key::Home => VK_HOME,
            Key::End => VK_END,
            Key::PageUp => VK_PRIOR,
            Key::PageDown => VK_NEXT,
        };
        let held: Vec<VIRTUAL_KEY> = [(mods.ctrl, VK_CONTROL), (mods.alt, VK_MENU), (mods.shift, VK_SHIFT), (mods.meta, VK_LWIN)]
            .into_iter().filter(|(on, _)| *on).map(|(_, vk)| vk).collect();
        let mut list: Vec<INPUT> = held.iter().map(|vk| stroke(*vk, false)).collect();
        list.extend([stroke(vk, false), stroke(vk, true)]);
        list.extend(held.iter().rev().map(|vk| stroke(*vk, true)));
        send(&list)
    }

    fn in_password(&self) -> bool {
        // SAFETY: COM is started on this thread for as long as it is used, and only ended if it was started here.
        unsafe {
            let begun = CoInitializeEx(None, COINIT_MULTITHREADED).is_ok();
            let is = CoCreateInstance::<_, IUIAutomation>(&CUIAutomation, None, CLSCTX_INPROC_SERVER)
                .and_then(|all| all.GetFocusedElement()).and_then(|focus| focus.CurrentIsPassword()).is_ok_and(|yes| yes.as_bool());
            if begun {
                CoUninitialize();
            }
            is
        }
    }

    fn open(&self, target: &Target) -> Result<(), String> {
        match target {
            Target::Page(url) => {
                let url = HSTRING::from(url.as_str());
                // SAFETY: the texts live through the call.
                let done = unsafe { ShellExecuteW(None, w!("open"), &url, PCWSTR::null(), PCWSTR::null(), SW_SHOWNORMAL) };
                // The number is an error up to 32
                if done.0 as isize > 32 { Ok(()) } else { Err("Siden kunne ikke åbnes".into()) }
            }
            Target::Program(name) => {
                // The Start menu knows the names people use, also of apps from the Store
                let script = "$n = $env:AIHUB_PROGRAM; $all = @(Get-StartApps | Sort-Object { $_.Name.Length }); \
                              $a = @($all | Where-Object { $_.Name -eq $n }) + @($all | Where-Object { $_.Name -like \"*$n*\" }); \
                              if ($a.Count) { Start-Process ('shell:AppsFolder\\' + $a[0].AppID) } else { Start-Process -FilePath $n -ErrorAction Stop }; exit 0";
                match powershell(script).env("AIHUB_PROGRAM", name).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status() {
                    Ok(s) if s.success() => Ok(()),
                    _ => Err("Programmet blev ikke fundet. Er navnet rigtigt?".into()),
                }
            }
        }
    }

    fn shell(&self, command: &str) -> Command {
        powershell(&format!("$ProgressPreference = 'SilentlyContinue'; [Console]::OutputEncoding = [Text.Encoding]::UTF8\n{command}"))
    }

    fn kill(&self, child: &mut Child) {
        let _ = Command::new("taskkill.exe").args(["/T", "/F", "/PID", &child.id().to_string()]).creation_flags(NO_WINDOW).stdout(Stdio::null()).stderr(Stdio::null()).status();
        let _ = child.kill();
    }

    fn watch(&self, tell: Sender<Touch>) -> Result<Box<dyn Send>, String> {
        let (ready, begun) = channel();
        std::thread::spawn(move || {
            TELL.set(Some(tell));
            // SAFETY: both are taken away again on this thread, which is also the one Windows calls them on.
            unsafe {
                let hooks = [SetWindowsHookExW(WH_MOUSE_LL, Some(on_mouse), None, 0), SetWindowsHookExW(WH_KEYBOARD_LL, Some(on_key), None, 0)];
                let _ = ready.send(hooks.iter().all(Result::is_ok).then(|| GetCurrentThreadId()));
                let mut msg = MSG::default();
                while hooks.iter().all(Result::is_ok) && GetMessageW(&mut msg, None, 0, 0).0 > 0 {}
                for hook in hooks.into_iter().flatten() {
                    let _ = UnhookWindowsHookEx(hook);
                }
            }
            TELL.set(None);
        });
        match begun.recv_timeout(Duration::from_secs(5)) {
            Ok(Some(thread)) => Ok(Box::new(Listening(thread))),
            _ => Err("Der kan ikke lyttes efter Stop-tasten, og derfor styres computeren ikke".into()),
        }
    }
}

thread_local! {
    static TELL: RefCell<Option<Sender<Touch>>> = const { RefCell::new(None) };
}

/// Only passes it on, because Windows holds every movement back until this is done.
fn told(touch: Touch) {
    TELL.with_borrow(|tell| {
        if let Some(tell) = tell {
            let _ = tell.send(touch);
        }
    });
}

unsafe extern "system" fn on_mouse(code: i32, what: WPARAM, about: LPARAM) -> LRESULT {
    if code == 0 {
        // SAFETY: Windows gives this structure when the code is 0.
        let m = unsafe { &*(about.0 as *const MSLLHOOKSTRUCT) };
        let own = m.dwExtraInfo == OURS;
        if what.0 as u32 == WM_MOUSEMOVE {
            told(Touch::Moved { x: f64::from(m.pt.x), y: f64::from(m.pt.y), own });
        } else if !own && matches!(what.0 as u32, WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN) {
            told(Touch::Clicked { x: f64::from(m.pt.x), y: f64::from(m.pt.y) });
        } else if !own {
            told(Touch::Pressed);
        }
    }
    unsafe { CallNextHookEx(None, code, what, about) }
}

unsafe extern "system" fn on_key(code: i32, what: WPARAM, about: LPARAM) -> LRESULT {
    if code == 0 && matches!(what.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN) {
        // SAFETY: as above.
        let k = unsafe { &*(about.0 as *const KBDLLHOOKSTRUCT) };
        if k.dwExtraInfo != OURS {
            told(if k.vkCode == u32::from(VK_ESCAPE.0) { Touch::Escape } else { Touch::Pressed });
        }
    }
    unsafe { CallNextHookEx(None, code, what, about) }
}

struct Listening(u32);

impl Drop for Listening {
    fn drop(&mut self) {
        // SAFETY: takes no pointer. If the thread is gone already, nothing happens.
        let _ = unsafe { PostThreadMessageW(self.0, WM_QUIT, WPARAM(0), LPARAM(0)) };
    }
}
