//! Research probe for the first 32 bytes after Magic2 and SREP.
//! It stops before the XTool decoder and does not apply installer transformations.

use std::fs::File;
use std::io::{BufReader, Read, Seek, SeekFrom};
use std::sync::Arc;
use std::thread;

use farc_core::{CodecRegistry, SrepCodec};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().collect();
    if args.len() != 4 {
        return Err("usage: inspect-xt-prefix ARCHIVE OFFSET PACKED_BYTES".into());
    }
    let mut input = File::open(&args[1])?;
    let offset: u64 = args[2].parse()?;
    let packed_size: u64 = args[3].parse()?;
    input.seek(SeekFrom::Start(offset))?;
    let mut input = BufReader::new(input.take(packed_size));

    let mut registry = CodecRegistry::with_builtins();
    registry.register(Arc::new(SrepCodec::with_ram_limit_mb(Some(256))));
    let magic2 = registry.get("magic2")?;
    let srep = registry.get("srep")?;
    let (mut decoded_magic2, mut magic2_output) = std::io::pipe()?;
    let (mut decoded_srep, mut srep_output) = std::io::pipe()?;

    let magic2_thread = thread::spawn(move || {
        magic2.decode(&mut input, &mut magic2_output, &[], None)
    });
    let srep_thread = thread::spawn(move || {
        srep.decode(&mut decoded_magic2, &mut srep_output, &["m3yf".into()], None)
    });
    let mut header = [0; 32];
    let result = decoded_srep.read_exact(&mut header);
    drop(decoded_srep);
    if result.is_ok() {
        let prefix: String = header.iter().map(|byte| format!("{byte:02x}")).collect();
        println!("framing prefix: {prefix}");
    }
    let srep_result = srep_thread.join().map_err(|_| "SREP thread panicked")?;
    let magic2_result = magic2_thread.join().map_err(|_| "Magic2 thread panicked")?;
    if result.is_err() {
        eprintln!("early stop: magic2={magic2_result:?}, srep={srep_result:?}");
    }
    result?;
    Ok(())
}
