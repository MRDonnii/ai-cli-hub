//! What a device is, what it is called, and when one that comes back is the same one. No window, no system, only rules.

use serde_json::{json, Value};

use crate::control::rules::hides_something;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub enum Kind {
    /// Something to talk with, like an ESP32
    Serial,
    /// A drive with files
    Storage,
    /// Can be seen, but the hub cannot use it
    #[default]
    Other,
}

impl Kind {
    pub fn word(self) -> &'static str {
        match self {
            Kind::Serial => "serial",
            Kind::Storage => "storage",
            Kind::Other => "other",
        }
    }

    pub fn wanted(word: &str) -> Option<Kind> {
        match word {
            "serial" => Some(Kind::Serial),
            "storage" => Some(Kind::Storage),
            _ => None,
        }
    }
}

/// Something that is plugged in.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Found {
    pub kind: Kind,
    /// Which socket of the computer it sits in, in the words of the system. Never shown and never sent.
    pub socket: String,
    /// Which part of it, when one device is several things
    pub part: String,
    /// The port to open or the folder of the drive. Never sent.
    pub place: String,
    /// What it calls itself
    pub product: String,
    pub vid: u16,
    pub pid: u16,
    pub serial: String,
    /// Bytes on a drive
    pub size: u64,
}

/// The chip that sits between the USB and the rest, or the one that has USB itself.
fn chip(vid: u16, pid: u16) -> Option<&'static str> {
    Some(match (vid, pid) {
        (0x303a, 0x1001) => "ESP32 USB-JTAG",
        (0x303a, _) => "ESP32",
        (0x10c4, 0xea60..=0xea71) => "CP210x",
        (0x1a86, 0x55d2..=0x55d8) => "CH9102",
        (0x1a86, 0x7522 | 0x7523 | 0x5523) => "CH340",
        (0x0403, 0x6001 | 0x6010 | 0x6011 | 0x6014 | 0x6015) => "FTDI",
        (0x067b, 0x2303..=0x23f3) => "PL2303",
        (0x2e8a, _) => "RP2040",
        (0x2341 | 0x2a03, _) => "Arduino",
        _ => return None,
    })
}

/// The part of an ESP32 that is reached without another chip has its own way to be started again.
pub fn is_usb_jtag(vid: u16, pid: u16) -> bool {
    (vid, pid) == (0x303a, 0x1001)
}

/// A name from the outside, made fit to be shown.
pub fn clean(text: &str, most: usize) -> String {
    text.chars().map(|c| if c.is_whitespace() { ' ' } else { c }).filter(|c| !hides_something(c.encode_utf8(&mut [0; 4]))).take(most).collect::<String>().trim().to_string()
}

impl Found {
    pub fn name(&self) -> String {
        let own = clean(&self.product, 60);
        match (self.kind, chip(self.vid, self.pid)) {
            (Kind::Storage, _) => if own.is_empty() { "USB-drev".into() } else { own },
            (_, Some("ESP32 USB-JTAG")) => "ESP32".into(),
            (_, _) if !own.is_empty() => own,
            (_, Some(chip)) => chip.into(),
            (Kind::Serial, None) => "Enhed med seriel port".into(),
            (Kind::Other, None) => "USB-enhed uden navn".into(),
        }
    }

    /// The line under the name.
    pub fn about(&self) -> String {
        match (self.kind, chip(self.vid, self.pid)) {
            (Kind::Storage, _) if self.size > 0 => format!("USB-drev, {}", size(self.size)),
            (Kind::Storage, _) => "USB-drev".into(),
            (Kind::Other, _) => "Kan ses, men ikke bruges direkte".into(),
            (_, Some("CP210x" | "CH340" | "CH9102" | "FTDI" | "PL2303")) => "Sidder tit på et ESP32-kort".into(),
            (_, Some("ESP32 USB-JTAG")) => "Sat direkte i med USB".into(),
            _ => "Klar til at tale med".into(),
        }
    }

    /// What the hub gets to know, and only after a yes.
    pub fn told(&self, key: u32) -> Value {
        let mut told = json!({
            "id": format!("d{key}"), "kind": self.kind.word(), "name": self.name(), "vid": format!("{:04x}", self.vid), "pid": format!("{:04x}", self.pid), "serial": clean(&self.serial, 80),
        });
        if let Some(chip) = chip(self.vid, self.pid) {
            told["chip"] = json!(chip);
        }
        told
    }

    /// The same thing in the same place, for the list.
    pub fn is_still(&self, now: &Found) -> bool {
        (self.kind, self.vid, self.pid) == (now.kind, now.vid, now.pid) && self.serial == now.serial && self.part == now.part && self.sits_with(now)
    }

    fn sits_with(&self, now: &Found) -> bool {
        if self.socket.is_empty() && now.socket.is_empty() { self.place == now.place } else { self.socket == now.socket }
    }

    /// Whether this one, which the user has said yes to, is the one that is here now. An ESP32 goes away and comes back
    /// each time it starts, sometimes with another number. A drive holds someone's files, so there it has to be the
    /// very same: another one in the same socket is not what was said yes to.
    pub fn returns_as(&self, now: &Found) -> bool {
        let one_of_a_kind = !self.serial.is_empty() && self.vid == now.vid && self.serial == now.serial;
        match (self.kind, now.kind) {
            (Kind::Serial, Kind::Serial) => self.sits_with(now) || one_of_a_kind,
            (Kind::Storage, Kind::Storage) => {
                self.pid == now.pid && self.part == now.part && (one_of_a_kind || (self.vid == now.vid && self.serial.is_empty() && now.serial.is_empty() && self.sits_with(now)))
            }
            // Some small computers turn into a drive to get a new program, and back again
            (a, b) if a != b && b != Kind::Other => self.vid == now.vid && !self.socket.is_empty() && self.socket == now.socket,
            _ => self.sits_with(now) && (self.vid, self.pid) == (now.vid, now.pid),
        }
    }
}

/// The one among those that are plugged in now that is `mine`.
pub fn find<'a>(mine: &Found, all: &'a [Found]) -> Option<&'a Found> {
    let close = |f: &&Found| (f.kind == mine.kind, f.kind != Kind::Other, f.sits_with(mine), f.part == mine.part, f.pid == mine.pid);
    all.iter().filter(|f| mine.returns_as(f)).max_by_key(close)
}

pub fn size(bytes: u64) -> String {
    match bytes as f64 {
        b if b >= 1e12 => format!("{:.1} TB", b / 1e12).replace('.', ","),
        b if b >= 1e9 => format!("{:.0} GB", b / 1e9),
        b => format!("{:.0} MB", (b / 1e6).max(1.0)),
    }
}

/// What the interfaces of a device say it is. Keyboards, mice and hubs are never shown: (class, protocol) of each.
pub fn is_for_hands(device_class: u8, parts: &[(u8, u8)]) -> bool {
    const HUB: u8 = 9;
    const HAND: u8 = 3;
    const SOUND: u8 = 1;
    // With the number 1 for a keyboard and 2 for a mouse
    device_class == HUB || (parts.iter().any(|p| matches!(p, (HAND, 1 | 2))) && parts.iter().all(|p| matches!(p.0, HAND | SOUND))) || (!parts.is_empty() && parts.iter().all(|p| p.0 == HUB))
}

/// A message with data: the number of the port, and then the bytes.
pub fn pack(handle: u32, bytes: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(bytes.len() + 4);
    out.extend_from_slice(&handle.to_be_bytes());
    out.extend_from_slice(bytes);
    out
}

pub fn unpack(msg: &[u8]) -> Option<(u32, &[u8])> {
    let (head, rest) = msg.split_first_chunk::<4>()?;
    Some((u32::from_be_bytes(*head), rest))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn found(kind: Kind, socket: &str, vid: u16, pid: u16, serial: &str) -> Found {
        Found { kind, socket: socket.into(), vid, pid, serial: serial.into(), ..Found::default() }
    }

    #[test]
    fn an_esp32_that_starts_again_is_the_same() {
        let mine = found(Kind::Serial, "1-2", 0x303a, 0x1001, "AA:BB");
        // Another number, the same socket
        assert!(mine.returns_as(&found(Kind::Serial, "1-2", 0x303a, 0x0009, "")));
        // Moved to another socket
        assert!(mine.returns_as(&found(Kind::Serial, "1-3", 0x303a, 0x1001, "AA:BB")));
        assert!(!mine.returns_as(&found(Kind::Serial, "1-3", 0x303a, 0x1001, "CC:DD")));
        // Without a number of its own there is only the socket
        let nameless = found(Kind::Serial, "1-2", 0x1a86, 0x7523, "");
        assert!(!nameless.returns_as(&found(Kind::Serial, "1-3", 0x1a86, 0x7523, "")));
    }

    #[test]
    fn a_yes_to_one_drive_is_not_a_yes_to_the_next() {
        let mine = found(Kind::Storage, "1-2", 0x0781, 0x5581, "4C53");
        assert!(mine.returns_as(&found(Kind::Storage, "1-4", 0x0781, 0x5581, "4C53")));
        assert!(!mine.returns_as(&found(Kind::Storage, "1-2", 0x0781, 0x5581, "4C54")));
        assert!(!mine.returns_as(&found(Kind::Storage, "1-2", 0x0951, 0x1666, "")));
        // Nor is a yes to an ESP32
        let esp = found(Kind::Serial, "1-2", 0x303a, 0x1001, "AA");
        assert!(!esp.returns_as(&found(Kind::Storage, "1-2", 0x0781, 0x5581, "4C53")));
        // But a Pico that gets a new program is itself
        let pico = found(Kind::Serial, "1-2", 0x2e8a, 0x000a, "E660");
        let boot = found(Kind::Storage, "1-2", 0x2e8a, 0x0003, "E0C9");
        assert!(pico.returns_as(&boot) && boot.returns_as(&pico));
        assert!(!pico.returns_as(&found(Kind::Storage, "1-3", 0x2e8a, 0x0003, "E0C9")));
    }

    #[test]
    fn the_closest_one_is_found() {
        let mut mine = found(Kind::Serial, "1-2", 0x0403, 0x6010, "FT1");
        mine.part = "1".into();
        let (mut a, mut b) = (mine.clone(), mine.clone());
        (a.part, b.part) = ("0".into(), "1".into());
        let all = [a, b.clone()];
        assert_eq!(find(&mine, &all), Some(&b));
        assert_eq!(find(&mine, &[]), None);
    }

    #[test]
    fn keyboards_mice_and_hubs_are_not_shown() {
        assert!(is_for_hands(9, &[(9, 0)]));
        assert!(is_for_hands(0, &[(3, 1), (3, 0)]) && is_for_hands(0, &[(3, 2)]));
        // A headset with buttons is no keyboard, and a programmer may use the same kind of line as one
        assert!(!is_for_hands(0, &[(1, 0), (3, 0)]) && !is_for_hands(0, &[(3, 0)]));
        // A key for logging in that can also write
        assert!(!is_for_hands(0, &[(3, 1), (11, 0)]));
        assert!(!is_for_hands(0, &[]));
    }

    #[test]
    fn names_are_plain_and_hide_nothing() {
        let mut f = found(Kind::Serial, "1", 0x10c4, 0xea60, "0001");
        f.product = "CP2102N\u{202e} USB\nto UART".into();
        assert_eq!(f.name(), "CP2102N USB to UART");
        f.product.clear();
        assert_eq!(f.name(), "CP210x");
        f.place = "/dev/cu.usbserial-1".into();
        let told = f.told(3).to_string();
        assert!(told.contains("\"vid\":\"10c4\"") && told.contains("\"id\":\"d3\"") && !told.contains("/dev"));
        assert_eq!((size(31_900_000_000).as_str(), size(2_000_400_000_000).as_str(), size(500).as_str()), ("32 GB", "2,0 TB", "1 MB"));
    }

    #[test]
    fn data_carries_the_number_of_its_port() {
        assert_eq!(pack(258, b"hi"), [0, 0, 1, 2, b'h', b'i']);
        assert_eq!(unpack(&[0, 0, 1, 2, b'h']), Some((258, &b"h"[..])));
        assert_eq!(unpack(&[0, 0, 1, 2]), Some((258, &b""[..])));
        assert_eq!(unpack(&[0, 0, 1]), None);
    }
}
