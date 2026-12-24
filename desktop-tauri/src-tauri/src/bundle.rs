//! Puts an update on the Mac so that the icon in the Dock stays the same one.
//!
//! The Dock remembers the folder of the app, not only where it is. The updater replaces that folder and starts
//! the new app before the old one is gone, which leaves the kept icon behind and adds another. Here the
//! folder stays, only what is inside is exchanged, and the app is opened again when it has closed.

use std::ffi::{c_char, c_int, c_uint, CString};
use std::io::{Error, ErrorKind, Result, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const RENAME_SWAP: c_uint = 2;

extern "C" {
    fn renamex_np(from: *const c_char, to: *const c_char, flags: c_uint) -> c_int;
}

/// The .app folder this program runs from.
fn root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let app = exe.ancestors().nth(3)?;
    (app.extension()? == "app" && exe.starts_with(app.join("Contents/MacOS"))).then(|| app.to_path_buf())
}

/// `archive` is the signed file, already checked by the updater. Nothing has changed if this fails.
pub fn replace_inside(archive: &[u8]) -> Result<()> {
    let app = root().ok_or(ErrorKind::NotFound)?;
    // An exchange only works on the same disk.
    let disk = app.metadata()?.dev();
    let near = [Some(std::env::temp_dir()), app.parent().map(Path::to_path_buf)];
    let near = near.into_iter().flatten().find(|d| d.metadata().is_ok_and(|m| m.dev() == disk)).ok_or(ErrorKind::CrossesDevices)?;
    let work = near.join(format!(".aihub-update-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&work);
    std::fs::create_dir(&work)?;
    let done = unpack(archive, &work).and_then(|new| swap(&new, &app.join("Contents")));
    // Holds the old version now, or the new one if it could not be put on.
    let _ = std::fs::remove_dir_all(&work);
    done?;
    // Finder looks at the folder to see that the app is another version.
    let _ = Command::new("/usr/bin/touch").arg(&app).status();
    Ok(())
}

/// Returns the new "Contents".
fn unpack(archive: &[u8], work: &Path) -> Result<PathBuf> {
    let mut tar = Command::new("/usr/bin/tar").args(["-xzf", "-", "--strip-components", "1", "-C"]).arg(work)
        .stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
    let written = tar.stdin.take().ok_or(ErrorKind::BrokenPipe)?.write_all(archive);
    if !tar.wait()?.success() {
        return Err(Error::other("tar"));
    }
    written?;
    let new = work.join("Contents");
    let program = std::env::current_exe()?.file_name().map(|name| new.join("MacOS").join(name)).ok_or(ErrorKind::NotFound)?;
    if !program.is_file() || !new.join("Info.plist").is_file() {
        return Err(ErrorKind::NotFound.into());
    }
    Ok(new)
}

/// In one step, so there is always a whole app.
fn swap(a: &Path, b: &Path) -> Result<()> {
    let (a, b) = (CString::new(a.as_os_str().as_bytes())?, CString::new(b.as_os_str().as_bytes())?);
    // SAFETY: both are valid C strings that live through the call, and it only reads them.
    if unsafe { renamex_np(a.as_ptr(), b.as_ptr(), RENAME_SWAP) } == 0 { Ok(()) } else { Err(Error::last_os_error()) }
}

/// Opens the app again as soon as this one has closed. False if that could not be arranged.
pub fn open_after_exit() -> bool {
    let Some(app) = root() else {
        return false;
    };
    // After 20 seconds it is opened anyway.
    let wait = "n=0; while kill -0 \"$1\" 2>/dev/null && [ $n -lt 200 ]; do sleep 0.1; n=$((n+1)); done; \
                if kill -0 \"$1\" 2>/dev/null; then exec /usr/bin/open -n \"$2\"; else exec /usr/bin/open \"$2\"; fi";
    Command::new("/bin/sh").args(["-c", wait, "sh"]).arg(std::process::id().to_string()).arg(app)
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
        // Its own group, so it is not closed together with the app.
        .process_group(0).spawn().is_ok()
}
