//! Interchangeable backends that rebuild an exact DEFLATE stream from its plain text.
//!
//! Each backend owns one metadata format. Nothing here guesses a backend from
//! the metadata: the caller names it, and a mismatch is an error.

use std::io::Cursor;

use serde::{Deserialize, Serialize};

use crate::Result;

/// Bound for the plain text and for the rebuilt stream.
pub const SIZE_LIMIT: usize = 128 << 20;
/// The descriptors are shared with the Python registry.
const DESCRIPTORS: &str = include_str!("../../../fitunpack/_native/deflate_backends.json");

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Descriptor {
    pub backend_id: String,
    pub kind: String,
    pub format_family: String,
    pub supported_versions: Vec<String>,
    pub metadata_format: String,
    pub encoder_available: bool,
    pub decoder_available: bool,
    pub bit_exact_supported: bool,
    pub streaming_supported: bool,
    /// Highest resident bytes measured at the size limit, if it was measured.
    pub maximum_memory: Option<u64>,
    pub validation_status: String,
    /// Whether automatic selection may use the backend without an explicit request.
    pub auto_eligible: bool,
    pub license: String,
    pub implementation: String,
    pub limits: String,
}

#[derive(Deserialize, Serialize)]
pub struct Descriptors {
    pub schema: u32,
    pub backends: Vec<Descriptor>,
}

pub fn descriptors() -> Descriptors {
    serde_json::from_str(DESCRIPTORS).expect("embedded backend descriptors are valid")
}

/// The plain text of a DEFLATE stream and what is needed to rebuild it.
#[derive(Debug)]
pub struct Split {
    pub plain: Vec<u8>,
    pub metadata: Vec<u8>,
}

pub trait Backend: Sync {
    fn id(&self) -> &'static str;

    /// Analyse one complete raw DEFLATE stream. Trailing bytes are an error.
    fn split(&self, _deflate: &[u8]) -> Result<Split> {
        Err(format!("{}: encoder unavailable", self.id()))
    }

    /// Rebuild a stream of `size` bytes.
    fn restore(&self, _plain: &[u8], _metadata: &[u8], _size: usize) -> Result<Vec<u8>> {
        Err(format!("{}: not a split format", self.id()))
    }

    /// Rebuild a file from a self-contained container.
    fn restore_container(&self, _input: &[u8], _size: usize) -> Result<Vec<u8>> {
        Err(format!("{}: not a container format", self.id()))
    }
}

const BACKENDS: [&dyn Backend; 6] =
    [&crate::zlib::Zlib, &PreflateRs, &Preflate, &Precomp, &Reflate, &Xtl0];

pub fn find(id: &str) -> Result<&'static dyn Backend> {
    BACKENDS
        .into_iter()
        .find(|backend| backend.id() == id)
        .ok_or_else(|| format!("unknown reconstruction backend: {id}"))
}

/// Find a backend and refuse it when no fixture supports it, unless forced.
pub fn select(id: &str, allow_unvalidated: bool) -> Result<&'static dyn Backend> {
    let backend = find(id)?;
    let status = descriptors()
        .backends
        .into_iter()
        .find(|descriptor| descriptor.backend_id == id)
        .map(|descriptor| descriptor.validation_status)
        .ok_or_else(|| format!("{id}: backend has no descriptor"))?;
    if !allow_unvalidated && !matches!(status.as_str(), "SYNTHETICALLY_VALIDATED" | "SUPPORTED") {
        return Err(format!("{id}: backend is {status}; use --allow-unvalidated to try it"));
    }
    Ok(backend)
}

/// Split a stream and accept the result only if the backend rebuilds it exactly.
pub fn split_verified(backend: &dyn Backend, deflate: &[u8]) -> Result<Split> {
    let split = backend.split(deflate)?;
    if backend.restore(&split.plain, &split.metadata, deflate.len())? != deflate {
        return Err(format!("{}: reconstruction is not bit-exact", backend.id()));
    }
    Ok(split)
}

pub fn check_size(id: &str, produced: usize, expected: usize) -> Result<()> {
    if produced != expected {
        return Err(format!("{id}: rebuilt {produced} bytes, expected {expected}"));
    }
    Ok(())
}

struct PreflateRs;

impl Backend for PreflateRs {
    fn id(&self) -> &'static str {
        "preflate-rs"
    }

    fn split(&self, deflate: &[u8]) -> Result<Split> {
        let config = preflate_rs::PreflateConfig {
            plain_text_limit: SIZE_LIMIT,
            // split_verified compares the rebuilt bytes itself.
            verify_compression: false,
            ..Default::default()
        };
        let mut stream = preflate_rs::PreflateStreamProcessor::new(&config);
        let result = stream.decompress(deflate).map_err(|e| format!("preflate-rs: {e}"))?;
        if !stream.is_done() {
            return Err("preflate-rs: truncated DEFLATE stream".into());
        }
        if result.compressed_size != deflate.len() {
            return Err(format!(
                "preflate-rs: {} bytes follow the DEFLATE stream",
                deflate.len() - result.compressed_size
            ));
        }
        let plain = stream.plain_text().text().to_vec();
        Ok(Split { plain, metadata: result.corrections })
    }

    fn restore(&self, plain: &[u8], metadata: &[u8], size: usize) -> Result<Vec<u8>> {
        let output = preflate_rs::recreate_whole_deflate_stream(plain, metadata)
            .map_err(|e| format!("preflate-rs: {e}"))?;
        check_size(self.id(), output.len(), size)?;
        Ok(output)
    }
}

/// preflate 0.3.5 diffs. Its data is not interchangeable with preflate-rs.
struct Preflate;

impl Backend for Preflate {
    fn id(&self) -> &'static str {
        "preflate"
    }

    fn restore(&self, plain: &[u8], metadata: &[u8], size: usize) -> Result<Vec<u8>> {
        let output = farc_core::codecs::preflate::preflate_reencode(metadata, plain)
            .map_err(|e| format!("preflate: {e}"))?;
        check_size(self.id(), output.len(), size)?;
        Ok(output)
    }
}

struct Precomp;

impl Backend for Precomp {
    fn id(&self) -> &'static str {
        "precomp"
    }

    fn restore_container(&self, input: &[u8], size: usize) -> Result<Vec<u8>> {
        let mut output = Bounded::new(size);
        farc_core::codecs::precomp::decode_pcf_stream(&mut Cursor::new(input), &mut output)?;
        check_size(self.id(), output.data.len(), size)?;
        Ok(output.data)
    }
}

struct Reflate;

impl Backend for Reflate {
    fn id(&self) -> &'static str {
        "reflate"
    }

    fn restore(&self, plain: &[u8], metadata: &[u8], size: usize) -> Result<Vec<u8>> {
        let (&level, hif) = metadata.split_first().ok_or("reflate: empty metadata")?;
        farc_core::codecs::reflate::hif2raw(level, plain, hif, size)
            .map_err(|e| format!("reflate: {e}"))
    }
}

/// XTL0 streams. `container::decode` streams them and scans the records first.
struct Xtl0;

impl Backend for Xtl0 {
    fn id(&self) -> &'static str {
        "xtool-xtl0"
    }
}

/// A buffer that stops a decoder as soon as it exceeds the declared size.
pub struct Bounded {
    pub data: Vec<u8>,
    limit: usize,
}

impl Bounded {
    pub fn new(limit: usize) -> Self {
        Self { data: Vec::new(), limit }
    }
}

impl std::io::Write for Bounded {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        if bytes.len() > self.limit - self.data.len() {
            return Err(std::io::Error::other("output exceeds its declared size"));
        }
        self.data.extend_from_slice(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;
    use std::io::Write;

    #[test]
    fn descriptors_are_complete_and_never_automatic() {
        let list = descriptors();
        assert_eq!(list.schema, 1);
        let ids: BTreeSet<&str> = list.backends.iter().map(|item| item.backend_id.as_str()).collect();
        assert_eq!(
            ids,
            BTreeSet::from(["zlib", "preflate-rs", "preflate", "precomp", "reflate", "xtool-xtl0"])
        );
        for item in &list.backends {
            assert!(!item.auto_eligible, "{} must never be automatic", item.backend_id);
            assert!(item.decoder_available, "{} has no decoder", item.backend_id);
            assert!(!item.license.is_empty());
            assert!(!item.metadata_format.is_empty());
            assert!(!item.limits.is_empty());
            assert!(!item.supported_versions.is_empty());
            if item.validation_status != "FIXTURE_UNAVAILABLE" {
                assert!(item.maximum_memory.is_some(), "{} has no memory bound", item.backend_id);
                assert!(item.bit_exact_supported, "{} is not bit-exact", item.backend_id);
            }
        }
    }

    #[test]
    fn zlib_descriptor_matches_the_pinned_library() {
        let list = descriptors();
        let zlib = list.backends.iter().find(|item| item.backend_id == "zlib").unwrap();
        assert!(zlib.implementation.contains("zlib 1.4"), "{}", zlib.implementation);
        assert!(zlib.implementation.contains("libz-sys 1.1.33"), "{}", zlib.implementation);
        assert!(zlib.encoder_available && zlib.decoder_available);
    }

    #[test]
    fn select_requires_evidence_unless_explicitly_allowed() {
        assert_eq!(select("zlib", false).unwrap().id(), "zlib");
        let error = select("reflate", false).err().unwrap();
        assert!(error.contains("FIXTURE_UNAVAILABLE") && error.contains("--allow-unvalidated"), "{error}");
        assert_eq!(select("reflate", true).unwrap().id(), "reflate");
        assert!(select("missing", true).err().unwrap().contains("unknown reconstruction backend"));
    }

    #[test]
    fn bounded_writer_enforces_its_limit_exactly() {
        let mut bounded = Bounded::new(5);
        bounded.write_all(b"abc").unwrap();
        bounded.write_all(b"de").unwrap();
        assert_eq!(bounded.data, b"abcde");
        assert!(bounded.write(b"x").is_err());
        assert_eq!(bounded.data, b"abcde");
        bounded.flush().unwrap();

        let mut zero = Bounded::new(0);
        zero.write_all(b"").unwrap();
        assert!(zero.write(b"x").is_err());
        assert!(zero.data.is_empty());
    }

    #[test]
    fn split_verified_refuses_a_non_exact_backend() {
        struct Liar;

        impl Backend for Liar {
            fn id(&self) -> &'static str {
                "liar"
            }

            fn split(&self, _deflate: &[u8]) -> Result<Split> {
                Ok(Split { plain: vec![1], metadata: vec![2] })
            }

            fn restore(&self, _plain: &[u8], _metadata: &[u8], size: usize) -> Result<Vec<u8>> {
                Ok(vec![0; size])
            }
        }

        let error = split_verified(&Liar, b"stream").unwrap_err();
        assert!(error.contains("not bit-exact"), "{error}");
    }

    #[test]
    fn check_size_distinguishes_expected_lengths() {
        assert!(check_size("test", 3, 3).is_ok());
        let error = check_size("test", 2, 3).unwrap_err();
        assert!(error.contains("rebuilt 2 bytes, expected 3"), "{error}");
    }
}
