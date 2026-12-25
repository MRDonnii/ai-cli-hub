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
use tauri::{AppHandle, Manager, Url, WebviewWindow, Wry};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

pub const HOST: &str = "aihub-app.invalid";
const RELEASES: &str = "https://github.com/MRDonnii/ai-cli-hub/releases";
const BOX_JS: &str = include_str!("update_box.js");
const FIRST_CHECK: Duration = Duration::from_secs(10);
const CHECK_EVERY: Duration = Duration::from_secs(4 * 60 * 60);
/// The first failed download is tried again soon and in silence. After the second the user is told.
const RETRY_AFTER: Duration = Duration::from_secs(10 * 60);
const TELL_AFTER: u32 = 2;
/// A connection that has been silent for this long is given up.
const STALLED: Duration = Duration::from_secs(60);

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
    /// Downloads in a row that failed although a new version was found.
    failed: u32,
    /// What the box shows now. Drawn again when the page is reloaded.
    view: Option<Value>,
    /// The check was asked for in the panel at the icon, which shows the answer itself.
    panel: bool,
    /// The version being put in place right now.
    installing: Option<String>,
    /// How the last check ended, and the version it found.
    last: Option<(&'static str, Option<String>)>,
}

enum Outcome {
    Newest,
    Ready(String),
    /// The app runs from a disk image or a place it cannot change.
    Stuck(String),
    /// Found, but it could not be downloaded.
    NotFetched(String),
    /// Downloaded, but not signed with our key for this version. The file is thrown away.
    Rejected(String),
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
    let info = json!({ "version": app.package_info().version.to_string(), "platform": PLATFORM, "links": true, "control": true, "usb": true });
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
            let pause = if state(&app).failed == 1 { RETRY_AFTER } else { CHECK_EVERY };
            while last.elapsed().is_ok_and(|t| t < pause) {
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
        "/file-show" | "/file-ok" => crate::links::answer(&app, action == "/file-show"),
        "/download" => download(&app),
        // Only opens the app's own window. Whether agents may ask is decided there.
        "/control" => crate::control::open(&app),
        "/usb" => crate::usb::open(),
        _ => {}
    });
    false
}

pub fn download(app: &AppHandle) {
    let page = state(app).page.clone().unwrap_or_else(|| format!("{RELEASES}/latest"));
    let _ = tauri_plugin_opener::open_url(page, None::<&str>);
    show(app, None);
}

/// The state of the app's own update, as the panel at the icon shows it.
pub fn app_state(app: &AppHandle) -> Value {
    let (name, version) = {
        let s = state(app);
        if let Some(version) = &s.installing {
            ("installing", Some(version.clone()))
        } else if let Some((update, _)) = &s.ready {
            ("ready", Some(update.version.clone()))
        } else if s.busy {
            ("checking", None)
        } else {
            s.last.clone().unwrap_or(("idle", None))
        }
    };
    json!({ "version": app.package_info().version.to_string(), "platform": PLATFORM, "state": name, "new_version": version, "control": crate::control::word(app), "usb": crate::usb::word() })
}

/// A check whose answer only the panel shows, as long as it is open.
pub fn check_for_panel(app: &AppHandle) {
    state(app).panel = true;
    check(app, false);
}

pub fn install_for_panel(app: &AppHandle) {
    install_now(app);
    // Still here with the update waiting: it failed, and the box in the main window tells what to do.
    if state(app).ready.is_some() {
        crate::quick::show_main(app);
    }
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
        draw_in(&win, view);
    }
}

pub fn draw_in(win: &WebviewWindow, view: &Option<Value>) {
    let _ = win.eval(format!("({BOX_JS})({}, 'https://{HOST}/')", json!(view)));
}

/// Back to what the box showed before a message about a file. Often that is nothing.
pub fn redraw(app: &AppHandle) {
    let view = state(app).view.clone();
    draw(app, &view);
}

pub fn message(title: &str, text: &str, buttons: &[(&str, &str)]) -> Option<Value> {
    Some(json!({ "title": title, "text": text, "buttons": buttons }))
}

fn ready_message(app: &AppHandle, version: &str) -> Option<Value> {
    message(
        &format!("Der er en ny udgave af appen ({version})"),
        if installs_on_exit(app, version) {
            "Den er hentet og klar. Vælger du Senere, lægges den på, når du afslutter appen fra ikonet."
        } else {
            "Den er hentet og klar. Vælger du Senere, spørger appen igen, næste gang du åbner den."
        },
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
        show(app, message("Søger efter en ny udgave", "Er der en, bliver den hentet nu.", &[("later", "Skjul")]));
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
    crate::panel::app_changed(app);
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let result = look(&app).await;
        // Asked before the lock is taken, because it waits for the main thread.
        let panel_open = crate::panel::visible(&app);
        let (seen, asked, told, failed) = {
            let mut s = state(&app);
            s.busy = false;
            let (asked, panel) = (std::mem::take(&mut s.asked), std::mem::take(&mut s.panel));
            // The panel shows the answer. Closed in the meantime, the box tells it as after any other check.
            let seen = panel && panel_open && !asked;
            match &result {
                // Not counted, or the box would never get to tell that it keeps failing.
                Ok(Outcome::NotFetched(_) | Outcome::Rejected(_)) if seen => {}
                Ok(Outcome::NotFetched(_) | Outcome::Rejected(_)) => s.failed += 1,
                // Without a network nothing is known, so the count stays.
                Err(_) => {}
                Ok(_) => s.failed = 0,
            }
            let told = s.told.clone();
            if let Ok(Outcome::Ready(v) | Outcome::Stuck(v)) = &result {
                s.told = Some(v.clone());
            }
            match &result {
                Ok(Outcome::Newest) => s.last = Some(("newest", None)),
                Ok(Outcome::Ready(v)) => s.last = Some(("ready", Some(v.clone()))),
                Ok(Outcome::Stuck(v)) => s.last = Some(("stuck", Some(v.clone()))),
                Ok(Outcome::NotFetched(v)) => s.last = Some(("not_fetched", Some(v.clone()))),
                Ok(Outcome::Rejected(v)) => s.last = Some(("rejected", Some(v.clone()))),
                Err(_) if asked || panel => s.last = Some(("offline", None)),
                // Nobody asked, so what was known before still stands.
                Err(_) => {}
            }
            (seen, asked, told, s.failed)
        };
        crate::panel::app_changed(&app);
        let view = match result {
            _ if seen => return,
            Ok(Outcome::Ready(v)) if asked || told.as_ref() != Some(&v) => ready_message(&app, &v),
            Ok(Outcome::Stuck(v)) if asked || told.as_ref() != Some(&v) => message(
                &format!("Der er en ny udgave af appen ({v})"),
                "Appen kan ikke opdatere sig selv herfra. Hent den nye, åbn filen, og træk AI CLI Hub over i mappen Programmer. Åbn den derfra bagefter, så klarer den det selv næste gang.",
                &[("download", "Hent den nye"), ("later", "Senere")],
            ),
            Ok(Outcome::NotFetched(v)) if asked || failed == TELL_AFTER => message(
                &format!("Der er en ny udgave af appen ({v})"),
                "Appen kunne ikke hente den. Du kan prøve igen eller selv hente den og lægge den på. Du beholder dine indstillinger.",
                &[("check", "Prøv igen"), ("download", "Hent den nye"), ("later", "Senere")],
            ),
            // No direct link to the file here: it is the one that just failed the check.
            Ok(Outcome::Rejected(v)) if asked || failed == TELL_AFTER => message(
                &format!("Den nye udgave ({v}) blev ikke godkendt"),
                "Filen kunne ikke bekræftes som ægte, så den er ikke lagt på. Appen prøver igen senere. Du kan også se udgaven på GitHub.",
                &[("later", "OK"), ("download", "Se udgaven")],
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
    let updater = app
        .updater_builder()
        .timeout(Duration::from_secs(30))
        // Used for the download too, which may take long but must not stand still.
        .configure_client(|client| client.read_timeout(STALLED))
        .build()?;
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
    let bytes = match update.download(|_, _| {}, || {}).await {
        Ok(bytes) => bytes,
        Err(Error::Network(_) | Error::Reqwest(_) | Error::Http(_) | Error::Io(_)) => return Ok(Outcome::NotFetched(version)),
        Err(_) => {
            state(app).page = release_page(update.download_url.as_str());
            return Ok(Outcome::Rejected(version));
        }
    };
    state(app).ready = Some((update, bytes));
    Ok(Outcome::Ready(version))
}

fn install_now(app: &AppHandle) {
    let (update, bytes) = {
        let mut s = state(app);
        let Some(ready) = s.ready.take() else {
            return;
        };
        s.installing = Some(ready.0.version.clone());
        ready
    };
    crate::panel::app_changed(app);
    show(app, message("Lægger den nye udgave på", "Appen åbner igen om et øjeblik.", &[]));
    // On Windows this ends the app, and the installer starts it again.
    match put_on(&update, &bytes) {
        Ok(()) => restart(app),
        Err(_) => {
            {
                let mut s = state(app);
                s.ready = Some((update, bytes));
                s.installing = None;
            }
            crate::panel::app_changed(app);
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

/// Puts the update on, on the Mac in a way that keeps the icon in the Dock.
fn put_on(update: &Update, bytes: &[u8]) -> tauri_plugin_updater::Result<()> {
    // If this is not allowed, the updater can ask for a password.
    #[cfg(target_os = "macos")]
    if crate::bundle::replace_inside(bytes).is_ok() {
        return Ok(());
    }
    update.install(bytes)
}

fn restart(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    if crate::bundle::open_after_exit() {
        app.exit(0);
        return;
    }
    app.restart()
}

/// Puts a waiting update in place when the app is closed. Never asks for a password here, and only
/// tries once per version, so a machine that refuses does not get a failed install at every exit.
pub fn install_on_exit(app: &AppHandle) {
    if !crate::quick::may_install(app) {
        return;
    }
    let Some((update, bytes)) = state(app).ready.take() else {
        return;
    };
    if !installs_on_exit(app, &update.version) {
        return;
    }
    if tried_file(app).is_some_and(|f| std::fs::write(f, &update.version).is_ok()) {
        let _ = put_on(&update.restart_after_install(false), &bytes);
    }
}

fn installs_on_exit(app: &AppHandle, version: &str) -> bool {
    place() == Place::Free && tried_file(app).is_some_and(|f| !std::fs::read_to_string(f).is_ok_and(|v| v == version))
}

/// Holds the last version that was put in place at exit.
fn tried_file(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("update-tried"))
}

/// The file a person can install: the installer itself on Windows, the disk image next to the update on macOS.
fn manual_download(update_url: &str) -> Option<String> {
    update_url
        .starts_with(&format!("{RELEASES}/download/"))
        .then(|| update_url.replace(".app.tar.gz", ".dmg"))
}

fn release_page(update_url: &str) -> Option<String> {
    let tag = update_url.strip_prefix(&format!("{RELEASES}/download/"))?.split('/').next()?;
    Some(format!("{RELEASES}/tag/{tag}"))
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
