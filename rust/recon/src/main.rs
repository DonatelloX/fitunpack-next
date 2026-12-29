//! Command line adapter. Results are one JSON object on standard output.

use std::path::Path;
use std::process::ExitCode;
use std::time::Duration;

use fitunpack_recon::backend::{Bounded, SIZE_LIMIT, descriptors, select, split_verified};
use fitunpack_recon::chain;
use fitunpack_recon::container::{self, Request};
use fitunpack_recon::verify::{check_digest, publish, sha256};
use fitunpack_recon::xtool::{dispatch, framing::Container};
use fitunpack_recon::Result;
use serde_json::json;

/// Raised only when an existing command, field or exit code changes its meaning.
const API_VERSION: u32 = 1;
const WORKER: &str = "fitunpack-recon";
const FAILED: u8 = 1;
const USAGE_ERROR: u8 = 2;
const UNSUPPORTED: u8 = 3;

const USAGE: &str = "usage:
  fitunpack-recon version
  fitunpack-recon capabilities
  fitunpack-recon probe INPUT [--offset N] [--length N]
  fitunpack-recon xtool-scan INPUT [--offset N] [--length N] [--outer METHOD]
                  [--max-size N] [--timeout SECONDS]
  fitunpack-recon decode BACKEND INPUT OUTPUT (--size N | --max-size N)
                  [--offset N] [--length N] [--sha256 HEX]
  fitunpack-recon verify BACKEND INPUT --sha256 HEX (--size N | --max-size N)
                  [--offset N] [--length N]
  fitunpack-recon verify BACKEND PLAIN METADATA --sha256 HEX --size N

  fitunpack-recon backends
  fitunpack-recon split BACKEND STREAM PLAIN METADATA
  fitunpack-recon restore BACKEND PLAIN METADATA OUTPUT --size N [--sha256 HEX]
  fitunpack-recon restore-container BACKEND INPUT OUTPUT --size N [--sha256 HEX]
  fitunpack-recon xtool-inspect INPUT
  fitunpack-recon xtool-restore INPUT OUTPUT --size N [--sha256 HEX]
  fitunpack-recon xtool-restore-profile INPUT OUTPUT --size N --sha256 HEX

--allow-unvalidated permits a backend that has no independent fixture.
STREAM is one raw DEFLATE stream. Existing files are never replaced.
xtool-scan undoes the FreeArc stages of --outer, reads at most --max-size bytes
of the XTL0 stream below them and names its records. It writes nothing.
decode streams one self-contained file; the other commands hold it in memory.
Exit codes: 0 done, 1 invalid data or I/O error, 2 usage, 3 unsupported format.";

struct Failure {
    code: u8,
    message: String,
}

impl From<String> for Failure {
    fn from(message: String) -> Self {
        // The prefix farc uses for recognised features without a decoder.
        let code = if message.starts_with("unsupported: ") { UNSUPPORTED } else { FAILED };
        Self { code, message }
    }
}

fn usage(message: impl Into<String>) -> Failure {
    Failure { code: USAGE_ERROR, message: message.into() }
}

fn unsupported(message: String) -> Failure {
    Failure { code: UNSUPPORTED, message }
}

#[derive(Default)]
struct Arguments {
    positional: Vec<String>,
    size: Option<u64>,
    maximum: Option<u64>,
    offset: u64,
    length: Option<u64>,
    sha256: Option<String>,
    outer: String,
    timeout: Option<u64>,
    allow_unvalidated: bool,
}

fn parse(mut arguments: impl Iterator<Item = String>) -> std::result::Result<Arguments, Failure> {
    let mut parsed = Arguments::default();
    while let Some(argument) = arguments.next() {
        let mut value = || arguments.next().ok_or_else(|| usage(format!("{argument} needs a value")));
        let mut number =
            || value()?.parse().map_err(|_| usage(format!("{argument} needs a byte count")));
        match argument.as_str() {
            "--size" => parsed.size = Some(number()?),
            "--max-size" => parsed.maximum = Some(number()?),
            "--offset" => parsed.offset = number()?,
            "--length" => parsed.length = Some(number()?),
            "--outer" => parsed.outer = value()?,
            "--timeout" => parsed.timeout = Some(number()?),
            "--sha256" => parsed.sha256 = Some(value()?),
            "--allow-unvalidated" => parsed.allow_unvalidated = true,
            option if option.starts_with("--") => {
                return Err(usage(format!("unknown option {option}\n{USAGE}")));
            }
            _ => parsed.positional.push(argument),
        }
    }
    Ok(parsed)
}

fn capabilities() -> serde_json::Value {
    let backends: Vec<_> = descriptors().backends.iter().map(|item| json!({
        "id": item.backend_id, "available": item.decoder_available, "kind": item.kind,
        "format": item.format_family, "versions": item.supported_versions,
        "encoder": item.encoder_available, "bit_exact": item.bit_exact_supported,
        "streaming": item.streaming_supported, "validation": item.validation_status,
        "auto_eligible": item.auto_eligible, "license": item.license,
    })).collect();
    json!({
        "worker": WORKER, "version": env!("CARGO_PKG_VERSION"), "api_version": API_VERSION,
        "commands": ["version", "capabilities", "probe", "decode", "verify", "xtool-scan", "xtool-restore-profile"],
        "in_memory_limit": SIZE_LIMIT, "backends": backends,
    })
}

fn read(path: &str) -> Result<Vec<u8>> {
    let size = std::fs::metadata(path).map_err(|e| format!("{path}: {e}"))?.len();
    // A container also holds metadata and literals.
    if size > 2 * SIZE_LIMIT as u64 {
        return Err(format!("{path}: exceeds the input limit of {} bytes", 2 * SIZE_LIMIT));
    }
    std::fs::read(path).map_err(|e| format!("{path}: {e}"))
}

fn to_value(value: impl serde::Serialize) -> std::result::Result<serde_json::Value, Failure> {
    serde_json::to_value(value).map_err(|e| e.to_string().into())
}

fn digest_required(options: &Arguments) -> std::result::Result<(), Failure> {
    if options.sha256.is_none() {
        return Err(usage("verify needs --sha256: without it nothing would be compared"));
    }
    Ok(())
}

/// Check that the input names the format of the requested backend.
fn request<'a>(
    id: &str, input: &'a str, options: &'a Arguments,
) -> std::result::Result<Request<'a>, Failure> {
    select(id, options.allow_unvalidated).map_err(unsupported)?;
    let path = Path::new(input);
    let found = container::probe(path, options.offset, options.length)?;
    if found.backend != Some(id) {
        let reason = found.reason.unwrap_or_else(|| "another backend applies".into());
        return Err(unsupported(format!("{id}: input is {}: {reason}", found.format)));
    }
    let maximum = options.size.or(options.maximum).ok_or_else(|| usage("--size or --max-size is required"))?;
    Ok(Request {
        backend: found.backend.unwrap_or_default(), allow_unvalidated: options.allow_unvalidated,
        input: path, offset: options.offset, length: options.length,
        size: options.size, maximum, sha256: options.sha256.as_deref(),
    })
}

fn run(arguments: Vec<String>) -> std::result::Result<serde_json::Value, Failure> {
    if matches!(arguments.first().map(String::as_str), Some("version" | "--version")) {
        return Ok(json!({
            "worker": WORKER, "version": env!("CARGO_PKG_VERSION"), "api_version": API_VERSION,
        }));
    }
    let options = parse(arguments.into_iter())?;
    let names: Vec<&str> = options.positional.iter().map(String::as_str).collect();
    let size = || match options.size {
        None => Err(usage("--size is required")),
        Some(size) if size > SIZE_LIMIT as u64 => {
            Err(usage(format!("--size exceeds the limit of {SIZE_LIMIT} bytes")))
        }
        Some(size) => Ok(size as usize),
    };
    let choose = |id: &str| select(id, options.allow_unvalidated).map_err(unsupported);
    let finish = |output: &[u8], path: &str| {
        check_digest(output, options.sha256.as_deref())?;
        publish(Path::new(path), output)?;
        Ok(json!({"size": output.len(), "sha256": sha256(output)}))
    };
    match names[..] {
        ["capabilities"] => Ok(capabilities()),
        ["probe", input] => to_value(container::probe(Path::new(input), options.offset, options.length)?),
        ["xtool-restore-profile", input, output] => {
            digest_required(&options)?;
            let size = options.size.ok_or_else(|| usage("--size is required"))?;
            let request = Request {
                backend: "xtool-xt09-profile", allow_unvalidated: false,
                input: Path::new(input), offset: options.offset, length: options.length,
                size: Some(size), maximum: size, sha256: options.sha256.as_deref(),
            };
            to_value(container::decode(&request, Path::new(output))?)
        }
        ["xtool-scan", input] => to_value(chain::probe(
            Path::new(input), options.offset, options.length, &options.outer,
            options.maximum.unwrap_or(u64::MAX), Duration::from_secs(options.timeout.unwrap_or(86400)),
        )?),
        ["decode", id, input, output] => {
            to_value(container::decode(&request(id, input, &options)?, Path::new(output))?)
        }
        ["verify", id, input] => {
            digest_required(&options)?;
            to_value(container::verify(&request(id, input, &options)?)?)
        }
        ["verify", id, plain, metadata] => {
            digest_required(&options)?;
            let output = choose(id)?.restore(&read(plain)?, &read(metadata)?, size()?)?;
            check_digest(&output, options.sha256.as_deref())?;
            Ok(json!({"size": output.len(), "sha256": sha256(&output)}))
        }
        ["backends"] => to_value(descriptors()),
        ["split", id, stream, plain, metadata] => {
            let split = split_verified(choose(id)?, &read(stream)?)?;
            publish(Path::new(plain), &split.plain)?;
            publish(Path::new(metadata), &split.metadata).inspect_err(|_| {
                let _ = std::fs::remove_file(plain);
            })?;
            Ok(json!({
                "backend": id, "bit_exact": true,
                "plain_size": split.plain.len(), "plain_sha256": sha256(&split.plain),
                "metadata_size": split.metadata.len(), "metadata_sha256": sha256(&split.metadata),
            }))
        }
        ["restore", id, plain, metadata, output] => {
            let backend = choose(id)?;
            finish(&backend.restore(&read(plain)?, &read(metadata)?, size()?)?, output)
        }
        ["restore-container", id, input, output] => {
            let backend = choose(id)?;
            finish(&backend.restore_container(&read(input)?, size()?)?, output)
        }
        ["xtool-inspect", input] => {
            let data = read(input)?;
            match Container::identify(&data) {
                Container::Xt09 => {
                    to_value(dispatch::inspect(&data)?)
                }
                other => Ok(json!({"container": other.name(), "framing_valid": null})),
            }
        }
        ["xtool-restore", input, output] => {
            let size = size()?;
            let mut data = Bounded::new(size);
            dispatch::restore(&read(input)?, &mut data, options.allow_unvalidated)?;
            fitunpack_recon::backend::check_size("xt09", data.data.len(), size)?;
            finish(&data.data, output)
        }
        _ => Err(usage(USAGE)),
    }
}

fn main() -> ExitCode {
    container::exit_on_panic(FAILED.into());
    match run(std::env::args().skip(1).collect()) {
        Ok(value) => {
            println!("{value}");
            ExitCode::SUCCESS
        }
        Err(failure) => {
            eprintln!("error: {}", failure.message);
            ExitCode::from(failure.code)
        }
    }
}
