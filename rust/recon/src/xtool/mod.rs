//! XTool streams, split into independent layers.
//!
//! | Layer | Module |
//! | --- | --- |
//! | Container identification | [`framing`] |
//! | Chunk and record parsing | `farc_core::codecs::xt09` |
//! | XTL0 framing and record names | [`xtl0`] |
//! | Record codec registry | [`registry`] |
//! | Dispatch to a decoder | [`dispatch`] |
//! | Reconstruction | [`crate::backend`] |
//! | Size and digest checks | [`crate::verify`] |

pub mod dispatch;
pub mod framing;
pub mod registry;
pub mod xtl0;
pub(crate) mod xt09;
