"""Own content for the official XTool encoder. Deterministic, except for the local zlib build."""
import random, struct, sys, zlib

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

out = b"fitunpack test content\n"
first = deflate(sample(6000, 0), 6)
for i, stream in enumerate((
    first, deflate(sample(7000, 1), 1), deflate(sample(8000, 2), 9, 9), mixed(sample(9000, 3)),
    mixed(sample(12000, 4)), deflate(sample(3000, 5) + deflate(sample(5000, 6), 6) + sample(2000, 7), 9), first,
)):
    out += b"gap%d" % i + stream
open(sys.argv[1], "wb").write(out + b"the end")
