"""Small bounded reader for Java disk NBT. Never writes or repairs the input."""
import hashlib
import json
import struct
import zlib

from .files import reader

MAX_BYTES = 16 << 20
MAX_NODES = 500_000


class Unknown(ValueError):
    """Unsupported data or a resource limit, distinct from proven damage."""


def inflate(raw, codec):
    if len(raw) > MAX_BYTES:
        raise Unknown("compressed_limit")
    if codec == 3:
        return raw
    if codec not in (1, 2):
        raise Unknown("external_chunk" if codec & 128 else f"compression_{codec}")
    obj = zlib.decompressobj(31 if codec == 1 else 15)
    try:
        data = obj.decompress(raw, MAX_BYTES + 1)
    except zlib.error as exc:
        raise ValueError("compression_error") from exc
    if len(data) > MAX_BYTES or obj.unconsumed_tail:
        raise Unknown("inflated_limit")
    if not obj.eof or obj.unused_data:
        raise ValueError("incomplete_or_trailing_stream")
    return data


class Compound(dict):
    """Keep tag kinds available for custom-field comparisons without changing JSON values."""

    def __init__(self):
        super().__init__()
        self.kinds = {}


class TagList(list):
    def __init__(self, kind, values):
        super().__init__(values)
        self.kind = kind


class Decoder:
    def __init__(self, data):
        self.raw = data
        self.pos = 0
        self.remaining = MAX_NODES

    def take(self, size):
        end = self.pos + size
        if end > len(self.raw):
            raise ValueError("short_nbt")
        start, self.pos = self.pos, end
        return self.raw[start:end]

    def number(self, fmt):
        return struct.unpack(">" + fmt, self.take(struct.calcsize(">" + fmt)))[0]

    def text(self):
        # DataInput.readUTF represents NUL and non-BMP characters differently from UTF-8.
        encoded = self.take(self.number("H")).replace(b"\xc0\x80", b"\x00")
        try:
            text = encoded.decode("utf-8", "surrogatepass")
            if b"\xed" in encoded:
                text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            return text
        except UnicodeError as exc:
            raise ValueError("invalid_string") from exc

    def node(self, tag, depth):
        self.remaining -= 1
        if self.remaining < 0 or depth > 96:
            raise Unknown("nbt_complexity_limit")
        if 1 <= tag <= 6:
            return self.number("bhiqfd"[tag - 1])
        if tag == 8:
            return self.text()
        if tag == 10:
            fields = Compound()
            while kind := self.number("B"):
                key = self.text()
                if key in fields:
                    raise ValueError("duplicate_field")
                fields.kinds[key] = kind
                fields[key] = self.node(kind, depth + 1)
            return fields
        if tag not in (7, 9, 11, 12):
            raise ValueError("invalid_tag")
        kind = self.number("B") if tag == 9 else None
        count = self.number("i")
        if count < 0:
            raise ValueError("negative_length")
        if tag == 9:
            if kind > 12 or (count and not kind):
                raise ValueError("invalid_list_tag")
            if count > self.remaining:
                raise Unknown("nbt_complexity_limit")
            return TagList(kind, (self.node(kind, depth + 1) for _ in range(count)))
        # Keep arrays compact, including the 4 signed network-order ints of a UUID.
        return (tag, self.take(count * {7: 1, 11: 4, 12: 8}[tag]))

    def root(self):
        if self.number("B") != 10:
            raise ValueError("not_a_compound")
        self.text()
        root = self.node(10, 0)
        if self.pos != len(self.raw):
            raise ValueError("trailing_nbt")
        return root


def read_dat(path):
    with reader(path) as stream:
        raw = stream.read(MAX_BYTES + 1)
    return Decoder(inflate(raw, 1)).root()


def digest(value):
    """Order-independent for compound keys. For inventory deduplication, not raw NBT."""
    def binary(blob):
        return {"bytes": hashlib.sha256(blob).hexdigest()}
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), default=binary)
    return hashlib.sha256(data.encode("ascii")).hexdigest()
