//! When the line is lost, Windows tries again by itself up to five times. Every try looks like a new download,
//! so without this the file gets a new name each time, and nobody hears how it ended.

use std::cell::RefCell;

use tauri::{AppHandle, Manager, Webview};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    ICoreWebView2DownloadOperation, ICoreWebView2_4, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE, COREWEBVIEW2_DOWNLOAD_STATE_IN_PROGRESS,
};
use webview2_com::{take_pwstr, DownloadStartingEventHandler};
use windows::core::{Interface, HSTRING, PWSTR};

use super::state;

/// Called at the first download in a window. The new tries come later.
pub fn watch(view: &Webview) {
    let (app, label) = (view.app_handle().clone(), view.label().to_string());
    {
        let mut s = state(&app);
        if s.watched.contains(&label) {
            return;
        }
        s.watched.push(label.clone());
    }
    let _ = view.with_webview(move |view| {
        // Windows only tells how a try ended while somebody holds on to it.
        let held = RefCell::new(Vec::<ICoreWebView2DownloadOperation>::new());
        let starting = DownloadStartingEventHandler::create(Box::new(move |_, args| unsafe {
            let Some(args) = args else {
                return Ok(());
            };
            let tried = args.DownloadOperation()?;
            let mut why = COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE;
            tried.InterruptReason(&mut why)?;
            if why == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE {
                return Ok(());
            }
            let mut url = PWSTR::null();
            tried.Uri(&mut url)?;
            if let Some(path) = first_path(&app, &label, &take_pwstr(url)) {
                args.SetResultFilePath(&HSTRING::from(path.as_path()))?;
            }
            let mut held = held.borrow_mut();
            held.retain(|d| {
                let mut state = Default::default();
                d.State(&mut state).is_ok() && state == COREWEBVIEW2_DOWNLOAD_STATE_IN_PROGRESS
            });
            held.push(tried);
            Ok(())
        }));
        unsafe {
            if let Ok(view) = view.controller().CoreWebView2().and_then(|v| v.cast::<ICoreWebView2_4>()) {
                let _ = view.add_DownloadStarting(&starting, &mut 0);
            }
        }
    });
}

/// Forgets the try that was just noted as a new download, and gives the name the file got at first.
fn first_path(app: &AppHandle, label: &str, url: &str) -> Option<std::path::PathBuf> {
    let mut s = state(app);
    let same = |d: &super::Download| d.window == label && d.url.as_str() == url;
    let last = s.running.iter().rposition(same)?;
    let first = s.running.iter().position(same).filter(|first| *first < last)?;
    s.running.remove(last);
    Some(s.running[first].path.clone())
}
