//! One open port. A thread writes and does everything else in the order it came, and another one reads, so an answer
//! from the device is on its way at once whatever is being sent. The number of the port stays the same when the device
//! goes away and comes back, which an ESP32 does each time it starts.

use std::io::{Error, ErrorKind, Result};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use serialport::{DataBits, Parity, StopBits};

use super::core::{Done, No};
use super::reset::{self, Mode, Turns};

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Setup {
    pub baud: u32,
    pub bits: DataBits,
    pub parity: Parity,
    pub stop: StopBits,
}

impl Setup {
    /// What the hub asks for. What it does not mention stays as it is.
    pub fn changed(self, args: &Value) -> std::result::Result<Setup, No> {
        let no = |what: &str| ("args", format!("Porten kan ikke sættes til {what}"));
        let mut how = self;
        if !args["baud"].is_null() {
            how.baud = args["baud"].as_u64().filter(|b| (50..=12_000_000).contains(b)).ok_or_else(|| no(&format!("hastigheden {}", args["baud"])))? as u32;
        }
        if !args["bits"].is_null() {
            how.bits = match args["bits"].as_u64() {
                Some(5) => DataBits::Five,
                Some(6) => DataBits::Six,
                Some(7) => DataBits::Seven,
                Some(8) => DataBits::Eight,
                _ => return Err(no(&format!("{} bits", args["bits"]))),
            };
        }
        if !args["parity"].is_null() {
            how.parity = match args["parity"].as_str() {
                Some("N" | "n") => Parity::None,
                Some("E" | "e") => Parity::Even,
                Some("O" | "o") => Parity::Odd,
                _ => return Err(no(&format!("pariteten {}", args["parity"]))),
            };
        }
        if !args["stop"].is_null() {
            how.stop = match args["stop"].as_f64() {
                Some(1.0) => StopBits::One,
                Some(2.0) => StopBits::Two,
                _ => return Err(no(&format!("{} stopbits", args["stop"]))),
            };
        }
        Ok(how)
    }
}

impl Default for Setup {
    fn default() -> Setup {
        Setup { baud: 115_200, bits: DataBits::Eight, parity: Parity::None, stop: StopBits::One }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Signals {
    pub cts: bool,
    pub dsr: bool,
    pub ri: bool,
    pub cd: bool,
}

/// An open port on this system. Used from two threads at the same time. It is closed when it is dropped.
pub trait Line: Send + Sync {
    /// Waits a moment for something to come and passes it on. An error means that the device is gone.
    fn read(&self, got: &mut dyn FnMut(&[u8])) -> Result<()>;
    /// How much was taken, which is nothing when the device is busy for a moment
    fn write(&self, data: &[u8]) -> Result<usize>;
    fn set(&self, how: &Setup) -> Result<()>;
    fn dtr(&self, on: bool) -> Result<()>;
    fn rts(&self, on: bool) -> Result<()>;
    /// Both at the very same time, or an error where that cannot be done
    fn both(&self, dtr: bool, rts: bool) -> Result<()>;
    fn hold(&self, on: bool) -> Result<()>;
    fn signals(&self) -> Result<Signals>;
    /// After this nothing comes that was there before
    fn purge(&self, rx: bool, tx: bool) -> Result<()>;
    /// Everything that was taken has left
    fn drained(&self) -> bool;
}

/// What a port has to tell.
pub enum Told {
    Data(Vec<u8>),
    Written(usize),
    Gone,
    Back,
}

pub type Reply = Box<dyn FnOnce(Done) + Send>;
pub type Tell = Arc<dyn Fn(Told) + Send + Sync>;
/// Opens the port at this place
pub type Open = Box<dyn Fn(&str, &Setup) -> Result<Arc<dyn Line>> + Send>;

enum Job {
    /// With the number of purges there had been when it came
    Data(Vec<u8>, u64),
    Set(Value, Reply),
    Lines { dtr: Option<bool>, rts: Option<bool>, hold: Option<bool>, reply: Reply },
    Purge(bool, bool, Reply),
    Reset(Mode, Reply),
    /// The line with this number does not work any more
    Lost(u64),
    /// The device is here, at this place and with this number
    Here(String, bool),
    Close,
}

#[derive(Default)]
struct Shared {
    /// Closed, so nothing more is sent
    stop: AtomicBool,
    away: AtomicBool,
    purges: AtomicU64,
}

pub struct Port {
    pub handle: u32,
    jobs: Sender<Job>,
    shared: Arc<Shared>,
    worker: Option<JoinHandle<()>>,
}

/// How long the rest may take to get away when a port is closed
const LAST: Duration = Duration::from_secs(1);
/// How long a reset waits for the device to come back
const PATIENCE: Duration = Duration::from_secs(5);

impl Port {
    /// `jtag` tells whether the device is the ESP32's own USB, which is started again in its own way. `full` tells
    /// whether so much waits to be sent that it is time to read a little slower.
    pub fn start(handle: u32, line: Arc<dyn Line>, how: Setup, jtag: bool, open: Open, tell: Tell, full: impl Fn() -> bool + Send + Sync + 'static) -> Port {
        let (jobs, todo) = channel();
        let shared = Arc::new(Shared::default());
        let mut worker = Worker {
            how,
            // As the system leaves them when a port is opened
            lines: (true, true),
            jtag,
            turns: Turns::default(),
            now: None,
            opened: 0,
            waiting: None,
            open,
            tell,
            full: Arc::new(full),
            jobs: jobs.clone(),
            shared: shared.clone(),
        };
        let worker = std::thread::spawn(move || {
            worker.take(line);
            worker.run(&todo);
            worker.leave();
        });
        Port { handle, jobs, shared, worker: Some(worker) }
    }

    pub fn away(&self) -> bool {
        self.shared.away.load(Ordering::Acquire)
    }

    fn give(&self, job: Job) {
        // The worker only ends when this is dropped
        let _ = self.jobs.send(job);
    }

    pub fn data(&self, bytes: Vec<u8>) {
        self.give(Job::Data(bytes, self.shared.purges.load(Ordering::Acquire)));
    }

    pub fn set(&self, args: &Value, reply: Reply) {
        self.give(Job::Set(args.clone(), reply));
    }

    pub fn lines(&self, args: &Value, reply: Reply) {
        self.give(Job::Lines { dtr: args["dtr"].as_bool(), rts: args["rts"].as_bool(), hold: args["brk"].as_bool(), reply });
    }

    pub fn purge(&self, rx: bool, tx: bool, reply: Reply) {
        if tx {
            // Seen at once, also in the middle of sending
            self.shared.purges.fetch_add(1, Ordering::AcqRel);
        }
        self.give(Job::Purge(rx, tx, reply));
    }

    pub fn reset(&self, mode: Mode, reply: Reply) {
        self.give(Job::Reset(mode, reply));
    }

    /// The device sits here now. Opens it again if it has been away.
    pub fn here(&self, place: &str, jtag: bool) {
        self.give(Job::Here(place.into(), jtag));
    }

    /// The device is not there any more, whatever the port says.
    pub fn lost(&self) {
        self.give(Job::Lost(u64::MAX));
    }

    /// Nothing more is read or sent from now on. Dropping it waits for the worker.
    pub fn halt(&self) {
        self.shared.stop.store(true, Ordering::Release);
        self.give(Job::Close);
    }

    /// Sends the last of it and lets go. What does not get away in a second is dropped.
    pub fn close(mut self) {
        self.give(Job::Close);
        if let Some(worker) = self.worker.take() {
            let until = Instant::now() + LAST;
            while !worker.is_finished() && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(5));
            }
            self.shared.stop.store(true, Ordering::Release);
            let _ = worker.join();
        }
    }
}

impl Drop for Port {
    /// At once, for when the user has said stop.
    fn drop(&mut self) {
        self.shared.stop.store(true, Ordering::Release);
        self.give(Job::Close);
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

struct Open1 {
    line: Arc<dyn Line>,
    done: Arc<AtomicBool>,
    reader: JoinHandle<()>,
}

struct Worker {
    how: Setup,
    lines: (bool, bool),
    jtag: bool,
    turns: Turns,
    now: Option<Open1>,
    /// How many times it has been opened
    opened: u64,
    /// A reset that waits for the device to come back: how many tries are left, and until when
    waiting: Option<(Mode, u8, Instant, Reply)>,
    open: Open,
    tell: Tell,
    full: Arc<dyn Fn() -> bool + Send + Sync>,
    jobs: Sender<Job>,
    shared: Arc<Shared>,
}

fn gone() -> No {
    ("gone", "Enheden er væk lige nu. Den bruges igen, så snart den er tilbage".into())
}

fn failed(e: &Error) -> No {
    ("failed", format!("Enheden tog ikke imod det: {e}"))
}

/// The device has no such lines. Nothing is wrong with the connection.
fn cannot(e: &Error) -> bool {
    let codes: &[i32] = if cfg!(windows) { &[1, 50, 87] } else { &[22, 25] };
    e.raw_os_error().is_some_and(|code| codes.contains(&code))
}

impl Worker {
    fn run(&mut self, todo: &Receiver<Job>) {
        loop {
            let job = match &self.waiting {
                None => todo.recv().map_err(|_| RecvTimeoutError::Disconnected),
                Some((_, _, until, _)) => todo.recv_timeout(until.saturating_duration_since(Instant::now())),
            };
            match job {
                Err(RecvTimeoutError::Timeout) => {
                    if let Some((_, _, _, reply)) = self.waiting.take() {
                        reply(Err(("gone", "Enheden kom ikke tilbage efter genstarten".into())));
                    }
                }
                Err(RecvTimeoutError::Disconnected) | Ok(Job::Close) => return,
                Ok(job) => self.do_it(job),
            }
            if self.shared.stop.load(Ordering::Acquire) {
                return;
            }
        }
    }

    fn do_it(&mut self, job: Job) {
        match job {
            Job::Data(bytes, purges) => self.write(&bytes, purges),
            Job::Set(args, reply) => reply(match self.how.changed(&args) {
                Err(no) => Err(no),
                // Kept for when it is back
                Ok(how) if self.now.is_none() => {
                    self.how = how;
                    Ok(json!({}))
                }
                Ok(how) => match self.now.as_ref().map_or(Ok(()), |n| if how == self.how { Ok(()) } else { n.line.set(&how) }) {
                    Ok(()) => {
                        self.how = how;
                        Ok(json!({}))
                    }
                    Err(e) => Err(failed(&e)),
                },
            }),
            Job::Lines { dtr, rts, hold, reply } => {
                let before = self.lines;
                self.lines = (dtr.unwrap_or(before.0), rts.unwrap_or(before.1));
                let Some(now) = &self.now else {
                    return reply(Ok(json!({})));
                };
                let line = now.line.as_ref();
                let set = match (dtr, rts) {
                    (Some(d), Some(r)) => line.both(d, r).or_else(|_| line.dtr(d).and_then(|()| line.rts(r))),
                    (Some(d), None) => line.dtr(d),
                    (None, Some(r)) => line.rts(r),
                    (None, None) => Ok(()),
                };
                reply(match set.and_then(|()| hold.map_or(Ok(()), |h| line.hold(h))) {
                    // Not every device has these
                    Ok(()) => Ok(line.signals().map_or(json!({}), |s| json!({ "cts": s.cts, "dsr": s.dsr, "ri": s.ri, "cd": s.cd }))),
                    Err(e) => Err(failed(&e)),
                });
            }
            Job::Purge(rx, tx, reply) => reply(match self.now.as_ref().map_or(Ok(()), |n| n.line.purge(rx, tx)) {
                Ok(()) => Ok(json!({})),
                Err(e) => Err(failed(&e)),
            }),
            Job::Reset(mode, reply) => {
                if let Some((_, _, _, old)) = self.waiting.take() {
                    old(Err(gone()));
                }
                self.reset(mode, reset::TRIES, reply);
            }
            Job::Lost(number) => {
                if self.now.is_some() && (number == u64::MAX || number == self.opened) {
                    self.lose();
                }
            }
            Job::Here(place, jtag) => {
                if self.now.is_some() {
                    return;
                }
                self.jtag = jtag;
                // Right after it has come the system may not be done with it. Then it is tried again in a moment.
                let Ok(line) = (self.open)(&place, &self.how) else {
                    return;
                };
                let (dtr, rts) = self.lines;
                let _ = line.both(dtr, rts).or_else(|_| line.dtr(dtr).and_then(|()| line.rts(rts)));
                self.take(line);
                (self.tell)(Told::Back);
                if let Some((mode, tries, _, reply)) = self.waiting.take() {
                    self.reset(mode, tries, reply);
                }
            }
            Job::Close => {}
        }
    }

    fn write(&mut self, bytes: &[u8], purges: u64) {
        let mut rest = bytes;
        while let (false, Some(now)) = (rest.is_empty(), &self.now) {
            if self.shared.stop.load(Ordering::Acquire) || self.shared.purges.load(Ordering::Acquire) != purges {
                break;
            }
            match now.line.write(rest) {
                Ok(0) => {}
                Ok(n) => {
                    rest = &rest[n..];
                    (self.tell)(Told::Written(n));
                }
                Err(_) => self.lose(),
            }
        }
        // What nobody gets is also done with, or the hub would wait for it
        if !rest.is_empty() {
            (self.tell)(Told::Written(rest.len()));
        }
    }

    fn reset(&mut self, mode: Mode, tries: u8, reply: Reply) {
        let done = match &self.now {
            None => Err(ErrorKind::NotConnected.into()),
            Some(now) => {
                let stop = &self.shared.stop;
                reset::run(now.line.as_ref(), mode, self.jtag, self.turns.next(mode, Instant::now()), self.lines.0, &|| stop.load(Ordering::Acquire))
            }
        };
        match done {
            Ok(()) => {
                self.lines = (false, false);
                reply(Ok(json!({})));
            }
            Err(e) if cannot(&e) => reply(Err(("failed", "Enheden kan ikke startes igen herfra. Brug knappen på den".into()))),
            // As esptool: the device may leave in the middle of it, and then it is done once more when it is back
            Err(_) if tries > 1 => {
                self.lines = (false, false);
                self.lose();
                self.waiting = Some((mode, tries - 1, Instant::now() + PATIENCE, reply));
            }
            Err(e) => reply(Err(failed(&e))),
        }
    }

    /// Begins to use a line that has been opened.
    fn take(&mut self, line: Arc<dyn Line>) {
        self.opened += 1;
        let (number, done) = (self.opened, Arc::new(AtomicBool::new(false)));
        let (reading, over, tell, full, jobs) = (line.clone(), done.clone(), self.tell.clone(), self.full.clone(), self.jobs.clone());
        let reader = std::thread::spawn(move || {
            while !over.load(Ordering::Acquire) {
                if full() {
                    std::thread::sleep(Duration::from_millis(2));
                } else if reading.read(&mut |bytes| tell(Told::Data(bytes.to_vec()))).is_err() {
                    let _ = jobs.send(Job::Lost(number));
                    return;
                }
            }
        });
        self.now = Some(Open1 { line, done, reader });
        self.shared.away.store(false, Ordering::Release);
    }

    fn lose(&mut self) {
        if self.now.is_some() {
            self.let_go();
            self.shared.away.store(true, Ordering::Release);
            (self.tell)(Told::Gone);
        }
    }

    fn let_go(&mut self) {
        if let Some(now) = self.now.take() {
            now.done.store(true, Ordering::Release);
            let _ = now.reader.join();
        }
    }

    fn leave(&mut self) {
        if let Some((_, _, _, reply)) = self.waiting.take() {
            reply(Err(("gone", "Forbindelsen til enheden er lukket".into())));
        }
        if let Some(now) = &self.now {
            let until = Instant::now() + LAST;
            while !self.shared.stop.load(Ordering::Acquire) && !now.line.drained() && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(5));
            }
            // Otherwise the system may keep the port for half a minute to get the last of it away
            let _ = now.line.purge(false, true);
        }
        self.let_go();
    }
}
