//! Identification and streaming decoding of self-contained files.
//!
//! A format is recognised by its own signature and version. Nothing is decoded
//! to find out what it is, and an unrecognised input never reaches a decoder.

use std::fs::{self, File, OpenOptions};
use std::io::{BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::Result;
use crate::xtool::{framing::Container, xtl0};

/// Enough for a PCF header with a very long file name.
const PREFIX: u64 = 4096;
const BUFFER: usize = 1 << 20;
/// Only this version has independent fixtures.
const PCF_VERSION: &str = "0.4.8";

#[derive(Debug, Serialize)]
pub struct Probe {
    pub format: &'static str,
    pub version: Option<String>,
    /// The backend of `decode` for this input, or none.
    pub backend: Option<&'static str>,
    pub reason: Option<String>,
}

/// Open `length` bytes at `offset`, or everything after it.
pub(crate) fn span(path: &Path, offset: u64, length: Option<u64>) -> Result<(std::io::Take<File>, u64)> {
    let describe = |e: std::io::Error| format!("{}: {e}", path.display());
    let mut file = File::open(path).map_err(describe)?;
    let size = file.metadata().map_err(describe)?.len();
    let available = size.checked_sub(offset).ok_or_else(|| format!("{}: offset beyond the end", path.display()))?;
    let length = length.unwrap_or(available);
    if length > available {
        return Err(format!("{}: {length} bytes requested, {available} available", path.display()));
    }
    file.seek(SeekFrom::Start(offset)).map_err(describe)?;
    Ok((file.take(length), length))
}

fn identify(prefix: &[u8]) -> Probe {
    if let Some(rest) = prefix.strip_prefix(b"PCF") {
        let mut probe = Probe { format: "precomp-pcf", version: None, backend: None, reason: None };
        let Some(&[major, minor, patch, method]) = rest.first_chunk::<4>() else {
            probe.reason = Some("truncated header".into());
            return probe;
        };
        let version = format!("{major}.{minor}.{patch}");
        if version != PCF_VERSION {
            probe.reason = Some(format!("only version {PCF_VERSION} is validated"));
        } else if method != 0 {
            probe.reason = Some(format!("on-the-fly compression method {method} has no decoder"));
        } else {
            probe.backend = Some("precomp");
        }
        probe.version = Some(version);
        return probe;
    }
    let container = Container::identify(prefix);
    if matches!(container, Container::Xtl0 | Container::Xtl0Guid) {
        return Probe { format: container.name(), version: None, backend: Some("xtool-xtl0"), reason: None };
    }
    let reason = match container {
        Container::Unknown => "no known signature",
        Container::Xt09 => "use xtool-inspect; some record codecs have no validated decoder",
        _ => "this worker has no decoder for the container",
    };
    Probe { format: container.name(), version: None, backend: None, reason: Some(reason.into()) }
}

pub fn probe(path: &Path, offset: u64, length: Option<u64>) -> Result<Probe> {
    let mut prefix = Vec::new();
    span(path, offset, length)?
        .0
        .take(PREFIX)
        .read_to_end(&mut prefix)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(identify(&prefix))
}

/// Hash and count the output, and stop as soon as it exceeds its bound.
struct Checked<W> {
    inner: W,
    hash: Sha256,
    written: u64,
    limit: u64,
}

impl<W: Write> Write for Checked<W> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        if bytes.len() as u64 > self.limit - self.written {
            return Err(std::io::Error::other("output exceeds its declared size"));
        }
        self.inner.write_all(bytes)?;
        self.hash.update(bytes);
        self.written += bytes.len() as u64;
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

pub struct Request<'a> {
    /// A backend of this module, already matched with the input by `probe`.
    pub backend: &'a str,
    /// Also decode records that no independent fixture covers.
    pub allow_unvalidated: bool,
    pub input: &'a Path,
    pub offset: u64,
    pub length: Option<u64>,
    pub size: Option<u64>,
    pub maximum: u64,
    pub sha256: Option<&'a str>,
}

#[derive(Debug, Serialize)]
pub struct Decoded {
    pub size: u64,
    pub sha256: String,
}

/// Refuse the stream before decoding it if any record lacks a decoder.
fn check_records(request: &Request) -> Result<()> {
    let (source, _) = span(request.input, request.offset, request.length)?;
    let scan = xtl0::scan(&mut BufReader::with_capacity(BUFFER, source), u64::MAX)?;
    let mut missing = scan.unsupported;
    for item in &scan.records {
        if !item.decoder {
            missing.push(format!("{} ({})", item.name, item.reason.as_deref().unwrap_or("no decoder")));
        } else if !request.allow_unvalidated && !xtl0::has_evidence(item.evidence) {
            missing.push(format!("{} records are {}; use --allow-unvalidated", item.name, item.evidence));
        }
    }
    if missing.is_empty() { Ok(()) } else { Err(format!("unsupported: {}", missing.join("; "))) }
}

fn run<W: Write>(request: &Request, output: W) -> Result<(Decoded, W)> {
    let id = request.backend;
    let (source, length) = span(request.input, request.offset, request.length)?;
    let mut source = BufReader::with_capacity(BUFFER, source);
    let limit = request.size.unwrap_or(request.maximum);
    let mut sink = Checked { inner: output, hash: Sha256::new(), written: 0, limit };
    if length == 0 {
        return Err(format!("{id}: empty input"));
    }
    match id {
        "precomp" => farc_core::codecs::precomp::decode_pcf_stream(&mut source, &mut sink)?,
        "xtool-xt09-profile" => crate::xtool::xt09::decode(&mut source, &mut sink)?,
        "xtool-xtl0" => {
            check_records(request)?;
            farc_core::codecs::decode_xtool_stream(&mut source, &mut sink)
                .map_err(|e| format!("{id}: {e}"))?
        }
        _ => return Err(format!("{id}: not a container format")),
    };
    let mut rest = [0];
    if source.read(&mut rest).map_err(|e| e.to_string())? != 0 {
        return Err(format!("{id}: data follows the end marker"));
    }
    if let Some(size) = request.size.filter(|size| *size != sink.written) {
        return Err(format!("{id}: rebuilt {} bytes, expected {size}", sink.written));
    }
    let sha256: String = sink.hash.finalize().iter().map(|byte| format!("{byte:02x}")).collect();
    if let Some(expected) = request.sha256.filter(|expected| !expected.eq_ignore_ascii_case(&sha256)) {
        return Err(format!("SHA-256 mismatch: expected {expected}, got {sha256}"));
    }
    Ok((Decoded { size: sink.written, sha256 }, sink.inner))
}

/// Decode without keeping the output.
pub fn verify(request: &Request) -> Result<Decoded> {
    Ok(run(request, std::io::sink())?.0)
}

/// Decode into a new file. It is removed again unless every check passes.
pub fn decode(request: &Request, output: &Path) -> Result<Decoded> {
    let describe = |e: std::io::Error| format!("{}: {e}", output.display());
    let file = OpenOptions::new().write(true).create_new(true).open(output).map_err(describe)?;
    let _guard = Partial::track(output);
    let result = run(request, BufWriter::with_capacity(BUFFER, file)).and_then(|(decoded, writer)| {
        writer.into_inner().map_err(|e| describe(e.into_error()))?.sync_all().map_err(describe)?;
        Ok(decoded)
    });
    if result.is_err() {
        let _ = fs::remove_file(output);
    }
    result
}

/// The unfinished output, for the panic hook.
static PARTIAL: Mutex<Option<PathBuf>> = Mutex::new(None);

struct Partial;

impl Partial {
    fn track(path: &Path) -> Self {
        *PARTIAL.lock().unwrap_or_else(|e| e.into_inner()) = Some(path.to_path_buf());
        Self
    }
}

impl Drop for Partial {
    fn drop(&mut self) {
        *PARTIAL.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }
}

/// End the process when a decoder panics on damaged input. farc's restore
/// threads would otherwise leave the writer waiting for a result forever.
pub fn exit_on_panic(code: i32) {
    std::panic::set_hook(Box::new(move |info| {
        if let Some(path) = PARTIAL.lock().unwrap_or_else(|e| e.into_inner()).take() {
            let _ = fs::remove_file(path);
        }
        let place = info.location().map(|at| format!(" ({}:{})", at.file(), at.line())).unwrap_or_default();
        eprintln!("error: the decoder stopped on invalid data{place}");
        std::process::exit(code);
    }));
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::verify::sha256;

    fn checked(limit: u64) -> Checked<Vec<u8>> {
        Checked { inner: Vec::new(), hash: Sha256::new(), written: 0, limit }
    }

    fn finish(sink: Checked<Vec<u8>>) -> (Vec<u8>, u64, String) {
        let Checked { inner, hash, written, limit: _ } = sink;
        let digest = hash.finalize().iter().map(|byte| format!("{byte:02x}")).collect();
        (inner, written, digest)
    }

    struct Failing {
        accept: usize,
    }

    impl Write for Failing {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            if bytes.len() > self.accept {
                return Err(std::io::Error::other("sink full"));
            }
            self.accept -= bytes.len();
            Ok(bytes.len())
        }

        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn checked_hashes_chunks_like_one_shot() {
        let data: Vec<u8> = (0..=255).cycle().take(200_000).collect();
        for step in [1usize, 7, 64, 4096, 65_537, data.len()] {
            let mut sink = checked(data.len() as u64);
            for chunk in data.chunks(step) {
                sink.write_all(chunk).unwrap();
            }
            let (output, written, digest) = finish(sink);
            assert_eq!(digest, sha256(&data), "chunk size {step}");
            assert_eq!(output, data);
            assert_eq!(written, data.len() as u64);
        }
    }

    #[test]
    fn checked_refuses_writes_beyond_the_limit() {
        let mut sink = checked(4);
        sink.write_all(b"ab").unwrap();
        sink.write_all(b"cd").unwrap();
        assert!(sink.write(b"e").is_err());
        assert_eq!(sink.inner, b"abcd");
        assert_eq!(sink.written, 4);
        sink.flush().unwrap();
        let (output, written, digest) = finish(sink);
        assert_eq!(output, b"abcd");
        assert_eq!(written, 4);
        assert_eq!(digest, sha256(b"abcd"));
    }

    #[test]
    fn checked_zero_limit_allows_only_empty_writes() {
        let mut sink = checked(0);
        sink.write_all(b"").unwrap();
        assert!(sink.write(b"x").is_err());
        let (output, written, digest) = finish(sink);
        assert!(output.is_empty());
        assert_eq!(written, 0);
        assert_eq!(digest, sha256(b""));
    }

    #[test]
    fn checked_does_not_hash_bytes_rejected_by_the_inner_writer() {
        let mut sink = Checked {
            inner: Failing { accept: 2 },
            hash: Sha256::new(),
            written: 0,
            limit: 10,
        };
        assert!(sink.write(b"abc").is_err());
        assert_eq!(sink.inner.accept, 2);
        assert_eq!(sink.written, 0);
        let (_, written, digest) = finish(Checked {
            inner: Vec::new(),
            hash: sink.hash,
            written: sink.written,
            limit: 10,
        });
        assert_eq!(written, 0);
        assert_eq!(digest, sha256(b""));
    }
}
