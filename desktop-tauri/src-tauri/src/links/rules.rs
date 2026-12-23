//! Where a link goes and what a downloaded file is called. Nothing here touches the app or the disk.

use std::path::{Path, PathBuf};

use tauri::Url;

#[derive(Debug, PartialEq)]
pub enum Goal {
    /// The user's own browser.
    Browser,
    /// A window in the app, which shares the login with the page.
    Window,
    Nowhere,
}

/// `page` is what the window shows now, which may be another hub than the saved one.
pub fn goal(link: &Url, page: Option<&Url>, own_host: &str) -> Goal {
    match link.scheme() {
        "mailto" => Goal::Browser,
        "http" | "https" if link.host_str() == Some(own_host) => Goal::Nowhere,
        "http" | "https" if page.is_some_and(|p| p.origin() == link.origin()) => Goal::Window,
        "http" | "https" => Goal::Browser,
        _ => Goal::Nowhere,
    }
}

/// A name that is safe on both systems. It can never point outside the folder or hide what kind of file it is.
pub fn clean(name: &str) -> String {
    const LONGEST: usize = 180;
    let safe: String = name
        .chars()
        // Invisible marks that can turn the text around, so "exe" looks like something else.
        .filter(|c| !matches!(c, '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{2069}' | '\u{feff}'))
        .map(|c| if c.is_control() || "/\\:*?\"<>|".contains(c) { '_' } else { c })
        .collect();
    // Windows drops dots and spaces at the end, and a dot in front hides the file on macOS.
    let safe = safe.trim_start_matches(['.', ' ']).trim_end_matches(['.', ' ']);
    if safe.is_empty() {
        return "fil".into();
    }
    let (stem, mut end) = split(safe);
    if end.len() > 20 {
        end = "";
    }
    let stem = if end.is_empty() { safe } else { stem };
    let mut cut = stem.len().min(LONGEST);
    while !stem.is_char_boundary(cut) {
        cut -= 1;
    }
    let first = safe.split('.').next().unwrap_or_default().trim_end().to_ascii_uppercase();
    let device = matches!(first.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || (first.len() == 4 && (first.starts_with("COM") || first.starts_with("LPT")) && first.ends_with(|c: char| c.is_ascii_digit()));
    format!("{}{}{end}", if device { "_" } else { "" }, stem[..cut].trim_end_matches(['.', ' ']))
}

/// The first name that is not taken: `name.ext`, `name (1).ext`, `name (2).ext` …
pub fn free(dir: &Path, name: &str, taken: impl Fn(&Path) -> bool) -> PathBuf {
    let name = unnumbered(name).filter(|n| taken(&dir.join(n))).unwrap_or_else(|| name.into());
    let (stem, end) = split(&name);
    let mut path = dir.join(&name);
    let mut n = 0;
    while taken(&path) {
        n += 1;
        path = dir.join(format!("{stem} ({n}){end}"));
    }
    path
}

/// The webview on macOS has already put a number before the first dot when the name was taken: `App-1 (1).0.dmg`.
fn unnumbered(name: &str) -> Option<String> {
    let (start, rest) = name.split_at(name.find('.').unwrap_or(name.len()));
    let (stem, number) = start.strip_suffix(')')?.rsplit_once(" (")?;
    (!number.is_empty() && number.bytes().all(|b| b.is_ascii_digit())).then(|| format!("{stem}{rest}"))
}

/// Splits before the ending, dot included. `.tar.gz` is one ending.
fn split(name: &str) -> (&str, &str) {
    let Some(mut at) = name.rfind('.').filter(|at| *at > 0) else {
        return (name, "");
    };
    if name[..at].ends_with(".tar") {
        at -= 4;
    }
    name.split_at(at)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn links_go_to_the_right_place() {
        let to = |link: &str, page: &str| goal(&Url::parse(link).unwrap(), Url::parse(page).ok().as_ref(), "app.invalid");
        let hub = "http://hub.example:8560/?samtale=1";
        for (link, want) in [
            ("https://github.com/a/b/releases/download/v1/App.dmg", Goal::Browser),
            ("mailto:navn@example.com", Goal::Browser),
            ("http://hub.example:8560/api/chats/1/export", Goal::Window),
            ("http://hub.example:9000/", Goal::Browser),
            ("https://hub.example:8560/", Goal::Browser),
            ("https://app.invalid/restart", Goal::Nowhere),
            ("file:///etc/passwd", Goal::Nowhere),
            ("ms-settings:", Goal::Nowhere),
            ("javascript:alert(1)", Goal::Nowhere),
            ("blob:http://hub.example:8560/1", Goal::Nowhere),
            ("about:blank", Goal::Nowhere),
        ] {
            assert_eq!(to(link, hub), want, "{link}");
        }
        // The usual port may be written or left out. Without a known page nothing is ours.
        assert_eq!(to("https://hub.example:443/x", "https://hub.example/"), Goal::Window);
        assert_eq!(to("https://hub.example/x", ""), Goal::Browser);
    }

    #[test]
    fn names_are_safe() {
        for (from, want) in [
            ("Årsrapport 2.pdf", "Årsrapport 2.pdf"),
            ("../../.zshrc", "_.._.zshrc"),
            (".zshrc", "zshrc"),
            ("C:\\a\\b.txt", "C__a_b.txt"),
            ("a\nb?.txt", "a_b_.txt"),
            ("billede\u{202e}gnp.exe", "billedegnp.exe"),
            ("navn. . ", "navn"),
            ("...", "fil"),
            ("", "fil"),
            ("con.txt", "_con.txt"),
            ("COM1", "_COM1"),
            ("company.txt", "company.txt"),
        ] {
            assert_eq!(clean(from), want, "{from:?}");
        }
        let long = clean(&format!("{}.tar.gz", "ø".repeat(400)));
        assert!(long.len() < 200 && long.ends_with("ø.tar.gz"));
        assert!(clean(&format!("a.{}", "b".repeat(400))).len() < 200);
    }

    #[test]
    fn nothing_is_overwritten() {
        let dir = Path::new("/d");
        let pick = |name: &str, have: &[&str]| {
            let path = free(dir, name, |p| have.iter().any(|h| dir.join(h) == p));
            path.file_name().unwrap().to_str().unwrap().to_string()
        };
        assert_eq!(pick("a.pdf", &[]), "a.pdf");
        assert_eq!(pick("a.pdf", &["a.pdf", "a (1).pdf"]), "a (2).pdf");
        assert_eq!(pick("a.tar.gz", &["a.tar.gz"]), "a (1).tar.gz");
        assert_eq!(pick("fil", &["fil"]), "fil (1)");
        // Numbered by the webview
        assert_eq!(pick("App-1 (1).0.dmg", &["App-1.0.dmg"]), "App-1.0 (1).dmg");
        assert_eq!(pick("fil (1)", &["fil"]), "fil (1)");
        // Its real name
        assert_eq!(pick("a (1).pdf", &[]), "a (1).pdf");
        assert_eq!(pick("a (b).pdf", &["a.pdf"]), "a (b).pdf");
    }
}
