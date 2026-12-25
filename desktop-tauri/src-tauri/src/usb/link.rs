//! The line to the hub for what is plugged in: `/ws/usb`. Commands and answers are text, and what goes to and from a
//! port is sent as it is.

use std::sync::Arc;

use serde_json::{json, Value};

use super::core::Core;
use crate::link::{Peer, Wire};

pub struct Link(pub Arc<Core>);

impl Peer for Link {
    const PATH: &'static str = "/ws/usb";

    fn hello(&self) -> Value {
        let machine = self.0.machine();
        json!({ "type": "hello", "proto": 1, "hostname": machine.name(), "platform": machine.platform(), "version": env!("CARGO_PKG_VERSION") })
    }

    fn on(&self, wire: &Wire) {
        self.0.on(wire);
    }

    fn text(&self, msg: Value, wire: &Wire) {
        if msg["type"] != "command" {
            return;
        }
        let (wire, id) = (wire.clone(), msg["req_id"].clone());
        self.0.handle(&msg, Box::new(move |done| {
            let mut answer = match done {
                Ok(mut data) => {
                    data["ok"] = json!(true);
                    data
                }
                Err((code, why)) => json!({ "ok": false, "code": code, "error": why }),
            };
            answer["type"] = json!("response");
            answer["req_id"] = id;
            wire.text(&answer);
        }));
    }

    fn data(&self, bytes: &[u8]) {
        self.0.data(bytes);
    }

    fn tick(&self, _: &Wire) {}

    fn lost(&self) {
        self.0.lost();
    }
}
