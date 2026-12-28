"""Build a one-block FreeArc archive around an independently encoded payload."""
import sys; from pathlib import Path; sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from struct import pack
from fitunpack.native import native_checksum
from fitunpack.arc import SIGNATURE, MKW_POLYNOMIAL
from tests.test_arc import integer
crcf=native_checksum()
def crc(b): return pack("<I",crcf(b,MKW_POLYNOMIAL,0))
def build(packed,raw,method,out):
    p=open(packed,'rb').read(); e=open(raw,'rb').read()
    d=b"".join([integer(1),integer(1),method.encode()+b"\0",integer(len(p))*2,integer(1),b"\0",b"data.bin\0",integer(0),integer(len(e)),bytes(5),crc(e)])
    f=integer(1)+integer(3)+b"storing\0"+integer(len(d))*3+crc(d)+bytes(2)
    s=SIGNATURE+integer(4)+b"storing\0"+integer(len(f))*2+crc(f)
    with open(out,'wb') as o:
        for x in (SIGNATURE+bytes((0,0,6,7)),p,d,f,s,crc(s)): o.write(x)
if __name__=='__main__': build(*sys.argv[1:])
