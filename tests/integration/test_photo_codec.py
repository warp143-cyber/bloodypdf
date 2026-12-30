"""Acceptance tests for the private native photo adapter, called through ctypes.

BLOODYPDF_CODEC_LIB     path of the built adapter library; unset skips everything.
BLOODYPDF_HEIC_FIXTURES optional folder holding the HEIC fixtures.

An unset variable skips. A configured library that cannot load is a failure.
"""

import ctypes
import io
import mmap
import os
import struct
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    from PIL import Image, features
except ImportError:
    Image = features = None

LIB_VAR = "BLOODYPDF_CODEC_LIB"
HEIC_VAR = "BLOODYPDF_HEIC_FIXTURES"
MAX_INPUT_BYTES = 536_870_912
OVER_PIXEL_LIMIT = 2**64 - 1
GUARD = 64
STORED_WIDTH, STORED_HEIGHT = 7, 5
SWAPPED_ORIENTATIONS = {5, 6, 7, 8}

BytePointer = ctypes.POINTER(ctypes.c_uint8)


class Codec:
    """One size/decode pair, with guard bytes around every output buffer."""

    def __init__(self, library, prefix):
        self._size = getattr(library, f"{prefix}_size")
        self._size.argtypes = [BytePointer, ctypes.c_size_t]
        self._size.restype = ctypes.c_uint64
        self._decode = getattr(library, f"{prefix}_decode")
        self._decode.argtypes = [
            BytePointer,
            ctypes.c_size_t,
            BytePointer,
            ctypes.c_size_t,
        ]
        self._decode.restype = ctypes.c_int32

    def raw_size(self, data, length):
        return self._size(data, length)

    def size(self, data):
        packed = self._size(_native(data), len(data))
        return packed >> 32, packed & 0xFFFFFFFF

    def decode(self, data, capacity, room=None, fill=0xA5):
        """Return (status, output bytes, whether the guards survived).

        `room` is the memory really allocated, so that a wrong capacity
        cannot corrupt the test process.
        """
        room = max(capacity, room or 0)
        storage = bytearray([fill]) * (room + 2 * GUARD)
        out = (ctypes.c_uint8 * room).from_buffer(storage, GUARD)
        status = self._decode(_native(data), len(data), out, capacity)
        guard = bytes([fill]) * GUARD
        intact = storage[:GUARD] == guard and storage[GUARD + room :] == guard
        return status, bytes(storage[GUARD : GUARD + room]), intact


def _native(data):
    return (ctypes.c_uint8 * len(data)).from_buffer_copy(data)


def load_codec(prefix):
    path = os.environ.get(LIB_VAR)
    if not path:
        raise unittest.SkipTest(f"{LIB_VAR} is not set")
    return Codec(ctypes.CDLL(str(Path(path).resolve())), prefix)


def stored_pixels():
    """Asymmetric RGBA rows; low alpha with bright color exposes premultiplying."""
    return [
        [(250 - 9 * x, 20 + 40 * y, 13 * x + 7 * y, 1 + 6 * x + 50 * y)
         for x in range(STORED_WIDTH)]
        for y in range(STORED_HEIGHT)
    ]


def flatten(rows):
    return bytes(channel for row in rows for pixel in row for channel in pixel)


def oriented(rows, orientation):
    """Apply an EXIF orientation, written out independently of Pillow."""
    height, width = len(rows), len(rows[0])
    right, bottom = width - 1, height - 1
    source = {
        1: lambda x, y: (x, y),
        2: lambda x, y: (right - x, y),
        3: lambda x, y: (right - x, bottom - y),
        4: lambda x, y: (x, bottom - y),
        5: lambda x, y: (y, x),
        6: lambda x, y: (y, bottom - x),
        7: lambda x, y: (right - y, bottom - x),
        8: lambda x, y: (right - y, x),
    }[orientation]
    if orientation in SWAPPED_ORIENTATIONS:
        width, height = height, width
    result = []
    for y in range(height):
        columns = (source(x, y) for x in range(width))
        result.append([rows[sy][sx] for sx, sy in columns])
    return result


def exif_orientation(orientation, order="<"):
    """A minimal TIFF block holding only the orientation tag."""
    mark = b"II" if order == "<" else b"MM"
    return (
        mark
        + struct.pack(order + "HI", 42, 8)
        + struct.pack(order + "H", 1)
        + struct.pack(order + "HHIHH", 0x0112, 3, 1, orientation, 0)
        + struct.pack(order + "I", 0)
    )


def encode_webp(image, **options):
    target = io.BytesIO()
    image.save(target, "WEBP", **options)
    return target.getvalue()


def marker_webp(orientation=None, order="<"):
    image = Image.frombytes(
        "RGBA", (STORED_WIDTH, STORED_HEIGHT), flatten(stored_pixels())
    )
    options = {"lossless": True, "exact": True}
    if orientation is not None:
        options["exif"] = exif_orientation(orientation, order)
    return encode_webp(image, **options)


class CodecAssertions:
    codec = None

    def assert_pixels(self, data, width, height, expected):
        self.assertEqual(self.codec.size(data), (width, height))
        status, pixels, intact = self.codec.decode(data, width * height * 4)
        self.assertEqual(status, 1)
        self.assertTrue(intact, "decoder wrote outside its buffer")
        self.assertEqual(pixels, expected)

    def assert_decode_refused(self, data, capacity, room=None):
        status, pixels, intact = self.codec.decode(data, capacity, room)
        self.assertEqual(status, 0)
        self.assertTrue(intact, "decoder wrote outside its buffer")
        return pixels

    def assert_wrong_capacities_refused(self, data, width, height):
        exact = width * height * 4
        for capacity in (0, 1, exact - 4, exact - 1, exact + 1, exact + 4):
            with self.subTest(capacity=capacity):
                pixels = self.assert_decode_refused(data, capacity, exact + 4)
                self.assertEqual(
                    pixels.count(0xA5), len(pixels), "output was modified"
                )

    def assert_not_an_image(self, data, capacity):
        self.assertEqual(self.codec.size(data), (0, 0))
        self.assert_decode_refused(data, capacity)


class WebpCodecTest(CodecAssertions, unittest.TestCase):
    CAPACITY = STORED_WIDTH * STORED_HEIGHT * 4

    @classmethod
    def setUpClass(cls):
        cls.codec = load_codec("bp_webp")
        if Image is None:
            raise unittest.SkipTest("Pillow is not installed")
        if not features.check("webp"):
            raise unittest.SkipTest("Pillow was built without WebP")

    def test_lossless_alpha_without_exif(self):
        self.assert_pixels(
            marker_webp(), STORED_WIDTH, STORED_HEIGHT, flatten(stored_pixels())
        )

    def test_every_exif_orientation(self):
        for order in ("<", ">"):
            for orientation in range(1, 9):
                with self.subTest(orientation=orientation, order=order):
                    rows = oriented(stored_pixels(), orientation)
                    self.assert_pixels(
                        marker_webp(orientation, order),
                        len(rows[0]),
                        len(rows),
                        flatten(rows),
                    )

    def test_lossy_opaque_image(self):
        color = (200, 40, 30)
        data = encode_webp(Image.new("RGB", (32, 16), color), quality=90)
        self.assertEqual(self.codec.size(data), (32, 16))
        status, pixels, intact = self.codec.decode(data, 32 * 16 * 4)
        self.assertEqual(status, 1)
        self.assertTrue(intact)
        self.assertEqual(set(pixels[3::4]), {255})
        for channel, wanted in enumerate(color):
            for sample in set(pixels[channel::4]):
                self.assertAlmostEqual(sample, wanted, delta=8)

    def test_wrong_capacity_leaves_output_untouched(self):
        self.assert_wrong_capacities_refused(
            marker_webp(), STORED_WIDTH, STORED_HEIGHT
        )
        rotated = marker_webp(6)
        self.assert_wrong_capacities_refused(
            rotated, STORED_HEIGHT, STORED_WIDTH
        )

    def test_every_truncation_is_refused(self):
        data = marker_webp(6)
        for length in range(len(data)):
            with self.subTest(length=length):
                self.assert_not_an_image(data[:length], self.CAPACITY)

    def test_malformed_containers_are_refused(self):
        valid = marker_webp()
        payload = valid.index(b"VP8L") + 8
        cases = {
            "garbage": b"not an image" * 20,
            "zeros": bytes(256),
            "riff tag": b"JUNK" + valid[4:],
            "webp tag": valid[:8] + b"JUNK" + valid[12:],
            "riff length": valid[:4] + struct.pack("<I", 1 << 30) + valid[8:],
            "vp8l signature": valid[:payload] + b"\0" + valid[payload + 1 :],
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.assert_not_an_image(data, self.CAPACITY)

    def test_null_input_is_refused(self):
        self.assertEqual(self.codec.raw_size(None, 0), 0)

    def test_animation_is_refused(self):
        first = Image.new("RGBA", (STORED_WIDTH, STORED_HEIGHT), (255, 0, 0, 255))
        second = Image.new("RGBA", first.size, (0, 0, 255, 255))
        data = encode_webp(
            first,
            save_all=True,
            append_images=[second],
            duration=100,
            lossless=True,
        )
        self.assertIn(b"ANMF", data, "the generated file is not animated")
        self.assert_not_an_image(data, self.CAPACITY)

    def test_pixel_limit(self):
        for height, expected in (
            (5000, 8000 << 32 | 5000),
            (5001, OVER_PIXEL_LIMIT),
        ):
            with self.subTest(height=height):
                image = Image.new("RGB", (8000, height), (10, 20, 30))
                data = encode_webp(image, lossless=True, quality=0, method=0)
                packed = self.codec.raw_size(_native(data), len(data))
                self.assertEqual(packed, expected)

        # `data` is now the oversized image. The exact capacity matters: only
        # the pixel limit can refuse it.
        for capacity in (self.CAPACITY, 8000 * 5001 * 4):
            with self.subTest(capacity=capacity):
                pixels = self.assert_decode_refused(data, capacity)
                self.assertEqual(
                    pixels.count(0xA5), len(pixels), "output was modified"
                )
        for name, broken in (("trailing", data + b"\0\0"), ("cut", data[:-1])):
            with self.subTest(case=name):
                self.assert_not_an_image(broken, self.CAPACITY)

    def test_input_byte_limit(self):
        # Anonymous mapping: really addressable, so a missing check cannot
        # crash the process, and untouched pages cost no memory.
        length = MAX_INPUT_BYTES + 1
        memory = mmap.mmap(-1, length)
        data = marker_webp()
        memory[: len(data)] = data
        view = (ctypes.c_uint8 * length).from_buffer(memory)
        self.assertEqual(self.codec.raw_size(view, length), 0)

    def test_concurrent_decodes_are_independent(self):
        def decode(orientation):
            return self.codec.decode(marker_webp(orientation), self.CAPACITY)

        orientations = list(range(1, 9)) * 8
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(decode, orientations))
        for orientation, (status, pixels, intact) in zip(orientations, results):
            self.assertEqual(status, 1)
            self.assertTrue(intact)
            self.assertEqual(
                pixels, flatten(oriented(stored_pixels(), orientation))
            )


class HeifCodecTest(CodecAssertions, unittest.TestCase):
    """HEIC checks that need no fixture."""

    @classmethod
    def setUpClass(cls):
        cls.codec = load_codec("bp_heif")

    def test_malformed_input_is_refused(self):
        cases = {
            "empty": b"",
            "garbage": b"not an image" * 20,
            "zeros": bytes(256),
            "brand only": struct.pack(">I", 24) + b"ftypheic" + bytes(4) + b"mif1heic",
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.assert_not_an_image(data, 64)

    def test_null_input_is_refused(self):
        self.assertEqual(self.codec.raw_size(None, 0), 0)


class HeicFixtureTest(CodecAssertions, unittest.TestCase):
    DECODED = {
        "rotated-64x48.heic": (48, 64),
        "tiled-1100x600.heic": (1100, 600),
    }
    LARGE = {
        "grid-5001x5001.heic": (5001, 5001),
        "grid-5712x4284.heic": (5712, 4284),
    }

    @classmethod
    def setUpClass(cls):
        cls.codec = load_codec("bp_heif")
        folder = os.environ.get(HEIC_VAR)
        if not folder:
            raise unittest.SkipTest(f"{HEIC_VAR} is not set")
        cls.folder = Path(folder)

    def test_fixtures_decode_completely(self):
        for name, (width, height) in self.DECODED.items():
            with self.subTest(fixture=name):
                data = (self.folder / name).read_bytes()
                self.assertEqual(self.codec.size(data), (width, height))
                # Equal results over different fills prove every byte is written.
                capacity = width * height * 4
                first = self.codec.decode(data, capacity, fill=0xA5)
                second = self.codec.decode(data, capacity, fill=0x5A)
                self.assertEqual((first[0], second[0]), (1, 1))
                self.assertTrue(first[2] and second[2])
                self.assertTrue(first[1] == second[1], "output is incomplete")

    def test_truncation_by_one_byte_is_refused(self):
        for name, (width, height) in self.DECODED.items():
            with self.subTest(fixture=name):
                data = (self.folder / name).read_bytes()[:-1]
                self.assert_decode_refused(data, width * height * 4)

    def test_wrong_capacity_leaves_output_untouched(self):
        name = "rotated-64x48.heic"
        data = (self.folder / name).read_bytes()
        self.assert_wrong_capacities_refused(data, *self.DECODED[name])

    def test_large_fixture_dimensions(self):
        for name, dimensions in self.LARGE.items():
            with self.subTest(fixture=name):
                data = (self.folder / name).read_bytes()
                self.assertEqual(self.codec.size(data), dimensions)


if __name__ == "__main__":
    unittest.main()
