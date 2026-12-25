"""Small synthetic inspection sketches. No photo, no person, no place."""
import struct
import zlib


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def sketch(seed, covered):
    """A floor grid whose shaded share equals ``covered`` between 0 and 1."""
    size, cell = 160, 16
    shaded = round(covered * (size // cell) ** 2)
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            index = (y // cell) * (size // cell) + x // cell
            if x % cell == 0 or y % cell == 0:
                rows += bytes((90, 100, 110))
            elif index < shaded:
                rows += bytes((120, 190, 170))
            else:
                rows += bytes((244, 238, 226))
    text = b"Comment\x00Synthetic sketch " + str(seed).encode()
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + _chunk(b"tEXt", text) + _chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + _chunk(b"IEND", b""))
