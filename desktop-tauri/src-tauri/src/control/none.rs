//! Other systems cannot be controlled. This is only here so the rest can be built and tested on them.

use std::process::{Child, Command};
use std::sync::mpsc::Sender;

use image::RgbImage;

use super::core::{Machine, Mouse};
use super::rules::{Area, Key, Mods, Target, Touch};

pub struct This;

fn no<T>() -> Result<T, String> {
    Err("Denne computer kan ikke styres".into())
}

impl Machine for This {
    fn name(&self) -> String {
        "Computer".into()
    }
    fn platform(&self) -> &'static str {
        "other"
    }
    fn missing(&self) -> Vec<&'static str> {
        vec!["screen", "input"]
    }
    fn locked(&self) -> bool {
        false
    }
    fn screens(&self) -> Result<Vec<Area>, String> {
        no()
    }
    fn grab(&self, _: Area) -> Result<RgbImage, String> {
        no()
    }
    fn mouse(&self, _: Mouse) -> Result<(), String> {
        no()
    }
    fn write(&self, _: char) -> Result<(), String> {
        no()
    }
    fn press(&self, _: Mods, _: Key) -> Result<(), String> {
        no()
    }
    fn in_password(&self) -> bool {
        false
    }
    fn open(&self, _: &Target) -> Result<(), String> {
        no()
    }
    fn shell(&self, _: &str) -> Command {
        Command::new("false")
    }
    fn kill(&self, child: &mut Child) {
        let _ = child.kill();
    }
    fn watch(&self, _: Sender<Touch>) -> Result<Box<dyn Send>, String> {
        no()
    }
}
