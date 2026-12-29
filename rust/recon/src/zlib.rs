//! Rebuild streams that zlib itself produced, from four parameters.

use std::mem::{MaybeUninit, size_of};

use libz_sys as z;

use crate::Result;
use crate::backend::{Backend, SIZE_LIMIT, Split, check_size};

pub struct Zlib;

const MAGIC: &[u8; 4] = b"ZP01";
const PROBE: usize = 64 << 10;

#[derive(Clone, Copy, Debug, PartialEq)]
struct Parameters {
    level: u8,
    memory: u8,
    window: u8,
    strategy: u8,
}

impl Parameters {
    fn decode(metadata: &[u8]) -> Result<Self> {
        let Some(&[level, memory, window, strategy]) = metadata.strip_prefix(MAGIC) else {
            return Err("zlib: unsupported parameter format".into());
        };
        if level > 9 || !(1..=9).contains(&memory) || !(9..=15).contains(&window) || strategy > 4 {
            return Err("zlib: parameters out of range".into());
        }
        Ok(Self { level, memory, window, strategy })
    }

    fn encode(self) -> Vec<u8> {
        [&MAGIC[..], &[self.level, self.memory, self.window, self.strategy]].concat()
    }
}

/// Compress `plain`. Stop early once the output differs from `target`.
fn deflate(plain: &[u8], p: Parameters, target: Option<&[u8]>) -> Result<Option<Vec<u8>>> {
    let mut output = Vec::new();
    let mut buffer = vec![0u8; PROBE];
    // SAFETY: the stream is zeroed, as zlib requires, and stays at one address
    // until deflateEnd. The pointers cover live buffers of the stated lengths.
    unsafe {
        let mut stream = Box::new(MaybeUninit::<z::z_stream>::zeroed());
        let stream = stream.as_mut_ptr();
        let status = z::deflateInit2_(
            stream, i32::from(p.level), z::Z_DEFLATED, -i32::from(p.window), i32::from(p.memory),
            i32::from(p.strategy), z::zlibVersion(), size_of::<z::z_stream>() as i32,
        );
        if status != z::Z_OK {
            return Err(format!("zlib: deflateInit2 failed ({status})"));
        }
        (*stream).next_in = plain.as_ptr().cast_mut();
        (*stream).avail_in = plain.len() as u32;
        let result = loop {
            (*stream).next_out = buffer.as_mut_ptr();
            (*stream).avail_out = buffer.len() as u32;
            let status = z::deflate(stream, z::Z_FINISH);
            let count = buffer.len() - (*stream).avail_out as usize;
            let start = output.len();
            output.extend_from_slice(&buffer[..count]);
            if target.is_some_and(|t| t.get(start..start + count) != Some(&buffer[..count])) {
                break Ok(None);
            }
            match status {
                z::Z_STREAM_END => break Ok(Some(output)),
                z::Z_OK | z::Z_BUF_ERROR if count > 0 => {}
                _ => break Err(format!("zlib: deflate failed ({status})")),
            }
        };
        z::deflateEnd(stream);
        result
    }
}

/// Recompress an XTool 0.9 record whose option stores decimal level and memory.
pub(crate) fn xt09(plain: &[u8], option: u8) -> Result<Vec<u8>> {
    let level = option / 10;
    let memory = option % 10;
    if plain.len() > SIZE_LIMIT || level > 9 || memory == 0 {
        return Err("unsupported xt09 zlib record size or option".into());
    }
    let parameters = Parameters { level, memory, window: 15, strategy: 0 };
    deflate(plain, parameters, None)?.ok_or_else(|| "zlib: no output".into())
}

fn inflate(deflate: &[u8]) -> Result<Vec<u8>> {
    let mut output = Vec::new();
    let mut buffer = vec![0u8; PROBE];
    // SAFETY: as in `deflate`.
    unsafe {
        let mut stream = Box::new(MaybeUninit::<z::z_stream>::zeroed());
        let stream = stream.as_mut_ptr();
        let status =
            z::inflateInit2_(stream, -15, z::zlibVersion(), size_of::<z::z_stream>() as i32);
        if status != z::Z_OK {
            return Err(format!("zlib: inflateInit2 failed ({status})"));
        }
        (*stream).next_in = deflate.as_ptr().cast_mut();
        (*stream).avail_in = deflate.len() as u32;
        let result = loop {
            (*stream).next_out = buffer.as_mut_ptr();
            (*stream).avail_out = buffer.len() as u32;
            let status = z::inflate(stream, z::Z_NO_FLUSH);
            let count = buffer.len() - (*stream).avail_out as usize;
            output.extend_from_slice(&buffer[..count]);
            if output.len() > SIZE_LIMIT {
                break Err("zlib: plain text exceeds the size limit".to_string());
            }
            match status {
                z::Z_STREAM_END if (*stream).avail_in == 0 => break Ok(output),
                z::Z_STREAM_END => {
                    break Err(format!("zlib: {} bytes follow the DEFLATE stream", (*stream).avail_in));
                }
                z::Z_OK if count > 0 || (*stream).avail_in > 0 => {}
                z::Z_OK | z::Z_BUF_ERROR => break Err("zlib: truncated DEFLATE stream".to_string()),
                _ => break Err("zlib: invalid DEFLATE stream".to_string()),
            }
        };
        z::inflateEnd(stream);
        result
    }
}

impl Backend for Zlib {
    fn id(&self) -> &'static str {
        "zlib"
    }

    fn split(&self, stream: &[u8]) -> Result<Split> {
        let plain = inflate(stream)?;
        // Common settings first. Most wrong candidates differ in the first block.
        for strategy in [z::Z_DEFAULT_STRATEGY, z::Z_FILTERED, z::Z_HUFFMAN_ONLY, z::Z_RLE, z::Z_FIXED] {
            for window in [15, 14, 13, 12, 11, 10, 9] {
                for memory in [8, 9, 7, 6, 5, 4, 3, 2, 1] {
                    for level in [6, 9, 1, 5, 8, 7, 4, 3, 2, 0] {
                        let p = Parameters { level, memory, window, strategy: strategy as u8 };
                        if let Some(output) = deflate(&plain, p, Some(stream))?
                            && output.len() == stream.len()
                        {
                            return Ok(Split { plain, metadata: p.encode() });
                        }
                    }
                }
            }
        }
        Err("zlib: no zlib parameters reproduce this stream".into())
    }

    fn restore(&self, plain: &[u8], metadata: &[u8], size: usize) -> Result<Vec<u8>> {
        let parameters = Parameters::decode(metadata)?;
        let output = deflate(plain, parameters, None)?.ok_or("zlib: no output")?;
        check_size(self.id(), output.len(), size)?;
        Ok(output)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::CStr;

    #[test]
    fn bundled_zlib_is_version_1_4() {
        // SAFETY: zlibVersion returns a pointer to a static NUL-terminated string.
        let version = unsafe { CStr::from_ptr(z::zlibVersion()) }.to_str().unwrap();
        assert!(version.starts_with("1.4"), "unexpected zlib version {version}");
    }

    #[test]
    fn parameters_round_trip() {
        for level in 0..=9u8 {
            for strategy in 0..=4u8 {
                for (memory, window) in [(1, 9), (8, 15), (9, 9)] {
                    let parameters = Parameters { level, memory, window, strategy };
                    assert_eq!(Parameters::decode(&parameters.encode()).unwrap(), parameters);
                }
            }
        }
    }

    #[test]
    fn parameters_reject_invalid_metadata() {
        let valid = b"ZP01\x06\x08\x0f\0";
        assert!(Parameters::decode(valid).is_ok());
        for metadata in [
            b"".as_slice(),
            b"ZP0".as_slice(),
            b"ZP02\x06\x08\x0f\0".as_slice(),
            b"ZP01\x06\x08\x0f\0extra".as_slice(),
            b"ZP01\x0a\x08\x0f\0".as_slice(),
            b"ZP01\x06\x00\x0f\0".as_slice(),
            b"ZP01\x06\x0a\x0f\0".as_slice(),
            b"ZP01\x06\x08\x08\0".as_slice(),
            b"ZP01\x06\x08\x10\0".as_slice(),
            b"ZP01\x06\x08\x0f\x05".as_slice(),
        ] {
            assert!(Parameters::decode(metadata).is_err(), "{metadata:?}");
        }
    }

    #[test]
    fn deflate_inflate_round_trip_and_refusals() {
        let plain = b"hello zlib 1.4 ".repeat(100);
        let parameters = Parameters { level: 6, memory: 8, window: 15, strategy: 0 };
        let stream = deflate(&plain, parameters, None).unwrap().unwrap();
        assert_eq!(inflate(&stream).unwrap(), plain);
        assert!(deflate(&plain, parameters, Some(b"not the stream")).unwrap().is_none());

        let mut trailing = stream.clone();
        trailing.push(0);
        assert!(inflate(&trailing).is_err());
        assert!(inflate(&stream[..stream.len() - 1]).is_err());
        assert!(inflate(b"").is_err());

        let backend = Zlib;
        let restored = backend.restore(&plain, &parameters.encode(), stream.len()).unwrap();
        assert_eq!(restored, stream);
        let error = backend.restore(&plain, &parameters.encode(), stream.len() + 1).unwrap_err();
        assert!(error.contains("rebuilt"), "{error}");
    }
}
