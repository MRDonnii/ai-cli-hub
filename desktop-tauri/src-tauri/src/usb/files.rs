//! The files on a drive the user has said yes to, and nothing else. Every path is resolved first, and it is the
//! resolved one that is used: a link on the drive could otherwise point at the user's own files.

use std::ffi::OsStr;
use std::fs::{File, Metadata, OpenOptions};
use std::io::{Error, ErrorKind, Read, Seek, SeekFrom, Write};
use std::path::{Component, Path, PathBuf};
use std::time::UNIX_EPOCH;

use base64::prelude::{Engine, BASE64_STANDARD};
use serde_json::{json, Value};

use super::core::{Done, No};

/// The most that goes in one message
const PIECE: usize = 256 * 1024;
const MOST: usize = 5000;

fn args(text: &str) -> No {
    ("args", text.into())
}

fn failed(e: &Error) -> No {
    let why = match e.kind() {
        ErrorKind::NotFound => "Den findes ikke på drevet".into(),
        ErrorKind::PermissionDenied => "Computeren gav ikke lov til det".into(),
        ErrorKind::AlreadyExists => "Den findes allerede".into(),
        ErrorKind::DirectoryNotEmpty => "Mappen er ikke tom".into(),
        ErrorKind::StorageFull => "Drevet er fuldt".into(),
        ErrorKind::ReadOnlyFilesystem => "Drevet er skrivebeskyttet".into(),
        _ => format!("Det gik ikke: {e}"),
    };
    ("failed", why)
}

fn outside() -> No {
    args("Stien går ud af drevet")
}

/// The parts of a path from the hub. Only plain names, also when the system would read more into them.
fn parts(path: &str) -> Result<PathBuf, No> {
    let plain = path.strip_prefix("./").unwrap_or(path);
    let plain = plain.strip_suffix('/').unwrap_or(plain);
    if plain.is_empty() || plain == "." {
        return Ok(PathBuf::new());
    }
    let mut out = PathBuf::new();
    for name in plain.split('/') {
        if name.is_empty() || name == "." || name == ".." || name.contains(['\\', '\0']) || (cfg!(windows) && !windows_takes(name)) {
            return Err(args("Skriv stien fra drevets rod, uden .. og uden / forrest"));
        }
        out.push(name);
    }
    // The last word is the one the system uses itself
    if out.components().all(|c| matches!(c, Component::Normal(_))) { Ok(out) } else { Err(outside()) }
}

/// Windows has names that are not files, hides streams behind a colon and drops a dot at the end.
fn windows_takes(name: &str) -> bool {
    let stem = name.split('.').next().unwrap_or("").trim_end().to_uppercase();
    let device = matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$") || (stem.len() >= 4 && (stem.starts_with("COM") || stem.starts_with("LPT")) && stem.chars().count() == 4);
    !device && !name.ends_with(['.', ' ']) && !name.chars().any(|c| c.is_control() || matches!(c, ':' | '*' | '?' | '"' | '<' | '>' | '|'))
}

pub struct Drive {
    root: PathBuf,
}

impl Drive {
    pub fn new(root: &str) -> Result<Drive, No> {
        Ok(Drive { root: Path::new(root).canonicalize().map_err(|e| failed(&e))? })
    }

    /// Something that is there, with every link followed.
    fn there(&self, path: &str) -> Result<PathBuf, No> {
        let full = self.root.join(parts(path)?).canonicalize().map_err(|e| failed(&e))?;
        if full.starts_with(&self.root) { Ok(full) } else { Err(outside()) }
    }

    /// Something that is there or can be made: its folder with every link followed, and its own name, which is not a link.
    fn place(&self, path: &str) -> Result<PathBuf, No> {
        let parts = parts(path)?;
        let name: &OsStr = parts.file_name().ok_or_else(|| args("Skriv navnet på en fil eller en mappe"))?;
        let above = self.root.join(parts.parent().unwrap_or(Path::new(""))).canonicalize().map_err(|e| failed(&e))?;
        let full = above.join(name);
        if !above.starts_with(&self.root) || full.symlink_metadata().is_ok_and(|m| is_link(&m)) {
            return Err(outside());
        }
        Ok(full)
    }

    pub fn act(&self, action: &str, a: &Value) -> Done {
        let path = a["path"].as_str().unwrap_or("");
        match action {
            "ls" => self.list(path),
            "read" => self.read(path, a),
            "write" => self.write(path, a),
            "rm" => {
                let full = self.place(path)?;
                let kind = full.symlink_metadata().map_err(|e| failed(&e))?;
                if kind.is_dir() { std::fs::remove_dir(&full) } else { std::fs::remove_file(&full) }.map_err(|e| failed(&e))?;
                Ok(json!({}))
            }
            "mkdir" => {
                std::fs::create_dir(self.place(path)?).map_err(|e| failed(&e))?;
                Ok(json!({}))
            }
            _ => Err(args("Det kender programmet ikke")),
        }
    }

    fn list(&self, path: &str) -> Done {
        let folder = self.there(path)?;
        let mut items: Vec<Value> = Vec::new();
        let mut more = false;
        for entry in std::fs::read_dir(&folder).map_err(|e| failed(&e))? {
            let entry = entry.map_err(|e| failed(&e))?;
            if items.len() >= MOST {
                more = true;
                break;
            }
            let Ok(mut about) = entry.path().symlink_metadata() else {
                continue;
            };
            if is_link(&about) {
                // Shown as what it points at, when that is on the drive
                match entry.path().canonicalize() {
                    Ok(to) if to.starts_with(&self.root) => match to.metadata() {
                        Ok(to) => about = to,
                        Err(_) => continue,
                    },
                    _ => continue,
                }
            }
            let mtime = about.modified().ok().and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map_or(0, |d| d.as_secs());
            items.push(json!({ "name": entry.file_name().to_string_lossy(), "dir": about.is_dir(), "size": if about.is_dir() { 0 } else { about.len() }, "mtime": mtime }));
        }
        items.sort_by_key(|i| (i["dir"] != true, i["name"].as_str().unwrap_or("").to_lowercase()));
        let mut done = json!({ "items": items });
        if more {
            done["more"] = json!(true);
        }
        Ok(done)
    }

    fn read(&self, path: &str, a: &Value) -> Done {
        let full = self.there(path)?;
        let (mut file, about) = open(&full, OpenOptions::new().read(true))?;
        let offset = a["offset"].as_u64().unwrap_or(0);
        let length = a["length"].as_u64().map_or(PIECE, |n| n.min(PIECE as u64) as usize);
        file.seek(SeekFrom::Start(offset)).map_err(|e| failed(&e))?;
        let mut data = Vec::with_capacity(length);
        file.take(length as u64).read_to_end(&mut data).map_err(|e| failed(&e))?;
        let eof = offset.saturating_add(data.len() as u64) >= about.len();
        Ok(json!({ "data": BASE64_STANDARD.encode(&data), "size": about.len(), "eof": eof }))
    }

    fn write(&self, path: &str, a: &Value) -> Done {
        let data = BASE64_STANDARD.decode(a["data"].as_str().unwrap_or("")).map_err(|_| args("Indholdet kunne ikke læses"))?;
        if data.len() > PIECE {
            return Err(args("Der må højst skrives 256 KB ad gangen"));
        }
        let full = self.place(path)?;
        let truncate = a["truncate"].as_bool().unwrap_or(false);
        let (mut file, _) = open(&full, OpenOptions::new().write(true).create(true).truncate(false))?;
        // Only now, when it is known to be a file
        if truncate {
            file.set_len(0).map_err(|e| failed(&e))?;
        }
        file.seek(SeekFrom::Start(a["offset"].as_u64().unwrap_or(0))).map_err(|e| failed(&e))?;
        file.write_all(&data).map_err(|e| failed(&e))?;
        if a["done"].as_bool().unwrap_or(false) {
            if let Err(e) = file.sync_all() {
                // A small computer that gets a new program this way starts with it at once and takes the drive away
                std::thread::sleep(std::time::Duration::from_millis(300));
                if self.root.exists() {
                    return Err(failed(&e));
                }
            }
        }
        Ok(json!({}))
    }
}

/// Opens a file, never a link that has come since, and never something that is not a file: a pipe would wait forever.
fn open(full: &Path, how: &mut OpenOptions) -> Result<(File, Metadata), No> {
    if full.symlink_metadata().is_ok_and(|m| !m.is_file()) {
        return Err(args("Det er ikke en fil"));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        how.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const OPEN_REPARSE_POINT: u32 = 0x0020_0000;
        how.custom_flags(OPEN_REPARSE_POINT);
    }
    let file = how.open(full).map_err(|e| failed(&e))?;
    let about = file.metadata().map_err(|e| failed(&e))?;
    if about.is_file() && !is_link(&about) { Ok((file, about)) } else { Err(args("Det er ikke en fil")) }
}

/// Also what Windows calls a junction, which it does not count as a link.
fn is_link(about: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        const REPARSE_POINT: u32 = 0x400;
        if about.file_attributes() & REPARSE_POINT != 0 {
            return true;
        }
    }
    about.file_type().is_symlink()
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Room(PathBuf);

    impl Room {
        fn new(name: &str) -> (Room, Drive) {
            let dir = std::env::temp_dir().join(format!("aihub-usb-{name}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(dir.join("drive/data")).unwrap();
            std::fs::write(dir.join("secret.txt"), "secret").unwrap();
            let drive = Drive::new(dir.join("drive").to_str().unwrap()).unwrap();
            (Room(dir), drive)
        }
    }

    impl Drop for Room {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn code(done: Done) -> &'static str {
        done.map_or_else(|no| no.0, |_| "ok")
    }

    #[test]
    fn a_file_goes_there_and_back_in_pieces() {
        let (_room, drive) = Room::new("pieces");
        let put = |offset: usize, text: &str, more: Value| {
            let mut a = json!({ "path": "data/a.txt", "offset": offset, "data": BASE64_STANDARD.encode(text) });
            a.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
            code(drive.act("write", &a))
        };
        assert_eq!(put(0, "an older and longer text", json!({ "truncate": true })), "ok");
        assert_eq!(put(0, "hello ", json!({ "truncate": true })), "ok");
        assert_eq!(put(6, "world", json!({ "done": true })), "ok");
        let got = drive.act("read", &json!({ "path": "data/a.txt", "offset": 6, "length": 3 })).unwrap();
        assert_eq!(got, json!({ "data": BASE64_STANDARD.encode("wor"), "size": 11, "eof": false }));
        assert_eq!(drive.act("read", &json!({ "path": "./data/a.txt" })).unwrap()["eof"], true);
        assert_eq!(code(drive.act("mkdir", &json!({ "path": "data/new" }))), "ok");
        let list = drive.act("ls", &json!({ "path": "data" })).unwrap();
        let names: Vec<_> = list["items"].as_array().unwrap().iter().map(|i| (i["name"].as_str().unwrap(), i["dir"].as_bool().unwrap(), i["size"].as_u64().unwrap())).collect();
        assert_eq!(names, [("new", true, 0), ("a.txt", false, 11)]);
        assert_eq!(drive.act("ls", &json!({ "path": "" })).unwrap()["items"][0]["name"], "data");
        // A folder only when it is empty
        assert_eq!(drive.act("rm", &json!({ "path": "data" })).unwrap_err().1, "Mappen er ikke tom");
        for path in ["data/new", "data/a.txt", "data"] {
            assert_eq!(code(drive.act("rm", &json!({ "path": path }))), "ok");
        }
    }

    #[test]
    fn nothing_leaves_the_drive() {
        let (room, drive) = Room::new("inside");
        let secret = room.0.join("secret.txt");
        for path in ["../secret.txt", "data/../../secret.txt", "/etc/passwd", secret.to_str().unwrap(), "data//x", "a\\b", "data/..", "a\0b", ".."] {
            for action in ["ls", "read", "write", "rm", "mkdir"] {
                assert_eq!(code(drive.act(action, &json!({ "path": path, "data": "" }))), "args", "{action} {path}");
            }
        }
        // The drive itself is not a thing on it
        assert_eq!((code(drive.act("rm", &json!({ "path": "" }))), code(drive.act("rm", &json!({ "path": "." })))), ("args", "args"));
        assert_eq!(std::fs::read_to_string(secret).unwrap(), "secret");
    }

    #[cfg(unix)]
    #[test]
    fn a_link_is_only_followed_on_the_drive() {
        use std::os::unix::fs::symlink;
        let (room, drive) = Room::new("links");
        let on = |name: &str| room.0.join("drive").join(name);
        std::fs::write(on("data/a.txt"), "mine").unwrap();
        symlink(room.0.join("secret.txt"), on("out")).unwrap();
        symlink(&room.0, on("up")).unwrap();
        symlink("data/a.txt", on("in")).unwrap();
        symlink(room.0.join("not-yet.txt"), on("empty")).unwrap();
        for (action, path) in [("read", "out"), ("read", "up/secret.txt"), ("ls", "up"), ("write", "out"), ("write", "up/new.txt"), ("write", "empty"), ("rm", "out"), ("rm", "up/secret.txt"), ("mkdir", "up/new")] {
            assert_eq!(code(drive.act(action, &json!({ "path": path, "data": "" }))), "args", "{action} {path}");
        }
        assert!(!room.0.join("not-yet.txt").exists() && !room.0.join("new.txt").exists());
        assert_eq!(drive.act("read", &json!({ "path": "in" })).unwrap()["size"], 4);
        // One that points out of the drive is not shown
        let list = drive.act("ls", &json!({ "path": "." })).unwrap();
        let names: Vec<_> = list["items"].as_array().unwrap().iter().map(|i| i["name"].as_str().unwrap()).collect();
        assert_eq!(names, ["data", "in"]);
        // Not a file: this would wait until somebody writes in it
        let pipe = std::ffi::CString::new(on("pipe").to_str().unwrap()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(pipe.as_ptr(), 0o600) }, 0);
        assert_eq!((code(drive.act("read", &json!({ "path": "pipe" }))), code(drive.act("write", &json!({ "path": "pipe", "data": "" })))), ("args", "args"));
    }

    #[test]
    fn windows_names_that_are_not_files() {
        for name in ["CON", "nul.txt", "com1", "LPT9.log", "a:b", "a.", "a ", "a?", "aux.h"] {
            assert!(!windows_takes(name), "{name}");
        }
        for name in ["console.txt", "firmware.bin", "com", "common.h", "æøå.txt", ".hidden"] {
            assert!(windows_takes(name), "{name}");
        }
    }
}
