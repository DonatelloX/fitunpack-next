//! DEFLATE reconstruction and XTool legacy dispatch for fitunpack.

pub mod backend;
pub mod chain;
pub mod container;
pub mod verify;
pub mod xtool;
mod zlib;

pub type Result<T> = std::result::Result<T, String>;
