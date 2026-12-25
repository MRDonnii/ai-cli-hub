//! The line to the hub for control of the computer: `/ws/companion`. It is only there while the user has allowed agents
//! to ask for this computer, and when it is lost whatever was going on ends.

use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use super::core::Core;
use crate::link::{Peer, Wire};

pub struct Link {
    core: Arc<Core>,
    /// The state the hub knows
    told: Mutex<String>,
}

impl Link {
    pub fn new(core: Arc<Core>) -> Link {
        Link { core, told: Mutex::default() }
    }

    fn told(&self) -> std::sync::MutexGuard<'_, String> {
        self.told.lock().unwrap_or_else(|e| e.into_inner())
    }
}

impl Peer for Link {
    const PATH: &'static str = "/ws/companion";

    fn hello(&self) -> Value {
        let machine = self.core.machine();
        json!({ "type": "hello", "proto": 2, "hostname": machine.name(), "platform": machine.platform(), "version": env!("CARGO_PKG_VERSION"), "control_enabled": true })
    }

    fn text(&self, msg: Value, wire: &Wire) {
        if msg["type"] != "command" {
            return;
        }
        let (core, wire) = (self.core.clone(), wire.clone());
        std::thread::spawn(move || {
            let mut answer = core.handle(&msg);
            answer["type"] = json!("response");
            answer["req_id"] = msg["req_id"].clone();
            wire.text(&answer);
        });
    }

    fn tick(&self, wire: &Wire) {
        self.core.tick();
        let view = self.core.view();
        let status = json!({ "type": "status", "state": view.state.word(), "chat": view.chat, "since": view.since });
        let (mut told, now) = (self.told(), status.to_string());
        if *told != now {
            wire.text(&status);
            *told = now;
        }
    }

    fn lost(&self) {
        self.told().clear();
        self.core.end();
    }
}
