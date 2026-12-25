//! How an ESP32 is started again through the two lines DTR and RTS, with the same steps and the same times as esptool:
//! `classic_bootloader_reset`, `unix_tight_bootloader_reset`, `usb_jtag_bootloader_reset` and `hard_reset`, and the
//! order they are tried in from `_construct_reset_strategy_sequence`.
//!
//! It has to happen here and not from the hub, because the times are too short to be sent over a network.

use std::io::Result;
use std::time::{Duration, Instant};

use super::port::Line;

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Mode {
    /// Starts the program on it
    Run,
    /// Waits for a new program
    Boot,
}

/// How many times it is tried when the device goes away in the middle
pub const TRIES: u8 = 3;

const HOLD: Duration = Duration::from_millis(100);
const USB: Duration = Duration::from_millis(200);
const RELEASE: Duration = Duration::from_millis(50);
const LONG_RELEASE: Duration = Duration::from_millis(550);

/// Boards differ, so esptool goes through four ways one after the other when a chip does not answer. Here the next way
/// is taken when the same is asked for again right after.
#[derive(Default)]
pub struct Turns(Option<(Instant, u8)>);

impl Turns {
    pub fn next(&mut self, mode: Mode, now: Instant) -> u8 {
        if mode == Mode::Run {
            self.0 = None;
            return 0;
        }
        let turn = match self.0 {
            Some((last, turn)) if now.duration_since(last) < Duration::from_secs(15) => (turn + 1) % 4,
            _ => 0,
        };
        self.0 = Some((now, turn));
        turn
    }
}

/// Pyserial's RTS: some programs in Windows only pass it on when DTR is set again after it.
fn rts(line: &dyn Line, on: bool, dtr: bool) -> Result<()> {
    line.rts(on)?;
    line.dtr(dtr)
}

/// `dtr` is how that line is now. A stop in the middle only skips the waiting, so the chip is never left held down.
pub fn run(line: &dyn Line, mode: Mode, jtag: bool, turn: u8, dtr: bool, stop: &dyn Fn() -> bool) -> Result<()> {
    let nap = |time: Duration| {
        if !stop() {
            std::thread::sleep(time);
        }
    };
    match (mode, jtag) {
        (Mode::Run, true) => {
            line.dtr(false)?;
            rts(line, true, false)?;
            nap(USB);
            rts(line, false, false)?;
            nap(USB);
            Ok(())
        }
        (Mode::Run, false) => {
            line.dtr(false)?;
            rts(line, true, false)?;
            nap(HOLD);
            rts(line, false, false)
        }
        (Mode::Boot, true) => {
            rts(line, false, dtr)?;
            line.dtr(false)?;
            nap(HOLD);
            line.dtr(true)?;
            rts(line, false, true)?;
            nap(HOLD);
            // Through both on and not through both off
            rts(line, true, true)?;
            line.dtr(false)?;
            rts(line, true, false)?;
            nap(HOLD);
            line.dtr(false)?;
            rts(line, false, false)
        }
        (Mode::Boot, false) => {
            let release = if turn % 2 == 0 { RELEASE } else { LONG_RELEASE };
            if turn < 2 && line.both(false, false).is_ok() {
                line.both(true, true)?;
                line.both(false, true)?;
                nap(HOLD);
                line.both(true, false)?;
                nap(release);
                line.both(false, false)?;
                return line.dtr(false);
            }
            line.dtr(false)?;
            rts(line, true, false)?;
            nap(HOLD);
            line.dtr(true)?;
            rts(line, false, true)?;
            nap(release);
            line.dtr(false)
        }
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use super::super::port::{Setup, Signals};
    use super::*;

    /// Writes down what the lines are after each step, and how long they stay so.
    struct Pins {
        together: bool,
        seen: Mutex<Vec<(u8, u8, Instant)>>,
    }

    impl Pins {
        fn put(&self, dtr: Option<bool>, rts: Option<bool>) -> Result<()> {
            let mut seen = self.seen.lock().unwrap();
            let (d, r, _) = *seen.last().unwrap();
            let now = (dtr.map_or(d, u8::from), rts.map_or(r, u8::from));
            if now != (d, r) {
                seen.push((now.0, now.1, Instant::now()));
            }
            Ok(())
        }
    }

    impl Line for Pins {
        fn read(&self, _: &mut dyn FnMut(&[u8])) -> Result<()> {
            Ok(())
        }
        fn write(&self, data: &[u8]) -> Result<usize> {
            Ok(data.len())
        }
        fn set(&self, _: &Setup) -> Result<()> {
            Ok(())
        }
        fn dtr(&self, on: bool) -> Result<()> {
            self.put(Some(on), None)
        }
        fn rts(&self, on: bool) -> Result<()> {
            self.put(None, Some(on))
        }
        fn both(&self, dtr: bool, rts: bool) -> Result<()> {
            if self.together { self.put(Some(dtr), Some(rts)) } else { Err(std::io::ErrorKind::Unsupported.into()) }
        }
        fn hold(&self, _: bool) -> Result<()> {
            Ok(())
        }
        fn signals(&self) -> Result<Signals> {
            Ok(Signals::default())
        }
        fn purge(&self, _: bool, _: bool) -> Result<()> {
            Ok(())
        }
        fn drained(&self) -> bool {
            true
        }
    }

    /// (DTR, RTS, tenths of a second), without the steps that are over at once
    fn steps(mode: Mode, jtag: bool, turn: u8, together: bool) -> Vec<(u8, u8, u32)> {
        let pins = Pins { together, seen: Mutex::new(vec![(1, 1, Instant::now())]) };
        run(&pins, mode, jtag, turn, true, &|| false).unwrap();
        let seen = pins.seen.into_inner().unwrap();
        let end = Instant::now();
        seen.iter().enumerate().map(|(i, s)| (s.0, s.1, (seen.get(i + 1).map_or(end, |n| n.2) - s.2).as_millis() as u32 / 45 * 45)).collect()
    }

    /// A busy machine sleeps too long now and then. The chip does not mind a longer pause, but it does mind a shorter one.
    fn check(mode: Mode, jtag: bool, turn: u8, together: bool, want: &[(u8, u8, u32)]) {
        let seen = steps(mode, jtag, turn, together);
        let pins = |steps: &[(u8, u8, u32)]| steps.iter().map(|s| (s.0, s.1)).collect::<Vec<_>>();
        assert_eq!(pins(&seen), pins(want));
        assert!(seen.iter().zip(want).all(|(s, w)| s.2 >= w.2), "{seen:?} is shorter than {want:?}");
        if !cfg!(target_os = "macos") {
            assert_eq!(seen, want);
        }
    }

    #[test]
    fn the_steps_are_those_of_esptool() {
        // EN is held down while only RTS is on, and the boot pin while only DTR is on
        check(Mode::Boot, false, 0, true, &[(1, 1, 0), (0, 0, 0), (1, 1, 0), (0, 1, 90), (1, 0, 45), (0, 0, 0)]);
        check(Mode::Boot, false, 0, false, &[(1, 1, 0), (0, 1, 90), (1, 1, 0), (1, 0, 45), (0, 0, 0)]);
        check(Mode::Boot, false, 3, true, &[(1, 1, 0), (0, 1, 90), (1, 1, 0), (1, 0, 540), (0, 0, 0)]);
        check(Mode::Boot, true, 0, true, &[(1, 1, 0), (1, 0, 0), (0, 0, 90), (1, 0, 90), (1, 1, 0), (0, 1, 90), (0, 0, 0)]);
        check(Mode::Run, false, 0, true, &[(1, 1, 0), (0, 1, 90), (0, 0, 0)]);
        check(Mode::Run, true, 0, true, &[(1, 1, 0), (0, 1, 180), (0, 0, 180)]);
    }

    #[test]
    fn the_next_way_is_tried_when_it_is_asked_for_again() {
        let (mut turns, now) = (Turns::default(), Instant::now());
        let at = |s| now + Duration::from_secs(s);
        assert_eq!([turns.next(Mode::Boot, at(0)), turns.next(Mode::Boot, at(2)), turns.next(Mode::Boot, at(4))], [0, 1, 2]);
        assert_eq!(turns.next(Mode::Boot, at(60)), 0);
        assert_eq!((turns.next(Mode::Boot, at(61)), turns.next(Mode::Run, at(62)), turns.next(Mode::Boot, at(63))), (1, 0, 0));
    }
}
