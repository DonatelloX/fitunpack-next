//! Scan a stream that other FreeArc stages still cover, decoding only its start.

use std::io::{BufReader, BufWriter, Read, Write, pipe};
use std::path::Path;
use std::sync::mpsc;
use std::time::Duration;

use farc_core::codec::CodecRegistry;
use farc_core::method::MethodChain;

use crate::Result;
use crate::container::span;
use crate::xtool::xtl0::{Scan, scan};

const BUFFER: usize = 1 << 20;

/// Undo `outer`, written in archive order, and scan up to `budget` bytes.
///
/// The stages run in threads that end with the process: the caller exits after
/// the answer, so a stage blocked on a full pipe is never waited for.
pub fn probe(
    path: &Path, offset: u64, length: Option<u64>, outer: &str, budget: u64, timeout: Duration,
) -> Result<Scan> {
    // LOLZ chunks reach 512 MiB and each worker holds one. A prefix needs a single worker.
    // SAFETY: no other thread exists yet, so nothing reads the environment meanwhile.
    unsafe { std::env::set_var("FARC_LOLZ_THREADS", "1") };
    let registry = CodecRegistry::with_builtins();
    let mut input: Box<dyn Read + Send> = Box::new(span(path, offset, length)?.0);
    let (report, answers) = mpsc::channel();
    if !outer.is_empty() {
        let chain = MethodChain::parse(outer).map_err(|e| e.to_string())?;
        for stage in chain.decompression_order() {
            let decoder =
                registry.get(&stage.name).map_err(|_| format!("unsupported: no decoder for {}", stage.name))?;
            let (reader, writer) = pipe().map_err(|e| e.to_string())?;
            let (name, parameters, report) = (stage.name.clone(), stage.params.clone(), report.clone());
            let mut source = BufReader::with_capacity(BUFFER, input);
            std::thread::spawn(move || {
                let mut output = BufWriter::with_capacity(BUFFER, writer);
                let result = decoder.decode(&mut source, &mut output, &parameters, None);
                let result = result.map_err(|e| e.to_string()).and_then(|_| output.flush().map_err(|e| e.to_string()));
                if let Err(reason) = result {
                    // Sent before the pipe closes, so it precedes "truncated stream".
                    let _ = report.send(Err(format!("{name}: {reason}")));
                }
            });
            input = Box::new(reader);
        }
    }
    std::thread::spawn(move || {
        let mut source = BufReader::with_capacity(BUFFER, input);
        let _ = report.send(scan(&mut source, budget));
        // Keeps the pipe open: closing it early would look like a stage error.
        loop {
            std::thread::park();
        }
    });
    answers
        .recv_timeout(timeout)
        .map_err(|_| format!("no answer within {} seconds", timeout.as_secs()))?
}
