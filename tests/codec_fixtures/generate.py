"""Rebuild the stored fixtures with independent encoders.

Usage: python3 -m tests.codec_fixtures.generate --preflate BIN --precomp BIN

preflate is ``preflate_demo2`` built from deus-libri/preflate 609eefa and
precomp is schnaader/precomp-cpp a11b077. No encoder comes from this project or
from the decoders under test. Expected output is always the encoder's input.
"""

import argparse
import ctypes
import ctypes.util
import json
from pathlib import Path
import re
import shutil
from struct import pack
import subprocess
import tempfile
import zlib

from . import DATA, ROOT, raw_deflate, sha256
from .sources import build

LICENSE = "CC0-1.0"
STRATEGIES = {
    "default": zlib.Z_DEFAULT_STRATEGY, "filtered": zlib.Z_FILTERED,
    "huffman": zlib.Z_HUFFMAN_ONLY, "rle": zlib.Z_RLE, "fixed": zlib.Z_FIXED,
}
DEFLATE, ZLIB, GZIP = "RFC 1951", "RFC 1950", "RFC 1952"


def output(*command, **options):
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, **options).stdout


def version(*command):
    text = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
    return re.search(r"\d+\.\d+(\.\d+)*", text).group()


class Writer:
    def __init__(self, sources):
        self.sources, self.fixtures = sources, []

    def add(self, name, kind, source, data, encoder, parameters, *, codec="deflate",
            format_version=DEFLATE, expected=None):
        origin = self.sources[source]
        expected = origin if expected is None else expected
        file = f"{name}.{kind}"
        (DATA / file).write_bytes(data)
        self.fixtures.append({
            "name": name, "file": file, "kind": kind, "source": source, "codec_id": codec,
            "format_version": format_version, "encoder_name": encoder[0],
            "encoder_version": encoder[1], "encoder_parameters": parameters,
            "source_sha256": sha256(origin), "encoded_sha256": sha256(data),
            "expected_output_sha256": sha256(expected), "expected_output_size": len(expected),
            "fixture_license": LICENSE,
        })
        return self.fixtures[-1], data


def python_zlib(data, level=6, window=-15, memory=8, strategy="default", flush=0):
    stream = zlib.compressobj(level, zlib.DEFLATED, window, memory, STRATEGIES[strategy])
    if not flush:
        return stream.compress(data) + stream.flush()
    parts = [
        stream.compress(data[start:start + flush]) + stream.flush(zlib.Z_FULL_FLUSH)
        for start in range(0, len(data), flush)
    ]
    return b"".join(parts) + stream.flush()


def zlib_streams(add, sources):
    encoder = "zlib", zlib.ZLIB_RUNTIME_VERSION
    for level in range(10):
        add(f"zlib-text-l{level}", "deflate", "text", python_zlib(sources["text"], level), encoder,
            f"level={level}")
    for source in ("empty", "random", "repetitive", "json", "xml", "long"):
        add(f"zlib-{source}", "deflate", source, python_zlib(sources[source]), encoder, "level=6")
    for strategy in ("filtered", "huffman", "rle", "fixed"):
        add(f"zlib-json-{strategy}", "deflate", "json",
            python_zlib(sources["json"], strategy=strategy), encoder, f"level=6 strategy={strategy}")
    add("zlib-xml-w12-m5", "deflate", "xml", python_zlib(sources["xml"], 9, -12, 5), encoder,
        "level=9 windowBits=12 memLevel=5")
    add("zlib-text-flushed", "deflate", "text", python_zlib(sources["text"], flush=4096), encoder,
        "level=6, Z_FULL_FLUSH every 4096 bytes")
    for level in (1, 9):
        add(f"zlib-wrapped-l{level}", "zlib", "json", python_zlib(sources["json"], level, 15),
            encoder, f"level={level}", format_version=ZLIB)


def chunk(tag, data):
    return pack(">I", len(data)) + tag + data + pack(">I", zlib.crc32(tag + data))


def containers(add, sources, scratch):
    encoder = "zlib", zlib.ZLIB_RUNTIME_VERSION
    body = python_zlib(sources["pixels"], 9, 15)
    split = len(body) // 3
    png = (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 96, 64, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", body[:split]) + chunk(b"IDAT", body[split:]) + chunk(b"IEND", b"")
    )
    add("png-two-idat", "png", "pixels", png, encoder, "level=9, two IDAT chunks",
        format_version="PNG 1.2")
    (scratch / "text").write_bytes(sources["text"])
    output("zip", "-q", "-X", "-9", "archive.zip", "text", cwd=scratch)
    add("zip-infozip", "zip", "text", (scratch / "archive.zip").read_bytes(),
        ("Info-ZIP zip", version("zip", "-v")), "-X -9", format_version="APPNOTE 2.0")


def other_encoders(add, sources, scratch):
    text = sources["text"]
    for level in (1, 6, 9):
        add(f"gzip-text-l{level}", "gzip", "text", output("gzip", "-n", f"-{level}", input=text),
            ("GNU gzip", version("gzip", "--version")), f"-n -{level}", format_version=GZIP)
    add("zopfli-text", "gzip", "text", output("pigz", "-n", "-11", "-p", "1", input=text),
        ("pigz zopfli", version("pigz", "--version")), "-n -11 -p 1", format_version=GZIP)
    for level in (1, 9):
        path = scratch / f"seven{level}.gz"
        output("7z", "a", "-tgzip", f"-mx={level}", str(path), str(scratch / "text"))
        add(f"7zip-text-x{level}", "gzip", "text", path.read_bytes(),
            ("7-Zip", version("7z")), f"-tgzip -mx={level}", format_version=GZIP)
    script = (
        "const z=require('zlib'),c=[];process.stdin.on('data',d=>c.push(d)).on('end',()=>"
        "process.stdout.write(z.deflateRawSync(Buffer.concat(c),{level:+process.argv[1]})))"
    )
    chromium = output("node", "-p", "process.versions.zlib", text=True).strip()
    for level in (1, 6):
        add(f"chromium-text-l{level}", "deflate", "text", output("node", "-e", script, str(level), input=text),
            ("Chromium zlib (Node.js)", chromium), f"level={level}")
    library = ctypes.CDLL(ctypes.util.find_library("deflate"))
    library.libdeflate_alloc_compressor.restype = ctypes.c_void_p
    library.libdeflate_deflate_compress.restype = ctypes.c_size_t
    libdeflate = output("dpkg-query", "-W", "-f=${Version}", "libdeflate0", text=True)
    for level in (1, 6, 12):
        compressor = ctypes.c_void_p(library.libdeflate_alloc_compressor(level))
        buffer = ctypes.create_string_buffer(len(text) + 1024)
        size = library.libdeflate_deflate_compress(
            compressor, text, ctypes.c_size_t(len(text)), buffer, ctypes.c_size_t(len(buffer)))
        library.libdeflate_free_compressor(compressor)
        add(f"libdeflate-text-l{level}", "deflate", "text", buffer.raw[:size],
            ("libdeflate", libdeflate), f"level={level}")


def xtl0(plain, size, *, sub_codec, extra=None, legacy=False):
    """One stream between two literals, laid out as in the public XTool 0.7.9 source."""
    body = plain if extra is None else plain + extra + pack("<I", len(extra))
    flags = 0 if extra is None else 1
    option = sub_codec | (68 << 3 if sub_codec == 0 else 0) | 7 << 10
    name = {0: b"zlib", 2: b"preflate"}[sub_codec]
    if legacy:
        header = b"XTL0" + bytes(range(0x80, 0x90)) + pack("<iB", 1, len(name)) + name + pack("<iB", 0, 0)
    else:
        header = b"XTL0" + pack("<iB", 1, len(name)) + name + pack("<iiBi", 0, -2, 0, 0)
    return (
        header + pack("<iq", 1, len(body))
        + pack("<BiiiBI", flags, size, len(body), -1, 5 if legacy else 6, option) + body
        + pack("<I", 4) + b"HEAD" + pack("<I", 4) + b"tail"
        + (b"" if legacy else pack("<i", 0)) + pack("<i", -1)
    )


def reconstruction(writer, streams, preflate, precomp, scratch):
    """Precompressed forms. The expected output is a DEFLATE stream made above."""
    add, sources = writer.add, writer.sources
    reference = "preflate", "0.3.5 (609eefa)"
    for fixture, data in streams:
        if fixture["source"] == "empty":
            continue
        raw = raw_deflate(fixture, data)
        path = scratch / "stream"
        path.write_bytes(raw)
        report = output(preflate, "-s", str(path), text=True)
        if "All ok" not in report:
            raise SystemExit(f"preflate refused {fixture['name']}")
        assert path.with_name("stream.u").read_bytes() == sources[fixture["source"]]
        difference = path.with_name("stream.r").read_bytes()
        add(f"preflate-{fixture['name']}", "preflate", fixture["source"], difference, reference,
            f"-s on {fixture['file']}", codec="preflate", format_version="0.3.5", expected=raw)
        if fixture["name"] in ("zlib-text-l6", "7zip-text-x9", "zopfli-text", "libdeflate-text-l6"):
            for legacy in (False, True):
                add(f"xtl0{'-guid' if legacy else ''}-{fixture['name']}", "xtl0", fixture["source"],
                    xtl0(sources[fixture["source"]], len(raw), sub_codec=2, extra=difference, legacy=legacy),
                    reference, f"diff of {fixture['file']} in an XTL0 stream",
                    codec="xtl0-guid:preflate" if legacy else "xtl0:preflate",
                    format_version="XTL0", expected=b"HEAD" + raw + b"tail")
    for fixture, data in streams:
        if fixture["name"] not in ("png-two-idat", "zip-infozip", "gzip-text-l6", "7zip-text-x9"):
            continue
        path = scratch / fixture["file"]
        path.write_bytes(data)
        target = scratch / "out.pcf"
        target.unlink(missing_ok=True)
        subprocess.run([precomp, "-cn", "-e", f"-o{target}", str(path)], check=False,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        add(f"pcf-{fixture['name']}", "pcf", fixture["source"], target.read_bytes(),
            ("Precomp", "0.4.8 (a11b077)"), f"-cn -e on {fixture['file']}", codec="precomp",
            format_version="PCF 0.4.8", expected=data)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--preflate", required=True)
    parser.add_argument("--precomp", required=True)
    options = parser.parse_args()
    sources = build()
    shutil.rmtree(DATA, ignore_errors=True)
    DATA.mkdir()
    writer = Writer(sources)
    streams = []

    def add(*args, **kwargs):
        streams.append(writer.add(*args, **kwargs))

    with tempfile.TemporaryDirectory(prefix="codec-fixtures-") as directory:
        scratch = Path(directory)
        zlib_streams(add, sources)
        containers(add, sources, scratch)
        other_encoders(add, sources, scratch)
        reconstruction(writer, streams, options.preflate, options.precomp, scratch)
    manifest = {"schema": 1, "fixtures": writer.fixtures}
    (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(writer.fixtures)} fixtures, {sum(p.stat().st_size for p in DATA.iterdir())} bytes")


if __name__ == "__main__":
    main()
