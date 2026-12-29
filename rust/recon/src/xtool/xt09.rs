//! XTool 0.9 records in the CRC-validated 16 MiB profile.

use std::io::{Cursor, Read, Write};

use farc_core::codecs::xt09::{PartRestorer, Reflate, decode_xt09};
use farc_core::error::{FarcError, Result as FarcResult};

struct Restore;

impl PartRestorer for Restore {
    fn restore_part(&self, codec: u8, option: u8, part: &[u8]) -> FarcResult<Vec<u8>> {
        match codec {
            0 | 2 => crate::zlib::xt09(part, option)
                .map_err(|reason| FarcError::CorruptedBlock { offset: 0, reason }),
            1 => {
                if let Some(size) = part.get(4..8) {
                    let size = u32::from_le_bytes(size.try_into().unwrap()) as usize;
                    if size > crate::backend::SIZE_LIMIT {
                        return Err(FarcError::CorruptedBlock {
                            offset: 0,
                            reason: format!("xt09 record declares {size} bytes"),
                        });
                    }
                }
                Reflate.restore_part(codec, option, part)
            }
            _ => Err(FarcError::UnsupportedCodec(format!("xt09: record codec {codec}"))),
        }
    }
}

pub(crate) fn decode(source: &mut dyn Read, sink: &mut dyn Write) -> crate::Result<u64> {
    let mut header = [0; 4];
    source.read_exact(&mut header).map_err(|error| error.to_string())?;
    if u32::from_le_bytes(header) != 16 << 20 {
        return Err("xt09: expected a 16 MiB chunk header".into());
    }
    decode_xt09(&Restore, &mut Cursor::new(header).chain(source), sink)
        .map_err(|error| format!("xt09: {error}"))
}
