//! Read the framing of an XTL0 stream and name its records without decoding them.
//!
//! The record codec identifiers depend on the XTool version, which the stream
//! does not declare. The scan accepts an identifier only when the names in the
//! method string leave a single reading, and when farc reads it the same way.

use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Cursor, Read};

use serde::Serialize;

use super::framing::Container;
use crate::Result;

const EXTENDED: u8 = 1;
const NESTED: u8 = 2;
const DUPLICATED: u8 = 4;
const MAX_ENTRIES: u32 = 32_000_000;
const MAX_DEPTH: u32 = 64;
const MAX_RECORDS: usize = 1 << 20;

/// Codec families in the order of XTool's codec list, starting at zlib.
const FAMILIES: [(&str, &[&str]); 7] = [
    ("zlib", &["zlib", "reflate", "preflate", "png"]),
    ("lz4", &["lz4"]),
    ("lzo", &["lzo"]),
    ("zstd", &["zstd"]),
    ("oodle", &["lzna", "kraken", "mermaid", "selkie", "hydra", "leviathan", "oodle"]),
    ("media", &["flac", "packjpg", "brunsli", "jojpeg"]),
    ("dstorage", &["gdeflate"]),
];

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
struct Key {
    codec: u8,
    sub: u8,
    patched: bool,
    blocked: bool,
    /// Options use the 5-bit codec layout of XTool up to 0.7.3.
    old: bool,
}

#[derive(Debug, Serialize)]
pub struct Records {
    pub name: String,
    pub codec: u8,
    pub records: u64,
    pub bytes: u64,
    pub decoder: bool,
    pub evidence: &'static str,
    /// Why there is no decoder: VERSION, SUBCODEC or AMBIGUOUS.
    pub problem: Option<&'static str>,
    pub reason: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct Scan {
    pub format: &'static str,
    pub method: String,
    pub chunks: u64,
    pub literal_bytes: u64,
    pub scanned_bytes: u64,
    /// The end marker was reached. Otherwise later records are unknown.
    pub complete: bool,
    pub records: Vec<Records>,
    /// Features outside the records that have no validated decoder.
    pub unsupported: Vec<String>,
    /// Every record and feature seen so far has a decoder.
    pub decodable: bool,
    /// The same, counting only what independent fixtures cover.
    pub validated: bool,
}

enum Stop {
    /// The read budget ended. What was read is well formed.
    Budget,
    Invalid(String),
}

type Step<T> = std::result::Result<T, Stop>;

struct Source<'a> {
    inner: &'a mut dyn Read,
    read: u64,
    budget: u64,
}

impl Source<'_> {
    fn take(&mut self, size: u64, mut keep: Option<&mut Vec<u8>>) -> Step<()> {
        let mut left = size;
        let mut buffer = [0u8; 1 << 16];
        while left > 0 {
            let allowed = self.budget - self.read;
            if allowed == 0 {
                return Err(Stop::Budget);
            }
            let want = left.min(allowed).min(buffer.len() as u64) as usize;
            match self.inner.read(&mut buffer[..want]) {
                Ok(0) => return Err(Stop::Invalid("truncated stream".into())),
                Ok(count) => {
                    if let Some(data) = keep.as_mut() {
                        data.extend_from_slice(&buffer[..count]);
                    }
                    self.read += count as u64;
                    left -= count as u64;
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => return Err(Stop::Invalid(error.to_string())),
            }
        }
        Ok(())
    }

    fn array<const N: usize>(&mut self) -> Step<[u8; N]> {
        let mut data = Vec::with_capacity(N);
        self.take(N as u64, Some(&mut data))?;
        Ok(data.try_into().expect("the requested length was read"))
    }

    fn u8(&mut self) -> Step<u8> {
        Ok(self.array::<1>()?[0])
    }

    fn i32(&mut self) -> Step<i32> {
        Ok(i32::from_le_bytes(self.array()?))
    }

    fn u32(&mut self) -> Step<u32> {
        Ok(u32::from_le_bytes(self.array()?))
    }

    fn size(&mut self, what: &str) -> Step<u64> {
        u64::try_from(self.i32()?).map_err(|_| invalid(format!("negative {what}")))
    }

    fn resources(&mut self) -> Step<()> {
        let count = self.size("resource count")?;
        if count > 65_536 {
            return Err(invalid(format!("{count} resources")));
        }
        for _ in 0..count {
            let name = self.u8()?;
            self.take(name.into(), None)?;
            let size = self.size("resource size")?;
            self.take(size, None)?;
        }
        Ok(())
    }
}

fn invalid(message: impl Into<String>) -> Stop {
    Stop::Invalid(message.into())
}

#[derive(Default)]
struct Tally {
    legacy: bool,
    deduplicated: bool,
    method: String,
    chunks: u64,
    literal_bytes: u64,
    records: BTreeMap<Key, (u64, u64)>,
    unsupported: BTreeSet<String>,
}

impl Tally {
    fn chunk(&mut self, source: &mut Source, count: i32, depth: u32) -> Step<()> {
        let count = count as usize;
        if count > MAX_RECORDS {
            return Err(invalid(format!("{count} records in one chunk")));
        }
        let mut declared = 0;
        if !self.legacy || count > 0 {
            declared = i64::from_le_bytes(source.array()?);
        }
        let mut headers = Vec::new();
        let mut total = 0i64;
        for _ in 0..count {
            let header: [u8; 18] = source.array()?;
            let word = |at: usize| i32::from_le_bytes(header[at..at + 4].try_into().expect("four bytes"));
            let (kind, old, new, option) = (header[0], word(1), word(5), word(14) as u32);
            if kind & !(EXTENDED | NESTED | DUPLICATED) != 0 || old < 0 || new < 0 {
                return Err(invalid("invalid record header"));
            }
            total += i64::from(new);
            headers.push((kind, new as u64, header[13], option));
        }
        if total != declared {
            return Err(invalid(format!("records hold {total} bytes, the chunk declares {declared}")));
        }
        for &(kind, size, codec, option) in &headers {
            self.record(source, kind, size, codec, option, depth)?;
        }
        for _ in 0..=count {
            let literal = source.u32()?;
            source.take(literal.into(), None)?;
            self.literal_bytes += u64::from(literal);
        }
        self.chunks += 1;
        Ok(())
    }

    fn record(
        &mut self, source: &mut Source, kind: u8, size: u64, codec: u8, option: u32, depth: u32,
    ) -> Step<()> {
        if kind & DUPLICATED != 0 {
            if depth > 0 {
                self.unsupported.insert("duplicated record inside a nested stream".into());
            } else if !self.deduplicated {
                return Err(invalid("duplicated record without a deduplication table"));
            }
            return source.take(size, None);
        }
        // The 3-bit layout puts 7 bits of zlib level at bit 3 and 3 bits of window
        // at bit 10. LZ4HC has only the default acceleration of 1 between its level and
        // the block size, when XTool 0.7.9 found the block without a plugin. Old levels
        // 5 to 7 look the same: the decoder then checks the restored size.
        let old = match option & 7 {
            0 if codec == 5 + u8::from(!self.legacy) || codec == 7 && !self.named(1) => option >> 13 != 0,
            1 if self.named(1) && !self.named(0) => match option >> 7 & 0xff {
                0 => false,
                1 => option >> 3 & 15 == 0,
                _ => true,
            },
            _ => false,
        };
        let key = Key {
            codec, old,
            sub: (option & if self.legacy { 31 } else { 7 }) as u8,
            patched: option >> 31 != 0,
            blocked: option >> 14 & 0x1fff != 0,
        };
        let entry = self.records.entry(key).or_default();
        entry.0 += 1;
        entry.1 += size;
        if kind & (EXTENDED | NESTED) == 0 {
            return source.take(size, None);
        }
        let mut data = Vec::new();
        source.take(size, Some(&mut data))?;
        let mut main = data.as_slice();
        if kind & EXTENDED != 0 {
            let (body, tail) = data.split_last_chunk::<4>().ok_or_else(|| invalid("short extended record"))?;
            let extra = u32::from_le_bytes(*tail) as usize;
            main = body
                .len()
                .checked_sub(extra)
                .map(|end| &body[..end])
                .ok_or_else(|| invalid("invalid extended record"))?;
        }
        if kind & NESTED != 0 {
            if depth >= MAX_DEPTH {
                return Err(invalid("nesting is too deep"));
            }
            let mut cursor = Cursor::new(main);
            let mut inner = Source { inner: &mut cursor, read: 0, budget: u64::MAX };
            loop {
                let count = inner.i32()?;
                if count < 0 {
                    break;
                }
                self.chunk(&mut inner, count, depth + 1)?;
            }
        }
        Ok(())
    }

    /// Chunks of nested streams are counted too.
    fn stream(&mut self, source: &mut Source) -> Step<()> {
        if source.array::<4>()? != *b"XTL0" {
            return Err(invalid("not an XTL0 stream"));
        }
        if self.legacy {
            source.take(16, None)?;
        }
        source.i32()?; // Depth.
        let length = source.u8()?;
        let mut name = Vec::new();
        source.take(length.into(), Some(&mut name))?;
        self.method = String::from_utf8_lossy(&name).to_ascii_lowercase();
        source.resources()?;
        if self.legacy {
            self.deduplicated = source.u8()? != 0;
            if self.deduplicated {
                source.take(16, None)?;
                self.duplicates(source)?;
            }
        } else {
            let mode = source.i32()?;
            let outer = source.u8()?;
            self.deduplicated = mode > -2;
            if outer != 0 {
                self.unsupported.insert(format!("outer compression {outer}"));
            }
            if mode > 0 {
                self.unsupported.insert("body compressed with SREP".into());
            }
            if outer != 0 || mode > 0 {
                return Err(Stop::Budget); // The chunks are not readable from here.
            }
            if self.deduplicated {
                self.duplicates(source)?;
                source.take(8, None)?;
            }
        }
        loop {
            if !self.legacy {
                source.resources()?;
            }
            let count = source.i32()?;
            if count < 0 {
                return Ok(());
            }
            self.chunk(source, count, 0)?;
        }
    }

    fn duplicates(&mut self, source: &mut Source) -> Step<()> {
        let count = source.u32()?;
        if count > MAX_ENTRIES {
            return Err(invalid(format!("{count} deduplication entries")));
        }
        source.take(u64::from(count) * 8, None)
    }

    fn named(&self, family: usize) -> bool {
        FAMILIES[family].1.iter().any(|name| self.method.contains(name))
    }

    /// Identifier of zlib, if one value explains all the identifiers seen.
    fn base(&self) -> Option<u8> {
        let candidates: &[u8] = if self.legacy { &[5] } else { &[6, 7] };
        let mut fitting = candidates.iter().copied().filter(|base| {
            self.records.keys().all(|key| {
                key.codec
                    .checked_sub(*base)
                    .is_some_and(|family| (family as usize) < FAMILIES.len() && self.named(family.into()))
            })
        });
        let first = fitting.next();
        first.filter(|_| fitting.next().is_none())
    }

    /// The family chosen by `resolve_codec_family` in farc 3ab222b.
    fn farc_family(&self, codec: u8) -> Option<&'static str> {
        let (zlib, lz4, zstd) = (self.named(0), self.named(1), self.named(3));
        match codec {
            5 if zlib => Some("zlib"),
            6 if zlib => Some("zlib"),
            6 if lz4 => Some("lz4"),
            7 if lz4 => Some("lz4"),
            7 if zlib => Some("zlib"),
            8 if lz4 => Some("lz4"),
            9 | 10 if zstd => Some("zstd"),
            _ => None,
        }
    }

    /// Name, evidence for the decoder, and the problem when there is none.
    fn describe(&self, key: Key, base: Option<u8>) -> (String, &'static str, Option<(&'static str, String)>) {
        const NONE: &str = "DECODER_UNAVAILABLE";
        let Some(base) = base else {
            return (
                format!("codec {}", key.codec), NONE,
                Some(("AMBIGUOUS", format!("codec identifiers do not match the method {:?}", self.method))),
            );
        };
        let family = FAMILIES[usize::from(key.codec - base)].0;
        let (name, evidence) = match (family, key.sub) {
            ("zlib", 0) => ("zlib", "SYNTHETICALLY_VALIDATED"),
            ("zlib", 1) => ("reflate", "FIXTURE_UNAVAILABLE"),
            ("zlib", 2) => ("preflate", "SYNTHETICALLY_VALIDATED"),
            ("zlib", 3) => ("png", "FIXTURE_UNAVAILABLE"),
            ("lz4", 0) => ("lz4", "SYNTHETICALLY_VALIDATED"),
            ("lz4", 1) => ("lz4hc", "REAL_SAMPLE_VALIDATED"),
            ("lz4", 2) => ("lz4f", "FIXTURE_UNAVAILABLE"),
            ("zstd", 0) => ("zstd", "FIXTURE_UNAVAILABLE"),
            _ => return (
                format!("{family} variant {}", key.sub), NONE, Some(("SUBCODEC", "no decoder for this record codec".into())),
            ),
        };
        if key.old || self.legacy && name == "reflate" {
            return (
                format!("{name} with old options"), NONE,
                Some(("VERSION", "farc does not read the option layout of XTool up to 0.7.3".into())),
            );
        }
        if self.farc_family(key.codec) != Some(family) {
            return (
                name.into(), NONE,
                Some(("SUBCODEC", format!("farc reads codec {} of {:?} as another family", key.codec, self.method))),
            );
        }
        match (family, key.patched, key.blocked) {
            ("lz4", true, _) => (format!("{name} with corrections"), "FIXTURE_UNAVAILABLE", None),
            ("zstd", true, _) => (
                "zstd with corrections".into(), NONE, Some(("SUBCODEC", "farc ignores the corrections".into())),
            ),
            ("zstd", _, true) => (
                "zstd with a block size".into(), NONE, Some(("SUBCODEC", "farc ignores the block size".into())),
            ),
            _ => (name.into(), evidence, None),
        }
    }
}

/// Whether independent data, synthetic or real, covers a decoder.
pub fn has_evidence(status: &str) -> bool {
    matches!(status, "SYNTHETICALLY_VALIDATED" | "REAL_SAMPLE_VALIDATED")
}

/// Scan at most `budget` bytes of a stream that starts with its magic.
pub fn scan(input: &mut dyn Read, budget: u64) -> Result<Scan> {
    let mut prefix = Vec::new();
    Read::take(&mut *input, 8).read_to_end(&mut prefix).map_err(|e| e.to_string())?;
    let container = Container::identify(&prefix);
    let mut result = Scan {
        format: container.name(), method: String::new(), chunks: 0, literal_bytes: 0,
        scanned_bytes: prefix.len() as u64, complete: false, records: Vec::new(),
        unsupported: Vec::new(), decodable: false, validated: false,
    };
    if !matches!(container, Container::Xtl0 | Container::Xtl0Guid) {
        result.unsupported.push(format!("container {}", container.name()));
        return Ok(result);
    }
    let mut joined = Cursor::new(prefix).chain(input);
    let mut source = Source { inner: &mut joined, read: 0, budget };
    let mut tally = Tally { legacy: container == Container::Xtl0Guid, ..Tally::default() };
    match tally.stream(&mut source) {
        Ok(()) => result.complete = true,
        Err(Stop::Budget) => {}
        Err(Stop::Invalid(reason)) => return Err(format!("{}: {reason}", container.name())),
    }
    let read = source.read;
    if result.complete && joined.read(&mut [0]).map_err(|e| e.to_string())? != 0 {
        return Err(format!("{}: data follows the end marker", container.name()));
    }
    let base = tally.base();
    let mut kinds: BTreeMap<(String, u8), Records> = BTreeMap::new();
    for (&key, &(records, bytes)) in &tally.records {
        let (name, evidence, problem) = tally.describe(key, base);
        let (problem, reason) = problem.unzip();
        let entry = kinds.entry((name.clone(), key.codec)).or_insert(Records {
            name, codec: key.codec, records: 0, bytes: 0, decoder: evidence != "DECODER_UNAVAILABLE",
            evidence, problem, reason,
        });
        entry.records += records;
        entry.bytes += bytes;
    }
    result.records = kinds.into_values().collect();
    result.unsupported = tally.unsupported.into_iter().collect();
    result.decodable = result.unsupported.is_empty() && result.records.iter().all(|item| item.decoder);
    result.validated = result.decodable
        && result.records.iter().all(|item| has_evidence(item.evidence));
    result.method = tally.method;
    result.chunks = tally.chunks;
    result.literal_bytes = tally.literal_bytes;
    result.scanned_bytes = read;
    Ok(result)
}
