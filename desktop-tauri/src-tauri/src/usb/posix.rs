//! An open port on the Mac. Also on Linux, where the rest is tried out.
//!
//! The crate opens it and sets it up. Reading and writing go straight to the system, because they happen on two threads
//! at the same time and neither may wait for the other.

use std::io::{Error, ErrorKind, Result};
use std::os::fd::{AsRawFd, RawFd};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use serialport::{ClearBuffer, SerialPort, TTYPort};

use super::port::{Line, Setup, Signals};

pub struct Tty {
    port: Mutex<TTYPort>,
    /// Belongs to `port`, which closes it
    fd: RawFd,
    /// Held while something is read and passed on, so nothing old comes after a purge
    gate: Mutex<()>,
    /// Let go of when the port is closed
    pub held: Option<Box<dyn Send + Sync>>,
}

/// The pretended ports in the tests are pseudo terminals, and on macOS they cannot be given a speed. 0 leaves it out.
fn speed(how: &Setup) -> u32 {
    if cfg!(all(test, target_os = "macos")) { 0 } else { how.baud }
}

impl Tty {
    pub fn open(path: &str, how: &Setup) -> Result<Tty> {
        // Exclusive, so no other program gets half of what is said
        let port = serialport::new(path, speed(how)).data_bits(how.bits).parity(how.parity).stop_bits(how.stop).timeout(Duration::from_millis(500)).open_native()?;
        let fd = port.as_raw_fd();
        // SAFETY: a descriptor that is open, and no pointers.
        let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
        if flags < 0 || unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) } < 0 {
            return Err(Error::last_os_error());
        }
        Ok(Tty { port: Mutex::new(port), fd, gate: Mutex::default(), held: None })
    }

    fn port(&self) -> MutexGuard<'_, TTYPort> {
        self.port.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn pin(&self, pin: libc::c_int, on: bool) -> Result<()> {
        // SAFETY: reads one number of ours.
        if unsafe { libc::ioctl(self.fd, if on { libc::TIOCMBIS } else { libc::TIOCMBIC }, &pin) } < 0 { Err(Error::last_os_error()) } else { Ok(()) }
    }

    /// What it is ready for, or nothing when the time is up.
    fn wait(&self, what: libc::c_short, millis: i32) -> Result<libc::c_short> {
        let mut one = libc::pollfd { fd: self.fd, events: what, revents: 0 };
        // SAFETY: a list of one that lives through the call.
        match unsafe { libc::poll(&mut one, 1, millis) } {
            0 => Ok(0),
            n if n < 0 => match Error::last_os_error() {
                e if e.kind() == ErrorKind::Interrupted => Ok(0),
                e => Err(e),
            },
            _ if one.revents & libc::POLLNVAL != 0 => Err(ErrorKind::BrokenPipe.into()),
            _ => Ok(one.revents),
        }
    }
}

/// The number from a call, or nothing when there is just nothing right now.
fn count(n: isize) -> Result<Option<usize>> {
    if n >= 0 {
        return Ok(Some(n as usize));
    }
    match Error::last_os_error() {
        e if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::Interrupted) => Ok(None),
        e => Err(e),
    }
}

impl Line for Tty {
    fn read(&self, got: &mut dyn FnMut(&[u8])) -> Result<()> {
        let ready = self.wait(libc::POLLIN, 100)?;
        if ready == 0 {
            return Ok(());
        }
        let _gate = self.gate.lock().unwrap_or_else(|e| e.into_inner());
        let mut room = [0u8; 16 * 1024];
        // SAFETY: the room is ours and has the size that is given.
        match count(unsafe { libc::read(self.fd, room.as_mut_ptr().cast(), room.len()) })? {
            Some(0) => Err(ErrorKind::UnexpectedEof.into()),
            Some(n) => {
                got(&room[..n]);
                Ok(())
            }
            None if ready & (libc::POLLHUP | libc::POLLERR) != 0 => Err(ErrorKind::BrokenPipe.into()),
            None => Ok(()),
        }
    }

    fn write(&self, data: &[u8]) -> Result<usize> {
        let ready = self.wait(libc::POLLOUT, 200)?;
        if ready & libc::POLLOUT == 0 {
            return if ready & (libc::POLLHUP | libc::POLLERR) != 0 { Err(ErrorKind::BrokenPipe.into()) } else { Ok(0) };
        }
        // SAFETY: the data lives through the call and has the size that is given.
        Ok(count(unsafe { libc::write(self.fd, data.as_ptr().cast(), data.len()) })?.unwrap_or(0))
    }

    fn set(&self, how: &Setup) -> Result<()> {
        let mut port = self.port();
        port.set_data_bits(how.bits)?;
        port.set_parity(how.parity)?;
        port.set_stop_bits(how.stop)?;
        if speed(how) > 0 {
            port.set_baud_rate(how.baud)?;
        }
        Ok(())
    }

    fn dtr(&self, on: bool) -> Result<()> {
        self.pin(libc::TIOCM_DTR, on)
    }

    fn rts(&self, on: bool) -> Result<()> {
        self.pin(libc::TIOCM_RTS, on)
    }

    /// In one step, as esptool does it, so the chip never sees a moment in between.
    fn both(&self, dtr: bool, rts: bool) -> Result<()> {
        let mut lines: libc::c_int = 0;
        // SAFETY: reads and writes one number of ours.
        if unsafe { libc::ioctl(self.fd, libc::TIOCMGET, &mut lines) } < 0 {
            return Err(Error::last_os_error());
        }
        for (on, line) in [(dtr, libc::TIOCM_DTR), (rts, libc::TIOCM_RTS)] {
            lines = if on { lines | line } else { lines & !line };
        }
        // SAFETY: as above.
        if unsafe { libc::ioctl(self.fd, libc::TIOCMSET, &lines) } < 0 { Err(Error::last_os_error()) } else { Ok(()) }
    }

    fn hold(&self, on: bool) -> Result<()> {
        let port = self.port();
        Ok(if on { port.set_break() } else { port.clear_break() }?)
    }

    fn signals(&self) -> Result<Signals> {
        let mut port = self.port();
        Ok(Signals { cts: port.read_clear_to_send()?, dsr: port.read_data_set_ready()?, ri: port.read_ring_indicator()?, cd: port.read_carrier_detect()? })
    }

    fn purge(&self, rx: bool, tx: bool) -> Result<()> {
        let what = match (rx, tx) {
            (true, true) => ClearBuffer::All,
            (true, false) => ClearBuffer::Input,
            (false, true) => ClearBuffer::Output,
            (false, false) => return Ok(()),
        };
        let _gate = self.gate.lock().unwrap_or_else(|e| e.into_inner());
        Ok(self.port().clear(what)?)
    }

    fn drained(&self) -> bool {
        self.port().bytes_to_write().map_or(true, |n| n == 0)
    }
}
