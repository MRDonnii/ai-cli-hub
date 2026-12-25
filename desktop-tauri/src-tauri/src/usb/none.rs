//! On other systems there is nothing to find. This is only here so the rest can be built on them.

use std::io::{ErrorKind, Result};
use std::sync::Arc;

use super::core::Machine;
use super::port::{Line, Setup};
use super::posix::Tty;
use super::rules::Found;
use crate::control::{self, core::Machine as _};

pub struct This;

impl Machine for This {
    fn name(&self) -> String {
        control::this().name()
    }
    fn platform(&self) -> &'static str {
        "linux"
    }
    fn locked(&self) -> bool {
        false
    }
    fn found(&self) -> Vec<Found> {
        vec![]
    }
    fn open(&self, place: &str, how: &Setup) -> Result<Arc<dyn Line>> {
        Ok(Arc::new(Tty::open(place, how)?))
    }
    fn eject(&self, _: &Found) -> std::result::Result<(), String> {
        Err(ErrorKind::Unsupported.to_string())
    }
}
