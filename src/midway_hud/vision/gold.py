"""Read the right-hand gold counter without a font installation or OCR runtime."""
from __future__ import annotations

from .frame import Frame

# 9×13 binary silhouettes. Each hex number is one row, high bit on the left.
_ROWS = (
    "038 07e 0e6 0c7 1c7 1c3 1c3 1c3 1c3 0c7 0c6 0fe 07c",
    "007 07f 1ff 18f 00f 00f 00f 00f 00f 00f 00f 00f 00f",
    "0f8 1fe 11e 00f 007 00e 00e 01c 038 070 0e0 1ff 1ff",
    "0f8 0fe 00e 007 00e 07c 07c 01e 007 007 00f 1fe 0f8",
    "004 00c 01c 01c 03c 06c 04c 0cc 1ff 1ff 00c 00c 00c",
    "0fe 0fe 0e0 0e0 0c0 0fc 0fe 00f 007 007 10f 1fe 0f8",
    "00c 038 070 060 0e0 0fe 1ee 1c7 183 183 1c7 0fe 038",
    "1ff 1ff 00e 00e 00c 01c 018 038 030 030 070 0e0 0e0",
    "07c 0fe 1c7 1c7 1c6 07c 07c 0ce 1c7 183 1c7 1ff 07c",
    "07c 0fe 1c7 187 187 1c7 0ff 0fe 00e 00c 01c 038 060",
)
_MASKS = tuple(sum(int(row, 16) << (9 * y) for y, row in enumerate(rows.split()))
               for rows in _ROWS)


def _components(counter: Frame, ink_test=None):
    """Split by empty columns, retaining the coin icon and comma for validation."""
    width = counter.width
    pixels = counter.pixels
    columns = [[] for _ in range(width + 1)]
    for i in range(0, len(pixels), 3):
        r, g, b = pixels[i:i + 3]
        if (ink_test(r, g, b) if ink_test else
                r > 140 and g > 95 and r >= g and g > b * 1.48):
            y, x = divmod(i // 3, width)
            columns[x].append(y)
    start = None
    for x, ys in enumerate(columns):
        if ys:
            if start is None:
                start = x
        elif start is not None:
            ink = [y for col in columns[start:x] for y in col]
            top, bottom = min(ink), max(ink) + 1
            if len(ink) > 1:
                yield start, top, x - start, bottom - top, columns[start:x]
            start = None


def _digit(columns, top, height):
    width = len(columns)
    # Area coverage avoids losing narrow strokes when scaling non-integer cells.
    cells = [0] * 117
    for x, ys in enumerate(columns):
        left = x * 9
        for y in ys:
            upper = (y - top) * 13
            for row in range(upper // height, (upper + 12) // height + 1):
                dy = min(upper + 13, (row + 1) * height) - max(upper, row * height)
                for col in range(left // width, (left + 8) // width + 1):
                    dx = min(left + 9, (col + 1) * width) - max(left, col * width)
                    cells[row * 9 + 8 - col] += dx * dy
    bits = sum(1 << i for i, ink in enumerate(cells) if ink * 2 >= width * height)
    scores = sorted(((bits ^ mask).bit_count(), digit) for digit, mask in enumerate(_MASKS))
    (misses, digit), (runner_up, _) = scores[:2]
    if misses > 26 or runner_up - misses < 4:
        return None, 0.0
    return digit, 1 - misses / 117


def read_status_number(panel: Frame, field: str) -> tuple[int | None, float]:
    """Read only centred, complete counters from the Chinese game HUD."""
    if min(panel.width, panel.height) < 10:
        return None, 0.0
    if field == "difficulty":
        # The white digit must sit on a red shield.
        if sum(r > 65 and r > g * 2 and r > b * 1.5
               for r, g, b in zip(panel.pixels[::3], panel.pixels[1::3],
                                  panel.pixels[2::3])) < panel.width * panel.height * .3:
            return None, 0.0
        ink = lambda r, g, b: min(r, g, b) > 150
    elif field == "round_no":
        ink = lambda r, g, b: r > 160 and r > g > b and g > 110
    elif field == "chapter":
        ink = lambda r, g, b: r > 150 and r > g > b and g > 110
    elif field == "hero_level" and panel.height <= 22:
        # 小字号边缘抗锯齿会压暗细笔画，仍需通过完整字形和居中检查。
        ink = lambda r, g, b: r > 140 and 100 < g < r and g > 1.3 * b
    else:
        ink = lambda r, g, b: r > 160 and 110 < g < r and g > 1.3 * b
    parts = list(_components(panel, ink))
    if not 1 <= len(parts) <= (2 if field == "hero_level" else 1):
        return None, 0.0
    left = parts[0][0]
    right = parts[-1][0] + parts[-1][2]
    if left == 0 or right == panel.width or abs(left + right - panel.width) > max(2, panel.width * .16):
        return None, 0.0
    value, confidence = 0, 1.0
    for _, y, w, h, columns in parts:
        if not (.5 < h / panel.height < .9 and .2 < w / h < .95 and
                0 < y and y + h < panel.height):
            return None, 0.0
        digit, score = _digit(columns, y, h)
        if digit is None or score < .81 or (not value and not digit):
            return None, 0.0
        confidence = min(confidence, score)
        value = value * 10 + digit
    if value > {"chapter": 3, "difficulty": 6, "hero_level": 30, "round_no": 9}[field]:
        return None, 0.0
    return value, confidence


def read_gold(counter: Frame) -> tuple[int | None, float]:
    """Require a coin, complete digits, and valid grouping. Never return a partial value."""
    parts = list(_components(counter))
    if not 2 <= len(parts) <= 8:
        return None, 0.0
    h = counter.height
    x, y, width, height, _ = parts[0]
    if not (0.73 * h < width < 1.2 * h and 0.4 * h < height < 0.8 * h):
        return None, 0.0
    # The counter is centred in the button. Occlusion of trailing digits
    # otherwise turns e.g. 123 into a plausible 12.
    if abs(x + parts[-1][0] + parts[-1][2] - 1.20 * counter.width) > 0.27 * h:
        return None, 0.0
    end = x + width
    digits = []
    comma = None
    confidence = 1.0
    for x, y, width, height, columns in parts[1:]:
        if x - end > 0.39 * h or x + width >= counter.width:
            return None, 0.0
        end = x + width
        if width < 0.2 * h and height < 0.35 * h and y > 0.55 * h:
            if not digits or comma is not None:
                return None, 0.0
            comma = len(digits)
            continue
        if not (0.12 * h < width < 0.48 * h and 0.4 * h < height < 0.69 * h
                and 0.08 * h < y < 0.33 * h):
            return None, 0.0
        digit, score = _digit(columns, y, height)
        if digit is None:
            return None, 0.0
        digits.append(str(digit))
        confidence = min(confidence, score)
    if (not digits or len(digits) > 6 or (len(digits) > 1 and digits[0] == "0")
            or comma != (len(digits) - 3 if len(digits) > 3 else None)):
        return None, 0.0
    return int("".join(digits)), confidence
