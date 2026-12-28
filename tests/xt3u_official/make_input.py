"""Own content for the complete xt3u archives. Deterministic, except for the local zlib and lz4 builds."""
import pathlib
import random
import struct
import sys
import zlib

import lz4.block as L

def sample(size, seed):
    r = random.Random(seed)
    words = [bytes(r.randrange(97, 123) for _ in range(r.randrange(3, 11))) + b" " for _ in range(200)]
    out = bytearray()
    while len(out) < size:
        out += r.choice(words) if r.random() < .97 else bytes([r.randrange(256)])
    return bytes(out[:size])

def deflate(data, level, memory=8):
    c = zlib.compressobj(level, 8, 15, memory)
    return c.compress(data) + c.flush()

def mixed(data):
    """Two levels joined by a full flush: no single zlib setting rebuilds this stream."""
    cut = len(data) // 2
    a, b = zlib.compressobj(9, 8, -15), zlib.compressobj(2, 8, -15)
    body = a.compress(data[:cut]) + a.flush(zlib.Z_FULL_FLUSH) + b.compress(data[cut:]) + b.flush()
    return b"\x78\xda" + body + struct.pack(">I", zlib.adler32(data))


d = pathlib.Path(sys.argv[1]); d.mkdir(parents=True, exist_ok=True)
def w(n, b): (d/n).parent.mkdir(parents=True, exist_ok=True); (d/n).write_bytes(b)
def lit(size, seed):
    # 40 literals, then a 6-byte match: XTool's scanner wants a first token of F0 to F4.
    head = bytes(random.Random(seed).sample(range(256), 40))
    return head + head[10:16] + (sample(3000, seed) * 50)[:size-46]
def hc(b, l): return L.compress(b, mode='high_compression', compression=l, store_size=False)
w('text/plain.txt', sample(5000, 100)); w('text/copy.txt', sample(5000, 100)); w('empty.dat', b'')
w('random.bin', random.Random(5).randbytes(2000))
w('zlib/streams.bin', b''.join(b'gap%d' % l + deflate(sample(6000, l), l) for l in (1, 6, 9)) + mixed(sample(9000, 20)))
w('lz4/hc9.bin', b'head' + hc(lit(131072, 209), 9)); w('lz4/hc12.bin', b'head' + hc(lit(131072, 212), 12))
w('lz4/fast.bin', b'head' + L.compress(lit(131072, 400), store_size=False))
