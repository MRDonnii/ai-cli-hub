//! A line to the hub that comes back by itself. `control` and `usb` each have their own, with the login of the window.
//!
//! One thread does it all. It sleeps until there is something to read or to send, so nothing waits for a fixed pause:
//! a tool that talks with a device goes back and forth a thousand times.

use std::io::ErrorKind;
use std::net::{TcpStream, ToSocketAddrs, UdpSocket};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::Value;
use tungstenite::client::IntoClientRequest;
use tungstenite::handshake::client::{ClientHandshake, Request};
use tungstenite::http::header::{COOKIE, LOCATION, USER_AGENT};
use tungstenite::http::{HeaderValue, Uri};
use tungstenite::stream::MaybeTlsStream;
use tungstenite::{HandshakeError, Message, WebSocket};

type Socket = WebSocket<MaybeTlsStream<TcpStream>>;

const SLOW: Duration = Duration::from_secs(15);
/// How often the rest is looked after when nothing happens
const BEAT: Duration = Duration::from_millis(40);
const PING: Duration = Duration::from_secs(20);
const SILENT: Duration = Duration::from_secs(65);

/// Our end of the line.
pub trait Peer {
    /// Where on the hub it goes
    const PATH: &'static str;
    /// The first message
    fn hello(&self) -> Value;
    /// The hub has said yes
    fn on(&self, _wire: &Wire) {}
    fn text(&self, msg: Value, wire: &Wire);
    fn data(&self, _bytes: &[u8]) {}
    /// Called often
    fn tick(&self, wire: &Wire);
    /// The line is gone, or it never came
    fn lost(&self);
}

/// What is on its way to the hub. Can be used from any thread, and everything arrives in the order it was sent.
#[derive(Clone)]
pub struct Wire(Arc<Sending>);

struct Sending {
    queue: Sender<Message>,
    /// Bytes that have not left yet
    waiting: AtomicUsize,
    /// The line has been told that there is something
    called: AtomicBool,
    bell: Option<UdpSocket>,
}

impl Wire {
    fn new(bell: Option<UdpSocket>) -> (Wire, Receiver<Message>) {
        let (queue, sent) = channel();
        (Wire(Arc::new(Sending { queue, waiting: AtomicUsize::new(0), called: AtomicBool::new(false), bell })), sent)
    }

    #[cfg(all(test, unix))]
    pub fn for_tests() -> (Wire, Receiver<Message>) {
        Wire::new(None)
    }

    pub fn text(&self, msg: &Value) {
        self.send(Message::text(msg.to_string()));
    }

    pub fn data(&self, bytes: Vec<u8>) {
        self.send(Message::binary(bytes));
    }

    /// How much waits to be sent. The one who has a lot to send looks here first.
    pub fn waiting(&self) -> usize {
        self.0.waiting.load(Ordering::Relaxed)
    }

    fn send(&self, msg: Message) {
        self.0.waiting.fetch_add(msg.len(), Ordering::Relaxed);
        // Nobody listens when the line is gone, and then it is of no use
        if self.0.queue.send(msg).is_ok() && !self.0.called.swap(true, Ordering::AcqRel) {
            if let Some(bell) = &self.0.bell {
                let _ = bell.send(&[1]);
            }
        }
    }
}

/// Runs for as long as the app. `hub` gives the address, or nothing while it is turned off or no hub is chosen.
/// `login` gives the cookies the window has there, and none when it needs none. `told` hears whether there is a line.
pub fn keep<P: Peer>(peer: &P, hub: impl Fn() -> Option<String>, login: impl Fn(&str) -> String, told: impl Fn(Line)) {
    let mut pause = 1;
    loop {
        let Some(now) = hub() else {
            told(Line::Off);
            std::thread::sleep(Duration::from_millis(500));
            pause = 1;
            continue;
        };
        let begun = Instant::now();
        let why = match connect(&now, P::PATH, &login) {
            Ok(mut socket) => {
                let why = talk(&mut socket, peer, || told(Line::On), || hub().is_some_and(|h| h == now));
                let _ = wait_for_it(socket.get_ref(), true);
                let _ = socket.close(None);
                why
            }
            Err(why) => why,
        };
        // Also when the connection never came: nothing may be left from before
        peer.lost();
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

fn socket_url(url: &str, path: &str) -> Option<String> {
    let url = url.trim_end_matches('/');
    let (kind, rest) = url.split_once("://")?;
    Some(format!("{}://{rest}{path}", match kind {
        "https" => "wss",
        "http" => "ws",
        _ => return None,
    }))
}

fn redirect_login_url(wss_url: &str) -> String {
    if let Some(rest) = wss_url.strip_prefix("wss://") {
        format!("https://{rest}")
    } else {
        wss_url.to_string()
    }
}

fn connect(hub: &str, path: &str, login: &impl Fn(&str) -> String) -> Result<Socket, Line> {
    let first = socket_url(hub, path).ok_or(Line::Lost)?;
    let first_cookie = login(hub);
    match open(&first, &first_cookie) {
        Err(Refused::Moved(to)) => {
            // Often from http to https. Never to another machine, because the login goes along.
            let host = |u: &str| u.parse::<Uri>().ok().and_then(|u| u.host().map(str::to_lowercase));
            let to = to.replacen("https://", "wss://", 1);
            if !to.starts_with("wss://") || host(&to) != host(&first) {
                return Err(Line::Refused);
            }
            let https_url = redirect_login_url(&to);
            let https_cookie = login(&https_url);
            let cookie = if https_cookie.is_empty() { &first_cookie } else { &https_cookie };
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
        Ok((socket, _)) => Ok(socket),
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

fn plain(stream: &MaybeTlsStream<TcpStream>) -> std::io::Result<&TcpStream> {
    match stream {
        MaybeTlsStream::Plain(s) => Ok(s),
        #[cfg(any(windows, target_os = "macos"))]
        MaybeTlsStream::NativeTls(s) => Ok(s.get_ref()),
        _ => Err(ErrorKind::Unsupported.into()),
    }
}

/// Everything is sent in full before the next thing happens, but a read only takes what is already there.
fn wait_for_it(stream: &MaybeTlsStream<TcpStream>, wait: bool) -> std::io::Result<()> {
    plain(stream)?.set_nonblocking(!wait)
}

/// Two ends on this computer. A letter in one of them wakes the thread that waits at the other.
fn bell() -> std::io::Result<(UdpSocket, UdpSocket)> {
    let (ring, hear) = (UdpSocket::bind(("127.0.0.1", 0))?, UdpSocket::bind(("127.0.0.1", 0))?);
    ring.connect(hear.local_addr()?)?;
    hear.connect(ring.local_addr()?)?;
    ring.set_nonblocking(true)?;
    hear.set_nonblocking(true)?;
    Ok((ring, hear))
}

/// Until there is something to read, the bell rings or the time is up.
#[cfg(unix)]
fn sleep_until(stream: &TcpStream, bell: &UdpSocket, wait: Duration) {
    use std::os::fd::AsRawFd;
    let mut both = [stream.as_raw_fd(), bell.as_raw_fd()].map(|fd| libc::pollfd { fd, events: libc::POLLIN, revents: 0 });
    // SAFETY: a list of two that lives through the call.
    if unsafe { libc::poll(both.as_mut_ptr(), 2, wait.as_millis() as i32) } < 0 {
        std::thread::sleep(Duration::from_millis(1));
    }
}

#[cfg(windows)]
fn sleep_until(stream: &TcpStream, bell: &UdpSocket, wait: Duration) {
    use std::os::windows::io::AsRawSocket;
    use windows::Win32::Networking::WinSock::{WSAPoll, POLLRDNORM, SOCKET, WSAPOLLFD};
    let mut both = [stream.as_raw_socket(), bell.as_raw_socket()].map(|s| WSAPOLLFD { fd: SOCKET(s as usize), events: POLLRDNORM, revents: Default::default() });
    // SAFETY: a list of two that lives through the call.
    if unsafe { WSAPoll(both.as_mut_ptr(), 2, wait.as_millis() as i32) } < 0 {
        std::thread::sleep(Duration::from_millis(1));
    }
}

/// Until the connection is lost or `wanted` says no.
fn talk<P: Peer>(socket: &mut Socket, peer: &P, on: impl Fn(), wanted: impl Fn() -> bool) -> Line {
    if socket.send(Message::text(peer.hello().to_string())).is_err() {
        return Line::Lost;
    }
    let Ok((ring, hear)) = bell() else {
        return Line::Lost;
    };
    let (wire, sent) = Wire::new(Some(ring));
    let (mut heard, mut pinged, mut checked, mut ticked) = (Instant::now(), Instant::now(), Instant::now(), None::<Instant>);
    loop {
        // Everything that has come. The answers get away in between, also when there is a lot.
        loop {
            if wait_for_it(socket.get_ref(), false).is_err() {
                return Line::Lost;
            }
            let got = socket.read();
            if wait_for_it(socket.get_ref(), true).is_err() {
                return Line::Lost;
            }
            match got {
                Ok(Message::Text(text)) => {
                    heard = Instant::now();
                    if let Ok(msg) = serde_json::from_str::<Value>(&text) {
                        if msg["type"] == "registered" {
                            peer.on(&wire);
                            on();
                        } else {
                            peer.text(msg, &wire);
                        }
                    }
                }
                Ok(Message::Binary(bytes)) => {
                    heard = Instant::now();
                    peer.data(&bytes);
                }
                Ok(Message::Close(why)) => return if why.is_some_and(|w| matches!(u16::from(w.code), 4401 | 4403)) { Line::Refused } else { Line::Lost },
                Ok(_) => heard = Instant::now(),
                Err(tungstenite::Error::Io(e)) if e.kind() == ErrorKind::Interrupted => {}
                Err(tungstenite::Error::Io(e)) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => break,
                Err(_) => return Line::Lost,
            }
            if !flush(socket, &wire, &sent) {
                return Line::Lost;
            }
        }
        if ticked.is_none_or(|t| t.elapsed() >= BEAT) {
            ticked = Some(Instant::now());
            peer.tick(&wire);
        }
        if !flush(socket, &wire, &sent) {
            return Line::Lost;
        }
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
        let Ok(stream) = plain(socket.get_ref()) else {
            return Line::Lost;
        };
        sleep_until(stream, &hear, BEAT);
        while hear.recv(&mut [0; 8]).is_ok() {}
    }
}

fn flush(socket: &mut Socket, wire: &Wire, sent: &Receiver<Message>) -> bool {
    // First, so that what comes after the last look rings again
    wire.0.called.store(false, Ordering::Release);
    let mut some = false;
    while let Ok(msg) = sent.try_recv() {
        wire.0.waiting.fetch_sub(msg.len(), Ordering::Relaxed);
        some = true;
        if socket.write(msg).is_err() {
            return false;
        }
    }
    !some || socket.flush().is_ok()
}

#[cfg(test)]
mod tests {
    use super::{redirect_login_url, socket_url};

    #[test]
    fn the_line_goes_to_the_chosen_hub() {
        assert_eq!(socket_url("https://hub.example.com/", "/ws/companion").as_deref(), Some("wss://hub.example.com/ws/companion"));
        assert_eq!(socket_url("http://hub.example.com:8560", "/ws/usb").as_deref(), Some("ws://hub.example.com:8560/ws/usb"));
        assert_eq!(socket_url("file:///x", "/ws/usb"), None);
        assert_eq!(redirect_login_url("wss://hub.example.com/ws/companion"), "https://hub.example.com/ws/companion");
    }
}
