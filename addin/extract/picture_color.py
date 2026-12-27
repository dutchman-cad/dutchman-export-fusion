"""Bounded picture averages, without imaging libraries or application objects.

JPEG entropy decoding follows ITU T.81, sections B.2, F.1 and G.1: only the
quantized DC coefficient is retained. Each 8 by 8 block is represented by its
mean (no inverse transform). Thus JPEG averages in linear light are estimates;
PNG averages include every visible sample. No exception text leaves this module.
"""

from array import array
import os
import posixpath
import stat
import struct
import time
import zlib

MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 100_000_000
MAX_SECONDS = 3.0


def _check(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError


def _size(width, height):
    if not width or not height or width * height > MAX_PIXELS:
        raise ValueError


def _is_local(path, windows=os.name == 'nt'):
    """Whether `path` is a full path on this computer. The design holds the path, and opening one on
    another computer would sign in there. So only the forms that can't leave this one are read."""
    if not isinstance(path, str) or '\0' in path:
        return False
    if windows:
        # Not \\server\share, and none of the other spellings of it, such as \\?\UNC and \??\UNC.
        return len(path) > 3 and path[0].isascii() and path[0].isalpha() and path[1] == ':' and path[2] in '\\/'
    if not path.startswith('/') or path.startswith('//'):
        return False
    # A Mac mounts a server when a path below these folders is opened.
    folders = posixpath.normpath(path).lower().split('/')[1:]
    if folders[:3] == ['system', 'volumes', 'data']:
        folders = folders[3:]
    return folders[:1] not in (['net'], ['network'])


def average_color(path):
    """An sRGB tuple, or None for an unreadable, unsupported or unsafe file."""
    deadline = time.monotonic() + MAX_SECONDS
    try:
        # A pipe or device must not hold up the export. The descriptor also avoids
        # a stat/open race, and a file that grows is still read only up to the cap.
        path = os.fspath(path)
        if not _is_local(path):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
        with os.fdopen(fd, 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
                return None
            data = file.read(MAX_FILE_BYTES + 1)
        _check(deadline)
        if len(data) > MAX_FILE_BYTES:
            return None
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            return _png(data, deadline)
        if data.startswith(b'\xff\xd8'):
            return _JPEG(data, deadline).decode()
    except Exception:
        pass
    return None


def _light(value):
    value = max(0, min(255, value)) / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


_LIGHT = tuple(_light(i) for i in range(256))


def _result(sums, weight):
    if not weight:
        return None
    def channel(light):
        value = 12.92 * light if light <= 0.0031308 else 1.055 * min(light, 1.0) ** (1 / 2.4) - 0.055
        return round(255 * value)
    return tuple(channel(value / weight) for value in sums)


def _png(data, deadline):
    at, compressed, palette, transparent = 8, bytearray(), None, b''
    header, ended, in_data, after_data = None, False, False, False
    while at < len(data):
        _check(deadline)
        length, kind = struct.unpack_from('>I4s', data, at)
        end = at + 12 + length
        if end > len(data):
            raise ValueError
        payload = data[at + 8:end - 4]
        if zlib.crc32(kind + payload) != struct.unpack_from('>I', data, end - 4)[0]:
            raise ValueError
        if header is None and kind != b'IHDR':
            raise ValueError
        if kind == b'IHDR':
            if header is not None or length != 13:
                raise ValueError
            width, height, depth, mode, method, filtering, interlace = struct.unpack('>IIBBBBB', payload)
            _size(width, height)
            if depth != 8 or mode not in (0, 2, 3, 4, 6) or (method, filtering, interlace) != (0, 0, 0):
                raise ValueError
            header = width, height, mode
        elif kind == b'PLTE':
            if in_data or not length or length % 3 or length > 768:
                raise ValueError
            palette = [tuple(payload[i:i + 3]) for i in range(0, length, 3)]
        elif kind == b'tRNS':
            if in_data:
                raise ValueError
            transparent = payload
        elif kind == b'IDAT':
            if after_data:
                raise ValueError
            in_data = True
            compressed.extend(payload)
        elif kind == b'IEND':
            if length or end != len(data):
                raise ValueError
            ended = True
            break
        elif not kind[0] & 32:
            raise ValueError
        if in_data and kind != b'IDAT':
            after_data = True
        at = end
    if not ended or not in_data:
        raise ValueError
    width, height, mode = header
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[mode]
    if mode == 3 and palette is None:
        raise ValueError
    if transparent and ((mode == 0 and len(transparent) != 2)
                        or (mode == 2 and len(transparent) != 6)
                        or (mode == 3 and len(transparent) > len(palette)) or mode in (4, 6)):
        raise ValueError
    hidden = (struct.unpack('>H', transparent)[0],) if mode == 0 and transparent else None
    if mode == 2 and transparent:
        hidden = struct.unpack('>HHH', transparent)
    stride = width * bpp
    inflater, source, pending = zlib.decompressobj(), 0, b''

    def take(count):
        nonlocal source, pending
        out = bytearray()
        while len(out) < count:
            _check(deadline)
            if not pending:
                pending = compressed[source:source + 65536]
                source += len(pending)
                if not pending:
                    raise ValueError
            block = inflater.decompress(pending, min(65536, count - len(out)))
            pending = inflater.unconsumed_tail
            if not block and inflater.eof:
                raise ValueError
            out.extend(block)
        return out

    previous = bytearray(stride)
    sums, weight = [0.0, 0.0, 0.0], 0
    done = 0
    try:
        for done in range(height):
            row = take(stride + 1)
            filtering = row.pop(0)
            if filtering > 4:
                raise ValueError
            for i in range(stride):
                if i % 4096 == 0:
                    _check(deadline)
                left = row[i - bpp] if i >= bpp else 0
                up = previous[i]
                corner = previous[i - bpp] if i >= bpp else 0
                if filtering == 1:
                    predictor = left
                elif filtering == 2:
                    predictor = up
                elif filtering == 3:
                    predictor = (left + up) // 2
                elif filtering == 4:
                    p = left + up - corner
                    distances = abs(p - left), abs(p - up), abs(p - corner)
                    predictor = (left, up, corner)[distances.index(min(distances))]
                else:
                    predictor = 0
                row[i] = (row[i] + predictor) & 255
            for i in range(width):
                if i % 4096 == 0:
                    _check(deadline)
                offset = i * bpp
                pixel = tuple(row[offset:offset + bpp])
                alpha = 255
                if mode == 3:
                    index = pixel[0]
                    rgb = palette[index]
                    alpha = transparent[index] if index < len(transparent) else 255
                elif mode in (0, 4):
                    rgb = pixel[:1] * 3
                    alpha = pixel[1] if mode == 4 else (0 if pixel == hidden else 255)
                else:
                    rgb = pixel[:3]
                    alpha = pixel[3] if mode == 6 else (0 if rgb == hidden else 255)
                for c in range(3):
                    sums[c] += _LIGHT[rgb[c]] * alpha
                weight += alpha
            previous = row
    except TimeoutError:
        # As for a large JPEG: a quarter of the picture is enough.
        return _result(sums, weight) if done * 4 >= height else None
    # Validate the end of the zlib stream, without allowing a decompression bomb.
    extra = inflater.decompress(pending + compressed[source:], 1)
    if extra or not inflater.eof or inflater.unused_data:
        raise ValueError
    return _result(sums, weight)


class _Bits:
    def __init__(self, data, at):
        self.data, self.at, self.value, self.count = data, at, 0, 0

    def bit(self):
        if not self.count:
            value = self.data[self.at]
            self.at += 1
            if value == 255:
                if self.data[self.at] != 0:
                    raise ValueError
                self.at += 1
            self.value, self.count = value, 8
        self.count -= 1
        return (self.value >> self.count) & 1

    def integer(self, count):
        value = 0
        for _ in range(count):
            value = (value << 1) | self.bit()
        return value

    def symbol(self, table):
        code = 0
        for length in range(1, 17):
            code = (code << 1) | self.bit()
            symbol = table.get((length, code))
            if symbol is not None:
                return symbol
        raise ValueError

    def restart(self, expected):
        self.count = 0
        if self.data[self.at] != 255:
            raise ValueError
        while self.data[self.at] == 255:
            self.at += 1
        if self.data[self.at] != 0xd0 + expected:
            raise ValueError
        self.at += 1


class _JPEG:
    def __init__(self, data, deadline):
        self.data, self.deadline = data, deadline
        self.quant, self.huff, self.components = {}, {}, {}
        self.restart = 0
        self.sums, self.weight, self.done = [0.0, 0.0, 0.0], 0, 0
        self.progressive = False

    def decode(self):
        at, ended = 2, False
        try:
            while at < len(self.data):
                _check(self.deadline)
                if self.data[at] != 255:
                    raise ValueError
                while self.data[at] == 255:
                    at += 1
                marker = self.data[at]
                at += 1
                if marker == 0xd9:
                    ended = True
                    break
                length = struct.unpack_from('>H', self.data, at)[0]
                if length < 2 or at + length > len(self.data):
                    raise ValueError
                segment = self.data[at + 2:at + length]
                at += length
                if marker in (0xc0, 0xc2):
                    self.frame(segment, marker == 0xc2)
                elif marker == 0xdb:
                    self.tables(segment)
                elif marker == 0xc4:
                    self.codes(segment)
                elif marker == 0xdd:
                    if len(segment) != 2:
                        raise ValueError
                    self.restart = struct.unpack('>H', segment)[0]
                elif marker == 0xda:
                    at = self.scan(segment, at)
                elif marker == 0xee:
                    # Three-channel RGB and CMYK JPEG are outside this reader.
                    if len(segment) != 12 or segment[-1] != 1:
                        raise ValueError
                elif marker not in (0xfe, *range(0xe0, 0xf0)):
                    raise ValueError
        except TimeoutError:
            if not self.progressive and self.done * 4 >= self.total:
                return _result(self.sums, self.weight)
            return None
        if not ended or not self.components or any(c['precision'] is None for c in self.components.values()):
            return None
        if not self.weight:
            for y in range(self.rows):
                for x in range(self.cols):
                    _check(self.deadline)
                    self.add_mcu(x, y)
        return _result(self.sums, self.weight)

    def frame(self, data, progressive):
        if self.components or len(data) < 6:
            raise ValueError
        depth, height, width, count = struct.unpack_from('>BHHB', data)
        _size(width, height)
        if depth != 8 or count not in (1, 3) or len(data) != 6 + 3 * count:
            raise ValueError
        self.width, self.height, self.progressive = width, height, progressive
        for i in range(count):
            identity, sampling, quant = data[6 + i * 3:9 + i * 3]
            h, v = sampling >> 4, sampling & 15
            if identity in self.components or h not in (1, 2, 4) or v not in (1, 2, 4) or quant > 3:
                raise ValueError
            self.components[identity] = dict(h=h, v=v, quant=quant, precision=None)
        self.h = max(c['h'] for c in self.components.values())
        self.v = max(c['v'] for c in self.components.values())
        if sum(c['h'] * c['v'] for c in self.components.values()) > 10:
            raise ValueError
        self.cols = (width + 8 * self.h - 1) // (8 * self.h)
        self.rows = (height + 8 * self.v - 1) // (8 * self.v)
        self.total = self.cols * self.rows
        for c in self.components.values():
            c['cols'], c['rows'] = self.cols * c['h'], self.rows * c['v']
            c['dc'] = array('i', [0]) * (c['cols'] * c['rows'])

    def tables(self, data):
        at = 0
        while at < len(data):
            info = data[at]
            at += 1
            size = 64 * (1 + (info >> 4))
            if info >> 4 > 1 or info & 15 > 3 or at + size > len(data):
                raise ValueError
            values = (list(data[at:at + size]) if size == 64
                      else struct.unpack('>64H', data[at:at + size]))
            if not all(values):
                raise ValueError
            self.quant[info & 15] = values[0]
            at += size

    def codes(self, data):
        at = 0
        while at < len(data):
            info = data[at]
            counts = data[at + 1:at + 17]
            if len(counts) != 16 or info >> 4 > 1 or info & 15 > 3:
                raise ValueError
            at += 17
            symbols = data[at:at + sum(counts)]
            if len(symbols) != sum(counts) or not symbols:
                raise ValueError
            table, code, index = {}, 0, 0
            for length, count in enumerate(counts, 1):
                for _ in range(count):
                    if code >= (1 << length) - 1:
                        raise ValueError
                    table[length, code] = symbols[index]
                    index, code = index + 1, code + 1
                code <<= 1
            self.huff[info >> 4, info & 15] = table
            at += len(symbols)

    def scan(self, data, at):
        if not self.components or not data:
            raise ValueError
        count = data[0]
        if not 1 <= count <= len(self.components) or len(data) != 4 + 2 * count:
            raise ValueError
        selected = []
        for i in range(count):
            identity, tables = data[1 + 2 * i:3 + 2 * i]
            c = self.components[identity]
            if any(c is entry[0] for entry in selected) or c['quant'] not in self.quant:
                raise ValueError
            selected.append((c, tables >> 4, tables & 15))
        start, end, shift = data[-3:]
        high, low = shift >> 4, shift & 15
        if self.progressive and start:
            # AC scans do not change DC. Skip stuffed bytes and restart markers,
            # bounded by the input cap and by the same deadline as DC decoding.
            if not 1 <= start <= end <= 63 or count != 1:
                raise ValueError
            while True:
                _check(self.deadline)
                at = self.data.index(255, at)
                following = at + 1
                while self.data[following] == 255:
                    following += 1
                if self.data[following] == 0 or 0xd0 <= self.data[following] <= 0xd7:
                    at = following + 1
                else:
                    return at
        if (self.progressive and (start != 0 or end != 0 or low > 13 or (high and high != low + 1))
                or (not self.progressive and (start, end, shift) != (0, 63, 0))):
            raise ValueError
        for c, _, _ in selected:
            if (high == 0 and c['precision'] is not None) or (high and c['precision'] != high):
                raise ValueError
        interleaved = count > 1
        first = selected[0][0]
        cols = self.cols if interleaved else (self.width * first['h'] + 8 * self.h - 1) // (8 * self.h)
        rows = self.rows if interleaved else (self.height * first['v'] + 8 * self.v - 1) // (8 * self.v)
        bits, predictors = _Bits(self.data, at), [0] * count
        last_baseline = not self.progressive and all(
            c['precision'] is not None or any(c is chosen[0] for chosen in selected)
            for c in self.components.values())
        for mcu in range(cols * rows):
            _check(self.deadline)
            if mcu and self.restart and mcu % self.restart == 0:
                bits.restart((mcu // self.restart - 1) % 8)
                predictors = [0] * count
            x, y = mcu % cols, mcu // cols
            for j, (c, dc, ac) in enumerate(selected):
                for dy in range(c['v'] if interleaved else 1):
                    for dx in range(c['h'] if interleaved else 1):
                        bx = x * c['h'] + dx if interleaved else x
                        by = y * c['v'] + dy if interleaved else y
                        index = by * c['cols'] + bx
                        if high:
                            c['dc'][index] |= bits.bit() << low
                            continue
                        size = bits.symbol(self.huff[0, dc])
                        if size > 11:
                            raise ValueError
                        value = bits.integer(size)
                        if size and value < 1 << (size - 1):
                            value -= (1 << size) - 1
                        predictors[j] += value
                        if not -2048 <= predictors[j] <= 2047:
                            raise ValueError
                        c['dc'][index] = predictors[j] << low
                        if not self.progressive:
                            k = 1
                            while k < 64:
                                symbol = bits.symbol(self.huff[1, ac])
                                run, size = symbol >> 4, symbol & 15
                                if size:
                                    k += run
                                    if size > 10 or k >= 64:
                                        raise ValueError
                                    bits.integer(size)
                                    k += 1
                                elif run == 15:
                                    k += 16
                                    if k > 64:
                                        raise ValueError
                                elif run == 0:
                                    break
                                else:
                                    raise ValueError
            if last_baseline:
                if interleaved:
                    self.add_mcu(x, y)
                    self.done += 1
                elif ((x % first['h'] == first['h'] - 1 or x == cols - 1)
                      and (y % first['v'] == first['v'] - 1 or y == rows - 1)):
                    self.add_mcu(x // first['h'], y // first['v'])
                    self.done += 1
        for c, _, _ in selected:
            c['precision'] = low
        return bits.at

    def add_mcu(self, x, y):
        components = list(self.components.values())
        # Sample the finest block grid, so each luma block uses its corresponding
        # chroma blocks. Edge blocks count only for pixels inside the picture.
        for dy in range(self.v):
            for dx in range(self.h):
                weight = (min(8, self.width - (x * self.h + dx) * 8)
                          * min(8, self.height - (y * self.v + dy) * 8))
                if (x * self.h + dx) * 8 >= self.width or (y * self.v + dy) * 8 >= self.height:
                    continue
                samples = []
                for c in components:
                    bx = x * c['h'] + dx * c['h'] // self.h
                    by = y * c['v'] + dy * c['v'] // self.v
                    samples.append(c['dc'][by * c['cols'] + bx] * self.quant[c['quant']] / 8)
                if len(samples) == 1:
                    rgb = [samples[0] + 128] * 3
                else:
                    lum, cb, cr = samples
                    rgb = lum + 128 + 1.402 * cr, lum + 128 - .344136 * cb - .714136 * cr, lum + 128 + 1.772 * cb
                for i in range(3):
                    self.sums[i] += _light(rgb[i]) * weight
                self.weight += weight
