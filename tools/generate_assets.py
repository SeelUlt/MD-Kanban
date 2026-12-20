"""Generate the original MD Kanban icon and a one-pixel demo attachment."""
from pathlib import Path
import struct
import zlib

def png(size, draw):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    def pixel(x, y):
        samples = [draw(x+(i+.5)/3, y+(j+.5)/3) for i in range(3) for j in range(3)]
        return bytes(sum(p[k] for p in samples)//9 for k in range(4))
    raw = b"".join(b"\0"+b"".join(pixel(x,y) for x in range(size)) for y in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", size,size,8,6,0,0,0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

def inside(x,y,left,top,w,h,r):
    a=abs(x-left-w/2)-w/2+r
    b=abs(y-top-h/2)-h/2+r
    return max(a,0)**2 + max(b,0)**2 <= r*r

def icon(x,y):
    if not inside(x,y,5,5,118,118,25):
        return (0,0,0,0)
    for n,(color,ys) in enumerate((((155,203,255,255),(35,61)),
                                  ((124,236,206,255),(35,61,87)),
                                  ((255,207,151,255),(35,)))):
        left=26+n*27
        for top in ys:
            if inside(x,y,left,top,21,17,5):
                return color
    return (24,35,49,255)

if __name__ == "__main__":
    import sys
    p=Path(sys.argv[1])
    p.write_bytes(png(128, icon))
    if len(sys.argv)>2:
        Path(sys.argv[2]).write_bytes(png(1, lambda x,y: (25,162,200,255)))
