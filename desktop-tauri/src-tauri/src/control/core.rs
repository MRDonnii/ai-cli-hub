//! Who may control the computer, and for how long. The hub also keeps an eye on this, but the last word is here:
//! nothing happens without a yes given on this computer, and it holds for one conversation until it ends.

use std::io::Read;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use image::RgbImage;
use serde_json::{json, Value};

use super::picture::{base64, small_jpeg};
use super::rules::{self, Area, Hand, Key, Mods, Shot, Target, Touch};

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Button {
    Left,
    Right,
    Middle,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Mouse {
    Move(f64, f64),
    /// With the button held down
    Drag(f64, f64, Button),
    /// The last number is 2 for the second press of a double click
    Down(f64, f64, Button, u8),
    Up(f64, f64, Button, u8),
    /// Steps to the right and down
    Scroll(i32, i32),
}

/// The computer itself. There is one for macOS and one for Windows, and a pretended one in the tests.
pub trait Machine: Send + Sync {
    fn name(&self) -> String;
    fn platform(&self) -> &'static str;
    /// The permissions macOS wants the user to give first: "screen" and "input"
    fn missing(&self) -> Vec<&'static str>;
    fn locked(&self) -> bool;
    /// The main one first
    fn screens(&self) -> Result<Vec<Area>, String>;
    fn grab(&self, area: Area) -> Result<RgbImage, String>;
    fn mouse(&self, what: Mouse) -> Result<(), String>;
    fn write(&self, c: char) -> Result<(), String>;
    fn press(&self, mods: Mods, key: Key) -> Result<(), String>;
    /// Whether what is typed now would end in a password field
    fn in_password(&self) -> bool;
    fn open(&self, target: &Target) -> Result<(), String>;
    fn shell(&self, command: &str) -> Command;
    /// Ends the command and everything it has started
    fn kill(&self, child: &mut Child);
    /// Tells about the mouse and the keyboard until the returned value is dropped
    fn watch(&self, tell: Sender<Touch>) -> Result<Box<dyn Send>, String>;
}

/// What the user sees.
pub trait Face: Send + Sync {
    /// Something in `Core::view` is new
    fn changed(&self);
    /// Whether the Stop button is here. The bar cannot be sure to hear a quick click itself.
    fn is_stop(&self, x: f64, y: f64) -> bool;
    /// The agent is about to press here. The bar with Stop lets it through to what lies behind.
    fn make_way(&self, x: f64, y: f64);
    /// The bar and the edge are not to be in the pictures
    fn step_aside(&self, away: bool);
}

#[derive(Clone, Debug, PartialEq)]
pub enum Question {
    /// A conversation wants to begin
    Start,
    Command(String),
    /// The agent wants a yes before something that cannot be undone
    Confirm(String),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Answer {
    No,
    Yes,
    /// Also the next commands, as long as this lasts
    AllCommands,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum State {
    Idle,
    Asking,
    Active,
    Paused,
}

impl State {
    pub fn word(self) -> &'static str {
        match self {
            State::Idle => "idle",
            State::Asking => "asking",
            State::Active => "active",
            State::Paused => "paused",
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct View {
    pub state: State,
    pub chat: String,
    pub title: String,
    /// Unix time
    pub since: u64,
    pub question: Option<(u64, Question)>,
}

struct Control {
    chat: String,
    title: String,
    grant: String,
    since: u64,
    last: Instant,
    commands: bool,
    shot: Option<Shot>,
    paused_until: Option<Instant>,
    /// Stops listening to the mouse and the keyboard when dropped
    _watch: Box<dyn Send>,
}

struct Asked {
    id: u64,
    chat: String,
    title: String,
    what: Question,
    answer: Sender<Answer>,
}

#[derive(Default)]
struct Inner {
    control: Option<Control>,
    asked: Option<Asked>,
    asks: u64,
    /// How many times it has been stopped, also when there was nothing to stop
    ends: u64,
    hand: Hand,
    looked: Option<Instant>,
}

/// Why something was not done: a short code for the hub and the words for the agent.
type No = (&'static str, String);
type Done = Result<Value, No>;

fn failed(text: String) -> No {
    ("failed", text)
}

pub struct Core {
    machine: Box<dyn Machine>,
    face: Box<dyn Face>,
    inner: Mutex<Inner>,
    /// One pair of hands: two commands at the same time would mix their keys
    hands: Mutex<()>,
    /// The app asks the user about something else, so the mouse and the keyboard are left alone
    pub hands_off: AtomicBool,
    pub idle: Duration,
    pub pause: Duration,
}

const OUTPUT: usize = 60_000;

impl Core {
    pub fn new(machine: Box<dyn Machine>, face: Box<dyn Face>) -> Core {
        Core {
            machine,
            face,
            inner: Mutex::default(),
            hands: Mutex::default(),
            hands_off: AtomicBool::new(false),
            idle: Duration::from_secs(30 * 60),
            pause: Duration::from_secs(4),
        }
    }

    pub fn machine(&self) -> &dyn Machine {
        self.machine.as_ref()
    }

    fn inner(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn view(&self) -> View {
        let s = self.inner();
        let question = s.asked.as_ref().map(|q| (q.id, q.what.clone()));
        let (chat, title, since) = match (&s.control, &s.asked) {
            (Some(c), _) => (c.chat.clone(), c.title.clone(), c.since),
            (None, Some(q)) => (q.chat.clone(), q.title.clone(), 0),
            (None, None) => Default::default(),
        };
        let state = match &s.control {
            None if question.is_some() => State::Asking,
            None => State::Idle,
            Some(c) if question.is_some() || c.paused_until.is_some() => State::Paused,
            Some(_) => State::Active,
        };
        View { state, chat, title, since, question }
    }

    // --- The user ---

    pub fn answer(&self, id: u64, answer: Answer) {
        let s = self.inner();
        if let Some(q) = s.asked.as_ref().filter(|q| q.id == id) {
            let _ = q.answer.send(answer);
        }
    }

    /// Stop, a lost connection, a locked screen or too long without anything to do. Also ends a question that waits.
    pub fn end(&self) {
        let old = {
            let mut s = self.inner();
            s.ends += 1;
            (s.control.take(), s.asked.take())
        };
        // Dropped without the lock, because the listener may be in the middle of telling something
        let had = old.0.is_some() || old.1.is_some();
        drop(old);
        if had {
            self.face.changed();
        }
    }

    pub fn touched(&self, touch: Touch) {
        let now = Instant::now();
        let stop = match touch {
            Touch::Escape => true,
            Touch::Clicked { x, y } => self.face.is_stop(x, y),
            _ => false,
        };
        {
            let mut s = self.inner();
            let by_hand = match touch {
                Touch::Moved { x, y, own } => s.hand.moved(x, y, own, now),
                Touch::Clicked { .. } | Touch::Pressed | Touch::Escape => true,
            };
            let Some(c) = s.control.as_mut().filter(|_| by_hand) else {
                return;
            };
            let was = c.paused_until.replace(now + self.pause).is_some();
            // The screen may be another one now, so the agent has to look again
            c.shot = None;
            if was && !stop {
                return;
            }
        }
        if stop { self.end() } else { self.face.changed() }
    }

    /// Called often. Ends what has run out, and lets the agent go on when the user has let go.
    pub fn tick(&self) {
        let now = Instant::now();
        let (over, look, on) = {
            let mut s = self.inner();
            if s.control.is_none() && s.asked.is_none() {
                return;
            }
            let look = s.looked.is_none_or(|t| now.duration_since(t) > Duration::from_secs(1));
            if look {
                s.looked = Some(now);
            }
            let asking = s.asked.is_some();
            let Some(c) = &mut s.control else {
                return;
            };
            let on = !asking && c.paused_until.is_some_and(|t| t <= now);
            if on {
                c.paused_until = None;
            }
            (now.duration_since(c.last) > self.idle, look, on)
        };
        if over || (look && self.machine.locked()) {
            self.end();
        } else if on {
            self.face.changed();
        }
    }

    // --- The agent ---

    /// One command from the hub. Runs on its own thread, because a question can wait for a long time.
    pub fn handle(self: &Arc<Self>, command: &Value) -> Value {
        let (chat, grant) = (text(command, "chat"), text(command, "grant"));
        let action = text(command, "action");
        let args = &command["payload"];
        let done = match action {
            "ask" => self.start(chat, grant, args),
            "stop" => {
                if self.view().chat == chat {
                    self.end();
                }
                Ok(json!({}))
            }
            _ => self.allowed(chat, grant).and_then(|()| self.act(action, chat, args)),
        };
        match done {
            Ok(mut data) => {
                data["ok"] = json!(true);
                data
            }
            Err((code, why)) => json!({ "ok": false, "code": code, "error": why }),
        }
    }

    fn start(self: &Arc<Self>, chat: &str, grant: &str, args: &Value) -> Done {
        if chat.is_empty() || grant.len() < 16 {
            return Err(("denied", "Spørgsmålet mangler en samtale".into()));
        }
        if let Some(c) = &self.inner().control {
            return if c.chat == chat && c.grant == grant { Ok(self.about()) } else { Err(("busy", "En anden samtale styrer computeren lige nu".into())) };
        }
        if !self.machine.missing().is_empty() {
            return Err(("missing", "Computeren mangler en tilladelse fra styresystemet. Brugeren kan give den i pc-programmet under »Lad agenter styre denne computer«".into()));
        }
        if self.machine.locked() {
            return Err(("locked", "Skærmen er låst".into()));
        }
        let title: String = text(args, "title").chars().filter(|c| !rules::hides_something(&c.to_string())).take(90).collect();
        let ends = self.inner().ends;
        match self.ask(chat, &title, Question::Start, args)? {
            Answer::No => return Err(("denied", "Brugeren sagde nej".into())),
            Answer::Yes | Answer::AllCommands => {}
        }
        if self.machine.locked() {
            return Err(("locked", "Skærmen er låst".into()));
        }
        let (tell, told) = channel();
        let watch = self.machine.watch(tell).map_err(failed)?;
        let core = Arc::downgrade(self);
        std::thread::spawn(move || {
            while let Ok(touch) = told.recv() {
                let Some(core) = core.upgrade() else {
                    return;
                };
                core.touched(touch);
            }
        });
        let since = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs());
        let last = Instant::now();
        let control = Control { chat: chat.into(), title, grant: grant.into(), since, last, commands: false, shot: None, paused_until: None, _watch: watch };
        {
            let mut s = self.inner();
            // The connection may have been lost since the yes
            if s.ends != ends || s.control.is_some() {
                return Err(("ended", "Styringen er stoppet".into()));
            }
            s.control = Some(control);
        }
        self.face.changed();
        Ok(self.about())
    }

    fn about(&self) -> Value {
        json!({ "name": self.machine.name(), "platform": self.machine.platform(), "screens": self.machine.screens().map_or(1, |s| s.len()) })
    }

    /// Shows a question and waits for the answer.
    fn ask(&self, chat: &str, title: &str, what: Question, args: &Value) -> Result<Answer, No> {
        let (answer, answered) = channel();
        let id = {
            let mut s = self.inner();
            if s.asked.is_some() {
                return Err(("busy", "Der venter allerede et spørgsmål på computeren".into()));
            }
            s.asks += 1;
            let id = s.asks;
            s.asked = Some(Asked { id, chat: chat.into(), title: title.into(), what, answer });
            id
        };
        self.face.changed();
        let wait = Duration::from_secs(args["wait_s"].as_u64().unwrap_or(90).clamp(1, 300));
        let got = answered.recv_timeout(wait);
        {
            let mut s = self.inner();
            if s.asked.as_ref().is_some_and(|q| q.id == id) {
                s.asked = None;
            }
        }
        self.face.changed();
        match got {
            Ok(answer) => Ok(answer),
            Err(RecvTimeoutError::Timeout) => Err(("no_answer", "Brugeren svarede ikke på computeren".into())),
            Err(RecvTimeoutError::Disconnected) => Err(("ended", "Styringen er stoppet".into())),
        }
    }

    fn allowed(&self, chat: &str, grant: &str) -> Result<(), No> {
        let s = self.inner();
        match &s.control {
            Some(c) if c.chat == chat && c.grant == grant && !grant.is_empty() => {
                if s.asked.is_some() {
                    return Err(("asking", "Der venter et spørgsmål på computeren. Vent på svaret".into()));
                }
            }
            _ => return Err(("ended", "Denne samtale har ikke lov til at styre computeren".into())),
        }
        drop(s);
        if self.machine.locked() {
            self.end();
            return Err(("locked", "Skærmen er låst, så styringen er stoppet".into()));
        }
        Ok(())
    }

    /// Whether it still goes on. Asked between the steps of everything that takes time, so Stop works at once.
    fn go_on(&self, chat: &str) -> Result<(), No> {
        match &self.inner().control {
            None => Err(("ended", "Styringen blev stoppet undervejs".into())),
            Some(c) if c.chat != chat => Err(("ended", "Styringen blev stoppet undervejs".into())),
            Some(c) if c.paused_until.is_some() => Err(("paused", PAUSED.into())),
            // Otherwise the agent could say yes to it itself
            Some(_) if self.hands_off.load(Ordering::Acquire) => Err(("asking", "Brugeren svarer på et andet spørgsmål på computeren. Vent lidt".into())),
            Some(_) => Ok(()),
        }
    }

    fn act(&self, action: &str, chat: &str, args: &Value) -> Done {
        let _hands = self.hands.lock().unwrap_or_else(|e| e.into_inner());
        {
            // It may have been stopped while this waited for its turn
            let mut s = self.inner();
            let c = s.control.as_mut().filter(|c| c.chat == chat).ok_or(("ended", "Styringen er stoppet".to_string()))?;
            c.last = Instant::now();
        }
        match action {
            "screenshot" => self.screenshot(chat, args),
            "confirm" => {
                let what = clean(text(args, "text"), 400)?;
                let title = self.view().title;
                match self.ask(chat, &title, Question::Confirm(what), args)? {
                    Answer::No => Err(("denied", "Brugeren sagde nej".into())),
                    _ => Ok(json!({})),
                }
            }
            "run" => self.run(chat, args),
            "open" => {
                self.go_on(chat)?;
                let target = rules::target(text(args, "target")).map_err(failed)?;
                self.machine.open(&target).map_err(failed)?;
                Ok(json!({}))
            }
            "click" | "move" | "drag" | "scroll" | "type" | "key" => {
                self.go_on(chat)?;
                let shot = self.inner().control.as_ref().and_then(|c| c.shot);
                let shot = shot.ok_or(("look_first", "Skærmen kan se anderledes ud nu. Tag et nyt skærmbillede først".to_string()))?;
                self.input(action, chat, shot, args)?;
                Ok(json!({}))
            }
            _ => Err(("failed", "Kommandoen kendes ikke. Pc-programmet er måske for gammelt".into())),
        }
    }

    fn screenshot(&self, chat: &str, args: &Value) -> Done {
        let screens = self.machine.screens().map_err(failed)?;
        let number = args["screen"].as_u64().unwrap_or(1) as usize;
        let area = if let Some(z) = args["zoom"].as_array() {
            let last = self.inner().control.as_ref().and_then(|c| c.shot);
            let last = last.ok_or(("look_first", "Tag først et billede af hele skærmen".to_string()))?;
            let n = |i: usize| z.get(i).and_then(Value::as_f64).unwrap_or(-1.0);
            last.part(n(0), n(1), n(2), n(3)).map_err(failed)?
        } else {
            *number.checked_sub(1).and_then(|i| screens.get(i)).ok_or_else(|| failed(format!("Der er kun skærm 1 til {}", screens.len())))?
        };
        let before = self.inner().control.as_ref().and_then(|c| c.paused_until);
        self.face.step_aside(true);
        let full = self.machine.grab(area);
        self.face.step_aside(false);
        let full = full.map_err(failed)?;
        // A picture of another shape is not of what was asked for, and every click would miss
        let shape = f64::from(full.width()) / f64::from(full.height().max(1)) / (area.w / area.h);
        if !(0.97..1.03).contains(&shape) && area.w.min(area.h) >= 100.0 {
            return Err(failed("Skærmbilledet passer ikke til skærmen".into()));
        }
        let (jpeg, w, h) = small_jpeg(full).map_err(failed)?;
        {
            let mut s = self.inner();
            let c = s.control.as_mut().filter(|c| c.chat == chat).ok_or(("ended", "Styringen er stoppet".to_string()))?;
            // Not if the user moved something while it was taken
            c.shot = (c.paused_until == before).then_some(Shot { area, w, h });
        }
        Ok(json!({ "jpeg": base64(&jpeg), "width": w, "height": h, "screen": number, "screens": screens.len(), "zoomed": args["zoom"].is_array() }))
    }

    fn input(&self, action: &str, chat: &str, shot: Shot, args: &Value) -> Result<(), No> {
        let at = |x: &str, y: &str| shot.spot(args[x].as_f64().unwrap_or(-1.0), args[y].as_f64().unwrap_or(-1.0)).map_err(failed);
        let mouse = |what| self.machine.mouse(what).map_err(failed);
        let nap = |ms| std::thread::sleep(Duration::from_millis(ms));
        let button = match text(args, "button") {
            "right" => Button::Right,
            "middle" => Button::Middle,
            _ => Button::Left,
        };
        match action {
            "move" => {
                let (x, y) = at("x", "y")?;
                mouse(Mouse::Move(x, y))?;
            }
            "click" => {
                let (x, y) = at("x", "y")?;
                self.face.make_way(x, y);
                mouse(Mouse::Move(x, y))?;
                // Menus and buttons that wake when the mouse is over them
                nap(60);
                for n in 1..=if args["double"] == true { 2 } else { 1 } {
                    self.go_on(chat)?;
                    mouse(Mouse::Down(x, y, button, n))?;
                    nap(30);
                    mouse(Mouse::Up(x, y, button, n))?;
                    nap(50);
                }
            }
            "drag" => {
                let ((x, y), (tx, ty)) = (at("x", "y")?, at("to_x", "to_y")?);
                self.face.make_way(x, y);
                self.face.make_way(tx, ty);
                mouse(Mouse::Move(x, y))?;
                nap(60);
                mouse(Mouse::Down(x, y, button, 1))?;
                let mut stopped = Ok(());
                for i in 1..=20 {
                    nap(15);
                    stopped = self.go_on(chat);
                    if stopped.is_err() {
                        break;
                    }
                    let part = f64::from(i) / 20.0;
                    // The button must come up again whatever happens
                    stopped = mouse(Mouse::Drag(x + (tx - x) * part, y + (ty - y) * part, button));
                }
                nap(60);
                mouse(Mouse::Up(tx, ty, button, 1))?;
                stopped?;
            }
            "scroll" => {
                let (x, y) = at("x", "y")?;
                mouse(Mouse::Move(x, y))?;
                nap(40);
                let steps = args["steps"].as_i64().unwrap_or(5).clamp(1, 50);
                let (dx, dy) = match text(args, "direction") {
                    "up" => (0, -1),
                    "down" => (0, 1),
                    "left" => (-1, 0),
                    "right" => (1, 0),
                    _ => return Err(failed("Skriv up, down, left eller right".into())),
                };
                for _ in 0..steps {
                    self.go_on(chat)?;
                    mouse(Mouse::Scroll(dx, dy))?;
                    nap(15);
                }
            }
            "type" => {
                let what = text(args, "text").replace("\r\n", "\n");
                if what.is_empty() || what.chars().count() > 5000 || rules::hides_something(&what) {
                    return Err(failed("Skriv en almindelig tekst på højst 5000 tegn".into()));
                }
                if rules::has_card_number(&what) {
                    return Err(("private", "Kortnumre skal brugeren selv skrive".into()));
                }
                for (i, c) in what.chars().enumerate() {
                    self.go_on(chat)?;
                    // Tab or Enter may have led into one
                    if i == 0 || matches!(c, '\n' | '\t') || i % 20 == 0 {
                        self.no_password()?;
                    }
                    match c {
                        '\n' => self.machine.press(Mods::default(), Key::Enter),
                        '\t' => self.machine.press(Mods::default(), Key::Tab),
                        c => self.machine.write(c),
                    }
                    .map_err(failed)?;
                    nap(if matches!(c, '\n' | '\t') { 60 } else { 8 });
                }
            }
            _ => {
                let (mods, key) = rules::combo(text(args, "keys")).map_err(failed)?;
                if !matches!(key, Key::Tab | Key::Escape) {
                    self.no_password()?;
                }
                for _ in 0..args["times"].as_i64().unwrap_or(1).clamp(1, 50) {
                    self.go_on(chat)?;
                    self.machine.press(mods, key).map_err(failed)?;
                    nap(30);
                }
            }
        }
        // Give the program time to show what happened, so the next picture is not of the moment before
        nap(120);
        self.go_on(chat)
    }

    fn no_password(&self) -> Result<(), No> {
        if self.machine.in_password() {
            return Err(("private", "Markøren står i et felt til en adgangskode. Det skal brugeren selv udfylde".into()));
        }
        Ok(())
    }

    fn run(&self, chat: &str, args: &Value) -> Done {
        let command = clean(text(args, "command"), 4000)?;
        let (known, title) = self.inner().control.as_ref().map(|c| (c.commands, c.title.clone())).unwrap_or_default();
        if !known {
            match self.ask(chat, &title, Question::Command(command.clone()), args)? {
                Answer::No => return Err(("denied", "Brugeren sagde nej til kommandoen".into())),
                Answer::Yes => {}
                Answer::AllCommands => {
                    if let Some(c) = &mut self.inner().control {
                        c.commands = true;
                    }
                }
            }
        }
        let alive = |core: &Core| core.inner().control.as_ref().is_some_and(|c| c.chat == chat);
        if !alive(self) {
            return Err(("ended", "Styringen er stoppet".into()));
        }
        let mut child = self.machine.shell(&command).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn()
            .map_err(|e| failed(format!("Kommandoen kunne ikke startes: {e}")))?;
        let said = Arc::new(Mutex::new(Vec::new()));
        // Each on its own thread, because a full pipe would stop the command
        let (over, ended) = channel::<()>();
        for pipe in [child.stdout.take().map(|p| Box::new(p) as Box<dyn Read + Send>), child.stderr.take().map(|p| Box::new(p) as _)].into_iter().flatten() {
            let (said, over, mut pipe) = (said.clone(), over.clone(), pipe);
            std::thread::spawn(move || {
                let mut part = [0u8; 8192];
                while let Ok(n @ 1..) = pipe.read(&mut part) {
                    let mut said = said.lock().unwrap_or_else(|e| e.into_inner());
                    let room = OUTPUT.saturating_sub(said.len());
                    said.extend_from_slice(&part[..n.min(room)]);
                }
                drop(over);
            });
        }
        drop(over);
        let limit = Instant::now() + Duration::from_secs(args["seconds"].as_u64().unwrap_or(60).clamp(1, 280));
        let code = loop {
            match child.try_wait() {
                Ok(Some(status)) => break status.code().unwrap_or(-1),
                Err(e) => return Err(failed(e.to_string())),
                Ok(None) => {}
            }
            let stopped = !alive(self);
            if stopped || Instant::now() > limit {
                self.machine.kill(&mut child);
                let _ = child.wait();
                return Err(if stopped { ("ended", "Styringen blev stoppet, og kommandoen er afbrudt".into()) } else { ("too_long", "Kommandoen tog for lang tid og er afbrudt".into()) });
            }
            std::thread::sleep(Duration::from_millis(40));
        };
        // A program left open by the command may hold the pipes for ever
        let _ = ended.recv_timeout(Duration::from_millis(700));
        if let Some(c) = &mut self.inner().control {
            c.last = Instant::now();
        }
        let output = String::from_utf8_lossy(&said.lock().unwrap_or_else(|e| e.into_inner())).into_owned();
        Ok(json!({ "code": code, "output": output }))
    }
}

const PAUSED: &str = "Brugeren bruger selv computeren lige nu. Vent, og tag så et nyt skærmbillede";

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or_default()
}

/// What the user is to say yes to must be readable as it is.
fn clean(text: &str, longest: usize) -> Result<String, No> {
    let text = text.trim();
    if text.is_empty() || text.chars().count() > longest || rules::hides_something(text) {
        return Err(failed(format!("Teksten skal kunne læses, som den er, og være på højst {longest} tegn")));
    }
    Ok(text.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, Ordering};

    const CHAT: &str = "aaaa";
    const GRANT: &str = "0123456789abcdef";

    #[derive(Default)]
    struct Seen {
        did: Mutex<Vec<String>>,
        locked: AtomicBool,
        password: AtomicBool,
        listening: AtomicBool,
        tell: Mutex<Option<Sender<Touch>>>,
    }

    /// Two screens, the first one a Retina, that write down what they are told to do
    struct Pretend(Arc<Seen>);

    struct Listening(Arc<Seen>);
    impl Drop for Listening {
        fn drop(&mut self) {
            self.0.listening.store(false, Ordering::SeqCst);
            self.0.tell.lock().unwrap().take();
        }
    }

    impl Pretend {
        fn note(&self, what: String) -> Result<(), String> {
            self.0.did.lock().unwrap().push(what);
            Ok(())
        }
    }

    impl Machine for Pretend {
        fn name(&self) -> String {
            "Prøve".into()
        }
        fn platform(&self) -> &'static str {
            "macos"
        }
        fn missing(&self) -> Vec<&'static str> {
            vec![]
        }
        fn locked(&self) -> bool {
            self.0.locked.load(Ordering::SeqCst)
        }
        fn screens(&self) -> Result<Vec<Area>, String> {
            Ok(vec![Area { x: 0.0, y: 0.0, w: 1600.0, h: 1000.0 }, Area { x: -1920.0, y: 0.0, w: 1920.0, h: 1080.0 }])
        }
        fn grab(&self, area: Area) -> Result<RgbImage, String> {
            Ok(RgbImage::new(area.w as u32 * 2, area.h as u32 * 2))
        }
        fn mouse(&self, what: Mouse) -> Result<(), String> {
            self.note(match what {
                Mouse::Move(x, y) => format!("move {x:.0} {y:.0}"),
                Mouse::Drag(..) => "drag".into(),
                Mouse::Down(x, y, b, n) => format!("down {x:.0} {y:.0} {b:?} {n}"),
                Mouse::Up(.., n) => format!("up {n}"),
                Mouse::Scroll(x, y) => format!("scroll {x} {y}"),
            })
        }
        fn write(&self, c: char) -> Result<(), String> {
            self.note(c.into())
        }
        fn press(&self, mods: Mods, key: Key) -> Result<(), String> {
            self.note(format!("{}{key:?}", if mods.ctrl { "ctrl+" } else { "" }))
        }
        fn in_password(&self) -> bool {
            self.0.password.load(Ordering::SeqCst)
        }
        fn open(&self, target: &Target) -> Result<(), String> {
            self.note(match target {
                Target::Page(u) => format!("page {u}"),
                Target::Program(p) => format!("program {p}"),
            })
        }
        fn shell(&self, command: &str) -> Command {
            let mut c = Command::new(if cfg!(windows) { "cmd" } else { "sh" });
            c.args([if cfg!(windows) { "/C" } else { "-c" }, command]);
            c
        }
        fn kill(&self, child: &mut Child) {
            let _ = child.kill();
        }
        fn watch(&self, tell: Sender<Touch>) -> Result<Box<dyn Send>, String> {
            self.0.listening.store(true, Ordering::SeqCst);
            *self.0.tell.lock().unwrap() = Some(tell);
            Ok(Box::new(Listening(self.0.clone())))
        }
    }

    struct Nobody;
    impl Face for Nobody {
        fn changed(&self) {}
        fn is_stop(&self, x: f64, y: f64) -> bool {
            (x, y) == (700.0, 30.0)
        }
        fn make_way(&self, _: f64, _: f64) {}
        fn step_aside(&self, _: bool) {}
    }

    fn core() -> (Arc<Core>, Arc<Seen>) {
        let seen = Arc::new(Seen::default());
        let mut core = Core::new(Box::new(Pretend(seen.clone())), Box::new(Nobody));
        core.pause = Duration::from_millis(250);
        (Arc::new(core), seen)
    }

    fn ask(core: &Arc<Core>, action: &str, args: Value) -> Value {
        ask_as(core, CHAT, GRANT, action, args)
    }

    fn ask_as(core: &Arc<Core>, chat: &str, grant: &str, action: &str, args: Value) -> Value {
        core.handle(&json!({ "action": action, "chat": chat, "grant": grant, "payload": args }))
    }

    /// Runs the command and answers the question it leads to.
    fn answered(core: &Arc<Core>, action: &str, args: Value, answer: Answer) -> Value {
        let other = core.clone();
        let action = action.to_string();
        let run = std::thread::spawn(move || ask(&other, &action, args));
        core.answer(wait_for_question(core), answer);
        run.join().unwrap()
    }

    fn wait_for_question(core: &Core) -> u64 {
        for _ in 0..200 {
            if let Some((id, _)) = core.view().question {
                return id;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        panic!("no question");
    }

    fn started() -> (Arc<Core>, Arc<Seen>) {
        let (core, seen) = core();
        let got = answered(&core, "ask", json!({ "title": "Ret arket" }), Answer::Yes);
        assert_eq!(got["ok"], true, "{got}");
        assert_eq!(got["screens"], 2);
        (core, seen)
    }

    #[test]
    fn nothing_happens_without_a_yes() {
        let (core, seen) = core();
        for action in ["screenshot", "click", "type", "key", "open", "run", "confirm", "whatever"] {
            assert_eq!(ask(&core, action, json!({ "x": 1, "y": 1, "text": "a", "command": "echo hi" }))["code"], "ended", "{action}");
        }
        assert_eq!(answered(&core, "ask", json!({}), Answer::No)["code"], "denied");
        assert_eq!(ask(&core, "screenshot", json!({}))["code"], "ended");
        assert_eq!(ask(&core, "ask", json!({ "wait_s": 1 }))["code"], "no_answer");
        assert_eq!(core.view().state, State::Idle);
        assert!(seen.did.lock().unwrap().is_empty() && !seen.listening.load(Ordering::SeqCst));
    }

    #[test]
    fn a_yes_is_for_one_conversation() {
        let (core, _) = started();
        assert_eq!(core.view().title, "Ret arket");
        assert_eq!(ask(&core, "screenshot", json!({}))["ok"], true);
        assert_eq!(ask_as(&core, "bbbb", GRANT, "screenshot", json!({}))["code"], "ended");
        assert_eq!(ask_as(&core, CHAT, "another grant 123456", "screenshot", json!({}))["code"], "ended");
        assert_eq!(ask_as(&core, "bbbb", "another grant 123456", "ask", json!({}))["code"], "busy");
        // Another conversation cannot stop it either
        ask_as(&core, "bbbb", GRANT, "stop", json!({}));
        assert_eq!(core.view().state, State::Active);
        ask(&core, "stop", json!({}));
        assert_eq!(core.view().state, State::Idle);
        assert_eq!(ask(&core, "screenshot", json!({}))["code"], "ended");
    }

    #[test]
    fn clicks_land_where_the_picture_shows_them() {
        let (core, seen) = started();
        assert_eq!(ask(&core, "click", json!({ "x": 5, "y": 5 }))["code"], "look_first");
        let shot = ask(&core, "screenshot", json!({}));
        assert_eq!((&shot["width"], &shot["height"], &shot["screens"]), (&json!(1568), &json!(980), &json!(2)));
        assert_eq!(ask(&core, "click", json!({ "x": 784, "y": 490, "double": true }))["ok"], true);
        assert_eq!(*seen.did.lock().unwrap(), ["move 801 501", "down 801 501 Left 1", "up 1", "down 801 501 Left 2", "up 2"]);
        assert_eq!(ask(&core, "click", json!({ "x": 1568, "y": 5 }))["ok"], false);
        // The other screen, and then a part of it
        ask(&core, "screenshot", json!({ "screen": 2 }));
        let near = ask(&core, "screenshot", json!({ "zoom": [0, 0, 784, 441] }));
        assert_eq!((&near["zoomed"], &near["width"]), (&json!(true), &json!(1568)));
        seen.did.lock().unwrap().clear();
        ask(&core, "click", json!({ "x": 0, "y": 0, "button": "right" }));
        assert_eq!(seen.did.lock().unwrap()[1], "down -1920 0 Right 1");
        assert_eq!(ask(&core, "screenshot", json!({ "screen": 3 }))["ok"], false);
    }

    #[test]
    fn the_user_comes_first() {
        let (core, seen) = started();
        ask(&core, "screenshot", json!({}));
        let tell = seen.tell.lock().unwrap().clone().unwrap();
        tell.send(Touch::Clicked { x: 5.0, y: 5.0 }).unwrap();
        std::thread::sleep(Duration::from_millis(50));
        assert_eq!(core.view().state, State::Paused);
        assert_eq!(ask(&core, "click", json!({ "x": 5, "y": 5 }))["code"], "paused");
        core.tick();
        assert_eq!(core.view().state, State::Paused);
        std::thread::sleep(Duration::from_millis(300));
        core.tick();
        assert_eq!(core.view().state, State::Active);
        // What was on the screen before may be gone
        assert_eq!(ask(&core, "key", json!({ "keys": "enter" }))["code"], "look_first");
        ask(&core, "screenshot", json!({}));
        assert_eq!(ask(&core, "key", json!({ "keys": "ctrl+s" }))["ok"], true);
        assert_eq!(seen.did.lock().unwrap().last().unwrap(), "ctrl+Char('s')");
        tell.send(Touch::Escape).unwrap();
        std::thread::sleep(Duration::from_millis(50));
        assert_eq!(core.view().state, State::Idle);
        assert!(!seen.listening.load(Ordering::SeqCst));
    }

    #[test]
    fn a_click_on_stop_is_heard_whoever_got_it() {
        let (core, seen) = started();
        seen.tell.lock().unwrap().clone().unwrap().send(Touch::Clicked { x: 700.0, y: 30.0 }).unwrap();
        std::thread::sleep(Duration::from_millis(50));
        assert_eq!(core.view().state, State::Idle);
    }

    #[test]
    fn stop_works_in_the_middle_of_a_text() {
        let (core, seen) = started();
        ask(&core, "screenshot", json!({}));
        let other = core.clone();
        let run = std::thread::spawn(move || ask(&other, "type", json!({ "text": "æøå ".repeat(500) })));
        std::thread::sleep(Duration::from_millis(200));
        core.end();
        assert_eq!(run.join().unwrap()["code"], "ended");
        let n = seen.did.lock().unwrap().len();
        assert!(n > 3 && n < 500, "{n}");
    }

    #[test]
    fn secrets_are_left_to_the_user() {
        let (core, seen) = started();
        ask(&core, "screenshot", json!({}));
        assert_eq!(ask(&core, "type", json!({ "text": "4242 4242 4242 4242" }))["code"], "private");
        seen.password.store(true, Ordering::SeqCst);
        assert_eq!(ask(&core, "type", json!({ "text": "hemmelig" }))["code"], "private");
        assert_eq!(ask(&core, "key", json!({ "keys": "enter" }))["code"], "private");
        assert!(seen.did.lock().unwrap().is_empty());
        assert_eq!(ask(&core, "key", json!({ "keys": "tab" }))["ok"], true);
    }

    #[test]
    fn a_locked_screen_ends_it() {
        let (core, seen) = started();
        seen.locked.store(true, Ordering::SeqCst);
        assert_eq!(ask(&core, "screenshot", json!({}))["code"], "locked");
        assert_eq!(core.view().state, State::Idle);
        assert_eq!(ask(&core, "ask", json!({}))["code"], "locked");
        let (core, seen) = started();
        seen.locked.store(true, Ordering::SeqCst);
        core.tick();
        assert_eq!(core.view().state, State::Idle);
    }

    #[test]
    fn it_ends_when_nothing_happens() {
        let seen = Arc::new(Seen::default());
        let mut core = Core::new(Box::new(Pretend(seen)), Box::new(Nobody));
        core.idle = Duration::from_millis(100);
        let core = Arc::new(core);
        answered(&core, "ask", json!({}), Answer::Yes);
        core.tick();
        assert_eq!(core.view().state, State::Active);
        std::thread::sleep(Duration::from_millis(150));
        core.tick();
        assert_eq!(core.view().state, State::Idle);
    }

    #[test]
    fn the_agent_does_not_answer_other_questions_of_the_app() {
        let (core, seen) = started();
        ask(&core, "screenshot", json!({}));
        core.hands_off.store(true, Ordering::Release);
        let before = seen.did.lock().unwrap().len();
        for (action, args) in [("click", json!({ "x": 5, "y": 5 })), ("key", json!({ "keys": "enter" })), ("type", json!({ "text": "a" })), ("open", json!({ "target": "Notes" }))] {
            assert_eq!(ask(&core, action, args)["code"], "asking", "{action}");
        }
        assert_eq!(seen.did.lock().unwrap().len(), before);
        core.hands_off.store(false, Ordering::Release);
        assert_eq!(ask(&core, "click", json!({ "x": 5, "y": 5 }))["ok"], true);
    }

    #[test]
    fn a_question_ends_with_the_connection() {
        let (core, _) = core();
        let other = core.clone();
        let run = std::thread::spawn(move || ask(&other, "ask", json!({})));
        let id = wait_for_question(&core);
        assert_eq!(core.view().state, State::Asking);
        core.end();
        core.answer(id, Answer::Yes);
        assert_eq!(run.join().unwrap()["code"], "ended");
        assert_eq!(core.view().state, State::Idle);
    }

    #[test]
    fn every_command_is_approved_until_the_user_says_all() {
        let (core, _) = started();
        assert_eq!(answered(&core, "run", json!({ "command": "echo a" }), Answer::No)["code"], "denied");
        let got = answered(&core, "run", json!({ "command": "echo hej; exit 3" }), Answer::Yes);
        assert_eq!(got["ok"], true, "{got}");
        assert!(got["output"].as_str().unwrap().starts_with("hej"));
        let other = core.clone();
        let run = std::thread::spawn(move || ask(&other, "run", json!({ "command": "echo b" })));
        let id = wait_for_question(&core);
        assert_eq!(core.view().question.unwrap().1, Question::Command("echo b".into()));
        // While it waits, the agent cannot do anything, so it cannot press Yes itself
        assert_eq!(ask(&core, "click", json!({ "x": 5, "y": 5 }))["code"], "asking");
        core.answer(id, Answer::AllCommands);
        assert_eq!(run.join().unwrap()["code"], 0);
        assert_eq!(ask(&core, "run", json!({ "command": "echo c" }))["ok"], true);
        assert_eq!(ask(&core, "run", json!({ "command": "echo \u{202e}c" }))["ok"], false);
        // Only this time
        core.end();
        let other = core.clone();
        let run = std::thread::spawn(move || ask(&other, "ask", json!({})));
        core.answer(wait_for_question(&core), Answer::Yes);
        run.join().unwrap();
        assert_eq!(answered(&core, "run", json!({ "command": "echo a" }), Answer::No)["code"], "denied");
    }

    #[cfg(unix)]
    #[test]
    fn a_command_stops_with_the_rest() {
        let (core, _) = started();
        assert_eq!(answered(&core, "run", json!({ "command": "sleep 20", "seconds": 1 }), Answer::AllCommands)["code"], "too_long");
        let other = core.clone();
        let run = std::thread::spawn(move || ask(&other, "run", json!({ "command": "sleep 20" })));
        std::thread::sleep(Duration::from_millis(200));
        core.end();
        assert_eq!(run.join().unwrap()["code"], "ended");
    }

    #[test]
    fn a_step_that_matters_gets_its_own_yes() {
        let (core, _) = started();
        assert_eq!(answered(&core, "confirm", json!({ "text": "Må jeg sende mailen?" }), Answer::No)["code"], "denied");
        assert_eq!(answered(&core, "confirm", json!({ "text": "Må jeg sende mailen?" }), Answer::Yes)["ok"], true);
    }
}
