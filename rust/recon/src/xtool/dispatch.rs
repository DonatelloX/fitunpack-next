//! Route the records of a parsed container to their reconstruction backend.

use std::collections::BTreeMap;
use std::io::{Cursor, Write};
use std::sync::Mutex;

use farc_core::FarcError;
use farc_core::codecs::xt09::{PartRestorer, decode_xt09};
use serde::Serialize;

use super::framing::Container;
use super::registry;
use crate::{Result, backend};

#[derive(Debug, Default, Serialize)]
pub struct RecordSummary {
    pub records: u64,
    pub bytes: u64,
    pub backend: Option<&'static str>,
}

#[derive(Debug, Serialize)]
pub struct Inspection {
    pub container: &'static str,
    pub framing_valid: bool,
    pub literal_bytes: u64,
    /// Record codec identifier to its totals.
    pub codecs: BTreeMap<u8, RecordSummary>,
    /// A decoder is registered for every record. It may still lack validation.
    pub decoders_complete: bool,
}

#[derive(Default)]
struct Counter(Mutex<BTreeMap<u8, RecordSummary>>);

impl PartRestorer for Counter {
    fn restore_part(&self, codec: u8, _level: u8, part: &[u8]) -> farc_core::Result<Vec<u8>> {
        let mut codecs = self.0.lock().expect("no worker panicked");
        let entry = codecs.entry(codec).or_default();
        entry.records += 1;
        entry.bytes += part.len() as u64;
        Ok(Vec::new())
    }
}

struct Dispatcher {
    allow_unvalidated: bool,
}

impl PartRestorer for Dispatcher {
    fn restore_part(&self, codec: u8, level: u8, part: &[u8]) -> farc_core::Result<Vec<u8>> {
        let corrupt = |reason: String| FarcError::CorruptedBlock { offset: 0, reason };
        let entry = registry::find(Container::Xt09, codec)
            .ok_or_else(|| FarcError::UnsupportedCodec(format!("xt09 record codec {codec}")))?;
        let backend = backend::select(entry.backend, self.allow_unvalidated)
            .map_err(FarcError::UnsupportedCodec)?;
        // u24 metadata size and a flag byte, u32 stream size, metadata, plain text.
        let header = part.first_chunk::<8>().ok_or_else(|| corrupt("short record".into()))?;
        let word = |at: usize| {
            u32::from_le_bytes([header[at], header[at + 1], header[at + 2], header[at + 3]]) as usize
        };
        let (size, expected) = (word(0) & 0x00ff_ffff, word(4));
        if expected > backend::SIZE_LIMIT {
            return Err(corrupt(format!("record declares {expected} bytes")));
        }
        let metadata = part.get(8..8 + size).ok_or_else(|| corrupt("short record metadata".into()))?;
        let metadata = [&[level], metadata].concat();
        backend.restore(&part[8 + size..], &metadata, expected).map_err(corrupt)
    }
}

fn run(restorer: &dyn PartRestorer, input: &[u8], output: &mut dyn Write) -> Result<u64> {
    let container = Container::identify(input);
    if container != Container::Xt09 {
        return Err(format!("expected the xt09 container, found {}", container.name()));
    }
    let mut cursor = Cursor::new(input);
    let written = decode_xt09(restorer, &mut cursor, output).map_err(|e| format!("xt09: {e}"))?;
    let rest = input.len() as u64 - cursor.position();
    if rest != 0 {
        return Err(format!("xt09: {rest} bytes follow the end marker"));
    }
    Ok(written)
}

/// Validate the framing and count the records without decoding any of them.
pub fn inspect(input: &[u8]) -> Result<Inspection> {
    let counter = Counter::default();
    let literal_bytes = run(&counter, input, &mut std::io::sink())?;
    let mut codecs = counter.0.into_inner().expect("no worker panicked");
    for (codec, summary) in &mut codecs {
        summary.backend = registry::find(Container::Xt09, *codec).map(|entry| entry.backend);
    }
    let decoders_complete = codecs.values().all(|summary| summary.backend.is_some());
    Ok(Inspection {
        container: Container::Xt09.name(), framing_valid: true, literal_bytes, codecs, decoders_complete,
    })
}

pub fn restore(input: &[u8], output: &mut dyn Write, allow_unvalidated: bool) -> Result<u64> {
    run(&Dispatcher { allow_unvalidated }, input, output)
}
