"""Perceptual image similarity via difference hash (dHash), compared block by block.

Shrink to ``(size+1) x size`` grayscale and record, per pixel, whether it is
brighter than its right neighbour. Cheap (~tens of ms on a 4K crop), robust
to re-encoding, but a page scroll or a new document flips many bits.

Averaged over the whole hash, a small local change (a new line in a chat input
box) disappears: a 16x16 hash didn't move from 1.000. So the 32x32 hash is cut
into a 4x4 grid of 8x8-bit blocks and similarity is that of the block that
changed most.
"""

from PIL import Image

HASH_SIZE = 32  # 32x32 = 1024 bits
GRID = 4  # compared as GRID x GRID blocks of (HASH_SIZE / GRID)^2 bits


def dhash(image: Image.Image, size: int = HASH_SIZE) -> str:
    """Return the hash as a hex string (JSON-friendly), rows top to bottom."""
    small = image.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = small.load()
    bits = 0
    for y in range(size):
        for x in range(size):
            bits = (bits << 1) | (px[x, y] > px[x + 1, y])
    return f"{bits:0{size * size // 4}x}"


def similarity(a: str, b: str, grid: int = GRID) -> float:
    """1 − the fraction of differing bits in the most-changed block.

    1.0 for identical hashes, ~0.4 for unrelated images; 0.0 for hashes of
    different sizes (e.g. the 16x16 hashes of schema < 15).
    """
    if not a or len(a) != len(b) or grid <= 0:
        return 0.0
    size = round((len(a) * 4) ** 0.5)
    block = size // grid
    if size * size != len(a) * 4 or block == 0 or block * grid != size:
        return 0.0
    diff = int(a, 16) ^ int(b, 16)
    row_mask, block_mask = (1 << size) - 1, (1 << block) - 1
    changed = [0] * grid * grid
    for y in range(size):  # row 0 is the most significant
        row = (diff >> (size * (size - 1 - y))) & row_mask
        for bx in range(grid):  # block column 0 is the leftmost
            changed[y // block * grid + bx] += ((row >> (block * (grid - 1 - bx))) & block_mask).bit_count()
    return 1 - max(changed) / (block * block)
