//! Links that ask for a new window, and downloads. Without this the webview drops both without a word.
//!
//! Links to other places open in the user's own browser. Links to the hub itself need the login, so
//! they open in a window here: a page or a picture is shown, and anything else becomes a download.

mod rules;

use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};
use std::thread;
use std::time::Duration;

use serde_json::Value;
use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent, WebviewWindowBuilder};
use tauri::{AppHandle, Manager, Url, Webview, WebviewUrl, Wry};

use crate::update;

/// A download that takes longer than this is mentioned while it runs.
const SLOW: Duration = Duration::from_secs(1);
/// The webview gives up after a minute without an answer, and on macOS it does not say so.
const NO_ANSWER: Duration = Duration::from_secs(90);
const NOTE_STAYS: Duration = Duration::from_secs(12);

#[derive(Default)]
pub struct Links(Mutex<Inner>);

#[derive(Default)]
struct Inner {
    windows: u32,
    /// Windows that are still out of sight, because nobody knows yet if there is anything to show.
    waiting: Vec<String>,
    running: Vec<Download>,
    /// What "Vis i mappen" shows.
    last: Option<PathBuf>,
    /// Counts the messages, so an old one does not take a newer one with it.
    notes: u32,
}

struct Download {
    window: String,
    url: Url,
    path: PathBuf,
}

fn state(app: &AppHandle) -> MutexGuard<'_, Inner> {
    let links: &Links = app.state::<Links>().inner();
    links.0.lock().unwrap_or_else(|e| e.into_inner())
}

type Builder<'a> = WebviewWindowBuilder<'a, Wry, AppHandle>;

pub fn attach<'a>(window: Builder<'a>, app: &AppHandle, label: &str) -> Builder<'a> {
    let (app, label) = (app.clone(), label.to_string());
    window
        .on_new_window(move |link, _| {
            let (app, label) = (app.clone(), label.clone());
            // Never here: this is the main thread, and Windows hangs if a window is made on it.
            thread::spawn(move || open(&app, &label, link));
            NewWindowResponse::Deny
        })
        .on_download(download)
}

fn open(app: &AppHandle, from: &str, link: Url) {
    let page = app.get_webview_window(from).and_then(|w| w.url().ok());
    let opened = match rules::goal(&link, page.as_ref(), update::HOST) {
        rules::Goal::Browser => tauri_plugin_opener::open_url(link, None::<&str>).is_ok(),
        rules::Goal::Window => show(app, link).is_ok(),
        rules::Goal::Nowhere => true,
    };
    if !opened {
        note(app, update::message("Linket kunne ikke åbnes", "Prøv igen om lidt.", &[("file-ok", "OK")]));
    }
}

/// Like every page from a hub it gets no access to Tauri commands.
fn show(app: &AppHandle, link: Url) -> tauri::Result<()> {
    let label = {
        let mut s = state(app);
        s.windows += 1;
        let label = format!("file-{}", s.windows);
        s.waiting.push(label.clone());
        label
    };
    let nav_app = app.clone();
    let window = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(link))
        .title("AI CLI Hub")
        .inner_size(1000.0, 800.0)
        .visible(false)
        .initialization_script(update::page_script(app))
        .on_navigation(move |url| update::allow_navigation(&nav_app, url))
        .on_document_title_changed(|win, title| {
            if !title.is_empty() {
                let _ = win.set_title(&title);
            }
        })
        .on_page_load(|win, load| {
            // Comes only when there is something to show. A download never gets this far.
            if load.event() == PageLoadEvent::Started && stop_waiting(win.app_handle(), win.label()) {
                thread::spawn(move || {
                    let _ = win.show();
                    let _ = win.set_focus();
                });
            }
        });
    if let Err(e) = attach(window, app, &label).build() {
        stop_waiting(app, &label);
        return Err(e);
    }
    #[cfg(windows)]
    if let Some(win) = app.get_webview_window(&label) {
        let _ = win.remove_menu();
    }
    thread::sleep(NO_ANSWER);
    let loading = state(app).running.iter().any(|d| d.window == label);
    if !loading && stop_waiting(app, &label) {
        close(app, &label);
        note(app, update::message("Filen kunne ikke hentes", "Der kom ikke noget svar. Prøv igen om lidt.", &[("file-ok", "OK")]));
    }
    Ok(())
}

/// True for the one that ended the wait.
fn stop_waiting(app: &AppHandle, label: &str) -> bool {
    let mut s = state(app);
    let before = s.waiting.len();
    s.waiting.retain(|l| l != label);
    s.waiting.len() < before
}

fn close(app: &AppHandle, label: &str) {
    if let Some(win) = app.get_webview_window(label) {
        let _ = win.destroy();
    }
}

fn download(view: Webview, event: DownloadEvent<'_>) -> bool {
    let (app, window) = (view.app_handle().clone(), view.label().to_string());
    match event {
        DownloadEvent::Requested { url, destination } => {
            let Some(dir) = app.path().download_dir().ok().or_else(|| destination.parent().map(PathBuf::from)) else {
                return false;
            };
            let _ = std::fs::create_dir_all(&dir);
            let name = rules::clean(&destination.file_name().unwrap_or_default().to_string_lossy());
            let path = {
                let mut s = state(&app);
                let path = rules::free(&dir, &name, |p| p.symlink_metadata().is_ok() || s.running.iter().any(|d| d.path == p));
                s.running.push(Download { window, url, path: path.clone() });
                path
            };
            destination.clone_from(&path);
            thread::spawn(move || {
                thread::sleep(SLOW);
                if state(&app).running.iter().any(|d| d.path == path) {
                    note(&app, update::message(&format!("Henter: {}", name_of(&path)), "Du får besked, når filen er klar.", &[("file-ok", "Skjul")]));
                }
            });
        }
        // macOS does not tell where the file is, so it is found by its address.
        DownloadEvent::Finished { url, success, .. } => {
            let done = {
                let mut s = state(&app);
                let at = s.running.iter().position(|d| d.window == window && d.url == url);
                at.map(|at| s.running.remove(at))
            };
            let Some(Download { path, .. }) = done else {
                return true;
            };
            // Not here: the window that is closed is the one that is calling.
            thread::spawn(move || {
                // Its only purpose was this file
                if stop_waiting(&app, &window) {
                    close(&app, &window);
                }
                let name = name_of(&path);
                let text = if success {
                    state(&app).last = Some(path);
                    update::message(&format!("Hentet: {name}"), "Ligger i Overførsler.", &[("file-show", "Vis i mappen"), ("file-ok", "OK")])
                } else {
                    update::message("Filen kunne ikke hentes", &format!("{name} blev ikke hentet. Prøv igen om lidt."), &[("file-ok", "OK")])
                };
                note(&app, text);
            });
        }
        _ => {}
    }
    true
}

fn name_of(path: &std::path::Path) -> String {
    path.file_name().unwrap_or_default().to_string_lossy().into_owned()
}

/// The buttons in the message. They hold no path, so all a page can do is to show the last file in its folder.
pub fn answer(app: &AppHandle, show: bool) {
    let last = state(app).last.clone();
    if let Some(path) = last.filter(|_| show) {
        if tauri_plugin_opener::reveal_item_in_dir(path).is_err() {
            note(app, update::message("Filen er her ikke mere", "Den er flyttet eller slettet.", &[("file-ok", "OK")]));
            return;
        }
    }
    draw(app, None);
}

fn note(app: &AppHandle, view: Option<Value>) {
    let number = {
        let mut s = state(app);
        s.notes += 1;
        s.notes
    };
    draw(app, view);
    let app = app.clone();
    thread::spawn(move || {
        thread::sleep(NOTE_STAYS);
        if state(&app).notes == number {
            draw(&app, None);
        }
    });
}

/// In all windows, because the user may be looking at any of them. An offer of an update comes back afterwards.
fn draw(app: &AppHandle, view: Option<Value>) {
    for (label, win) in app.webview_windows() {
        if label == "main" && view.is_none() {
            update::redraw(app);
        } else if label == "main" || label.starts_with("file-") {
            update::draw_in(&win, &view);
        }
    }
}
