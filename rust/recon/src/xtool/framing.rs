//! Container identification from the first bytes, never from a method name.

const XT09_CHUNK: u32 = 0x0800_0000;
const MAX_DEPTH: u32 = 64;

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub enum Container {
    /// XTool 0.9 legacy framing.
    Xt09,
    /// XTL0 as written by XTool 0.4 and 0.5.
    Xtl0Guid,
    /// XTL0 as written by later versions.
    Xtl0,
    /// XTL1 and XTL2 hold I/O and executable containers, not precompressed data.
    XtlOther,
    /// XTP1 and XTP2, written by ytool.
    Ytool,
    Unknown,
}

impl Container {
    pub fn name(self) -> &'static str {
        match self {
            Self::Xt09 => "xt09",
            Self::Xtl0Guid => "xtl0-guid",
            Self::Xtl0 => "xtl0",
            Self::XtlOther => "xtl-other",
            Self::Ytool => "ytool",
            Self::Unknown => "unknown",
        }
    }

    pub fn identify(prefix: &[u8]) -> Self {
        let Some(&[a, b, c, d, e, f, g, h]) = prefix.first_chunk::<8>() else {
            return Self::Unknown;
        };
        match &[a, b, c, d] {
            b"XTL0" if u32::from_le_bytes([e, f, g, h]) <= MAX_DEPTH => Self::Xtl0,
            b"XTL0" => Self::Xtl0Guid,
            b"XTL1" | b"XTL2" => Self::XtlOther,
            b"XTP1" | b"XTP2" => Self::Ytool,
            word if u32::from_le_bytes(*word) == XT09_CHUNK => Self::Xt09,
            _ => Self::Unknown,
        }
    }
}
