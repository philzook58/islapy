"""islapy: thin PyO3 bindings to Isla, the symbolic executor for Sail ISA models.

>>> import islapy
>>> rv64 = islapy.riscv64()
>>> traces, errors = rv64.footprint(bytes.fromhex("13853500"), simplify=True)  # addi a0, a1, 3
>>> len(traces), errors
(1, [])
"""

import ctypes
import functools
import importlib.resources
import lzma
import os

import z3  # noqa: F401  (loads libz3)


def _share_libz3() -> None:
    """Make the libz3 z3py loaded global, so the extension's Z3_* symbols resolve to it.

    The extension is linked without libz3 (build.rs). z3py loads
    ``z3/lib/libz3.so.<major>.<minor>`` (else ``libz3.so``, ``libz3.dylib``)
    and keeps no handle, so find that file and promote it to ``RTLD_GLOBAL``.
    """
    lib = importlib.resources.files("z3") / "lib"
    names = sorted(
        (p.name for p in lib.iterdir() if p.name.startswith("libz3.")),
        key=len,
        reverse=True,
    )
    for mode in (os.RTLD_NOLOAD | os.RTLD_GLOBAL, os.RTLD_GLOBAL):
        for name in names:
            try:
                ctypes.CDLL(str(lib / name), mode=mode)
                return
            except OSError:
                pass
    raise ImportError(f"islapy: no libz3 in {lib}")


_share_libz3()

from ._islapy import ISLA_VERSION, Arch, Value, z3_version
from .sexp import SExp, parse

__all__ = [
    "ISLA_VERSION",
    "Arch",
    "SExp",
    "Value",
    "parse",
    "riscv32",
    "riscv64",
    "z3_version",
]


def _bundled(ir: str, config: str) -> Arch:
    models = importlib.resources.files(__package__) / "models"
    text = lzma.decompress((models / ir).read_bytes()).decode()
    return Arch.parse(text, (models / config).read_text())


@functools.cache
def riscv64() -> Arch:
    """The bundled Sail RISC-V RV64 model (``rv64d.ir``), loaded once."""
    return _bundled("rv64d.ir.xz", "riscv64.toml")


@functools.cache
def riscv32() -> Arch:
    """The bundled Sail RISC-V RV32 model (``rv32d.ir``), loaded once."""
    return _bundled("rv32d.ir.xz", "riscv32.toml")
