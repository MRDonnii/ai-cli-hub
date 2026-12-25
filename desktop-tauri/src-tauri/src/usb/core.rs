//! Who may use what is plugged in, and for how long. The hub also keeps an eye on this, but the last word is here:
//! a conversation gets one device, after a yes given on this computer, and the hub hears nothing about the others.

use std::collections::HashMap;
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime};

use serde_json::{json, Value};

use super::files::Drive;
use super::port::{Line, Port, Reply, Setup, Told};
use super::reset::Mode;
use super::rules::{self, clean, Found, Kind};
use crate::link::Wire;

/// Why something was not done: a short code for the hub and the words for the agent.
pub type No = (&'static str, String);
pub type Done = Result<Value, No>;

/// The computer itself. There is one for macOS and one for Windows, and a pretended one in the tests.
pub trait Machine: Send + Sync {
    fn name(&self) -> String;
    fn platform(&self) -> &'static str;
    fn locked(&self) -> bool;
    /// Everything that is plugged in, without keyboards, mice, hubs and what is built in
    fn found(&self) -> Vec<Found>;
    fn open(&self, place: &str, how: &Setup) -> std::io::Result<Arc<dyn Line>>;
    /// What is in the drive right now: its number and size. Nothing when it is not there.
    /// Macs and Windows ask the drive itself, which is quicker than looking at everything.
    fn media(&self, drive: &Found) -> Option<(String, u64)> {
        self.found().into_iter().find(|f| f.kind == Kind::Storage && f.place == drive.place).map(|f| f.media())
    }
    /// Makes a drive ready to be taken out
    fn eject(&self, drive: &Found) -> Result<(), String>;
}

/// What the user sees.
pub trait Face: Send + Sync {
    /// Something in `Core::view` is new
    fn changed(&self);
}

/// One line in the list.
#[derive(Clone, Debug, PartialEq)]
pub struct Row {
    pub key: u32,
    pub kind: Kind,
    pub name: String,
    pub about: String,
    /// Came while the question was there
    pub new: bool,
    /// Another conversation has it
    pub taken: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Question {
    pub id: u64,
    pub title: String,
    pub wish: String,
    pub want: Option<Kind>,
    pub rows: Vec<Row>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct InUse {
    pub name: String,
    pub title: String,
    pub present: bool,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct View {
    pub question: Option<Question>,
    pub uses: Vec<InUse>,
}

struct Use {
    chat: String,
    grant: String,
    title: String,
    key: u32,
    /// What was said yes to. Never changes.
    yes: Found,
    /// The way it is here now, or was last
    device: Found,
    /// Another one with the same number has been there, so only the socket tells them apart
    twins: bool,
    last: Instant,
    /// Since when it has been away
    absent: Option<Instant>,
    /// How many times in a row it was not in the list. One time can be a slip.
    missed: u8,
    port: Option<Port>,
}

struct Asked {
    id: u64,
    chat: String,
    title: String,
    wish: String,
    want: Option<Kind>,
    /// The highest number a device had when the question came
    before: u32,
    /// The number of the device, or nothing for a no
    answer: Sender<Option<u32>>,
}

#[derive(Default)]
struct Inner {
    uses: Vec<Use>,
    asked: Option<Asked>,
    asks: u64,
    /// How many times everything has been ended, also when there was nothing to end
    ends: u64,
    /// What is plugged in, and the number each has in the list
    seen: Vec<(u32, Found)>,
    keys: u32,
    handles: u32,
    /// Conversations that got a no or a stop, and when
    refused: HashMap<String, Instant>,
    /// How many times the hub has said stop for each conversation
    stops: HashMap<String, u64>,
    wire: Option<Wire>,
    /// Since when there has been no line to the hub
    down: Option<SystemTime>,
    /// What the hub has to know when it is there again
    unsent: Vec<Value>,
}

pub struct Times {
    pub refused: Duration,
    pub absent: Duration,
    pub idle: Duration,
    pub down: Duration,
}

impl Default for Times {
    fn default() -> Times {
        let minutes = |n: u64| Duration::from_secs(n * 60);
        Times { refused: minutes(1), absent: minutes(10), idle: minutes(60), down: minutes(2) }
    }
}

type Task = Box<dyn FnOnce() + Send>;

pub struct Core {
    machine: Arc<dyn Machine>,
    face: Box<dyn Face>,
    inner: Mutex<Inner>,
    times: Times,
    /// Wakes the one that looks at what is plugged in
    look: Sender<()>,
    /// Everything with files happens one thing at a time and in the order it came
    files: Sender<Task>,
}

/// So much may wait to be sent before a device is read a little slower
const FULL: usize = 1024 * 1024;

impl Core {
    pub fn start(machine: Arc<dyn Machine>, face: Box<dyn Face>, times: Times) -> Arc<Core> {
        let ((look, looks), (files, tasks)) = (channel(), channel::<Task>());
        let core = Arc::new(Core { machine, face, inner: Mutex::default(), times, look, files });
        let watched = Arc::downgrade(&core);
        std::thread::spawn(move || {
            let mut pause = Duration::ZERO;
            while wait(&looks, pause) {
                let Some(core) = watched.upgrade() else {
                    return;
                };
                pause = core.watch();
            }
        });
        std::thread::spawn(move || {
            while let Ok(task) = tasks.recv() {
                task();
            }
        });
        core
    }

    pub fn machine(&self) -> &dyn Machine {
        self.machine.as_ref()
    }

    fn inner(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn view(&self) -> View {
        let s = self.inner();
        let question = s.asked.as_ref().map(|q| {
            let mut rows: Vec<Row> = s.seen.iter()
                // A drive is not offered to one who asks for a port, and the other way round. The rest may lack a driver.
                .filter(|(_, f)| q.want.is_none_or(|w| f.kind == w || f.kind == Kind::Other))
                .map(|(key, f)| Row {
                    key: *key,
                    kind: f.kind,
                    name: f.name(),
                    about: f.about(),
                    new: *key > q.before,
                    taken: s.uses.iter().any(|u| u.chat != q.chat && u.key == *key),
                })
                .collect();
            rows.sort_by_key(|r| (r.kind == Kind::Other, !r.new, r.key));
            Question { id: q.id, title: q.title.clone(), wish: q.wish.clone(), want: q.want, rows }
        });
        let uses = s.uses.iter().map(|u| InUse { name: u.device.name(), title: u.title.clone(), present: u.absent.is_none() }).collect();
        View { question, uses }
    }

    // --- The user ---

    /// The device with this number in the list, or a no.
    pub fn answer(&self, id: u64, key: Option<u32>) {
        let s = self.inner();
        if let Some(q) = s.asked.as_ref().filter(|q| q.id == id) {
            let _ = q.answer.send(key);
        }
    }

    /// Stop from the user: everything ends, and those who had something have to wait before they ask again.
    pub fn stop(&self) {
        self.end(true);
    }

    /// It is turned off.
    pub fn off(&self) {
        self.end(false);
    }

    fn end(&self, refuse: bool) {
        let (old, asked) = {
            let mut s = self.inner();
            s.ends += 1;
            let (uses, asked) = (std::mem::take(&mut s.uses), s.asked.take());
            if refuse {
                let now = Instant::now();
                for chat in uses.iter().map(|u| &u.chat).chain(asked.iter().map(|q| &q.chat)) {
                    s.refused.insert(chat.clone(), now);
                }
            }
            (uses, asked)
        };
        if !old.is_empty() || asked.is_some() {
            self.let_go(old, true);
            self.face.changed();
        }
    }

    /// Closes the ports, without the lock because they may be in the middle of telling something.
    fn let_go(&self, uses: Vec<Use>, tell: bool) {
        // Nothing more is sent from any of them, and the hub is told, before any of them is waited for
        uses.iter().filter_map(|u| u.port.as_ref()).for_each(Port::halt);
        if tell {
            for old in &uses {
                self.tell(json!({ "type": "event", "event": "stopped", "chat": old.chat, "grant": old.grant }), true);
            }
        }
        drop(uses);
    }

    // --- The hub ---

    pub fn on(&self, wire: &Wire) {
        let old = {
            let mut s = self.inner();
            for old in std::mem::take(&mut s.unsent) {
                wire.text(&old);
            }
            s.wire = Some(wire.clone());
            // Also when the computer has slept, and nobody was awake to end it
            let long = s.down.take().is_some_and(|t| t.elapsed().unwrap_or_default() >= self.times.down);
            if long { std::mem::take(&mut s.uses) } else { vec![] }
        };
        if !old.is_empty() {
            self.let_go(old, true);
            self.face.changed();
        }
    }

    /// The line is gone. A question ends, but what is in use waits a little for it to come back.
    pub fn lost(&self) {
        let asked = {
            let mut s = self.inner();
            s.wire = None;
            s.down.get_or_insert_with(SystemTime::now);
            s.asked.take().is_some()
        };
        if asked {
            self.face.changed();
        }
    }

    fn tell(&self, event: Value, keep: bool) {
        let mut s = self.inner();
        match &s.wire {
            Some(wire) => wire.text(&event),
            None if keep && s.unsent.len() < 20 => s.unsent.push(event),
            None => {}
        }
    }

    /// Data for a port.
    pub fn data(&self, msg: &[u8]) {
        let Some((handle, bytes)) = rules::unpack(msg) else {
            return;
        };
        let mut s = self.inner();
        if let Some(u) = s.uses.iter_mut().find(|u| u.port.as_ref().is_some_and(|p| p.handle == handle)) {
            u.last = Instant::now();
            if let Some(port) = &u.port {
                port.data(bytes.to_vec());
            }
        }
    }

    /// One command from the hub. Called on the line's own thread, so those for a port keep their order and are on their
    /// way at once. What takes time happens elsewhere.
    pub fn handle(self: &Arc<Self>, command: &Value, reply: Reply) {
        let word = |name: &str| command[name].as_str().unwrap_or("").to_string();
        let (action, chat, grant, args) = (word("action"), word("chat"), word("grant"), command["payload"].clone());
        let core = self.clone();
        match action.as_str() {
            "ask" => {
                // Noted here, where things come in order, so a stop right after is not lost
                let stops = self.stops(&chat);
                std::thread::spawn(move || reply(core.ask(&chat, &grant, &args, stops)));
            }
            "open" => {
                std::thread::spawn(move || reply(core.open(&chat, &grant, &args)));
            }
            "stop" => {
                *self.inner().stops.entry(chat.clone()).or_default() += 1;
                std::thread::spawn(move || {
                    core.stop_chat(&chat);
                    reply(Ok(json!({})));
                });
            }
            "state" => {
                // The hub also asks this while a program holds the port, which is use, however quiet it is
                let done = self.with(&chat, &grant, |u| {
                    u.last = Instant::now();
                    let mut state = json!({ "device": u.device.told(u.key), "present": u.absent.is_none() });
                    if let Some(port) = &u.port {
                        state["handle"] = json!(port.handle);
                    }
                    state
                });
                reply(done);
            }
            "config" | "lines" | "purge" | "reset" | "close" => self.port(&action, &chat, &grant, args, reply),
            "ls" | "read" | "write" | "rm" | "mkdir" | "eject" => {
                let _ = self.files.send(Box::new(move || reply(core.file(&action, &chat, &grant, &args))));
            }
            _ => reply(Err(("args", "Det kender programmet ikke. Måske skal det opdateres".into()))),
        }
    }

    /// Something with the one use this conversation has, if it is its own.
    fn with<T>(&self, chat: &str, grant: &str, what: impl FnOnce(&mut Use) -> T) -> Result<T, No> {
        let mut s = self.inner();
        match s.uses.iter_mut().find(|u| u.chat == chat && u.grant == grant && !grant.is_empty()) {
            Some(u) => Ok(what(u)),
            None => Err(("denied", "Denne samtale har ikke lov til at bruge noget på computeren. Spørg først".into())),
        }
    }

    fn stops(&self, chat: &str) -> u64 {
        self.inner().stops.get(chat).copied().unwrap_or(0)
    }

    fn ask(&self, chat: &str, grant: &str, args: &Value, stops: u64) -> Done {
        if chat.is_empty() || grant.len() < 16 {
            return Err(("denied", "Spørgsmålet mangler en samtale".into()));
        }
        // Asked once more for what it already has
        if let Ok(told) = self.with(chat, grant, |u| u.device.told(u.key)) {
            return Ok(json!({ "device": told }));
        }
        if self.machine.locked() {
            return Err(("locked", "Skærmen er låst, så ingen kan svare".into()));
        }
        let text = |name: &str, most| clean(args[name].as_str().unwrap_or(""), most);
        let (answer, answered) = channel();
        self.look();
        let (id, ends) = {
            let mut s = self.inner();
            if s.refused.get(chat).is_some_and(|t| t.elapsed() < self.times.refused) {
                return Err(("denied", "Brugeren har lige sagt nej. Spørg ikke igen, før brugeren selv nævner det".into()));
            }
            if s.stops.get(chat).copied().unwrap_or(0) != stops {
                return Err(("denied", "Det blev stoppet".into()));
            }
            if s.asked.is_some() {
                return Err(("busy", "Der venter allerede et spørgsmål på computeren".into()));
            }
            s.asks += 1;
            let (id, before) = (s.asks, s.keys);
            s.asked = Some(Asked { id, chat: chat.into(), title: text("title", 90), wish: text("wish", 160), want: Kind::wanted(args["kind"].as_str().unwrap_or("")), before, answer });
            (id, s.ends)
        };
        self.wake();
        self.face.changed();
        let got = answered.recv_timeout(Duration::from_secs(args["wait_s"].as_u64().unwrap_or(300).clamp(1, 900)));
        let (done, old) = {
            let mut s = self.inner();
            let ours = s.asked.take_if(|q| q.id == id);
            let title = ours.map(|q| q.title).unwrap_or_default();
            match got {
                // It may have been stopped or lost since the yes
                Ok(_) if s.ends != ends || s.wire.is_none() || s.stops.get(chat).copied().unwrap_or(0) != stops => (Err(("denied", "Det blev stoppet".into())), None),
                Ok(None) => {
                    s.refused.insert(chat.into(), Instant::now());
                    (Err(("denied", "Brugeren sagde nej".into())), None)
                }
                Ok(Some(key)) => match s.seen.iter().find(|(k, _)| *k == key).map(|(_, f)| f.clone()) {
                    None => (Err(("gone", "Enheden blev taget ud igen".into())), None),
                    Some(_) if s.uses.iter().any(|u| u.key == key && u.chat != chat) => (Err(("busy", "En anden samtale bruger den lige nu".into())), None),
                    Some(device) => {
                        // One thing at a time for each conversation
                        let old = s.uses.iter().position(|u| u.chat == chat).map(|i| s.uses.remove(i));
                        let told = device.told(key);
                        let all: Vec<Found> = s.seen.iter().map(|(_, f)| f.clone()).collect();
                        let (yes, twins) = (device.clone(), rules::has_twin(&device, &all));
                        s.uses.push(Use { chat: chat.into(), grant: grant.into(), title, key, yes, device, twins, last: Instant::now(), absent: None, missed: 0, port: None });
                        (Ok(json!({ "device": told })), old)
                    }
                },
                Err(RecvTimeoutError::Timeout) => (Err(("timeout", "Brugeren svarede ikke på computeren".into())), None),
                Err(RecvTimeoutError::Disconnected) => (Err(("denied", "Spørgsmålet blev trukket tilbage".into())), None),
            }
        };
        self.let_go(old.into_iter().collect(), true);
        self.wake();
        self.face.changed();
        done
    }

    /// From the hub, which itself keeps a conversation from asking again when it was the user who stopped it.
    fn stop_chat(&self, chat: &str) {
        let (old, asked) = {
            let mut s = self.inner();
            let (mine, rest): (Vec<_>, Vec<_>) = std::mem::take(&mut s.uses).into_iter().partition(|u| u.chat == chat);
            s.uses = rest;
            (mine, s.asked.take_if(|q| q.chat == chat))
        };
        if !old.is_empty() || asked.is_some() {
            self.let_go(old, false);
            self.face.changed();
        }
    }

    fn open(self: &Arc<Self>, chat: &str, grant: &str, args: &Value) -> Done {
        let how = Setup::default().changed(args)?;
        // An ESP32 that has just been started again is only away for a moment
        let until = Instant::now() + Duration::from_secs(5);
        let (device, opened) = loop {
            let (device, absent, opened) = self.with(chat, grant, |u| {
                u.last = Instant::now();
                (u.device.clone(), u.absent.is_some(), u.port.as_ref().map(|p| p.handle))
            })?;
            if !absent {
                break (device, opened);
            }
            if Instant::now() > until {
                return Err(("gone", "Enheden sidder ikke i computeren lige nu".into()));
            }
            std::thread::sleep(Duration::from_millis(100));
        };
        if device.kind != Kind::Serial {
            return Err(("args", if device.kind == Kind::Storage { "Det er et drev med filer og ikke en port" } else { "Enheden har ingen port, som hubben kan bruge" }.into()));
        }
        if let Some(handle) = opened {
            // Asked again after a lost line: the same port, set as it is wanted now
            let (say, said) = channel();
            self.port("config", chat, grant, args.clone(), Box::new(move |done| drop(say.send(done))));
            said.recv().unwrap_or_else(|_| Err(("failed", "Porten blev lukket".into())))?;
            return Ok(json!({ "handle": handle }));
        }
        let line = self.machine.open(&device.place, &how).map_err(|e| match e.kind() {
            std::io::ErrorKind::NotFound | std::io::ErrorKind::PermissionDenied | std::io::ErrorKind::WouldBlock => ("busy", "Porten kunne ikke åbnes. Måske bruger et andet program på computeren den".into()),
            _ => ("failed", format!("Porten kunne ikke åbnes: {e}")),
        })?;
        let handle = {
            let mut s = self.inner();
            s.handles += 1;
            s.handles
        };
        let (machine, core, own, wire) = (self.machine.clone(), Arc::downgrade(self), (chat.to_string(), grant.to_string()), Arc::downgrade(self));
        let tell = move |told: Told| {
            if let Some(core) = core.upgrade() {
                core.port_told(handle, &own.0, &own.1, told);
            }
        };
        let full = move || wire.upgrade().is_some_and(|c| c.inner().wire.as_ref().is_some_and(|w| w.waiting() > FULL));
        let jtag = rules::is_usb_jtag(device.vid, device.pid);
        let port = Port::start(handle, line, how, jtag, Box::new(move |place, how| machine.open(place, how)), Arc::new(tell), full);
        let mut port = Some(port);
        // The user may have said stop in the meantime, and then it is closed again
        self.with(chat, grant, |u| {
            if u.port.is_none() {
                u.port = port.take();
            }
        })?;
        if port.is_some() { Err(("busy", "Porten er lige ved at blive åbnet".into())) } else { Ok(json!({ "handle": handle })) }
    }

    fn port_told(&self, handle: u32, chat: &str, grant: &str, told: Told) {
        match told {
            Told::Data(bytes) => {
                // What a device says on its own is not use, and after a stop nothing of it is passed on
                let s = self.inner();
                if let Some(wire) = s.wire.as_ref().filter(|_| s.uses.iter().any(|u| u.chat == chat && u.grant == grant)) {
                    wire.data(rules::pack(handle, &bytes));
                }
            }
            Told::Written(n) => self.tell(json!({ "type": "written", "handle": handle, "bytes": n }), false),
            Told::Gone => self.here(chat, grant, false, Some(handle)),
            Told::Back => self.here(chat, grant, true, Some(handle)),
        }
    }

    /// The device of this one has gone or come back. Tells the hub when it is news.
    fn here(&self, chat: &str, grant: &str, here: bool, handle: Option<u32>) {
        let news = self.with(chat, grant, |u| {
            // A port only tells that it is back when it has been away, also if the device was here as a drive in between
            let news = u.absent.is_none() != here || (here && handle.is_some());
            u.absent = if here { None } else { u.absent.or_else(|| Some(Instant::now())) };
            u.missed = 0;
            news
        });
        if news != Ok(true) {
            return;
        }
        let mut event = json!({ "type": "event", "event": if here { "back" } else { "gone" }, "chat": chat, "grant": grant });
        if let Some(handle) = handle {
            event["handle"] = json!(handle);
        }
        self.tell(event, false);
        self.wake();
        self.face.changed();
    }

    fn port(&self, action: &str, chat: &str, grant: &str, args: Value, reply: Reply) {
        let mut s = self.inner();
        let Some(u) = s.uses.iter_mut().find(|u| u.chat == chat && u.grant == grant && !grant.is_empty()) else {
            drop(s);
            return reply(Err(("denied", "Denne samtale har ikke lov til at bruge noget på computeren. Spørg først".into())));
        };
        u.last = Instant::now();
        let asked = args["handle"].as_u64();
        let Some(port) = u.port.as_ref().filter(|p| asked.is_none_or(|h| h == u64::from(p.handle))) else {
            let done = if action == "close" { Ok(json!({})) } else { Err(("args", "Porten er ikke åben".into())) };
            drop(s);
            return reply(done);
        };
        match action {
            "config" => port.set(&args, reply),
            "lines" => port.lines(&args, reply),
            "purge" => port.purge(args["rx"].as_bool().unwrap_or(false), args["tx"].as_bool().unwrap_or(false), reply),
            "reset" => match args["mode"].as_str() {
                Some("run") | None => port.reset(Mode::Run, reply),
                Some("boot") => port.reset(Mode::Boot, reply),
                _ => {
                    drop(s);
                    reply(Err(("args", "mode er run eller boot".into())));
                }
            },
            _ => {
                let port = u.port.take();
                drop(s);
                std::thread::spawn(move || {
                    if let Some(port) = port {
                        port.close();
                    }
                    reply(Ok(json!({})));
                });
            }
        }
    }

    fn file(&self, action: &str, chat: &str, grant: &str, args: &Value) -> Done {
        let (device, absent) = self.with(chat, grant, |u| {
            u.last = Instant::now();
            (u.device.clone(), u.absent.is_some())
        })?;
        if absent {
            return Err(("gone", "Drevet sidder ikke i computeren lige nu".into()));
        }
        if device.kind != Kind::Storage {
            return Err(("args", "Der er ingen filer på enheden. Det er ikke et drev".into()));
        }
        // Looked at again right before, as another card may just have been put in
        match self.machine.media(&device) {
            Some(now) if now == device.media() => {}
            Some(_) => {
                self.end_one(chat, grant);
                return Err(("gone", "Der sidder et andet drev eller kort nu. Spørg igen".into()));
            }
            None => return Err(("gone", "Drevet sidder ikke i computeren lige nu".into())),
        }
        if action == "eject" {
            return self.machine.eject(&device).map(|()| json!({})).map_err(|e| ("failed", e));
        }
        Drive::new(&device.place)?.act(action, args)
    }

    fn end_one(&self, chat: &str, grant: &str) {
        let old = {
            let mut s = self.inner();
            s.uses.iter().position(|u| u.chat == chat && u.grant == grant).map(|i| s.uses.remove(i))
        };
        if let Some(old) = old {
            self.let_go(vec![old], true);
            self.face.changed();
        }
    }

    // --- What is plugged in ---

    fn wake(&self) {
        let _ = self.look.send(());
    }

    /// Looks at what is there now, and gives what is new a number.
    fn look(&self) {
        let now = self.machine.found();
        let mut s = self.inner();
        let old = std::mem::take(&mut s.seen);
        let changed = old.len() != now.len();
        for f in now {
            let key = old.iter().find(|(key, o)| o.is_still(&f) && !s.seen.iter().any(|(k, _)| k == key)).map(|(key, _)| *key);
            let key = key.unwrap_or_else(|| {
                s.keys += 1;
                s.keys
            });
            s.seen.push((key, f));
        }
        let changed = changed || old != s.seen;
        let asking = s.asked.is_some();
        drop(s);
        if changed && asking {
            self.face.changed();
        }
    }

    /// Ends what has run out, follows the devices that are in use, and tells how long there is until the next look.
    fn watch(&self) -> Duration {
        let over = {
            let mut s = self.inner();
            let (now, times) = (Instant::now(), &self.times);
            s.refused.retain(|_, t| now.duration_since(*t) < times.refused);
            let down = s.down.is_some_and(|t| t.elapsed().unwrap_or_default() >= times.down);
            let (over, rest): (Vec<_>, Vec<_>) = std::mem::take(&mut s.uses).into_iter()
                .partition(|u| down || now.duration_since(u.last) >= times.idle || u.absent.is_some_and(|t| now.duration_since(t) >= times.absent));
            s.uses = rest;
            over
        };
        if !over.is_empty() {
            self.let_go(over, true);
            self.face.changed();
        }
        {
            let s = self.inner();
            if s.uses.is_empty() && s.asked.is_none() {
                // Nothing to look for before somebody asks
                return Duration::from_secs(3600);
            }
        }
        self.look();
        let mut news = Vec::new();
        let mut changed = Vec::new();
        let away = {
            let mut s = self.inner();
            let Inner { uses, seen, .. } = &mut *s;
            let mut away = false;
            for i in 0..uses.len() {
                // What another conversation has is not for this one to move over to
                let taken: Vec<u32> = uses.iter().enumerate().filter(|(j, o)| *j != i && o.absent.is_none()).map(|(_, o)| o.key).collect();
                let u = &mut uses[i];
                let everything: Vec<Found> = seen.iter().map(|(_, f)| f.clone()).collect();
                u.twins |= rules::has_twin(&u.yes, &everything);
                let mine = Found { socket: u.device.socket.clone(), place: u.device.place.clone(), ..u.yes.clone() };
                let all: Vec<Found> = seen.iter().filter(|(key, f)| !taken.contains(key) && (!u.twins || f.sits_with(&mine))).map(|(_, f)| f.clone()).collect();
                match rules::find(&mine, &all) {
                    Some(f) => {
                        u.missed = 0;
                        let moved = f.place != u.device.place;
                        if let Some((key, _)) = seen.iter().find(|(_, o)| o == f) {
                            u.key = *key;
                        }
                        u.device = f.clone();
                        match &u.port {
                            Some(port) if f.kind == Kind::Serial => {
                                if moved && !port.away() {
                                    port.lost();
                                }
                                if moved || port.away() {
                                    port.here(&f.place, rules::is_usb_jtag(f.vid, f.pid));
                                }
                            }
                            // Now a drive, so the port stays away until it is a port again
                            Some(port) => {
                                port.lost();
                                if u.absent.is_some() {
                                    news.push((u.chat.clone(), u.grant.clone(), true));
                                }
                            }
                            None if u.absent.is_some() => news.push((u.chat.clone(), u.grant.clone(), true)),
                            None => {}
                        }
                    }
                    None if all.iter().any(|f| mine.other_media(f)) => changed.push((u.chat.clone(), u.grant.clone())),
                    None => {
                        u.missed = u.missed.saturating_add(1);
                        if u.missed >= 2 && u.absent.is_none() {
                            match &u.port {
                                Some(port) => port.lost(),
                                None => news.push((u.chat.clone(), u.grant.clone(), false)),
                            }
                        }
                        // Soon again, to be sure
                        away |= u.missed < 3;
                    }
                }
                away |= u.absent.is_some();
            }
            away || s.asked.is_some()
        };
        for (chat, grant) in changed {
            self.end_one(&chat, &grant);
        }
        for (chat, grant, here) in news {
            self.here(&chat, &grant, here, None);
        }
        Duration::from_millis(if away { 300 } else { 1000 })
    }
}

/// Until the time is up or somebody wants a look. False when the core is gone.
fn wait(looks: &Receiver<()>, pause: Duration) -> bool {
    let done = looks.recv_timeout(pause);
    while looks.try_recv().is_ok() {}
    !matches!(done, Err(RecvTimeoutError::Disconnected))
}
