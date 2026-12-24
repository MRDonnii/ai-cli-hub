//! What needs no screen to be right: from a picture to the screen, names of keys, and what is never typed.

use std::time::{Duration, Instant};

/// A part of the desktop, in the units of the system: points on macOS, pixels on Windows.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Area {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Area {
    pub fn holds(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.w && y >= self.y && y < self.y + self.h
    }
}

/// The longest side of a picture. The agents' models make larger ones smaller themselves, and then their coordinates would be off.
pub const LONGEST: u32 = 1568;

/// The picture the agent saw last. Its coordinates are always pixels in that picture.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Shot {
    pub area: Area,
    pub w: u32,
    pub h: u32,
}

impl Shot {
    /// The middle of the pixel, so a click never lands on the edge between two.
    pub fn spot(&self, x: f64, y: f64) -> Result<(f64, f64), String> {
        if !(x >= 0.0 && y >= 0.0 && x < f64::from(self.w) && y < f64::from(self.h)) {
            return Err(format!("Punktet ligger uden for billedet, som er {} x {}", self.w, self.h));
        }
        Ok((
            self.area.x + (x + 0.5) * self.area.w / f64::from(self.w),
            self.area.y + (y + 0.5) * self.area.h / f64::from(self.h),
        ))
    }

    /// The part of the screen behind a part of the picture.
    pub fn part(&self, x: f64, y: f64, w: f64, h: f64) -> Result<Area, String> {
        let (right, bottom) = ((x + w).min(f64::from(self.w)), (y + h).min(f64::from(self.h)));
        if !(x >= 0.0 && y >= 0.0 && right - x >= 8.0 && bottom - y >= 8.0) {
            return Err(format!("Udsnittet skal ligge i billedet, som er {} x {}, og være mindst 8 x 8", self.w, self.h));
        }
        let (sx, sy) = (self.area.w / f64::from(self.w), self.area.h / f64::from(self.h));
        // Whole units, because the systems only take pictures of those. Otherwise the clicks would be off by a part of one.
        let (left, top) = ((self.area.x + x * sx).floor(), (self.area.y + y * sy).floor());
        Ok(Area { x: left, y: top, w: (self.area.x + right * sx).ceil() - left, h: (self.area.y + bottom * sy).ceil() - top })
    }
}

/// Smaller, never larger, and with the same shape.
pub fn fit(w: u32, h: u32) -> (u32, u32) {
    let long = w.max(h);
    if long <= LONGEST {
        return (w, h);
    }
    let small = |v: u32| (u64::from(v) * u64::from(LONGEST) / u64::from(long)).max(1) as u32;
    (small(w), small(h))
}

/// Windows wants the place as a part of 65536 across all screens, and rounds down when it turns it into a pixel again.
#[cfg(any(windows, test))]
pub fn of_65536(at: f64, start: i32, size: i32) -> i32 {
    let (at, size) = ((at.floor() as i64 - i64::from(start)).clamp(0, i64::from(size) - 1), i64::from(size));
    ((at * 65536 + size - 1) / size) as i32
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Mods {
    pub ctrl: bool,
    pub alt: bool,
    pub shift: bool,
    /// Command on a Mac, the Windows key elsewhere.
    pub meta: bool,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Key {
    Char(char),
    F(u8),
    Enter,
    Tab,
    Escape,
    Space,
    Backspace,
    Delete,
    Up,
    Down,
    Left,
    Right,
    Home,
    End,
    PageUp,
    PageDown,
}

/// `enter`, `ctrl+s`, `cmd+shift+4`, `alt+f4`, `ctrl++`
pub fn combo(text: &str) -> Result<(Mods, Key), String> {
    let text = text.trim().to_lowercase();
    let unknown = || format!("Tasten »{text}« kendes ikke. Skriv f.eks. enter, tab, ctrl+s, cmd+shift+t eller f5");
    let (mods_text, last) = match text.strip_suffix("++") {
        Some(rest) => (rest, "+"),
        None => text.rsplit_once('+').filter(|(_, last)| !last.is_empty()).unwrap_or(("", &text)),
    };
    let mut mods = Mods::default();
    for m in mods_text.split('+').filter(|m| !m.is_empty()) {
        match m {
            "ctrl" | "control" => mods.ctrl = true,
            "alt" | "option" | "opt" => mods.alt = true,
            "shift" => mods.shift = true,
            "cmd" | "command" | "win" | "super" | "meta" => mods.meta = true,
            _ => return Err(unknown()),
        }
    }
    let mut chars = last.chars();
    let key = match (last, chars.next(), chars.next()) {
        (_, Some(c), None) => Key::Char(c),
        ("enter" | "return" | "ret", ..) => Key::Enter,
        ("tab", ..) => Key::Tab,
        ("esc" | "escape", ..) => Key::Escape,
        ("space" | "mellemrum", ..) => Key::Space,
        ("backspace", ..) => Key::Backspace,
        ("delete" | "del", ..) => Key::Delete,
        ("up" | "op", ..) => Key::Up,
        ("down" | "ned", ..) => Key::Down,
        ("left" | "venstre", ..) => Key::Left,
        ("right" | "højre", ..) => Key::Right,
        ("home", ..) => Key::Home,
        ("end", ..) => Key::End,
        ("pageup" | "pgup", ..) => Key::PageUp,
        ("pagedown" | "pgdn", ..) => Key::PageDown,
        (f, Some('f'), _) => match f[1..].parse() {
            Ok(n @ 1..=12) => Key::F(n),
            _ => return Err(unknown()),
        },
        _ => return Err(unknown()),
    };
    Ok((mods, key))
}

/// A card number: 13 to 19 digits, perhaps in groups, where the last one fits the others.
pub fn has_card_number(text: &str) -> bool {
    let mut run: Vec<u32> = Vec::new();
    for c in text.chars().chain(std::iter::once('.')) {
        if let Some(d) = c.to_digit(10) {
            run.push(d);
        } else if !(c == ' ' || c == '-') {
            if is_card(&run) {
                return true;
            }
            run.clear();
        }
    }
    false
}

fn is_card(digits: &[u32]) -> bool {
    let sum: u32 = digits.iter().rev().enumerate().map(|(i, d)| if i % 2 == 0 { *d } else { d * 2 / 10 + d * 2 % 10 }).sum();
    // Zeros alone also add up
    (13..=19).contains(&digits.len()) && sum % 10 == 0 && sum > 0
}

/// Characters that make a text look like something else than it is. The user has to see what is approved.
pub fn hides_something(text: &str) -> bool {
    text.chars().any(|c| (c.is_control() && !matches!(c, '\n' | '\t' | '\r')) || matches!(c, '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{2069}' | '\u{feff}'))
}

/// What may be opened: a page on the net, or a program by its name. A path or arguments would be a command in disguise.
pub enum Target {
    Page(String),
    Program(String),
}

pub fn target(text: &str) -> Result<Target, String> {
    let text = text.trim();
    let lower = text.to_lowercase();
    if (lower.starts_with("https://") || lower.starts_with("http://")) && !text.contains(char::is_whitespace) && !hides_something(text) {
        return Ok(Target::Page(text.into()));
    }
    let plain = |c: char| c.is_alphanumeric() || " .&+_-".contains(c);
    if !text.is_empty() && text.chars().count() <= 60 && text.chars().all(plain) && text.starts_with(char::is_alphanumeric) {
        return Ok(Target::Program(text.into()));
    }
    Err("Skriv en adresse, der begynder med https://, eller kun navnet på et program".into())
}

/// What was done with the mouse and the keyboard while an agent controls the computer.
#[derive(Clone, Copy, Debug)]
pub enum Touch {
    Moved { x: f64, y: f64, own: bool },
    Clicked { x: f64, y: f64 },
    /// A key, or the wheel
    Pressed,
    Escape,
}

/// A mouse on an uneven table must not stop the agent, but a hand on it must.
#[derive(Default)]
pub struct Hand {
    last: Option<(f64, f64)>,
    way: f64,
    at: Option<Instant>,
}

impl Hand {
    const ENOUGH: f64 = 12.0;
    const CALM: Duration = Duration::from_millis(700);

    /// True when it was the user, and on purpose.
    pub fn moved(&mut self, x: f64, y: f64, own: bool, now: Instant) -> bool {
        let before = self.last.replace((x, y));
        if own {
            return false;
        }
        if self.at.is_none_or(|t| now.duration_since(t) > Self::CALM) {
            self.way = 0.0;
        }
        self.at = Some(now);
        if let Some((bx, by)) = before {
            self.way += (x - bx).hypot(y - by);
        }
        self.way >= Self::ENOUGH
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAC: Area = Area { x: 0.0, y: 0.0, w: 1512.0, h: 982.0 };

    #[test]
    fn a_click_lands_where_the_picture_shows_it() {
        // A Retina screen gives 3024 x 1964 pixels, which is made smaller, and the mouse counts in points
        let (w, h) = fit(3024, 1964);
        assert_eq!((w, h), (1568, 1018));
        let shot = Shot { area: MAC, w, h };
        let (x, y) = shot.spot(784.0, 509.0).unwrap();
        assert!((x - 756.0).abs() < 1.0 && (y - 491.0).abs() < 1.0, "{x} {y}");
        let (x, y) = shot.spot(1567.0, 1017.0).unwrap();
        assert!(MAC.holds(x, y));
        // A second screen to the left and higher up
        let left = Shot { area: Area { x: -2560.0, y: -200.0, w: 2560.0, h: 1440.0 }, w: 1568, h: 882 };
        let (x, y) = left.spot(0.0, 0.0).unwrap();
        assert!(left.area.holds(x, y) && x < -2558.0 && y < -198.0);
    }

    #[test]
    fn a_click_outside_the_picture_is_refused() {
        let shot = Shot { area: MAC, w: 1568, h: 1018 };
        for (x, y) in [(1568.0, 5.0), (5.0, 1018.0), (-1.0, 5.0), (f64::NAN, 5.0)] {
            assert!(shot.spot(x, y).is_err());
        }
    }

    #[test]
    fn a_part_of_the_picture_fits_the_screen() {
        let shot = Shot { area: Area { x: 100.0, y: 0.0, w: 3136.0, h: 2036.0 }, w: 1568, h: 1018 };
        let part = shot.part(100.0, 50.0, 400.0, 300.0).unwrap();
        assert_eq!(part, Area { x: 300.0, y: 100.0, w: 800.0, h: 600.0 });
        // In a picture of the part, the same button is found again
        let near = Shot { area: part, w: 800, h: 600 };
        let (a, b) = (shot.spot(300.0, 200.0).unwrap(), near.spot(400.0, 300.0).unwrap());
        assert!((a.0 - b.0).abs() <= 1.0 && (a.1 - b.1).abs() <= 1.0, "{a:?} {b:?}");
        // Pushed in at the edge
        assert_eq!(shot.part(1500.0, 1000.0, 400.0, 300.0).unwrap(), Area { x: 3100.0, y: 2000.0, w: 136.0, h: 36.0 });
        assert!(shot.part(1600.0, 0.0, 50.0, 50.0).is_err());
        assert!(shot.part(0.0, 0.0, 2.0, 2.0).is_err());
    }

    #[test]
    fn small_screens_are_not_made_larger() {
        assert_eq!(fit(1280, 720), (1280, 720));
        assert_eq!(fit(1080, 1920), (882, 1568));
        assert_eq!(fit(5120, 1440), (1568, 441));
    }

    #[test]
    fn windows_finds_the_same_pixel_again() {
        for (start, size) in [(0, 1920), (-2560, 4480), (0, 5760), (-1080, 3000)] {
            for px in start..start + size {
                let back = (i64::from(of_65536(f64::from(px) + 0.5, start, size)) * i64::from(size) / 65536) as i32 + start;
                assert_eq!(back, px);
            }
        }
    }

    #[test]
    fn keys_by_name() {
        let ctrl = Mods { ctrl: true, ..Mods::default() };
        assert_eq!(combo("enter").unwrap(), (Mods::default(), Key::Enter));
        assert_eq!(combo("Ctrl+S").unwrap(), (ctrl, Key::Char('s')));
        assert_eq!(combo("ctrl++").unwrap(), (ctrl, Key::Char('+')));
        assert_eq!(combo("+").unwrap(), (Mods::default(), Key::Char('+')));
        assert_eq!(combo("cmd+shift+å").unwrap(), (Mods { shift: true, meta: true, ..Mods::default() }, Key::Char('å')));
        assert_eq!(combo("alt+f4").unwrap(), (Mods { alt: true, ..Mods::default() }, Key::F(4)));
        assert_eq!(combo("f").unwrap(), (Mods::default(), Key::Char('f')));
        for bad in ["", "f13", "ctrl+", "hyper+a", "abc", "fæ"] {
            assert!(combo(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn card_numbers_are_found() {
        for card in ["4242424242424242", "kort 4242 4242 4242 4242 udløb", "5555-5555-5555-4444", "378282246310005"] {
            assert!(has_card_number(card), "{card}");
        }
        for fine in ["4242424242424241", "0000000000000000", "ring 12345678", "2026-12-24 08:42", ""] {
            assert!(!has_card_number(fine), "{fine}");
        }
    }

    #[test]
    fn only_pages_and_names_are_opened() {
        assert!(matches!(target("https://example.com/a?b=1"), Ok(Target::Page(_))));
        assert!(matches!(target("Visual Studio Code"), Ok(Target::Program(_))));
        assert!(matches!(target("Påmindelser"), Ok(Target::Program(_))));
        for bad in ["", "file:///etc/passwd", "C:\\Windows\\x.exe", "\\\\server\\x", "/Applications/X.app", "ms-settings:x", "javascript:alert(1)", "calc; dir", "..", "-a", "https://a b"] {
            assert!(target(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_text_cannot_hide_what_it_is() {
        assert!(!hides_something("echo æøå\nls\t-l"));
        assert!(hides_something("echo \u{202e}fr- mr"));
        assert!(hides_something("a\u{200b}b") && hides_something("a\x1b[2Jb"));
    }

    #[test]
    fn a_shaking_table_is_not_a_hand() {
        let (mut hand, start) = (Hand::default(), Instant::now());
        let at = |ms| start + Duration::from_millis(ms);
        assert!(!hand.moved(100.0, 100.0, true, at(0)));
        assert!(!hand.moved(101.0, 100.0, false, at(10)));
        assert!(!hand.moved(100.0, 101.0, false, at(20)));
        // The agent itself moves the mouse far
        assert!(!hand.moved(900.0, 500.0, true, at(30)));
        assert!(!hand.moved(901.0, 500.0, false, at(40)));
        assert!(!hand.moved(909.0, 500.0, false, at(2000)));
        assert!(hand.moved(915.0, 500.0, false, at(2010)));
    }
}
