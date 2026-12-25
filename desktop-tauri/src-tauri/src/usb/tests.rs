//! The whole of it with a pretended computer. The ports are real ones from the system with the other end in the test.

use std::io::{Read, Result, Write};
use std::sync::mpsc::{channel, Receiver};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use serialport::{SerialPort, TTYPort};
use tungstenite::Message;

use super::core::{Core, Done, Face, Machine, Times};
use super::port::{Line, Setup, Signals};
use super::posix::Tty;
use super::rules::{unpack, Found, Kind};
use crate::link::Wire;

const A: (&str, &str) = ("chat-a", "0123456789abcdef-a");
const B: (&str, &str) = ("chat-b", "0123456789abcdef-b");

#[derive(Default)]
struct Bench {
    found: Vec<Found>,
    /// What the lines of the last opened port have been
    pins: Vec<(bool, bool)>,
    setups: Vec<Setup>,
    ejected: Vec<String>,
    locked: bool,
}

#[derive(Clone, Default)]
struct Fake(Arc<Mutex<Bench>>);

impl Fake {
    fn bench(&self) -> std::sync::MutexGuard<'_, Bench> {
        self.0.lock().unwrap()
    }

    /// Plugs an ESP32 in and gives the other end of its port.
    fn plug(&self, socket: &str, pid: u16, serial: &str) -> TTYPort {
        let (mut far, near) = TTYPort::pair().unwrap();
        far.set_timeout(Duration::from_secs(3)).unwrap();
        self.bench().found.push(Found { kind: Kind::Serial, socket: socket.into(), place: near.name().unwrap(), vid: 0x303a, pid, serial: serial.into(), ..Found::default() });
        far
    }

    fn pull(&self, socket: &str) {
        self.bench().found.retain(|f| f.socket != socket);
    }
}

impl Machine for Fake {
    fn name(&self) -> String {
        "Test".into()
    }
    fn platform(&self) -> &'static str {
        "linux"
    }
    fn locked(&self) -> bool {
        self.bench().locked
    }
    fn found(&self) -> Vec<Found> {
        self.bench().found.clone()
    }
    fn open(&self, place: &str, how: &Setup) -> Result<Arc<dyn Line>> {
        self.bench().setups.push(*how);
        Ok(Arc::new(Pinned(Tty::open(place, how)?, self.clone())))
    }
    fn eject(&self, drive: &Found) -> std::result::Result<(), String> {
        self.bench().ejected.push(drive.product.clone());
        Ok(())
    }
}

/// A pretended port has no DTR and RTS, so they are written down here.
struct Pinned(Tty, Fake);

impl Pinned {
    fn put(&self, dtr: Option<bool>, rts: Option<bool>) -> Result<()> {
        let mut bench = self.1.bench();
        let (d, r) = bench.pins.last().copied().unwrap_or((true, true));
        bench.pins.push((dtr.unwrap_or(d), rts.unwrap_or(r)));
        Ok(())
    }
}

impl Line for Pinned {
    fn read(&self, got: &mut dyn FnMut(&[u8])) -> Result<()> {
        self.0.read(got)
    }
    fn write(&self, data: &[u8]) -> Result<usize> {
        self.0.write(data)
    }
    fn set(&self, how: &Setup) -> Result<()> {
        self.1.bench().setups.push(*how);
        self.0.set(how)
    }
    fn dtr(&self, on: bool) -> Result<()> {
        self.put(Some(on), None)
    }
    fn rts(&self, on: bool) -> Result<()> {
        self.put(None, Some(on))
    }
    fn both(&self, dtr: bool, rts: bool) -> Result<()> {
        self.put(Some(dtr), Some(rts))
    }
    fn hold(&self, _: bool) -> Result<()> {
        Ok(())
    }
    fn signals(&self) -> Result<Signals> {
        Ok(Signals { cts: true, ..Signals::default() })
    }
    fn purge(&self, rx: bool, tx: bool) -> Result<()> {
        self.0.purge(rx, tx)
    }
    fn drained(&self) -> bool {
        self.0.drained()
    }
}

struct Nobody;
impl Face for Nobody {
    fn changed(&self) {}
}

struct Hub {
    core: Arc<Core>,
    fake: Fake,
    sent: Receiver<Message>,
}

impl Hub {
    fn new(times: Times) -> Hub {
        let fake = Fake::default();
        let core = Core::start(Arc::new(fake.clone()), Box::new(Nobody), times);
        let (wire, sent) = Wire::for_tests();
        core.on(&wire);
        Hub { core, fake, sent }
    }

    fn send(&self, who: (&str, &str), action: &str, payload: Value) -> Receiver<Done> {
        let (say, said) = channel();
        self.core.handle(&json!({ "action": action, "chat": who.0, "grant": who.1, "payload": payload }), Box::new(move |done| drop(say.send(done))));
        said
    }

    fn call(&self, who: (&str, &str), action: &str, payload: Value) -> Done {
        self.send(who, action, payload).recv_timeout(Duration::from_secs(8)).expect(action)
    }

    fn code(&self, who: (&str, &str), action: &str, payload: Value) -> &'static str {
        self.call(who, action, payload).map_or_else(|no| no.0, |_| "ok")
    }

    fn until<T>(&self, what: &str, mut look: impl FnMut() -> Option<T>) -> T {
        let begun = Instant::now();
        loop {
            if let Some(it) = look() {
                return it;
            }
            assert!(begun.elapsed() < Duration::from_secs(6), "never: {what}");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    /// Asks and answers with the device in this socket.
    fn yes(&self, who: (&str, &str), row: usize) -> Value {
        let asked = self.send(who, "ask", json!({ "title": "En samtale", "wish": "ESP32" }));
        let q = self.until("the question", || self.core.view().question.filter(|q| q.rows.len() > row));
        self.core.answer(q.id, Some(q.rows[row].key));
        asked.recv_timeout(Duration::from_secs(3)).unwrap().unwrap()["device"].clone()
    }

    fn open(&self, who: (&str, &str)) -> u32 {
        self.call(who, "open", json!({ "baud": 115200 })).unwrap()["handle"].as_u64().unwrap() as u32
    }

    fn data(&self, handle: u32, bytes: &[u8]) {
        self.core.data(&super::rules::pack(handle, bytes));
    }

    /// The next bytes from a port, and everything that is told on the way.
    fn next(&self) -> Heard {
        match self.sent.recv_timeout(Duration::from_secs(6)).expect("something for the hub") {
            Message::Binary(b) => {
                let (handle, bytes) = unpack(&b).unwrap();
                Heard::Data(handle, bytes.to_vec())
            }
            Message::Text(t) => Heard::Told(serde_json::from_str(&t).unwrap()),
            other => panic!("{other:?}"),
        }
    }

    fn event(&self) -> (String, Value) {
        loop {
            if let Heard::Told(t) = self.next() {
                if t["type"] == "event" {
                    return (t["event"].as_str().unwrap().into(), t["handle"].clone());
                }
            }
        }
    }

    fn hears(&self, handle: u32, wanted: &[u8]) {
        let mut all = Vec::new();
        while all.len() < wanted.len() {
            if let Heard::Data(h, bytes) = self.next() {
                assert_eq!(h, handle);
                all.extend(bytes);
            }
        }
        assert_eq!(all, wanted);
    }
}

#[derive(Debug)]
enum Heard {
    Data(u32, Vec<u8>),
    Told(Value),
}

#[test]
fn nothing_is_told_and_nothing_is_allowed_before_a_yes() {
    let hub = Hub::new(Times::default());
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    for action in ["open", "state", "ls", "read", "write", "rm", "eject", "lines", "reset", "config", "purge", "close"] {
        assert_eq!(hub.code(A, action, json!({})), "denied", "{action}");
    }
    let asked = hub.send(A, "ask", json!({ "title": "Min samtale", "wish": "ESP32 til\u{202e} måleren", "kind": "serial" }));
    let q = hub.until("the question", || hub.core.view().question.filter(|q| !q.rows.is_empty()));
    assert_eq!((q.title.as_str(), q.wish.as_str(), q.rows[0].name.as_str(), q.rows[0].new), ("Min samtale", "ESP32 til måleren", "ESP32", false));
    assert_eq!(hub.code(B, "ask", json!({})), "busy");
    // Something that comes now is new. A drive is nothing for one who asks for a port.
    hub.fake.bench().found.push(Found { kind: Kind::Storage, socket: "1-3".into(), product: "Mine billeder".into(), vid: 1, pid: 1, ..Found::default() });
    let _new = hub.fake.plug("1-2", 0x1001, "BB");
    let q = hub.until("the new one", || hub.core.view().question.filter(|q| q.rows.len() == 2));
    assert!(q.rows[0].new && !q.rows[1].new);
    hub.core.answer(q.id + 1, Some(q.rows[0].key));
    hub.core.answer(q.id, None);
    assert_eq!(asked.recv_timeout(Duration::from_secs(3)).unwrap().unwrap_err().0, "denied");
    // And not right again
    assert_eq!((hub.code(A, "ask", json!({ "wait_s": 1 })), hub.core.view().question), ("denied", None));
    assert!(hub.sent.try_recv().is_err(), "the hub has heard something");
}

#[test]
fn no_answer_is_not_a_no() {
    let hub = Hub::new(Times::default());
    assert_eq!(hub.code(A, "ask", json!({ "wait_s": 1 })), "timeout");
    assert_eq!(hub.code(A, "ask", json!({ "wait_s": 1 })), "timeout");
}

#[test]
fn a_quiet_port_that_the_hub_asks_about_is_in_use() {
    let hub = Hub::new(Times { idle: Duration::from_millis(700), ..Times::default() });
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    for _ in 0..6 {
        std::thread::sleep(Duration::from_millis(300));
        assert_eq!(hub.code(A, "state", json!({})), "ok");
    }
    hub.until("the end of it", || hub.core.view().uses.is_empty().then_some(()));
}

#[test]
fn a_port_goes_both_ways_without_waiting() {
    let hub = Hub::new(Times::default());
    let mut far = hub.fake.plug("1-1", 0x1001, "AA");
    let device = hub.yes(A, 0);
    assert_eq!((device["vid"].as_str(), device["serial"].as_str(), device["kind"].as_str()), (Some("303a"), Some("AA"), Some("serial")));
    let handle = hub.open(A);
    hub.data(handle, b"hello");
    let mut got = [0; 5];
    far.read_exact(&mut got).unwrap();
    assert_eq!(&got, b"hello");
    assert!(matches!(hub.next(), Heard::Told(t) if t == json!({ "type": "written", "handle": handle, "bytes": 5 })));
    far.write_all(b"yes?").unwrap();
    hub.hears(handle, b"yes?");

    // A tool goes back and forth again and again. Nothing on the way may wait for a clock.
    let mut echo = far.try_clone().unwrap();
    std::thread::spawn(move || {
        let mut one = [0; 1];
        while echo.read_exact(&mut one).is_ok() {
            echo.write_all(&one).unwrap();
        }
    });
    let begun = Instant::now();
    for i in 0..300u32 {
        hub.data(handle, &[i as u8]);
        hub.hears(handle, &[i as u8]);
    }
    assert!(begun.elapsed() < Duration::from_millis(1500), "300 times took {:?}", begun.elapsed());

    // The settings stay as they are where nothing is said
    assert_eq!(hub.code(A, "config", json!({ "handle": handle, "baud": 921600 })), "ok");
    assert_eq!(hub.code(A, "config", json!({ "handle": handle, "parity": "E" })), "ok");
    let how = *hub.fake.bench().setups.last().unwrap();
    assert_eq!((how.baud, how.parity), (921_600, serialport::Parity::Even));
    assert_eq!(hub.code(A, "config", json!({ "handle": handle, "parity": "X" })), "args");
    assert_eq!(hub.code(A, "config", json!({ "handle": handle + 1, "baud": 9600 })), "args");
    assert_eq!(hub.call(A, "lines", json!({ "handle": handle, "dtr": false })).unwrap()["cts"], true);
    // A stranger gets nowhere, also with the right number or the right conversation
    assert_eq!(hub.code(B, "lines", json!({ "handle": handle, "dtr": true })), "denied");
    assert_eq!(hub.code((A.0, B.1), "config", json!({ "handle": handle })), "denied");
    // Asked again after a lost line
    assert_eq!(hub.open(A), handle);
    assert_eq!(hub.call(A, "state", json!({})).unwrap()["handle"], handle);
    assert_eq!(hub.code(A, "close", json!({ "handle": handle })), "ok");
    assert_eq!(hub.code(A, "lines", json!({ "handle": handle })), "args");
}

#[test]
fn nothing_old_comes_after_a_purge() {
    let hub = Hub::new(Times::default());
    let mut far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    let handle = hub.open(A);
    for round in 0..200u8 {
        far.write_all(&[0xff; 64]).unwrap();
        // The answer goes the same way as the data, so what lies after it is what came after the purge
        let (say, said) = channel();
        hub.core.handle(&json!({ "action": "purge", "chat": A.0, "grant": A.1, "payload": { "handle": handle, "rx": true } }), Box::new(move |done| drop(say.send(done))));
        said.recv_timeout(Duration::from_secs(3)).unwrap().unwrap();
        while hub.sent.try_recv().is_ok() {}
        far.write_all(&[round]).unwrap();
        hub.hears(handle, &[round]);
    }
}

#[test]
fn an_esp32_that_starts_again_keeps_its_yes_and_its_number() {
    let hub = Hub::new(Times::default());
    let far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    let handle = hub.open(A);
    hub.call(A, "config", json!({ "baud": 460800 })).unwrap();
    hub.call(A, "lines", json!({ "dtr": false, "rts": false })).unwrap();
    // Gone, and back with another number and another port
    hub.fake.pull("1-1");
    drop(far);
    assert_eq!(hub.event(), ("gone".into(), json!(handle)));
    assert_eq!(hub.call(A, "state", json!({})).unwrap()["present"], false);
    // What is sent now is lost, but it is told, so the hub does not wait
    hub.data(handle, b"lost");
    assert!(matches!(hub.next(), Heard::Told(t) if t["type"] == "written" && t["bytes"] == 4));
    let mut far = hub.fake.plug("1-1", 0x0009, "");
    assert_eq!(hub.event(), ("back".into(), json!(handle)));
    assert_eq!(hub.fake.bench().setups.last().unwrap().baud, 460_800);
    assert_eq!(hub.fake.bench().pins.last(), Some(&(false, false)));
    far.write_all(b"boot:0x3").unwrap();
    hub.hears(handle, b"boot:0x3");
    let state = hub.call(A, "state", json!({})).unwrap();
    assert_eq!((state["present"].as_bool(), state["device"]["pid"].as_str(), state["handle"].as_u64()), (Some(true), Some("0009"), Some(handle.into())));
}

#[test]
fn a_reset_survives_that_the_device_leaves() {
    let hub = Hub::new(Times::default());
    let far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    let handle = hub.open(A);
    assert_eq!(hub.code(A, "reset", json!({ "handle": handle, "mode": "boot" })), "ok");
    assert_eq!(hub.fake.bench().pins.last(), Some(&(false, false)));
    assert_eq!(hub.code(A, "reset", json!({ "mode": "sideways" })), "args");
    hub.fake.pull("1-1");
    drop(far);
    assert_eq!(hub.event().0, "gone");
    let reset = hub.send(A, "reset", json!({ "handle": handle, "mode": "run" }));
    std::thread::sleep(Duration::from_millis(400));
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    assert!(reset.recv_timeout(Duration::from_secs(4)).unwrap().is_ok());
    assert_eq!(hub.event().0, "back");
}

#[test]
fn stop_ends_it_at_once() {
    let hub = Hub::new(Times { refused: Duration::from_millis(700), ..Times::default() });
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    let _two = hub.fake.plug("1-2", 0x1001, "BB");
    hub.yes(A, 0);
    let handle = hub.open(A);
    // The device can hardly take this, and the stop does not wait for it
    for _ in 0..16 {
        hub.data(handle, &[7; 16 * 1024]);
    }
    // Another conversation can have another device, but not the same
    let asked = hub.send(B, "ask", json!({}));
    let q = hub.until("the question", || hub.core.view().question.filter(|q| q.rows.len() == 2));
    let taken = q.rows.iter().find(|r| r.taken).unwrap().key;
    hub.core.answer(q.id, Some(taken));
    assert_eq!(asked.recv_timeout(Duration::from_secs(3)).unwrap().unwrap_err().0, "busy");
    hub.yes(B, if q.rows[0].taken { 1 } else { 0 });
    assert_eq!(hub.core.view().uses.len(), 2);

    let begun = Instant::now();
    hub.core.stop();
    assert!(begun.elapsed() < Duration::from_millis(600), "{:?}", begun.elapsed());
    assert_eq!((hub.event().0, hub.event().0), ("stopped".into(), "stopped".into()));
    assert_eq!((hub.code(A, "state", json!({})), hub.code(A, "ask", json!({}))), ("denied", "denied"));
    std::thread::sleep(Duration::from_millis(750));
    hub.yes(A, 0);
    // When the agent itself is done it may ask again
    assert_eq!(hub.code(A, "stop", json!({})), "ok");
    assert_eq!(hub.code(A, "state", json!({})), "denied");
    hub.yes(A, 0);
}

#[test]
fn a_yes_runs_out() {
    let short = Duration::from_millis(500);
    let hub = Hub::new(Times { idle: short, ..Times::default() });
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    assert_eq!(hub.event().0, "stopped");

    let hub = Hub::new(Times { absent: short, ..Times::default() });
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    hub.fake.pull("1-1");
    assert_eq!((hub.event().0, hub.event().0), ("gone".into(), "stopped".into()));

    let hub = Hub::new(Times { down: short, ..Times::default() });
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    hub.yes(A, 0);
    let handle = hub.open(A);
    // Short enough to be forgiven
    hub.core.lost();
    let (wire, _sent) = Wire::for_tests();
    hub.core.on(&wire);
    std::thread::sleep(short * 2);
    assert_eq!(hub.call(A, "state", json!({})).unwrap()["handle"], handle);
    hub.core.lost();
    hub.until("the end", || hub.core.view().uses.is_empty().then_some(()));
    // The hub is told when it is there again
    let (wire, sent) = Wire::for_tests();
    hub.core.on(&wire);
    assert!(sent.recv_timeout(Duration::from_secs(3)).unwrap().to_text().unwrap().contains("stopped"));
}

#[test]
fn a_question_ends_with_the_line() {
    let hub = Hub::new(Times::default());
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    let asked = hub.send(A, "ask", json!({}));
    let q = hub.until("the question", || hub.core.view().question.filter(|q| !q.rows.is_empty()));
    hub.core.lost();
    hub.core.answer(q.id, Some(q.rows[0].key));
    assert_eq!(asked.recv_timeout(Duration::from_secs(3)).unwrap().unwrap_err().0, "denied");
    assert_eq!(hub.core.view(), Default::default());
    hub.fake.bench().locked = true;
    assert_eq!(hub.code(A, "ask", json!({})), "locked");
}

#[test]
fn a_drive_gives_its_files_and_nothing_else() {
    let hub = Hub::new(Times::default());
    let dir = std::env::temp_dir().join(format!("aihub-usb-core-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("a.txt"), "hi").unwrap();
    hub.fake.bench().found.push(Found { kind: Kind::Storage, socket: "1-1".into(), place: dir.to_str().unwrap().into(), product: "MIT DREV".into(), vid: 0x781, pid: 0x5581, serial: "S1".into(), size: 32_000_000_000, ..Found::default() });
    let device = hub.yes(A, 0);
    assert_eq!((device["name"].as_str(), device["kind"].as_str()), (Some("MIT DREV"), Some("storage")));
    assert_eq!(hub.call(A, "ls", json!({ "path": "" })).unwrap()["items"][0]["name"], "a.txt");
    assert_eq!((hub.code(A, "ls", json!({ "path": "../" })), hub.code(A, "open", json!({})), hub.code(B, "ls", json!({}))), ("args", "args", "denied"));
    assert_eq!(hub.code(A, "eject", json!({})), "ok");
    assert_eq!(hub.fake.bench().ejected, ["MIT DREV"]);
    // Another drive in the same socket is not the one that was said yes to
    hub.fake.bench().found[0].serial = "S2".into();
    assert_eq!(hub.event().0, "gone");
    assert_eq!(hub.code(A, "ls", json!({ "path": "" })), "gone");
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_yes_does_not_go_over_to_another_drive_by_way_of_one_only_seen() {
    let hub = Hub::new(Times::default());
    let dir = std::env::temp_dir().join(format!("aihub-usb-swap-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let a = Found { kind: Kind::Storage, socket: "1-1".into(), place: dir.to_str().unwrap().into(), vid: 0x781, pid: 0x5581, serial: "S1".into(), volume: "AAAA".into(), size: 32, ..Found::default() };
    let seen = |serial: &str| Found { kind: Kind::Other, place: String::new(), serial: serial.into(), ..a.clone() };
    hub.fake.bench().found.push(a.clone());
    hub.yes(A, 0);
    hub.fake.bench().found = vec![seen("S1")];
    assert_eq!(hub.event().0, "gone");
    for next in [vec![], vec![seen("S2")], vec![Found { serial: "S2".into(), ..a.clone() }]] {
        hub.fake.bench().found = next;
        std::thread::sleep(Duration::from_millis(700));
        assert_eq!(hub.code(A, "ls", json!({ "path": "" })), "gone");
    }
    // The same reader with another card ends it, also if nothing has looked yet
    hub.fake.bench().found = vec![a.clone()];
    assert_eq!(hub.event().0, "back");
    hub.fake.bench().found[0].volume = "BBBB".into();
    assert!(["gone", "denied"].contains(&hub.code(A, "ls", json!({ "path": "" }))));
    assert_eq!(hub.event().0, "stopped");
    assert_eq!(hub.code(A, "ls", json!({ "path": "" })), "denied");
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_stop_right_after_a_question_takes_it_back() {
    let hub = Hub::new(Times::default());
    let _far = hub.fake.plug("1-1", 0x1001, "AA");
    let asked = hub.send(A, "ask", json!({ "title": "En samtale" }));
    hub.call(A, "stop", json!({})).unwrap();
    assert_eq!(asked.recv_timeout(Duration::from_secs(3)).unwrap().unwrap_err().0, "denied");
    assert!(hub.core.view().question.is_none() && hub.core.view().uses.is_empty());
}
