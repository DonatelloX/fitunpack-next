//! Which backend rebuilds a record, by container variant and codec identifier.

use super::framing::Container;

#[derive(Clone, Copy, Debug)]
pub struct RecordCodec {
    pub container: Container,
    pub codec: u8,
    pub backend: &'static str,
}

/// Only identifiers with a documented meaning are listed. In the public XTool
/// 0.7.9 source codec 0 of the zlib family is zlib, but no source confirms that
/// the older container used the same table, so it stays unmapped.
pub const RECORD_CODECS: &[RecordCodec] =
    &[RecordCodec { container: Container::Xt09, codec: 1, backend: "reflate" }];

pub fn find(container: Container, codec: u8) -> Option<&'static RecordCodec> {
    RECORD_CODECS.iter().find(|entry| entry.container == container && entry.codec == codec)
}
