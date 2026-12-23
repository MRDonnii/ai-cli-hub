//! Self-update. The app fetches a new version quietly, checks its signature and then asks the user
//! in a small box that the app itself draws on top of the page, so the hub needs no support for it.
//!
//! The page comes from another machine and gets no access to Tauri commands. All it can do is to
//! navigate to `https://aihub-app.invalid/<action>`. That navigation never leaves the app, and the
//! most it can start is an update that is already downloaded and signed with our key.

use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, SystemTime};

use serde_json::{json, Value};
use tauri::plugin::TauriPlugin;
use tauri::{AppHandle, Manager, Url, Wry};
use tauri_plugin_updater::{Update, UpdaterExt};

const HOST: &str = "aihub-app.invalid";
const RELEASES: &str = "https://github.com/MRDonnii/ai-cli-hub/releases";
const BOX_JS: &str = include_str!("update_box.js");
const FIRST_CHECK: Duration = Duration::from_secs(10);
const CHECK_EVERY: Duration = Duration::from_secs(4 * 60 * 60);

#[cfg(all(target_os = "macos", target_arch = "aarch64"))]
const PLATFORM: &str = "mac-arm64";
#[cfg(all(target_os = "macos", not(target_arch = "aarch64")))]
const PLATFORM: &str = "mac-x64";
#[cfg(windows)]
const PLATFORM: &str = "windows";
#[cfg(not(any(target_os = "macos", windows)))]
const PLATFORM: &str = "linux";

#[derive(Default)]
pub struct Updates(Mutex<Inner>);

#[derive(Default)]
struct Inner {
    /// A check or download is running.
    busy: bool,
    /// The user asked and wants an answer, also when there is nothing new.
    asked: bool,
    /// Downloaded and signature-checked, ready to install.
    ready: Option<(Update, Vec<u8>)>,
    /// The version the user has already been told about, so "Senere" is not followed by nagging.
    told: Option<String>,
    /// Where that version can be downloaded by hand.
    page: Option<String>,
    /// What the box shows now. Drawn again when the page is reloaded.
    view: Option<Value>,
}

enum Outcome {
    Newest,
    Ready(String),
    /// The app runs from a disk image or a place it cannot change.
    Stuck(String),
}

fn state(app: &AppHandle) -> MutexGuard<'_, Inner> {
    let updates: &Updates = app.state::<Updates>().inner();
    updates.0.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn plugin() -> TauriPlugin<Wry, tauri_plugin_updater::Config> {
    tauri_plugin_updater::Builder::new().build()
}

/// Tells the page which app it is shown in, and lets it ask for a check. Nothing else.
pub fn page_script(app: &AppHandle) -> String {
    let info = json!({ "version": app.package_info().version.to_string(), "platform": PLATFORM });
    format!(
        "Object.defineProperty(window, '__AIHUB_APP', {{ value: Object.freeze({{ ...{info}, check() {{ location.href = 'https://{HOST}/check'; }} }}) }});"
    )
}

pub fn start(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(FIRST_CHECK);
        loop {
            check(&app, false);
            // Short naps against the wall clock, because a long sleep stands still while the machine sleeps.
            let last = SystemTime::now();
            while last.elapsed().is_ok_and(|t| t < CHECK_EVERY) {
                std::thread::sleep(Duration::from_secs(60));
            }
        }
    });
}

/// Returns false for our own address, so the webview stays where it is.
pub fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    if url.host_str() != Some(HOST) {
        return true;
    }
    let (app, action) = (app.clone(), url.path().to_string());
    // Not on the webview's own thread: installing takes time, and macOS may ask for a password.
    std::thread::spawn(move || match action.as_str() {
        "/check" => check(&app, true),
        "/restart" => install_now(&app),
        "/later" => show(&app, None),
        "/download" => {
            let page = state(&app).page.clone().unwrap_or_else(|| format!("{RELEASES}/latest"));
            let _ = tauri_plugin_opener::open_url(page, None::<&str>);
            show(&app, None);
        }
        _ => {}
    });
    false
}

pub fn page_loaded(app: &AppHandle) {
    let view = state(app).view.clone();
    if view.is_some() {
        draw(app, &view);
    }
}

fn show(app: &AppHandle, view: Option<Value>) {
    state(app).view = view.clone();
    draw(app, &view);
}

fn draw(app: &AppHandle, view: &Option<Value>) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.eval(format!("({BOX_JS})({}, 'https://{HOST}/')", json!(view)));
    }
}

fn message(title: &str, text: &str, buttons: &[(&str, &str)]) -> Option<Value> {
    Some(json!({ "title": title, "text": text, "buttons": buttons }))
}

fn ready_message(version: &str) -> Option<Value> {
    message(
        &format!("Der er en ny udgave af appen ({version})"),
        "Den er hentet og klar. Vælger du Senere, lægges den på, når du lukker appen.",
        &[("restart", "Genstart nu"), ("later", "Senere")],
    )
}

pub fn check(app: &AppHandle, asked: bool) {
    {
        let mut s = state(app);
        s.asked |= asked;
        if s.busy && !asked {
            return;
        }
    }
    if asked {
        show(app, message("Søger efter en ny udgave", "Er der en, bliver den hentet nu.", &[]));
    }
    {
        let mut s = state(app);
        // The running check sees `asked` and answers when it is done.
        s.asked |= asked;
        if s.busy {
            return;
        }
        s.busy = true;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let result = look(&app).await;
        let (asked, told) = {
            let mut s = state(&app);
            s.busy = false;
            let told = s.told.clone();
            if let Ok(Outcome::Ready(v) | Outcome::Stuck(v)) = &result {
                s.told = Some(v.clone());
            }
            (std::mem::take(&mut s.asked), told)
        };
        let view = match result {
            Ok(Outcome::Ready(v)) if asked || told.as_ref() != Some(&v) => ready_message(&v),
            Ok(Outcome::Stuck(v)) if asked || told.as_ref() != Some(&v) => message(
                &format!("Der er en ny udgave af appen ({v})"),
                "Appen kan ikke opdatere sig selv herfra. Hent den nye, åbn filen, og træk AI CLI Hub over i mappen Programmer. Åbn den derfra bagefter, så klarer den det selv næste gang.",
                &[("download", "Hent den nye"), ("later", "Senere")],
            ),
            Ok(Outcome::Newest) if asked => message(
                "Du har den nyeste udgave",
                &format!("Appen er version {}.", app.package_info().version),
                &[("later", "OK")],
            ),
            Err(_) if asked => message(
                "Der kunne ikke søges lige nu",
                "Prøv igen om lidt. Appen søger også selv.",
                &[("check", "Prøv igen"), ("later", "Luk")],
            ),
            _ => return,
        };
        show(&app, view);
    });
}

async fn look(app: &AppHandle) -> tauri_plugin_updater::Result<Outcome> {
    let updater = app.updater_builder().timeout(Duration::from_secs(30)).build()?;
    let Some(mut update) = updater.check().await? else {
        return Ok(Outcome::Newest);
    };
    let version = update.version.clone();
    state(app).page = manual_download(update.download_url.as_str());
    if state(app).ready.as_ref().is_some_and(|(have, _)| have.version == version) {
        return Ok(Outcome::Ready(version));
    }
    if place() == Place::Stuck {
        return Ok(Outcome::Stuck(version));
    }
    update.timeout = Some(Duration::from_secs(60 * 60));
    // `download` fails unless the file is signed with our key for exactly this version.
    let bytes = update.download(|_, _| {}, || {}).await?;
    state(app).ready = Some((update, bytes));
    Ok(Outcome::Ready(version))
}

fn install_now(app: &AppHandle) {
    let Some((update, bytes)) = state(app).ready.take() else {
        return;
    };
    show(app, message("Lægger den nye udgave på", "Appen åbner igen om et øjeblik.", &[]));
    // On Windows this ends the app, and the installer starts it again.
    match update.install(&bytes) {
        Ok(()) => app.restart(),
        Err(_) => {
            state(app).ready = Some((update, bytes));
            show(
                app,
                message(
                    "Den nye udgave kunne ikke lægges på",
                    "Hent den i stedet, og læg den på selv. Du beholder dine indstillinger.",
                    &[("download", "Hent den nye"), ("restart", "Prøv igen"), ("later", "Senere")],
                ),
            );
        }
    }
}

/// Puts a waiting update in place when the app is closed. Never asks for a password here, and only
/// tries once per version, so a machine that refuses does not get a failed install at every exit.
pub fn install_on_exit(app: &AppHandle) {
    let Some((update, bytes)) = state(app).ready.take() else {
        return;
    };
    let Ok(tried) = app.path().app_config_dir().map(|d| d.join("update-tried")) else {
        return;
    };
    if place() != Place::Free || std::fs::read_to_string(&tried).is_ok_and(|v| v == update.version) {
        return;
    }
    if std::fs::write(&tried, &update.version).is_ok() {
        let _ = update.restart_after_install(false).install(&bytes);
    }
}

/// The file a person can install: the installer itself on Windows, the disk image next to the update on macOS.
fn manual_download(update_url: &str) -> Option<String> {
    update_url
        .starts_with(&format!("{RELEASES}/download/"))
        .then(|| update_url.replace(".app.tar.gz", ".dmg"))
}

#[derive(PartialEq)]
enum Place {
    /// The app may replace itself.
    Free,
    /// It needs an administrator's password.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    Password,
    /// Read-only: a disk image, or the hidden copy macOS runs an app from until it has been moved.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    Stuck,
}

/// Windows installs through the installer, which has its own rights. Only macOS replaces the app in place.
fn place() -> Place {
    if !cfg!(target_os = "macos") {
        return Place::Free;
    }
    let exe: PathBuf = std::env::current_exe().unwrap_or_default();
    let Some(folder) = exe.ancestors().find(|p| p.extension().is_some_and(|e| e == "app")).and_then(|p| p.parent()) else {
        return Place::Stuck;
    };
    if folder.components().any(|c| c.as_os_str() == "AppTranslocation") {
        return Place::Stuck;
    }
    let probe = folder.join(format!(".aihub-update-{}", std::process::id()));
    match std::fs::write(&probe, b"") {
        Ok(()) => {
            let _ = std::fs::remove_file(&probe);
            Place::Free
        }
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => Place::Password,
        Err(_) => Place::Stuck,
    }
}
