"""CQR: a rectangular eight-colour 2D code printable with solid CMYK inks.

The palette is white, cyan, magenta, yellow, red (M+Y), green (C+Y), blue (C+M)
and black, so each module holds 3 bits.

Layout of an H x W grid (rows x columns), each side 4k + 1 >= 25, with modules
indexed (row, col):

- Finder patterns (7x7: black ring, white ring, 3x3 black core) in the top-left,
  top-right and bottom-left corners, each bordered by a one-module white separator.
- Calibration lines: row 6 and column 6 between the separators cycle through the
  palette, module i holding colour (i - 8) % 8.
- An alignment pattern (5x5: black ring, white ring, black core) centred on (H-7, W-7).
- Every other module holds data, read row-major.

The payload is prefixed with its 16-bit big-endian length, zero padded, and split
into Reed-Solomon blocks over GF(256) (polynomial 0x11d, generator 2, first
consecutive root 0) whose codewords are interleaved. The interleaved stream is read
as bits, most significant first, three per module, each 3-bit value XORed with the
whitening sequence. Leftover modules are white.
"""

import numpy as np

WHITE, CYAN, MAGENTA, YELLOW, RED, GREEN, BLUE, BLACK = range(8)
PALETTE = np.array(
    [
        [255, 255, 255],
        [0, 174, 239],
        [236, 0, 140],
        [255, 242, 0],
        [237, 28, 36],
        [0, 166, 81],
        [46, 49, 146],
        [0, 0, 0],
    ],
    dtype=np.uint8,
)
COLOURS = len(PALETTE)
BITS_PER_MODULE = 3
MIN_SIZE = 25
MAX_BLOCK = 255
QUIET = 3

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def rs_encode(msg: bytes, nsym: int) -> bytes:
    """Append nsym Reed-Solomon parity bytes to msg."""
    gen = [1]
    for i in range(nsym):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _gf_mul(g, _EXP[i])
        gen = nxt
    out = list(msg) + [0] * nsym
    for i in range(len(msg)):
        coef = out[i]
        if coef:
            for j in range(1, len(gen)):
                out[i + j] ^= _gf_mul(gen[j], coef)
    return bytes(msg) + bytes(out[len(msg) :])


Shape = tuple[int, int]


def reserved(shape: Shape) -> np.ndarray:
    h, w = shape
    mask = np.zeros(shape, dtype=bool)
    mask[:8, :8] = mask[:8, w - 8 :] = mask[h - 8 :, :8] = True
    mask[6, :] = mask[:, 6] = True
    mask[h - 9 : h - 4, w - 9 : w - 4] = True
    return mask


def data_positions(shape: Shape) -> np.ndarray:
    """Return (row, col) of every data module in reading order."""
    return np.argwhere(~reserved(shape))


def capacity(shape: Shape) -> int:
    """Return the codeword capacity in bytes of a grid of shape (rows, cols)."""
    return len(data_positions(shape)) * BITS_PER_MODULE // 8


def block_layout(codewords: int) -> tuple[list[int], int]:
    """Return per-block codeword counts and the parity bytes per block."""
    count = -(-codewords // MAX_BLOCK)
    base, extra = divmod(codewords, count)
    return [base + (i < extra) for i in range(count)], 2 * ((base + 5) // 10)


def payload_capacity(shape: Shape) -> int:
    sizes, nsym = block_layout(capacity(shape))
    return sum(s - nsym for s in sizes) - 2


def shape_for(length: int, aspect: float = 1.0) -> Shape:
    """Return the smallest (rows, cols) holding length bytes whose rendered
    image, quiet zone included, is about aspect times as tall as it is wide."""
    w = MIN_SIZE
    while True:
        rows = aspect * (w + 2 * QUIET) - 2 * QUIET
        h = max(MIN_SIZE, 4 * round((rows - 1) / 4) + 1)
        if payload_capacity((h, w)) >= length:
            return h, w
        w += 4


def whitening(count: int) -> np.ndarray:
    out = np.empty(count, dtype=np.int64)
    x = 1
    for i in range(count):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out[i] = (x >> 16) & (COLOURS - 1)
    return out


def encode(payload: bytes, shape: Shape | None = None, aspect: float = 1.0) -> np.ndarray:
    """Return the grid of palette indices encoding payload.

    shape is (rows, cols); by default it is the smallest of the given aspect that fits.
    """
    h, w = shape or shape_for(len(payload), aspect)
    if any((side - 1) % 4 or side < MIN_SIZE for side in (h, w)):
        raise ValueError(f"shape {h}x{w} sides are not 4k + 1 >= {MIN_SIZE}")
    if len(payload) > payload_capacity((h, w)):
        raise ValueError(f"{len(payload)} bytes exceeds the {payload_capacity((h, w))} byte capacity of {h}x{w}")

    sizes, nsym = block_layout(capacity((h, w)))
    message = len(payload).to_bytes(2, "big") + payload
    message += bytes(sum(sizes) - len(sizes) * nsym - len(message))
    blocks, offset = [], 0
    for size in sizes:
        blocks.append(rs_encode(message[offset : offset + size - nsym], nsym))
        offset += size - nsym
    stream = bytes(b[i] for i in range(max(sizes)) for b in blocks if i < len(b))

    bits = np.unpackbits(np.frombuffer(stream, dtype=np.uint8))
    bits = np.pad(bits, (0, -bits.size % BITS_PER_MODULE))
    digits = bits.reshape(-1, BITS_PER_MODULE) @ (1 << np.arange(BITS_PER_MODULE - 1, -1, -1))
    digits ^= whitening(digits.size)

    grid = np.full((h, w), WHITE, dtype=np.uint8)
    positions = data_positions((h, w))[: digits.size]
    grid[positions[:, 0], positions[:, 1]] = digits

    for r0, c0 in ((0, 0), (0, w - 7), (h - 7, 0)):
        grid[r0 : r0 + 7, c0 : c0 + 7] = BLACK
        grid[r0 + 1 : r0 + 6, c0 + 1 : c0 + 6] = WHITE
        grid[r0 + 2 : r0 + 5, c0 + 2 : c0 + 5] = BLACK
    ar, ac = h - 9, w - 9
    grid[ar : ar + 5, ac : ac + 5] = BLACK
    grid[ar + 1 : ar + 4, ac + 1 : ac + 4] = WHITE
    grid[ar + 2, ac + 2] = BLACK
    for i in range(8, w - 8):
        grid[6, i] = (i - 8) % COLOURS
    for i in range(8, h - 8):
        grid[i, 6] = (i - 8) % COLOURS
    return grid


def render(grid: np.ndarray, module_px: int, quiet: int = QUIET) -> np.ndarray:
    """Return an RGB image of grid with a white quiet zone of quiet modules."""
    padded = np.pad(grid, quiet, constant_values=WHITE)
    return np.kron(PALETTE[padded], np.ones((module_px, module_px, 1), dtype=np.uint8))
