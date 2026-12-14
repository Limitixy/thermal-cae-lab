"""Read / write the nTop 6.1.2 ``.ntop`` chunk container.

Measured layout (nTop 6.1.2, files built by the GUI):

  file   := header(344) chunk*
  header := magic(8) + 16 zero bytes
            + N * (name[16] + u64 end_offset)   # end offset relative to 344
            + zero fill to 344 bytes
  chunk  := magic(8) + name(16) + name2(16) + u64 payload_len(8)
            + 80 zero bytes + payload

Some payloads are containers themselves (``ntopfn/main`` holds ``json/fn`` and
``obj_container/leaves``); those may prepend a small opaque prolog before their
first ``MAGIC`` marker (``obj_container/leaves`` and ``obj_container/cache``
start with 8 bytes).  Everything is re-serialised from the parsed tree, so a
payload may grow or shrink: chunk lengths and the header directory are
recomputed.

Round-tripping an unmodified notebook reproduces the original bytes exactly,
which ``tools/check_ntopio.py`` asserts.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

MAGIC = b'MAGIC'
CHUNK_HDR = 128          # magic + name + name2 + len + 80 byte fill
HEADER_LEN = 344         # legacy file header (magic + dir + fill), header_len() computes the real one
DIR_OFF = 0x18
DIR_REC = 24             # name[16] + u64
ZERO_FILL = b'\x00' * 80
DIR_COUNT_OFF = 8        # u64: number of directory entries (0 in files written by the GUI)


def header_len(sig: bytes) -> int:
    """Real header size of a notebook, from its first bytes.

    GUI-written notebooks carry ``count == 0`` and always list 10 directory
    entries; ``ntopcl -s`` notebooks carry the true count (e.g. 7).  In both
    cases the header ends with an 80 byte zero fill after the directory.
    """
    if sig[:5] != MAGIC:
        raise ValueError('not an nTop notebook')
    (count,) = struct.unpack_from('<Q', sig, DIR_COUNT_OFF)
    return DIR_OFF + (count or 10) * DIR_REC + len(ZERO_FILL)


class Chunk:
    __slots__ = ('magic', 'name', 'name2', 'payload')

    def __init__(self, magic: bytes, name: str, name2: str, payload: bytes):
        self.magic = magic
        self.name = name
        self.name2 = name2
        self.payload = payload

    def to_bytes(self) -> bytes:
        return (self.magic + self.name.encode().ljust(16, b'\x00')
                + self.name2.encode().ljust(16, b'\x00')
                + struct.pack('<Q', len(self.payload)) + ZERO_FILL + self.payload)

    def __repr__(self) -> str:
        return f'Chunk({self.name}/{self.name2}, {len(self.payload)}B)'


def parse_chunks(blob: bytes) -> tuple[bytes, list[Chunk]]:
    """Split ``blob`` into (opaque prolog, chunks)."""
    idx = blob.find(MAGIC)
    if idx < 0:
        raise ValueError('no MAGIC chunk marker found')
    prolog, rest = blob[:idx], blob[idx:]
    chunks: list[Chunk] = []
    off = 0
    while off < len(rest):
        if rest[off:off + 5] != MAGIC:
            raise ValueError(f'trailing garbage at {off}: {rest[off:off + 16]!r}')
        name = rest[off + 8:off + 24].split(b'\x00')[0].decode('latin-1')
        name2 = rest[off + 24:off + 40].split(b'\x00')[0].decode('latin-1')
        (ln,) = struct.unpack_from('<Q', rest, off + 40)
        payload = rest[off + CHUNK_HDR:off + CHUNK_HDR + ln]
        if len(payload) != ln:
            raise ValueError(f'truncated chunk {name}/{name2} at {off}')
        chunks.append(Chunk(rest[off:off + 8], name, name2, payload))
        off += CHUNK_HDR + ln
    return prolog, chunks


def build_payload(prolog: bytes, chunks: list[Chunk]) -> bytes:
    return prolog + b''.join(c.to_bytes() for c in chunks)


def find(chunks: list[Chunk], name: str, name2: str = '') -> Chunk:
    for c in chunks:
        if c.name2 == name2 and c.name == name:
            return c
    raise KeyError(f'chunk {name}/{name2} not found')


class Notebook:
    """One ``.ntop`` file: file header + top level chunks."""

    def __init__(self, header: bytes, chunks: list[Chunk], count_field: int = 0):
        self.header = header
        self.chunks = chunks
        self.count_field = count_field

    # ---------------------------------------------------------------- io
    @classmethod
    def load(cls, path: str | Path) -> 'Notebook':
        raw = Path(path).read_bytes()
        if len(raw) < DIR_OFF + DIR_REC or raw[:5] != MAGIC:
            raise ValueError(f'{path}: not an nTop notebook')
        (count,) = struct.unpack_from('<Q', raw, DIR_COUNT_OFF)
        hlen = header_len(raw[:DIR_OFF + DIR_REC])
        return cls(bytearray(raw[:hlen]), parse_chunks(raw[hlen:])[1], count_field=count)

    def to_bytes(self) -> bytes:
        n_dir = self.count_field or 10
        if n_dir < len(self.chunks):
            raise ValueError(f'header lists {n_dir} chunks but file has {len(self.chunks)}')
        head_len = DIR_OFF + n_dir * DIR_REC + len(ZERO_FILL)
        head = bytearray(self.header[:DIR_OFF])
        if len(head) != DIR_OFF:
            raise ValueError(f'unexpected header prefix {len(head)}')
        off = 0
        for c in self.chunks:
            off += CHUNK_HDR + len(c.payload)
            head += c.name2.encode().ljust(16, b'\x00') + struct.pack('<Q', off)
        head += self.header[DIR_OFF + n_dir * DIR_REC:head_len]   # keep the zero fill verbatim
        if len(head) != head_len:
            head += b'\x00' * (head_len - len(head))
        return bytes(head) + build_payload(b'', self.chunks)

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(self.to_bytes())

    def copy(self) -> 'Notebook':
        return Notebook(bytearray(self.header),
                        [Chunk(c.magic, c.name, c.name2, c.payload) for c in self.chunks],
                        count_field=self.count_field)

    # ------------------------------------------------------------ access
    def chunk(self, name: str, name2: str = '') -> Chunk:
        if name2:
            return find(self.chunks, name, name2)
        return find_by_name(self.chunks, name)

    def json_chunk(self, name: str, name2: str):
        return json.loads(self.chunk(name, name2).payload.decode())

    # workbook sub-documents -------------------------------------------
    def main(self) -> 'Container':
        return Container.parse(self.chunk('ntopfn', 'main').payload,
                               name='ntopfn/main')

    def set_main(self, container: 'Container') -> None:
        self.chunk('ntopfn', 'main').payload = container.to_bytes()

    def fn(self) -> dict:
        return self.main().json('json', 'fn')

    def set_fn(self, obj: dict) -> None:
        main = self.main()
        main.set_json('json', 'fn', obj)
        self.set_main(main)

    def literals(self) -> list:
        main = self.main()
        leaves = main.container('obj_container', 'leaves')
        return leaves.json('json', 'index')

    def set_literals(self, entries: list) -> None:
        main = self.main()
        leaves = main.container('obj_container', 'leaves')
        leaves.set_json('json', 'index', entries)
        main.set_chunk('obj_container', 'leaves', leaves.to_bytes())
        self.set_main(main)


class Container:
    """A payload that is itself a chunk container (optionally with a prolog)."""

    def __init__(self, prolog: bytes, chunks: list[Chunk], name: str = ''):
        self.prolog = prolog
        self.chunks = chunks
        self.name = name

    @classmethod
    def parse(cls, payload: bytes, name: str = '') -> 'Container':
        prolog, chunks = parse_chunks(payload)
        return cls(prolog, chunks, name)

    def to_bytes(self) -> bytes:
        return build_payload(self.prolog, self.chunks)

    def chunk(self, name: str, name2: str = '') -> Chunk:
        if name2:
            return find(self.chunks, name, name2)
        return find_by_name(self.chunks, name)

    def json(self, name: str, name2: str):
        return json.loads(self.chunk(name, name2).payload.decode())

    def set_json(self, name: str, name2: str, obj) -> None:
        self.chunk(name, name2).payload = json.dumps(
            obj, separators=(',', ':'), ensure_ascii=True).encode()

    def set_chunk(self, name: str, name2: str, payload: bytes) -> None:
        self.chunk(name, name2).payload = payload

    def container(self, name: str, name2: str) -> 'Container':
        return Container.parse(self.chunk(name, name2).payload,
                               name=f'{name}/{name2}')

    def set_container(self, name: str, name2: str, sub: 'Container') -> None:
        self.chunk(name, name2).payload = sub.to_bytes()

    def __repr__(self) -> str:
        return f'Container({self.name or "?"}, {len(self.chunks)} chunks)'


def find_by_name(chunks: list[Chunk], name: str) -> Chunk:
    for c in chunks:
        if c.name == name:
            return c
    raise KeyError(f'chunk name {name!r} not found')


def find_by_name2(chunks: list[Chunk], name2: str) -> Chunk:
    for c in chunks:
        if c.name2 == name2:
            return c
    raise KeyError(f'chunk name2 {name2!r} not found')


def set_output(src: str | Path, dst: str | Path, node_id: int) -> None:
    """Copy ``src`` to ``dst`` declaring ``node_id`` as the notebook output.

    ``ntopcl`` evaluates exactly the chain that feeds the declared output, so
    one notebook is copied per exported block.
    """
    nb = Notebook.load(src)
    fn = nb.fn()
    fn['output'] = int(node_id)
    nb.set_fn(fn)
    nb.save(dst)
