//! What is plugged into a Mac. The system keeps one tree of everything there is, and each thing in it can be asked for
//! what it and those above it know. The files of a drive are not touched before the user has said yes: macOS asks for
//! its own permission when they are.

use std::collections::{HashMap, HashSet};
use std::ffi::{c_char, c_void, CStr};
use std::io::Result;
use std::process::{Command, Stdio};
use std::sync::Arc;

use core_foundation::base::{kCFAllocatorDefault, CFType, TCFType};
use core_foundation::boolean::CFBoolean;
use core_foundation::dictionary::CFDictionary;
use core_foundation::number::CFNumber;
use core_foundation::string::{CFString, CFStringRef};
use io_kit_sys::keys::kIOServicePlane;
use io_kit_sys::types::{io_iterator_t, io_object_t};
use io_kit_sys::{
    kIOMasterPortDefault, kIORegistryIterateParents, kIORegistryIterateRecursively, IOBSDNameMatching, IOIteratorNext, IOObjectRelease, IORegistryEntryCreateCFProperty,
    IORegistryEntrySearchCFProperty, IOServiceGetMatchingService, IOServiceGetMatchingServices, IOServiceMatching,
};
use serialport::{Location, SerialPortType};

use super::core::Machine;
use super::port::{Line, Setup};
use super::posix::Tty;
use super::rules::{is_for_hands, Found, Kind};
use crate::control::{self, core::Machine as _};

const APPLE: u16 = 0x05ac;
/// `kIOUSBHostPortTypeInternal`: a socket that cannot be reached from the outside
const INSIDE: i64 = 2;

pub struct This;

#[link(name = "IOKit", kind = "framework")]
extern "C" {
    fn IOPMAssertionCreateWithName(kind: CFStringRef, level: u32, name: CFStringRef, id: *mut u32) -> i32;
    fn IOPMAssertionRelease(id: u32) -> i32;
}

/// While a port is open the app is behind other windows, and macOS would slow it down (App Nap) or let the Mac go to
/// sleep in the middle of writing to a chip. The screen may still turn off.
struct Awake(u32);

impl Awake {
    fn new() -> Option<Awake> {
        let (kind, name) = (CFString::from_static_string("PreventUserIdleSystemSleep"), CFString::from_static_string("AI CLI Hub: USB is in use"));
        let mut id = 0;
        // SAFETY: both texts live through the call, and 255 is kIOPMAssertionLevelOn.
        let done = unsafe { IOPMAssertionCreateWithName(kind.as_concrete_TypeRef(), 255, name.as_concrete_TypeRef(), &mut id) };
        (done == 0).then_some(Awake(id))
    }
}

impl Drop for Awake {
    fn drop(&mut self) {
        // SAFETY: given to us, and let go of once.
        unsafe { IOPMAssertionRelease(self.0) };
    }
}

/// Something in the tree.
struct Node(io_object_t);

impl Drop for Node {
    fn drop(&mut self) {
        // SAFETY: given to us, and let go of once.
        unsafe { IOObjectRelease(self.0) };
    }
}

fn nodes(class: &CStr) -> Vec<Node> {
    let mut all = Vec::new();
    // SAFETY: the name lives through the call. The search takes over the description it gets, and the list is ours to let go of.
    unsafe {
        let what = IOServiceMatching(class.as_ptr());
        let mut list: io_iterator_t = 0;
        if what.is_null() || IOServiceGetMatchingServices(kIOMasterPortDefault, what, &mut list) != 0 {
            return all;
        }
        loop {
            match IOIteratorNext(list) {
                0 => break,
                one => all.push(Node(one)),
            }
        }
        IOObjectRelease(list);
    }
    all
}

impl Node {
    /// The disk with this name, like disk4s1.
    fn disk(name: &str) -> Option<Node> {
        let name = std::ffi::CString::new(name).ok()?;
        // SAFETY: as in `nodes`.
        let found = unsafe {
            let what = IOBSDNameMatching(kIOMasterPortDefault, 0, name.as_ptr());
            if what.is_null() { 0 } else { IOServiceGetMatchingService(kIOMasterPortDefault, what) }
        };
        (found != 0).then_some(Node(found))
    }

    fn own(&self, key: &str) -> Option<CFType> {
        let key = CFString::new(key);
        // SAFETY: gives something we own, or nothing.
        let value = unsafe { IORegistryEntryCreateCFProperty(self.0, key.as_concrete_TypeRef(), kCFAllocatorDefault, 0) };
        // SAFETY: checked, and ours.
        (!value.is_null()).then(|| unsafe { CFType::wrap_under_create_rule(value) })
    }

    /// From the nearest above it that knows, or itself.
    fn above(&self, key: &str) -> Option<CFType> {
        let key = CFString::new(key);
        // SAFETY: the plane is a name that comes with the crate, and the rest is as in `own`.
        let value = unsafe {
            IORegistryEntrySearchCFProperty(self.0, kIOServicePlane, key.as_concrete_TypeRef(), kCFAllocatorDefault, kIORegistryIterateRecursively | kIORegistryIterateParents)
        };
        // SAFETY: checked, and ours.
        (!value.is_null()).then(|| unsafe { CFType::wrap_under_create_rule(value) })
    }
}

fn number(value: Option<CFType>) -> Option<i64> {
    value?.downcast::<CFNumber>()?.to_i64()
}

fn text(value: Option<CFType>) -> Option<String> {
    Some(value?.downcast::<CFString>()?.to_string())
}

fn yes(value: Option<CFType>) -> bool {
    value.is_some_and(|v| v.downcast::<CFBoolean>().map_or_else(|| v.downcast::<CFString>().is_some_and(|s| s.to_string() == "yes"), bool::from))
}

fn socket(location: i64) -> String {
    Location::from_location_id(location as u32).to_string()
}

/// A device as the tree has it, before it is known what it can do.
struct Device {
    found: Found,
    class: u8,
    /// Built in, or for the hands
    hidden: bool,
}

/// By the socket each of them sits in.
fn devices() -> HashMap<String, Device> {
    let mut all = HashMap::new();
    for node in nodes(c"IOUSBHostDevice") {
        let (Some(location), Some(vid), Some(pid)) = (number(node.own("locationID")), number(node.own("idVendor")), number(node.own("idProduct"))) else {
            continue;
        };
        let product = text(node.own("USB Product Name")).unwrap_or_default();
        let (vid, pid) = (vid as u16, pid as u16);
        // Apple's own are the camera, the keyboard and the like, apart from a phone or a tablet in a cable
        let built_in = yes(node.own("Built-In")) || yes(node.own("non-removable")) || number(node.own("USBPortType")) == Some(INSIDE) || (vid == APPLE && !product.starts_with("iP"));
        let found = Found { socket: socket(location), product, vid, pid, serial: text(node.own("USB Serial Number")).unwrap_or_default(), ..Found::default() };
        all.insert(found.socket.clone(), Device { found, class: number(node.own("bDeviceClass")).unwrap_or(0) as u8, hidden: built_in });
    }
    let mut parts: HashMap<String, Vec<(u8, u8)>> = HashMap::new();
    for node in nodes(c"IOUSBHostInterface") {
        if let (Some(location), Some(class)) = (number(node.own("locationID")), number(node.own("bInterfaceClass"))) {
            parts.entry(socket(location)).or_default().push((class as u8, number(node.own("bInterfaceProtocol")).unwrap_or(0) as u8));
        }
    }
    for (socket, device) in &mut all {
        device.hidden |= is_for_hands(device.class, parts.get(socket).map_or(&[], Vec::as_slice));
    }
    all
}

fn ports(devices: &HashMap<String, Device>) -> Vec<Found> {
    let mut all = Vec::new();
    for port in serialport::available_ports().unwrap_or_default() {
        // The other name of the same port waits for a signal that a small computer does not give
        let (true, SerialPortType::UsbPort(usb)) = (port.port_name.starts_with("/dev/cu."), port.port_type) else {
            continue;
        };
        let socket = usb.location.map(|l| l.to_string()).unwrap_or_default();
        let device = devices.get(&socket).map(|d| &d.found);
        let or = |own: Option<String>, device: Option<&String>| own.filter(|t| !t.is_empty()).or_else(|| device.cloned()).unwrap_or_default();
        all.push(Found {
            kind: Kind::Serial,
            part: usb.interface.map(|i| i.to_string()).unwrap_or_default(),
            place: port.port_name,
            product: or(usb.product, device.map(|d| &d.product)),
            vid: if usb.vid == 0 { device.map_or(0, |d| d.vid) } else { usb.vid },
            pid: if usb.pid == 0 { device.map_or(0, |d| d.pid) } else { usb.pid },
            serial: or(usb.serial_number, device.map(|d| &d.serial)),
            socket,
            size: 0,
            volume: String::new(),
        });
    }
    all
}

/// "disk4s1" in the name of what is mounted. Some kinds of drives have more around it.
fn disk_name(from: &str) -> Option<&str> {
    // A picture of a disk at an earlier time
    if from.contains('@') {
        return None;
    }
    let rest = &from[from.find("disk")?..];
    let end = rest.find(|c: char| !c.is_ascii_alphanumeric()).unwrap_or(rest.len());
    let name = &rest[..end];
    name["disk".len()..].starts_with(|c: char| c.is_ascii_digit()).then_some(name)
}

/// What is mounted, from what the system already knows. Nothing is asked, so a server that does not answer is no problem.
fn mounted() -> Vec<libc::statfs> {
    // SAFETY: with no room it only counts. Then it gets the room it is told about, and only what was filled in is kept.
    unsafe {
        let count = libc::getfsstat(std::ptr::null_mut(), 0, libc::MNT_NOWAIT);
        if count <= 0 {
            return vec![];
        }
        let mut all: Vec<libc::statfs> = Vec::with_capacity(count as usize + 4);
        let room = all.capacity() * std::mem::size_of::<libc::statfs>();
        let got = libc::getfsstat(all.as_mut_ptr(), room as libc::c_int, libc::MNT_NOWAIT);
        all.set_len(got.clamp(0, all.capacity() as libc::c_int) as usize);
        all
    }
}

fn words(name: &[c_char]) -> String {
    let bytes: Vec<u8> = name.iter().take_while(|c| **c != 0).map(|c| *c as u8).collect();
    String::from_utf8(bytes).unwrap_or_default()
}

fn bytes(disk: &libc::statfs) -> u64 {
    disk.f_blocks.saturating_mul(u64::from(disk.f_bsize))
}

/// The number the volume has on it, so one card is told from another. Empty when it has none.
fn volume_id(place: &str) -> String {
    #[repr(C)]
    struct Got {
        length: u32,
        id: [u8; 16],
    }
    let Ok(path) = std::ffi::CString::new(place) else {
        return String::new();
    };
    let mut got = Got { length: 0, id: [0; 16] };
    // SAFETY: the path and the rooms live through the call, and the answer is told how much there is room for.
    let done = unsafe {
        let mut want: libc::attrlist = std::mem::zeroed();
        want.bitmapcount = libc::ATTR_BIT_MAP_COUNT;
        want.volattr = libc::ATTR_VOL_INFO | libc::ATTR_VOL_UUID;
        libc::getattrlist(path.as_ptr(), (&raw mut want).cast(), (&raw mut got).cast(), std::mem::size_of::<Got>(), 0)
    };
    if done != 0 {
        return String::new();
    }
    got.id.iter().map(|b| format!("{b:02x}")).collect()
}

fn drives(devices: &HashMap<String, Device>) -> Vec<Found> {
    let mut all = Vec::new();
    for disk in mounted() {
        let place = words(&disk.f_mntonname);
        let Some(product) = place.strip_prefix("/Volumes/").filter(|n| !n.is_empty() && !n.contains('/')) else {
            continue;
        };
        let from = words(&disk.f_mntfromname);
        let Some(name) = disk_name(&from) else {
            continue;
        };
        let Some(node) = Node::disk(name) else {
            continue;
        };
        if !outside_with_usb(&node) {
            continue;
        }
        // The device it is on tells the rest. Asked for here, a missing number would come from the hub it is plugged into.
        let Some(device) = number(node.above("locationID")).and_then(|l| devices.get(&socket(l))) else {
            continue;
        };
        all.push(Found {
            kind: Kind::Storage,
            part: name["disk".len()..].trim_start_matches(|c: char| c.is_ascii_digit()).into(),
            product: product.into(),
            size: bytes(&disk),
            volume: volume_id(&place),
            place,
            ..device.found.clone()
        });
    }
    all
}

/// Never a disk inside the Mac, and never a file or a server that looks like one.
fn outside_with_usb(disk: &Node) -> bool {
    let Some(how) = disk.above("Protocol Characteristics").and_then(|c| c.downcast::<CFDictionary>()) else {
        return false;
    };
    let word = |key: &str| {
        let key = CFString::new(key);
        let value = how.find(key.as_concrete_TypeRef().cast::<c_void>())?;
        // SAFETY: belongs to the dictionary, which lives on here.
        text(Some(unsafe { CFType::wrap_under_get_rule(*value) }))
    };
    word("Physical Interconnect").as_deref() == Some("USB") && word("Physical Interconnect Location").as_deref() != Some("Internal")
}

impl Machine for This {
    fn name(&self) -> String {
        control::this().name()
    }

    fn platform(&self) -> &'static str {
        "macos"
    }

    fn locked(&self) -> bool {
        control::this().locked()
    }

    fn found(&self) -> Vec<Found> {
        let devices = devices();
        let mut all = ports(&devices);
        all.extend(drives(&devices));
        // The rest can be seen, so the user is not left to wonder whether it is plugged in
        let known: HashSet<String> = all.iter().map(|f| f.socket.clone()).collect();
        let mut rest: Vec<Found> = devices.into_values().filter(|d| !d.hidden && !known.contains(&d.found.socket)).map(|d| d.found).collect();
        rest.sort_by(|a, b| a.socket.cmp(&b.socket));
        all.extend(rest);
        all
    }

    fn open(&self, place: &str, how: &Setup) -> Result<Arc<dyn Line>> {
        let mut port = Tty::open(place, how)?;
        port.held = Awake::new().map(|a| Box::new(a) as Box<dyn Send + Sync>);
        Ok(Arc::new(port))
    }

    fn media(&self, drive: &Found) -> Option<(String, u64)> {
        let disk = mounted().into_iter().find(|d| words(&d.f_mntonname) == drive.place)?;
        Some((volume_id(&drive.place), bytes(&disk)))
    }

    fn eject(&self, drive: &Found) -> std::result::Result<(), String> {
        let done = Command::new("/usr/sbin/diskutil").arg("eject").arg(&drive.place).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status();
        if done.is_ok_and(|s| s.success()) { Ok(()) } else { Err("Drevet er i brug. Luk de filer og vinduer, der viser det, og prøv igen".into()) }
    }
}

#[cfg(test)]
mod tests {
    use super::{disk_name, volume_id, Awake, This};
    use crate::usb::core::Machine as _;

    #[test]
    fn the_system_answers() {
        assert!(Awake::new().is_some());
        assert!(!volume_id("/").is_empty());
        assert!(This.found().iter().all(|f| f.place != "/"));
    }


    #[test]
    fn the_disk_behind_what_is_mounted() {
        for (from, name) in [("/dev/disk4s1", Some("disk4s1")), ("msdos://disk4s1/BOOT", Some("disk4s1")), ("/dev/disk12", Some("disk12")), ("com.apple.TimeMachine.x@/dev/disk5s2", None), ("//me@nas/disk", None), ("/dev/diskette", None)] {
            assert_eq!(disk_name(from), name, "{from}");
        }
    }
}
