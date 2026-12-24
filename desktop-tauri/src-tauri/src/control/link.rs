//! The line to the hub: `/ws/companion`. It is only there while the user has allowed agents to ask for this
//! computer, it comes back by itself, and when it is lost whatever was going on ends.

use std::io::ErrorKind;
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::mpsc::{channel, Receiver};
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tungstenite::client::IntoClientRequest;
use tungstenite::handshake::client::{ClientHandshake, Request};
use tungstenite::http::header::{COOKIE, LOCATION, USER_AGENT};
use tungstenite::http::{HeaderValue, Uri};
use tungstenite::stream::MaybeTlsStream;
use tungstenite::{HandshakeError, Message, WebSocket};

use super::core::Core;

type Socket = WebSocket<MaybeTlsStream<TcpStream>>;

const SLOW: Duration = Duration::from_secs(15);
/// How long a command can wait before it is sent, and thereby how often the rest is looked after
const BEAT: Duration = Duration::from_millis(40);
const PING: Duration = Duration::from_secs(20);
const SILENT: Duration = Duration::from_secs(65);

/// Runs for as long as the app. `hub` gives the address, or nothing while it is turned off or no hub is chosen.
/// `login` gives the cookies the window has there, and none when it needs none. `told` hears whether there is a line.
pub fn keep(core: &Arc<Core>, hub: impl Fn() -> Option<String>, login: impl Fn(&str) -> String, told: impl Fn(Line)) {
    let mut pause = 1;
    loop {
        let Some(now) = hub() else {
            told(Line::Off);
            std::thread::sleep(Duration::from_millis(500));
            pause = 1;
            continue;
        };
        let begun = Instant::now();
        let why = match connect(&now, &login(&now)) {
            Ok(mut socket) => {
                let why = talk(&mut socket, core, || told(Line::On), || hub().is_some_and(|h| h == now));
                let _ = socket.close(None);
                why
            }
            Err(why) => why,
        };
        // Also when the connection never came: nothing may be left from before
        core.end();
        told(why);
        if begun.elapsed() > Duration::from_secs(60) {
            pause = 1;
        }
        // Short naps, so it comes at once when it is turned on again
        let until = Instant::now() + Duration::from_secs(pause);
        while Instant::now() < until && hub().is_some_and(|h| h == now) {
            std::thread::sleep(Duration::from_millis(300));
        }
        pause = (pause * 2).min(30);
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Line {
    Off,
    On,
    /// Not logged in, or not as the owner
    Refused,
    /// No answer. An older hub also ends here.
    Lost,
}

fn socket_url(url: &str) -> Option<String> {
    let url = url.trim_end_matches('/');
    let (kind, rest) = url.split_once("://")?;
    Some(format!("{}://{rest}/ws/companion", match kind {
        "https" => "wss",
        "http" => "ws",
        _ => return None,
    }))
}

fn connect(hub: &str, cookie: &str) -> Result<Socket, Line> {
    let first = socket_url(hub).ok_or(Line::Lost)?;
    match open(&first, cookie) {
        Err(Refused::Moved(to)) => {
            // Often from http to https. Never to another machine, because the login goes along.
            let host = |u: &str| u.parse::<Uri>().ok().and_then(|u| u.host().map(str::to_lowercase));
            let to = to.replacen("https://", "wss://", 1);
            if !to.starts_with("wss://") || host(&to) != host(&first) {
                return Err(Line::Refused);
            }
            open(&to, cookie).map_err(Refused::line)
        }
        other => other.map_err(Refused::line),
    }
}

enum Refused {
    Moved(String),
    Line(Line),
}

impl Refused {
    fn line(self) -> Line {
        match self {
            Refused::Moved(_) => Line::Refused,
            Refused::Line(line) => line,
        }
    }
}

fn open(url: &str, cookie: &str) -> Result<Socket, Refused> {
    let lost = || Refused::Line(Line::Lost);
    let mut request = url.into_client_request().map_err(|_| lost())?;
    if let Ok(cookie) = HeaderValue::from_str(cookie) {
        if !cookie.is_empty() {
            request.headers_mut().insert(COOKIE, cookie);
        }
    }
    request.headers_mut().insert(USER_AGENT, HeaderValue::from_static("AI-CLI-Hub-Desktop"));
    let host = request.uri().host().ok_or_else(lost)?.trim_matches(['[', ']']).to_string();
    let port = request.uri().port_u16().unwrap_or(if url.starts_with("wss") { 443 } else { 80 });
    let stream = (host.as_str(), port).to_socket_addrs().map_err(|_| lost())?
        .find_map(|at| TcpStream::connect_timeout(&at, Duration::from_secs(6)).ok()).ok_or_else(lost)?;
    let _ = stream.set_nodelay(true);
    let _ = stream.set_read_timeout(Some(SLOW));
    let _ = stream.set_write_timeout(Some(SLOW));
    match shake(request, stream) {
        Ok((socket, _)) => {
            beat(socket.get_ref()).map_err(|_| lost())?;
            Ok(socket)
        }
        Err(HandshakeError::Failure(tungstenite::Error::Http(answer))) => Err(match answer.status().as_u16() {
            301 | 302 | 307 | 308 => match answer.headers().get(LOCATION).and_then(|l| l.to_str().ok()) {
                Some(to) => Refused::Moved(to.into()),
                None => lost(),
            },
            // Closed before it began is how the hub says that the login is missing
            401 | 403 => Refused::Line(Line::Refused),
            _ => lost(),
        }),
        Err(_) => Err(lost()),
    }
}

type Shaken = Result<(Socket, tungstenite::handshake::client::Response), HandshakeError<ClientHandshake<MaybeTlsStream<TcpStream>>>>;

#[cfg(any(windows, target_os = "macos"))]
fn shake(request: Request, stream: TcpStream) -> Shaken {
    tungstenite::client_tls_with_config(request, stream, None, None)
}

/// Only for trying the rest out. The app is not made for other systems.
#[cfg(not(any(windows, target_os = "macos")))]
fn shake(request: Request, stream: TcpStream) -> Shaken {
    tungstenite::client(request, MaybeTlsStream::Plain(stream))
}

/// From here on a read only waits a moment, so that answers and the state get away at once. It has to be set on the
/// connection itself: Windows keeps the time per handle, and a copy of it would leave the long wait in place.
fn beat(stream: &MaybeTlsStream<TcpStream>) -> std::io::Result<()> {
    match stream {
        MaybeTlsStream::Plain(s) => s.set_read_timeout(Some(BEAT)),
        #[cfg(any(windows, target_os = "macos"))]
        MaybeTlsStream::NativeTls(s) => s.get_ref().set_read_timeout(Some(BEAT)),
        _ => Err(ErrorKind::Unsupported.into()),
    }
}

/// Until the connection is lost or `wanted` says no.
fn talk(socket: &mut Socket, core: &Arc<Core>, on: impl Fn(), wanted: impl Fn() -> bool) -> Line {
    let machine = core.machine();
    let hello = json!({ "type": "hello", "proto": 2, "hostname": machine.name(), "platform": machine.platform(), "version": env!("CARGO_PKG_VERSION"), "control_enabled": true });
    if socket.send(Message::text(hello.to_string())).is_err() {
        return Line::Lost;
    }
    let (send, answers) = channel::<String>();
    let mut told = None;
    let (mut heard, mut pinged, mut checked) = (Instant::now(), Instant::now(), Instant::now());
    loop {
        match socket.read() {
            Ok(Message::Text(text)) => {
                heard = Instant::now();
                let Ok(msg) = serde_json::from_str::<Value>(&text) else {
                    continue;
                };
                match msg["type"].as_str() {
                    Some("registered") => on(),
                    Some("command") => {
                        let (core, send) = (core.clone(), send.clone());
                        std::thread::spawn(move || {
                            let mut answer = core.handle(&msg);
                            answer["type"] = json!("response");
                            answer["req_id"] = msg["req_id"].clone();
                            // Nobody listens when the connection is gone, and then it is of no use
                            let _ = send.send(answer.to_string());
                        });
                    }
                    _ => {}
                }
            }
            Ok(Message::Close(why)) => return if why.is_some_and(|w| matches!(u16::from(w.code), 4401 | 4403)) { Line::Refused } else { Line::Lost },
            Ok(_) => heard = Instant::now(),
            Err(tungstenite::Error::Io(e)) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted) => {}
            Err(_) => return Line::Lost,
        }
        core.tick();
        let view = core.view();
        let status = json!({ "type": "status", "state": view.state.word(), "chat": view.chat, "since": view.since }).to_string();
        if !flush(socket, &answers) || (told.as_ref() != Some(&status) && socket.send(Message::text(status.clone())).is_err()) {
            return Line::Lost;
        }
        told = Some(status);
        if pinged.elapsed() > PING {
            pinged = Instant::now();
            if socket.send(Message::Ping(Vec::new().into())).is_err() {
                return Line::Lost;
            }
        }
        if heard.elapsed() > SILENT {
            return Line::Lost;
        }
        if checked.elapsed() > Duration::from_millis(400) {
            checked = Instant::now();
            if !wanted() {
                return Line::Off;
            }
        }
    }
}

fn flush(socket: &mut Socket, answers: &Receiver<String>) -> bool {
    while let Ok(answer) = answers.try_recv() {
        if socket.send(Message::text(answer)).is_err() {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::socket_url;

    #[test]
    fn the_line_goes_to_the_chosen_hub() {
        assert_eq!(socket_url("https://hub.example.com/").as_deref(), Some("wss://hub.example.com/ws/companion"));
        assert_eq!(socket_url("http://hub.example.com:8560").as_deref(), Some("ws://hub.example.com:8560/ws/companion"));
        assert_eq!(socket_url("file:///x"), None);
    }
}
