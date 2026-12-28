//! Integrity checks and publication of verified output.

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

use sha2::{Digest, Sha256};

use crate::Result;

pub fn sha256(data: &[u8]) -> String {
    Sha256::digest(data).iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn check_digest(data: &[u8], expected: Option<&str>) -> Result<()> {
    let actual = sha256(data);
    match expected {
        Some(expected) if !expected.eq_ignore_ascii_case(&actual) => {
            Err(format!("SHA-256 mismatch: expected {expected}, got {actual}"))
        }
        _ => Ok(()),
    }
}

/// Write a new file. An existing file is never replaced.
pub fn publish(path: &Path, data: &[u8]) -> Result<()> {
    let describe = |e: std::io::Error| format!("{}: {e}", path.display());
    let mut file = OpenOptions::new().write(true).create_new(true).open(path).map_err(describe)?;
    if let Err(error) = file.write_all(data).and_then(|()| file.sync_all()) {
        drop(file);
        let _ = fs::remove_file(path);
        return Err(describe(error));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temporary(label: &str) -> std::path::PathBuf {
        let nonce = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        std::env::temp_dir().join(format!(
            "fitunpack-recon-test-{label}-{}-{nonce}",
            std::process::id()
        ))
    }

    #[test]
    fn sha256_matches_nist_vectors() {
        assert_eq!(sha256(b""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert_eq!(sha256(b"abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        assert_eq!(
            sha256(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
        assert_eq!(
            sha256(b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu"),
            "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1"
        );
        assert_eq!(
            sha256(&vec![b'a'; 1_000_000]),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
    }

    #[test]
    fn streaming_sha256_matches_one_shot_across_block_boundaries() {
        for length in 0..=130usize {
            let data: Vec<u8> = (0..length)
                .map(|index| ((index * 37 + length * 11) & 0xff) as u8)
                .collect();
            let mut hasher = Sha256::new();
            let split = length / 3;
            hasher.update(&data[..split]);
            hasher.update(&data[split..]);
            let digest: String = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect();
            assert_eq!(digest, sha256(&data), "length {length}");
        }
    }

    #[test]
    fn check_digest_accepts_none_and_case_insensitive_match() {
        let digest = sha256(b"abc");
        assert!(check_digest(b"abc", None).is_ok());
        assert!(check_digest(b"abc", Some(&digest)).is_ok());
        assert!(check_digest(b"abc", Some(&digest.to_ascii_uppercase())).is_ok());
    }

    #[test]
    fn check_digest_rejects_wrong_and_malformed_values() {
        let digest = sha256(b"abc");
        for wrong in [
            "0".repeat(64),
            digest[..63].to_string(),
            format!("{digest}0"),
            "g".repeat(64),
            String::new(),
            format!(" {digest}"),
        ] {
            let error = check_digest(b"abc", Some(&wrong)).unwrap_err();
            assert!(error.contains("SHA-256 mismatch"), "{error}");
            assert!(error.contains(&digest), "{error}");
        }
    }

    #[test]
    fn publish_creates_new_files_and_never_replaces_them() {
        let path = temporary("publish");
        let _ = fs::remove_file(&path);
        publish(&path, b"first").unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"first");

        let error = publish(&path, b"second").unwrap_err();
        assert!(!error.is_empty());
        assert_eq!(fs::read(&path).unwrap(), b"first");
        fs::remove_file(&path).unwrap();

        publish(&path, b"").unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"");
        fs::remove_file(&path).unwrap();
    }
}
