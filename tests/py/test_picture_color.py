"""Pictures made here from the PNG chunk layout and T.81 marker/entropy syntax.

The tiny JPEG writer emits our own constant-DC blocks, with optional AC symbols,
subsampling, DC refinement and restart markers. No third-party fixtures or codec.
"""

import json
import struct
import zlib

import pytest

from extract import appearance, picture_color, screen_colors
from extract.bodies import _look, apply_looks
from fakes import NS
from test_face_colors import DARK, FACE, face, paint, painted


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def png(width, height, mode, rows, palette=None, transparent=None):
    data = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, mode, 0, 0, 0))
    if palette is not None:
        data += chunk(b'PLTE', bytes(palette))
    if transparent is not None:
        data += chunk(b'tRNS', transparent)
    return data + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')


def segment(marker, data):
    return bytes([255, marker]) + struct.pack('>H', len(data) + 2) + data


def entropy(bits):
    bits += '1' * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)).replace(b'\xff', b'\xff\0')


def difference(value):
    size = abs(value).bit_length()
    encoded = value if value >= 0 else value + (1 << size) - 1
    return format(size, '04b') + (format(encoded, f'0{size}b') if size else '')


def jpeg(width=8, height=8, values=((0,),), sampling=((1, 1),), progressive=False,
         restart=0, ac=False, refine=False, separate=False):
    """`values` lists quantized DCs per component, in raster block order."""
    n = len(values)
    header = struct.pack('>BHHB', 8, height, width, n)
    header += b''.join(bytes([i + 1, h * 16 + v, 0]) for i, (h, v) in enumerate(sampling))
    out = b'\xff\xd8' + segment(0xdb, b'\0' + bytes([1] * 64))
    out += segment(0xc2 if progressive else 0xc0, header)
    dc = bytes([0, 0, 0, 0, 12] + [0] * 12 + list(range(12)))
    act = bytes([16, 0, 3] + [0] * 14 + [0, 1, 0xf0])
    out += segment(0xc4, dc + act)
    if restart:
        out += segment(0xdd, struct.pack('>H', restart))
    max_h, max_v = max(h for h, _ in sampling), max(v for _, v in sampling)
    cols, rows = (width + 8 * max_h - 1) // (8 * max_h), (height + 8 * max_v - 1) // (8 * max_v)

    def scan(selected, high=0, low=0):
        interleaved = len(selected) > 1
        first = selected[0]
        nx = cols if interleaved else (width * sampling[first][0] + 8 * max_h - 1) // (8 * max_h)
        ny = rows if interleaved else (height * sampling[first][1] + 8 * max_v - 1) // (8 * max_v)
        header = bytes([len(selected)]) + b''.join(bytes([i + 1, 0]) for i in selected)
        result = segment(0xda, header + bytes([0, 0 if progressive else 63, high * 16 + low]))
        predictors, bits = [0] * n, ''
        for mcu in range(nx * ny):
            if mcu and restart and mcu % restart == 0:
                result += entropy(bits) + bytes([255, 0xd0 + (mcu // restart - 1) % 8])
                bits, predictors = '', [0] * n
            x, y = mcu % nx, mcu // nx
            for i in selected:
                h, v = sampling[i]
                for dy in range(v if interleaved else 1):
                    for dx in range(h if interleaved else 1):
                        bx, by = (x * h + dx, y * v + dy) if interleaved else (x, y)
                        value = values[i][by * cols * h + bx]
                        if high:
                            bits += str((value >> low) & 1)
                        else:
                            current = value >> low
                            bits += difference(current - predictors[i])
                            predictors[i] = current
                            if not progressive:
                                # One AC coefficient then a run of 16 zeros, then EOB.
                                bits += '0111000' if ac else '00'
        return result + entropy(bits)

    groups = [[i] for i in range(n)] if separate else [list(range(n))]
    for selected in groups:
        out += scan(selected, low=1 if refine else 0)
    if refine:
        for selected in groups:
            out += scan(selected, high=1)
    if progressive:
        # An actual all-zero AC scan, for the first component only.
        out += segment(0xda, bytes([1, 1, 0, 1, 63, 0]))
        count = ((width + 7) // 8) * ((height + 7) // 8)
        for start in range(0, count, restart or count):
            if start:
                out += bytes([255, 0xd0 + (start // restart - 1) % 8])
            out += entropy('00' * min(restart or count, count - start))
    return out + b'\xff\xd9'


def write(tmp_path, data, name='picture'):
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('mode,pixels,palette,trns,expected', [
    (0, b'\0\xff', None, None, (188, 188, 188)),
    (2, b'\xff\0\0\0\0\xff', None, None, (188, 0, 188)),
    (3, b'\0\1', [255, 0, 0, 0, 0, 255], None, (188, 0, 188)),
    (4, b'\0\0\xff\xff', None, None, (255, 255, 255)),
    (6, b'\xff\0\0\0\0\0\xff\xff', None, None, (0, 0, 255)),
    (3, b'\0\1', [255, 0, 0, 0, 0, 255], b'\0\xff', (0, 0, 255)),
    (0, b'\0\xff', None, b'\0\0', (255, 255, 255)),
    (2, b'\xff\0\0\0\0\xff', None, b'\0\xff\0\0\0\0', (0, 0, 255)),
    (6, b'\xff\0\0\xff\0\0\xff\x80', None, None, (213, 0, 156)),
    (4, b'\xff\0\0\0', None, None, None),
])
def test_png_modes_and_visible_linear_average(tmp_path, mode, pixels, palette, trns, expected):
    assert picture_color.average_color(write(tmp_path, png(2, 1, mode, b'\0' + pixels, palette, trns))) == expected


@pytest.mark.parametrize('filtering', range(5))
def test_png_filters(tmp_path, filtering):
    previous, current = [10, 40, 90, 200, 50, 70], [100, 60, 30, 220, 80, 110]
    encoded = []
    for i, value in enumerate(current):
        left, up, corner = current[i - 3] if i >= 3 else 0, previous[i], previous[i - 3] if i >= 3 else 0
        p = left + up - corner
        distances = [abs(p - left), abs(p - up), abs(p - corner)]
        predict = [0, left, up, (left + up) // 2, (left, up, corner)[distances.index(min(distances))]][filtering]
        encoded.append((value - predict) & 255)
    data = png(2, 2, 2, b'\0' + bytes(previous) + bytes([filtering] + encoded))
    plain = png(2, 2, 2, b'\0' + bytes(previous) + b'\0' + bytes(current))
    assert picture_color.average_color(write(tmp_path, data)) == picture_color.average_color(write(tmp_path, plain, 'plain'))


@pytest.mark.parametrize('progressive,separate,refine', [(False, False, False), (False, True, False), (True, False, False), (True, True, False), (True, True, True)])
@pytest.mark.parametrize('sampling', [((1, 1), (1, 1), (1, 1)), ((2, 1), (1, 1), (1, 1)), ((2, 2), (1, 1), (1, 1))])
def test_jpeg_color_subsampling_and_dc_scans(tmp_path, progressive, separate, refine, sampling):
    h, v = sampling[0]
    # Neutral chroma, two luma regions with means 0 and 255.
    values = (tuple(value for _ in range(v) for value in [-1024] * h + [1016] * h), (0, 0), (0, 0))
    data = jpeg(16 * h, 8 * v, values, sampling, progressive, restart=1, ac=True, refine=refine, separate=separate)
    assert picture_color.average_color(write(tmp_path, data)) == (188, 188, 188)


@pytest.mark.parametrize('progressive', [False, True])
def test_jpeg_gray_and_restart_predictors(tmp_path, progressive):
    data = jpeg(24, 8, ((-1024, 0, 1016),), progressive=progressive, restart=1)
    assert picture_color.average_color(write(tmp_path, data)) == (171, 171, 171)


def test_jpeg_ycbcr_and_cropped_edge_blocks(tmp_path):
    data = jpeg(values=((0,), (-512,), (512,)), sampling=((1, 1),) * 3)
    assert picture_color.average_color(write(tmp_path, data)) == (218, 104, 15)
    data = jpeg(9, 1, ((-1024, 1016),))
    assert picture_color.average_color(write(tmp_path, data)) == (94, 94, 94)


@pytest.mark.parametrize('dc,expected', [(5, 129), (-1019, 1)])
def test_progressive_dc_refinement_changes_the_mean(tmp_path, dc, expected):
    data = jpeg(values=((dc,),), progressive=True, refine=True)
    assert picture_color.average_color(write(tmp_path, data)) == (expected,) * 3


@pytest.mark.parametrize('data', [
    b'', b'not a picture', jpeg()[:-3], jpeg()[:12],
    jpeg().replace(b'\xff\xc4', b'\xff\xfe'),
    jpeg().replace(b'\x00\x08\x00\x08', b'\xff\xff\xff\xff'),
    png(1, 1, 2, b'\0\xff\xff\xff')[:-1],
    png(1, 1, 2, b'\0\xff\xff'), png(1, 1, 2, b'\0' + b'\xff' * 100000),
    png(100_000_001, 1, 0, b''), png(1, 1, 3, b'\0\x02', [0, 0, 0]),
    png(1, 1, 0, b'\5\0'),
])
def test_unsafe_and_incomplete_files_return_none(tmp_path, data):
    assert picture_color.average_color(write(tmp_path, data)) is None


def test_file_cap_and_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(picture_color, 'MAX_FILE_BYTES', 8)
    assert picture_color.average_color(write(tmp_path, jpeg())) is None
    assert picture_color.average_color(tmp_path / 'absent') is None
    assert picture_color.average_color(tmp_path) is None


def test_deadline_and_partial_baseline(tmp_path, monkeypatch):
    data = jpeg(32, 8, ((0, 0, 0, 0),))
    path = write(tmp_path, data)
    original = picture_color._JPEG.add_mcu

    def timed(self, x, y):
        original(self, x, y)
        self.deadline = -1

    monkeypatch.setattr(picture_color._JPEG, 'add_mcu', timed)
    assert picture_color.average_color(path) == (128, 128, 128)
    separate = jpeg(32, 8, ((0,) * 4,) * 3, sampling=((1, 1),) * 3, separate=True)
    assert picture_color.average_color(write(tmp_path, separate)) == (128, 128, 128)
    assert picture_color.average_color(write(tmp_path, jpeg(40, 8, ((0,) * 5,)))) is None
    monkeypatch.setattr(picture_color, 'MAX_SECONDS', 0)
    assert picture_color.average_color(path) is None
    assert picture_color.average_color(write(tmp_path, png(1, 1, 0, b'\0\xff'))) is None


def texture(path, base=None, **settings):
    look = paint('Grain', base)
    entry = look.appearanceProperties[0]
    entry.id, entry.hasConnectedTexture = 'opaque_albedo', True
    props = [NS(id='unifiedbitmap_Bitmap', value=str(path))]
    props.extend(NS(id=key, value=value) for key, value in settings.items())
    entry.connectedTexture = NS(properties=props)
    return look


def body_color(look, colors=None, material=DARK):
    body = NS(name='Panel', appearance=look, material=NS(appearance=material), faces=[])
    component = NS(appearance=None)
    return appearance.body_look(body, component, {}, colors if colors is not None else {})[1]


def test_picture_wins_over_material_and_path_is_cached(tmp_path, monkeypatch):
    path = write(tmp_path, png(2, 1, 2, b'\0\xff\0\0\0\0\xff'))
    calls, original = [], picture_color.average_color

    def read(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(picture_color, 'average_color', read)
    colors = {}
    assert body_color(texture(path), colors) == (188, 0, 188)
    inverted = texture(path, unifiedbitmap_Invert=True)
    inverted.id = inverted.name = 'Inverted'
    assert body_color(inverted, colors) == (67, 255, 67)
    assert calls == [str(path)]
    assert body_color(texture(path)) == (188, 0, 188)
    assert len(calls) == 2  # A new export has a new cache.


@pytest.mark.parametrize('settings,expected', [
    ({'unifiedbitmap_Invert': True}, (155, 105, 55)),
    ({'unifiedbitmap_RGBAmount': .5}, (50, 75, 100)),
    ({'common_Tint_toggle': False, 'common_Tint_color': NS(red=0, green=0, blue=0)}, (100, 150, 200)),
    ({'common_Tint_toggle': True, 'common_Tint_color': NS(red=255, green=0, blue=128)}, (100, 0, 100)),
    ({'unifiedbitmap_Invert': True, 'unifiedbitmap_RGBAmount': .5,
      'common_Tint_toggle': True, 'common_Tint_color': NS(red=255, green=0, blue=255)}, (78, 0, 28)),
])
def test_texture_settings(tmp_path, settings, expected):
    path = write(tmp_path, png(1, 1, 2, b'\0\x64\x96\xc8'))
    assert body_color(texture(path, **settings)) == expected


def test_missing_picture_gray_only_without_any_known_color(tmp_path):
    look = texture(tmp_path / 'absent')
    assert body_color(look, material=None) == (176, 176, 176)
    assert body_color(look) == (40, 40, 40)
    assert body_color(paint('Dark', (0, 0, 0)), material=None) == (0, 0, 0)
    assert body_color(texture(tmp_path / 'absent', base=(10, 20, 30)), material=None) == (10, 20, 30)


def test_picture_faces_get_average_and_unreadable_face_keeps_body(tmp_path):
    path = write(tmp_path, png(1, 1, 2, b'\0\x14\x28\x50'))
    row, notes = painted(face(), face(), face(texture(path), FACE))
    assert row['color'] == [40, 40, 40]
    assert row['face_colors'][0]['color'] == [20, 40, 80]
    assert notes == []
    row, notes = painted(face(), face(), face(texture(tmp_path / 'absent'), FACE))
    assert 'face_colors' not in row
    assert len(notes) == 1


@pytest.mark.parametrize('readable', [True, False])
def test_model_and_notes_never_contain_picture_path(tmp_path, readable, capsys):
    path = tmp_path / 'private-location' / 'private-picture.jpg'
    path.parent.mkdir()
    if readable:
        path.write_bytes(jpeg(values=((0,),)))
    look = texture(path)
    body = NS(name='Panel', appearance=look, material=None, faces=[])
    screen = NS(unsure=lambda *_: False)
    opacity, color, _, faces, notes, _ = _look(body, NS(appearance=None), {}, {}, None, screen)
    assert color == ((128, 128, 128) if readable else (176, 176, 176))
    assert notes == (["Info: Panel: the picture isn't exported; the body has its average color"] if readable else
                     ["Info: Panel: the picture can't be read; the body has plain gray (176, 176, 176)"])
    row = {'name': 'Panel', 'step_text': "COLOUR_RGB('',0.,0.,0.);"}
    apply_looks([row], {'Panel': (opacity, color, faces, False)})
    assert row['color'] == list(color)
    text = json.dumps([row, notes]) + str(capsys.readouterr())
    assert str(path) not in text and path.name not in text and path.parent.name not in text


def test_screen_black_placeholder_does_not_replace_average_or_real_black_face(tmp_path):
    path = write(tmp_path, png(1, 1, 2, b'\0\x14\x28\x50'))
    body = NS(name='Panel', appearance=texture(path), material=None,
              faces=[face(texture(path)), face(texture(path)), face(paint('Black', (0, 0, 0)), FACE)])
    screen = NS(unsure=lambda *_: True, look=lambda *_: ((0, 0, 0), [], [], False))
    _, color, _, faces, notes, _ = _look(body, NS(), {}, {}, None, screen)
    assert color == (20, 40, 80)
    assert faces == [{'color': [0, 0, 0], 'points_mm': [[0.0, 0.0, 0.0]]}]
    assert len(notes) == 1


def test_jpeg_subsampled_chroma_is_used_for_each_luma_block(tmp_path):
    values = ((-512, 0, 256, 512, -256, 0, 512, 256), (-256, 256), (256, -256))
    data = jpeg(32, 16, values, ((2, 2), (1, 1), (1, 1)))
    light = [0, 0, 0]
    for index, dc in enumerate(values[0]):
        chroma = (index % 4) // 2
        lum = dc / 8 + 128
        cb, cr = values[1][chroma] / 8, values[2][chroma] / 8
        rgb = lum + 1.402 * cr, lum - .344136 * cb - .714136 * cr, lum + 1.772 * cb
        for i, channel in enumerate(rgb):
            light[i] += appearance._linear(max(0, min(255, channel)))
    expected = tuple(appearance._channel(value / 8) for value in light)
    assert picture_color.average_color(write(tmp_path, data)) == expected


def test_broken_crc_restart_and_tables_are_refused(tmp_path):
    data = bytearray(png(1, 1, 0, b'\0\xff'))
    data[-1] ^= 1
    assert picture_color.average_color(write(tmp_path, data)) is None
    data = jpeg(16, 8, ((0, 0),), restart=1).replace(b'\xff\xd0', b'\xff\xd3')
    assert picture_color.average_color(write(tmp_path, data)) is None
    data = jpeg().replace(b'\xff\xdb', b'\xff\xfe')
    assert picture_color.average_color(write(tmp_path, data)) is None


def test_png_idat_can_be_split_between_compressed_bytes(tmp_path):
    header = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
    data = zlib.compress(b'\0\x14\x28\x50')
    data = header + b''.join(chunk(b'IDAT', bytes([value])) for value in data) + chunk(b'IEND', b'')
    assert picture_color.average_color(write(tmp_path, data)) == (20, 40, 80)


def test_bad_property_reads_and_errors_do_not_disclose_the_path(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'private-picture.jpg'
    look = texture(path)

    class Broken:
        id = 'unifiedbitmap_Bitmap'

        @property
        def value(self):
            raise RuntimeError(str(path))

    look.appearanceProperties[0].connectedTexture.properties = [Broken()]
    assert body_color(look, material=None) == (176, 176, 176)

    def failed(*_):
        raise OSError(str(path))

    monkeypatch.setattr(picture_color.os, 'open', failed)
    assert picture_color.average_color(path) is None
    assert not any(capsys.readouterr())


def test_all_truncations_and_small_mutations_are_bounded(tmp_path):
    # Exercise parser boundaries without large files or random external inputs.
    for data in (jpeg(16, 8, ((0, 128),), restart=1),
                 jpeg(progressive=True), png(1, 1, 2, b'\0\x14\x28\x50')):
        for end in range(len(data)):
            assert picture_color.average_color(write(tmp_path, data[:end])) is None
        for at in range(0, len(data), 3):
            damaged = bytearray(data)
            damaged[at] ^= 255
            result = picture_color.average_color(write(tmp_path, damaged))
            assert result is None or (len(result) == 3 and all(0 <= value <= 255 for value in result))


def test_unreadable_path_is_cached_even_for_different_appearances(tmp_path, monkeypatch):
    calls = []

    def read(path):
        calls.append(path)
        return None

    monkeypatch.setattr(picture_color, 'average_color', read)
    colors, path = {}, tmp_path / 'absent'
    first, second = texture(path), texture(path)
    second.id = second.name = 'Other grain'
    assert body_color(first, colors, material=None) == (176, 176, 176)
    assert body_color(second, colors, material=None) == (176, 176, 176)
    assert calls == [str(path)]


def test_known_screen_color_wins_over_gray_fallback(tmp_path):
    body = NS(name='Panel', appearance=texture(tmp_path / 'absent'), material=None, faces=[])
    screen = NS(unsure=lambda *_: True, look=lambda *_: ((20, 40, 80), [], [], False))
    _, color, _, _, notes, _ = _look(body, NS(), {}, {}, None, screen)
    assert color == (20, 40, 80)
    assert notes == []


def test_screen_black_placeholder_on_a_picture_face_gets_its_average(tmp_path):
    path = write(tmp_path, png(1, 1, 2, b"\0\x14\x28\x50"))
    body = NS(name="Panel", appearance=DARK, material=None,
              faces=[face(), face(), face(texture(path), FACE)])
    screen = NS(unsure=lambda *_: True,
                look=lambda *_: ((40, 40, 40), [((0, 0, 0), [[0.0, 0.0, 0.0]])], [], False))
    _, color, _, faces, notes, _ = _look(body, NS(), {}, {}, None, screen)
    assert color == (40, 40, 40)
    assert faces == [{"color": [20, 40, 80], "points_mm": [[0.0, 0.0, 0.0]]}]
    assert notes == []


@pytest.mark.parametrize("rows_in_time, told", [(3, True), (1, False)])
def test_a_large_png_that_takes_too_long_needs_a_quarter_of_its_rows(tmp_path, monkeypatch, rows_in_time, told):
    path = write(tmp_path, png(1, 8, 2, b"\0\x14\x28\x50" * 8))
    read, light = [], picture_color._LIGHT

    class Light:
        def __getitem__(self, value):
            read.append(value)
            return light[value]
    monkeypatch.setattr(picture_color, "_LIGHT", Light())
    monkeypatch.setattr(picture_color, "time", NS(monotonic=lambda: 10 if len(read) >= 3 * rows_in_time else 0))
    assert picture_color.average_color(path) == ((20, 40, 80) if told else None)


@pytest.mark.parametrize('path', [
    r'\\host\share\x.png', '//host/share/x.png', r'\/host\share\x.png', r'/\host/share/x.png',
    r'\\?\UNC\host\share\x.png', r'\??\UNC\host\share\x.png', r'\\.\pipe\x', r'\host\x.png', 'x.png', r'C:x.png',
    ' \\\\host\\share\\x.png', 'C:', 'file://host/share/x.png', 'http://host/x.png', '', 'C:\\x\0.png', None, 7])
def test_a_picture_that_may_be_on_another_computer_is_never_opened(monkeypatch, path):
    monkeypatch.setattr(picture_color.os, 'open', lambda *a: pytest.fail('opened'))
    assert not picture_color._is_local(path, windows=True)
    if not (isinstance(path, str) and path.startswith('/')) or path.startswith('//'):
        assert not picture_color._is_local(path, windows=False)
        assert picture_color.average_color(path) is None


def test_only_full_paths_on_this_computer_are_read():
    for path in (r'C:\Textures\wood.png', 'd:/Textures/wood.png'):
        assert picture_color._is_local(path, windows=True) and not picture_color._is_local(path, windows=False)
    assert picture_color._is_local('/Users/me/wood.png', windows=False)
    # A Mac connects to the server that these name.
    for path in ('/net/host/x.png', '/Net/host/x.png', '/a/../net/host/x.png', '/Network/Servers/host/x.png',
                 '/System/Volumes/Data/net/host/x.png'):
        assert not picture_color._is_local(path, windows=False)


def test_faces_are_not_read_again_on_every_placement_to_look_for_pictures(tmp_path):
    """In Fusion each such read makes an object for each face."""
    path = write(tmp_path, png(1, 1, 2, b'\0\x14\x28\x50'))
    reads = []

    class Faces(list):
        def __iter__(self):
            reads.append(1)
            return super().__iter__()

    faces = Faces([face(), face(texture(path), FACE)])
    body = NS(name='Panel', appearance=DARK, material=NS(appearance=DARK), faces=faces)
    body.createForAssemblyContext = lambda occurrence: NS(name='Panel', appearance=DARK, faces=faces)
    component, placements = NS(appearance=None), [NS(appearance=None, assemblyContext=None) for _ in range(5)]
    assert len(appearance._placed(body, component, placements)) > 1
    assert len(appearance._looks_of(body, component, placements)) == 2
    assert len(reads) == 1
    assert appearance.body_texture_note(body, component, placements) is not None


def test_lights_are_told_without_reading_a_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(picture_color, 'average_color', lambda path: pytest.fail('read a picture that no body needs'))
    component = NS(parentDesign=NS(appearances=[texture(tmp_path / 'unused')]))
    screen = screen_colors.ScreenColors()
    monkeypatch.setattr(screen_colors, 'component_key', lambda component: ('design', 'part'))
    assert screen._lights(component) == {}
