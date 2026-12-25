//! What is plugged into a Windows computer, and its open ports.
//!
//! A port is opened so that reading and writing can happen at the same time. Opened in the simple way, Windows lets
//! one wait for the other, and each small message would have to wait for a read that has nothing to read.

use std::collections::HashMap;
use std::io::{Error, ErrorKind, Result};
use std::mem::size_of;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::Duration;

use serialport::{DataBits, Parity, StopBits};
use windows::core::{w, GUID, HSTRING, PCWSTR};
use windows::Win32::Devices::Communication::{
    ClearCommBreak, ClearCommError, EscapeCommFunction, GetCommModemStatus, GetCommState, PurgeComm, SetCommBreak, SetCommState, SetCommTimeouts, SetupComm, CLRDTR, CLRRTS,
    COMMTIMEOUTS, COMSTAT, DCB, DCB_PARITY, DCB_STOP_BITS, MODEM_STATUS_FLAGS, MS_CTS_ON, MS_DSR_ON, MS_RING_ON, MS_RLSD_ON, PURGE_COMM_FLAGS, PURGE_RXABORT, PURGE_RXCLEAR,
    PURGE_TXABORT, PURGE_TXCLEAR, SETDTR, SETRTS,
};
use windows::Win32::Devices::DeviceAndDriverInstallation::{
    CM_Get_Parent, CM_Request_Device_EjectW, SetupDiDestroyDeviceInfoList, SetupDiEnumDeviceInfo, SetupDiEnumDeviceInterfaces, SetupDiGetClassDevsW, SetupDiGetDeviceInstanceIdW,
    SetupDiGetDeviceInterfaceDetailW, SetupDiGetDevicePropertyW, SetupDiGetDeviceRegistryPropertyW, SetupDiOpenDevRegKey, CM_DEVCAP_REMOVABLE, CR_SUCCESS, DICS_FLAG_GLOBAL,
    DIGCF_ALLCLASSES, DIGCF_DEVICEINTERFACE, DIGCF_PRESENT, DIREG_DEV, GUID_DEVCLASS_PORTS, HDEVINFO, PNP_VETO_TYPE, SETUP_DI_GET_CLASS_DEVS_FLAGS, SETUP_DI_REGISTRY_PROPERTY,
    SPDRP_CAPABILITIES, SPDRP_COMPATIBLEIDS, SPDRP_FRIENDLYNAME, SPDRP_LOCATION_PATHS, SP_DEVICE_INTERFACE_DATA, SP_DEVICE_INTERFACE_DETAIL_DATA_W, SP_DEVINFO_DATA,
};
use windows::Win32::Devices::Properties::{DEVPKEY_Device_BusReportedDeviceDesc, DEVPROPTYPE};
use windows::Win32::Foundation::{CloseHandle, ERROR_IO_PENDING, ERROR_OPERATION_ABORTED, GENERIC_READ, GENERIC_WRITE, HANDLE, WAIT_TIMEOUT};
use windows::Win32::Storage::FileSystem::{
    CreateFileW, GetDiskFreeSpaceExW, GetLogicalDrives, GetVolumeInformationW, ReadFile, WriteFile, FILE_FLAG_OVERLAPPED, FILE_FLAGS_AND_ATTRIBUTES, FILE_SHARE_MODE, FILE_SHARE_READ,
    FILE_SHARE_WRITE, OPEN_EXISTING,
};
use windows::Win32::System::Diagnostics::Debug::{SetThreadErrorMode, SEM_FAILCRITICALERRORS};
use windows::Win32::System::Ioctl::{GUID_DEVINTERFACE_DISK, IOCTL_STORAGE_GET_DEVICE_NUMBER, STORAGE_DEVICE_NUMBER};
use windows::Win32::System::Registry::{RegCloseKey, RegQueryValueExW, KEY_READ};
use windows::Win32::System::Threading::{CreateEventW, WaitForSingleObject};
use windows::Win32::System::IO::{CancelIoEx, DeviceIoControl, GetOverlappedResult, OVERLAPPED};

use super::core::Machine;
use super::port::{Line, Setup, Signals};
use super::rules::{is_for_hands, Found, Kind};
use crate::control::{self, core::Machine as _};

pub struct This;

// --- What is there ---

/// A list of devices from Windows.
struct Devices(HDEVINFO);

impl Drop for Devices {
    fn drop(&mut self) {
        // SAFETY: given to us, and let go of once.
        let _ = unsafe { SetupDiDestroyDeviceInfoList(self.0) };
    }
}

fn chars(text: &[u16]) -> String {
    String::from_utf16_lossy(&text[..text.iter().position(|c| *c == 0).unwrap_or(text.len())])
}

impl Devices {
    fn new(class: Option<&GUID>, bus: PCWSTR, how: SETUP_DI_GET_CLASS_DEVS_FLAGS) -> Option<Devices> {
        // SAFETY: the class and the name live through the call.
        unsafe { SetupDiGetClassDevsW(class.map(|c| c as *const GUID), bus, None, how | DIGCF_PRESENT) }.ok().map(Devices)
    }

    fn all(&self) -> Vec<SP_DEVINFO_DATA> {
        let mut all = Vec::new();
        loop {
            let mut one = SP_DEVINFO_DATA { cbSize: size_of::<SP_DEVINFO_DATA>() as u32, ..Default::default() };
            // SAFETY: the list is open, and the room is ours and has the size it says.
            if unsafe { SetupDiEnumDeviceInfo(self.0, all.len() as u32, &mut one) }.is_err() {
                return all;
            }
            all.push(one);
        }
    }

    /// Its name in the system, which tells the bus, the numbers and the serial number.
    fn id(&self, one: &SP_DEVINFO_DATA) -> String {
        let mut room = [0u16; 400];
        // SAFETY: as above.
        if unsafe { SetupDiGetDeviceInstanceIdW(self.0, one, Some(&mut room), None) }.is_err() {
            return String::new();
        }
        chars(&room).to_uppercase()
    }

    fn raw(&self, one: &SP_DEVINFO_DATA, what: SETUP_DI_REGISTRY_PROPERTY) -> Option<Vec<u8>> {
        let (mut room, mut size) = (vec![0u8; 4096], 0);
        // SAFETY: as above.
        unsafe { SetupDiGetDeviceRegistryPropertyW(self.0, one, what, None, Some(&mut room), Some(&mut size)) }.ok()?;
        room.truncate(size as usize);
        Some(room)
    }

    /// One text or several
    fn texts(&self, one: &SP_DEVINFO_DATA, what: SETUP_DI_REGISTRY_PROPERTY) -> Vec<String> {
        let wide: Vec<u16> = self.raw(one, what).unwrap_or_default().chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
        wide.split(|c| *c == 0).filter(|t| !t.is_empty()).map(String::from_utf16_lossy).collect()
    }

    /// What the device calls itself, and not what the driver calls it.
    fn product(&self, one: &SP_DEVINFO_DATA) -> String {
        let (mut room, mut kind) = ([0u8; 512], DEVPROPTYPE::default());
        // SAFETY: as above.
        if unsafe { SetupDiGetDevicePropertyW(self.0, one, &DEVPKEY_Device_BusReportedDeviceDesc, &mut kind, Some(&mut room), None, 0) }.is_err() {
            return String::new();
        }
        chars(&room.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect::<Vec<_>>())
    }

    /// The name of the port, like COM5.
    fn port(&self, one: &SP_DEVINFO_DATA) -> Option<String> {
        let (mut room, mut size) = ([0u16; 64], 126u32);
        // SAFETY: the key is closed again, and the room is ours and larger than the size that is given.
        unsafe {
            let key = SetupDiOpenDevRegKey(self.0, one, DICS_FLAG_GLOBAL.0, 0, DIREG_DEV, KEY_READ.0).ok()?;
            let done = RegQueryValueExW(key, w!("PortName"), None, None, Some(room.as_mut_ptr().cast()), Some(&mut size));
            let _ = RegCloseKey(key);
            done.ok().ok()?;
        }
        Some(chars(&room)).filter(|n| n.starts_with("COM"))
    }
}

struct Device {
    found: Found,
    /// What each part of it is
    parts: Vec<(u8, u8)>,
    /// Windows knows it as something inside the computer
    built_in: bool,
}

/// The number after this word, in "USB\Class_03&SubClass_01&Prot_01" and "USB\VID_303A&PID_1001".
fn after(id: &str, word: &str) -> Option<u16> {
    let at = id.split(['\\', '&', '+']).find_map(|p| p.strip_prefix(word))?;
    u16::from_str_radix(at, 16).ok()
}

/// A number the device has itself. When it has none, Windows makes one up with & in it.
fn serial(id: &str) -> String {
    id.rsplit('\\').next().filter(|s| !s.contains('&')).unwrap_or("").to_string()
}

/// By the number each has in the tree of Windows.
fn devices() -> HashMap<u32, Device> {
    let mut all = HashMap::new();
    let Some(list) = Devices::new(None, w!("USB"), DIGCF_ALLCLASSES) else {
        return all;
    };
    let mut parts = Vec::new();
    for one in list.all() {
        let id = list.id(&one);
        let (Some(vid), Some(pid)) = (after(&id, "VID_"), after(&id, "PID_")) else {
            continue;
        };
        let what = list.texts(&one, SPDRP_COMPATIBLEIDS).iter().map(|c| c.to_uppercase()).find_map(|c| Some((after(&c, "CLASS_")? as u8, after(&c, "PROT_").unwrap_or(0) as u8)));
        if id.contains("&MI_") {
            parts.push((above(one.DevInst), what));
            continue;
        }
        let product = Some(list.product(&one)).filter(|p| !p.is_empty()).or_else(|| list.texts(&one, SPDRP_FRIENDLYNAME).into_iter().next()).unwrap_or_default();
        let can = list.raw(&one, SPDRP_CAPABILITIES).and_then(|c| c.first_chunk::<4>().map(|c| u32::from_le_bytes(*c))).unwrap_or(CM_DEVCAP_REMOVABLE.0);
        let found = Found { socket: list.texts(&one, SPDRP_LOCATION_PATHS).into_iter().next().unwrap_or_default(), product, vid, pid, serial: serial(&id), ..Found::default() };
        all.insert(one.DevInst, Device { found, parts: what.into_iter().collect(), built_in: can & CM_DEVCAP_REMOVABLE.0 == 0 });
    }
    for (device, what) in parts {
        if let (Some(device), Some(what)) = (device.and_then(|d| all.get_mut(&d)), what) {
            device.parts.push(what);
        }
    }
    all
}

fn above(node: u32) -> Option<u32> {
    let mut up = 0;
    // SAFETY: writes one number of ours.
    (unsafe { CM_Get_Parent(&mut up, node, 0) } == CR_SUCCESS).then_some(up)
}

/// The USB device that something belongs to.
fn behind(node: u32, devices: &HashMap<u32, Device>) -> Option<u32> {
    std::iter::successors(Some(node), |n| above(*n)).take(8).find(|n| devices.contains_key(n))
}

fn ports(devices: &HashMap<u32, Device>) -> Vec<(u32, Found)> {
    let Some(list) = Devices::new(Some(&GUID_DEVCLASS_PORTS), PCWSTR::null(), SETUP_DI_GET_CLASS_DEVS_FLAGS(0)) else {
        return vec![];
    };
    let mut all = Vec::new();
    for one in list.all() {
        let (Some(place), Some(node)) = (list.port(&one), behind(one.DevInst, devices)) else {
            continue;
        };
        let id = list.id(&one);
        // Which one of several: a number, or the last letter from the maker that has its own way
        let part = match after(&id, "MI_") {
            Some(n) => n.to_string(),
            None if id.starts_with("FTDIBUS\\") => id.split('\\').nth(1).and_then(|p| p.chars().last()).map(String::from).unwrap_or_default(),
            None => String::new(),
        };
        let mut found = Found { kind: Kind::Serial, place, part, ..devices[&node].found.clone() };
        if found.product.is_empty() {
            let name = list.texts(&one, SPDRP_FRIENDLYNAME).into_iter().next().unwrap_or_default();
            found.product = name.split(" (COM").next().unwrap_or("").to_string();
        }
        all.push((node, found));
    }
    all
}

struct Handle(HANDLE);

impl Drop for Handle {
    fn drop(&mut self) {
        // SAFETY: opened by us, and closed once.
        let _ = unsafe { CloseHandle(self.0) };
    }
}

/// Which disk this is, and which part of it. Nothing on it is read.
fn disk_number(path: &str) -> Option<(u32, u32)> {
    const DISK: u32 = 7;
    let mut number = STORAGE_DEVICE_NUMBER::default();
    let mut size = 0;
    // SAFETY: the path lives through the call, and the answer has the size that is given.
    unsafe {
        let disk = Handle(CreateFileW(&HSTRING::from(path), 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, FILE_FLAGS_AND_ATTRIBUTES(0), None).ok()?);
        DeviceIoControl(disk.0, IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 0, Some((&raw mut number).cast()), size_of::<STORAGE_DEVICE_NUMBER>() as u32, Some(&mut size), None).ok()?;
    }
    (number.DeviceType == DISK).then_some((number.DeviceNumber, number.PartitionNumber))
}

/// The disks that belong to a USB device, by their number.
fn disks(devices: &HashMap<u32, Device>) -> HashMap<u32, u32> {
    let mut all = HashMap::new();
    let Some(list) = Devices::new(Some(&GUID_DEVINTERFACE_DISK), PCWSTR::null(), DIGCF_DEVICEINTERFACE) else {
        return all;
    };
    for i in 0.. {
        let mut one = SP_DEVICE_INTERFACE_DATA { cbSize: size_of::<SP_DEVICE_INTERFACE_DATA>() as u32, ..Default::default() };
        // SAFETY: as in `Devices::all`.
        if unsafe { SetupDiEnumDeviceInterfaces(list.0, None, &GUID_DEVINTERFACE_DISK, i, &mut one) }.is_err() {
            break;
        }
        // Numbers of four bytes, so the structure lies as it should in it
        let mut room = [0u32; 512];
        let detail: *mut SP_DEVICE_INTERFACE_DETAIL_DATA_W = room.as_mut_ptr().cast();
        let mut owner = SP_DEVINFO_DATA { cbSize: size_of::<SP_DEVINFO_DATA>() as u32, ..Default::default() };
        // SAFETY: the room is ours, larger than the structure, and Windows is told how large. The name in it ends with a zero.
        let path = unsafe {
            (*detail).cbSize = size_of::<SP_DEVICE_INTERFACE_DETAIL_DATA_W>() as u32;
            if SetupDiGetDeviceInterfaceDetailW(list.0, &one, Some(detail), size_of_val(&room) as u32, None, Some(&mut owner)).is_err() {
                continue;
            }
            PCWSTR((&raw const (*detail).DevicePath).cast()).to_string().unwrap_or_default()
        };
        if let (Some(device), Some((number, _))) = (behind(owner.DevInst, devices), disk_number(&path)) {
            all.insert(number, device);
        }
    }
    all
}

/// The name, the number and the size of what is in a drive. Nothing when it is empty.
fn volume(place: &str) -> Option<(String, String, u64)> {
    let (root, mut label, mut number, mut size) = (HSTRING::from(place), [0u16; 261], 0u32, 0u64);
    // SAFETY: the names and the room live through the calls. The first one fails when there is nothing in it.
    let there = unsafe { GetVolumeInformationW(&root, Some(&mut label), Some(&mut number), None, None, None).is_ok() && GetDiskFreeSpaceExW(&root, None, Some(&mut size), None).is_ok() };
    there.then(|| (chars(&label), format!("{number:08x}"), size))
}

fn drives(devices: &HashMap<u32, Device>) -> Vec<(u32, Found)> {
    let disks = disks(devices);
    if disks.is_empty() {
        return vec![];
    }
    let system = std::env::var("SystemDrive").unwrap_or_else(|_| "C:".into()).to_uppercase();
    // SAFETY: takes nothing. An empty card reader must not make Windows show a box about it.
    let letters = unsafe {
        let _ = SetThreadErrorMode(SEM_FAILCRITICALERRORS, None);
        GetLogicalDrives()
    };
    let mut all = Vec::new();
    for letter in (0..26u8).filter(|i| letters & (1 << i) != 0).map(|i| format!("{}:", char::from(b'A' + i))).filter(|l| *l != system) {
        let Some((node, part)) = disk_number(&format!(r"\\.\{letter}")).and_then(|(disk, part)| Some((*disks.get(&disk)?, part))) else {
            continue;
        };
        let place = format!(r"{letter}\");
        if let Some((label, volume, size)) = volume(&place) {
            let product = if label.is_empty() { format!("USB-drev ({letter})") } else { format!("{label} ({letter})") };
            all.push((node, Found { kind: Kind::Storage, place, part: part.to_string(), product, size, volume, ..devices[&node].found.clone() }));
        }
    }
    all
}

impl Machine for This {
    fn name(&self) -> String {
        control::this().name()
    }

    fn platform(&self) -> &'static str {
        "windows"
    }

    fn locked(&self) -> bool {
        control::this().locked()
    }

    fn found(&self) -> Vec<Found> {
        let mut devices = devices();
        let known: Vec<(u32, Found)> = ports(&devices).into_iter().chain(drives(&devices)).collect();
        for (node, _) in &known {
            devices.remove(node);
        }
        // The rest can be seen, so the user is not left to wonder whether it is plugged in
        let mut rest: Vec<Found> = devices.into_values().filter(|d| !d.built_in && !is_for_hands(0, &d.parts)).map(|d| d.found).collect();
        rest.sort_by(|a, b| a.socket.cmp(&b.socket));
        known.into_iter().map(|(_, f)| f).chain(rest).collect()
    }

    fn open(&self, place: &str, how: &Setup) -> Result<Arc<dyn Line>> {
        Ok(Arc::new(Com::open(place, how)?))
    }

    fn media(&self, drive: &Found) -> Option<(String, u64)> {
        volume(&drive.place).map(|(_, number, size)| (number, size))
    }

    fn eject(&self, drive: &Found) -> std::result::Result<(), String> {
        let devices = devices();
        let device = disk_number(&format!(r"\\.\{}", drive.place.trim_end_matches('\\'))).and_then(|(disk, _)| disks(&devices).get(&disk).copied()).ok_or("Drevet er der ikke mere")?;
        let (mut why, mut who) = (PNP_VETO_TYPE::default(), [0u16; 260]);
        // SAFETY: the room is ours. With room for the reason Windows gives it here and shows nothing itself.
        let done = unsafe { CM_Request_Device_EjectW(device, Some(&mut why), Some(&mut who), 0) };
        if done == CR_SUCCESS && why == PNP_VETO_TYPE::default() { Ok(()) } else { Err("Drevet er i brug. Luk de filer og vinduer, der viser det, og prøv igen".into()) }
    }
}

// --- An open port ---

struct Com {
    port: Handle,
    /// Tells that a read or a write is done
    read: Handle,
    written: Handle,
    lines: Mutex<Lines>,
    purges: Mutex<Purges>,
    begun: Condvar,
}

struct Lines {
    dtr: bool,
    rts: bool,
    /// So much is sent in about a tenth of a second
    piece: usize,
}

#[derive(Default)]
struct Purges {
    count: u64,
    /// The count when the read that is going on began
    reading: u64,
}

// SAFETY: Windows lets several threads use the same port. One reads and one writes, each with its own event.
unsafe impl Send for Com {}
// SAFETY: as above.
unsafe impl Sync for Com {}

/// With the number Windows has for it, so it can be told from others.
fn io(e: windows::core::Error) -> Error {
    let code = e.code().0 as u32;
    if code >> 16 == 0x8007 { Error::from_raw_os_error((code & 0xffff) as i32) } else { Error::other(e.message()) }
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Com {
    fn open(place: &str, how: &Setup) -> Result<Com> {
        // SAFETY: the name lives through the call, and what is opened is closed by `Handle`.
        let com = unsafe {
            let port = Handle(CreateFileW(&HSTRING::from(format!(r"\\.\{place}")), (GENERIC_READ | GENERIC_WRITE).0, FILE_SHARE_MODE(0), None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None).map_err(io)?);
            let event = || CreateEventW(None, true, false, PCWSTR::null()).map(Handle).map_err(io);
            Com { port, read: event()?, written: event()?, lines: Mutex::new(Lines { dtr: true, rts: true, piece: 1024 }), purges: Mutex::default(), begun: Condvar::new() }
        };
        // A read ends as soon as there is something, or after a tenth of a second. A write has no clock, see `write`.
        let times = COMMTIMEOUTS { ReadIntervalTimeout: u32::MAX, ReadTotalTimeoutMultiplier: u32::MAX, ReadTotalTimeoutConstant: 100, WriteTotalTimeoutMultiplier: 0, WriteTotalTimeoutConstant: 0 };
        // SAFETY: the port is open and the structure lives through the call.
        unsafe {
            // Only a wish, which some drivers do not grant
            let _ = SetupComm(com.port.0, 64 * 1024, 16 * 1024);
            SetCommTimeouts(com.port.0, &times).map_err(io)?;
        }
        com.set(how)?;
        Ok(com)
    }

    /// The end of a read or a write, and how much it was.
    fn done(&self, begun: windows::core::Result<()>, state: &OVERLAPPED, wait: Option<u32>) -> Result<usize> {
        if let Err(e) = begun {
            if e.code() != ERROR_IO_PENDING.to_hresult() {
                return Err(io(e));
            }
        }
        let mut n = 0;
        // SAFETY: the state and what it reads to or writes from belong to the caller, who waits here until it is over.
        unsafe {
            if wait.is_some_and(|w| WaitForSingleObject(state.hEvent, w) == WAIT_TIMEOUT) {
                let _ = CancelIoEx(self.port.0, Some(state));
            }
            match GetOverlappedResult(self.port.0, state, &mut n, true) {
                Err(e) if e.code() != ERROR_OPERATION_ABORTED.to_hresult() => Err(io(e)),
                _ => Ok(n as usize),
            }
        }
    }

    fn escape(&self, what: windows::Win32::Devices::Communication::ESCAPE_COMM_FUNCTION) -> Result<()> {
        // SAFETY: the port is open.
        unsafe { EscapeCommFunction(self.port.0, what) }.map_err(io)
    }

    fn about(&self) -> Result<COMSTAT> {
        let mut now = COMSTAT::default();
        // SAFETY: the port is open and the room is ours.
        unsafe { ClearCommError(self.port.0, None, Some(&mut now)) }.map_err(io)?;
        Ok(now)
    }
}

impl Line for Com {
    fn read(&self, got: &mut dyn FnMut(&[u8])) -> Result<()> {
        let count = {
            let mut p = lock(&self.purges);
            p.reading = p.count;
            self.begun.notify_all();
            p.count
        };
        let mut room = [0u8; 16 * 1024];
        let mut state = OVERLAPPED { hEvent: self.read.0, ..Default::default() };
        let start = std::time::Instant::now();
        // SAFETY: the room and the state stay here until `done` has waited for the end of it.
        let begun = unsafe { ReadFile(self.port.0, Some(&mut room), None, Some(&mut state)) };
        let n = self.done(begun, &state, None)?;
        if n == 0 {
            // Some drivers answer at once with nothing when the device is gone
            if start.elapsed() < Duration::from_millis(20) {
                self.about()?;
                std::thread::sleep(Duration::from_millis(5));
            }
            return Ok(());
        }
        let p = lock(&self.purges);
        if p.count == count {
            got(&room[..n]);
        }
        Ok(())
    }

    fn write(&self, data: &[u8]) -> Result<usize> {
        /// Long after it should have been done. Only a device that takes nothing gets here.
        const STUCK: u32 = 1500;
        let piece = &data[..data.len().min(lock(&self.lines).piece)];
        let mut state = OVERLAPPED { hEvent: self.written.0, ..Default::default() };
        // SAFETY: as in `read`.
        let begun = unsafe { WriteFile(self.port.0, Some(piece), None, Some(&mut state)) };
        self.done(begun, &state, Some(STUCK))
    }

    fn set(&self, how: &Setup) -> Result<()> {
        let mut lines = lock(&self.lines);
        lines.piece = (how.baud as usize / 100).clamp(32, 16 * 1024);
        let mut dcb = DCB { DCBlength: size_of::<DCB>() as u32, ..Default::default() };
        // SAFETY: the port is open and the structure is ours.
        unsafe { GetCommState(self.port.0, &mut dcb) }.map_err(io)?;
        dcb.BaudRate = how.baud;
        dcb.ByteSize = match how.bits {
            DataBits::Five => 5,
            DataBits::Six => 6,
            DataBits::Seven => 7,
            DataBits::Eight => 8,
        };
        dcb.Parity = DCB_PARITY(match how.parity {
            Parity::None => 0,
            Parity::Odd => 1,
            Parity::Even => 2,
        });
        dcb.StopBits = DCB_STOP_BITS(match how.stop {
            StopBits::One => 0,
            StopBits::Two => 2,
        });
        // From the lowest: binary, parity is checked, DTR (two bits from 4) and RTS (two bits from 12) as they are now.
        // Everything else is off, so no byte means anything to Windows.
        dcb._bitfield = 1 | u32::from(how.parity != Parity::None) << 1 | u32::from(lines.dtr) << 4 | u32::from(lines.rts) << 12;
        // SAFETY: as above.
        unsafe { SetCommState(self.port.0, &dcb) }.map_err(io)
    }

    fn dtr(&self, on: bool) -> Result<()> {
        let mut lines = lock(&self.lines);
        self.escape(if on { SETDTR } else { CLRDTR })?;
        lines.dtr = on;
        Ok(())
    }

    fn rts(&self, on: bool) -> Result<()> {
        let mut lines = lock(&self.lines);
        self.escape(if on { SETRTS } else { CLRRTS })?;
        lines.rts = on;
        // The driver for most of them only passes it on when DTR is set
        self.escape(if lines.dtr { SETDTR } else { CLRDTR })
    }

    fn both(&self, _: bool, _: bool) -> Result<()> {
        Err(ErrorKind::Unsupported.into())
    }

    fn hold(&self, on: bool) -> Result<()> {
        // SAFETY: the port is open.
        unsafe { if on { SetCommBreak(self.port.0) } else { ClearCommBreak(self.port.0) } }.map_err(io)
    }

    fn signals(&self) -> Result<Signals> {
        let mut now = MODEM_STATUS_FLAGS::default();
        // SAFETY: the port is open and the room is ours.
        unsafe { GetCommModemStatus(self.port.0, &mut now) }.map_err(io)?;
        Ok(Signals { cts: now.contains(MS_CTS_ON), dsr: now.contains(MS_DSR_ON), ri: now.contains(MS_RING_ON), cd: now.contains(MS_RLSD_ON) })
    }

    fn purge(&self, rx: bool, tx: bool) -> Result<()> {
        let mut what = PURGE_COMM_FLAGS(0);
        if rx {
            what |= PURGE_RXABORT | PURGE_RXCLEAR;
        }
        if tx {
            what |= PURGE_TXABORT | PURGE_TXCLEAR;
        }
        let mut p = lock(&self.purges);
        if rx {
            p.count += 1;
        }
        // SAFETY: the port is open.
        unsafe { PurgeComm(self.port.0, what) }.map_err(io)?;
        if rx {
            // What the read that was going on has is old and is dropped. From the next one on everything counts.
            let count = p.count;
            drop(self.begun.wait_timeout_while(p, Duration::from_millis(250), |p| p.reading != count));
        }
        Ok(())
    }

    fn drained(&self) -> bool {
        self.about().map_or(true, |a| a.cbOutQue == 0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_names_of_windows_are_read() {
        assert_eq!((after(r"USB\VID_303A&PID_1001&MI_00\6&A69&0&0000", "PID_"), after(r"USB\VID_303A&PID_1001&MI_00\6&A69&0&0000", "MI_")), (Some(0x1001), Some(0)));
        assert_eq!((after(r"USB\CLASS_03&SUBCLASS_01&PROT_02", "CLASS_"), after(r"USB\CLASS_03&SUBCLASS_01&PROT_02", "PROT_")), (Some(3), Some(2)));
        assert_eq!(after(r"USB\DEVCLASS_00&SUBCLASS_00&PROT_00", "CLASS_"), None);
        assert_eq!((serial(r"USB\VID_303A&PID_1001\AA:BB:CC").as_str(), serial(r"USB\VID_1A86&PID_7523\5&2A3B&0&3").as_str()), ("AA:BB:CC", ""));
    }
}
