//! Thin CLI entry calling the headless `rla-app` facade for diagnostics and replay.

use rla_app::{AppCommand, AppEvent, WorkbenchApp};
use rla_storage::InMemoryStorage;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut app = WorkbenchApp::new(InMemoryStorage::default());

    if args.first().map(String::as_str) == Some("doctor") {
        match app.dispatch(AppCommand::RunDoctor) {
            Ok(events) => {
                for ev in events {
                    if let AppEvent::DoctorReport(report) = ev {
                        println!("rla-cli doctor: {report}");
                    }
                }
            }
            Err(err) => {
                eprintln!("doctor error ({:?}): {}", err.code, err.message);
                std::process::exit(1);
            }
        }
        return;
    }

    println!("rla-cli (headless core skeleton). Subcommands: doctor");
}
