# islapy

Thin Python bindings to [Isla](https://github.com/rems-project/isla), the
symbolic executor for [Sail](https://github.com/rems-project/sail)
instruction-set models. Import name `islapy`, PyPI name `kdrag-isla`.

`isla-footprint` re-parses the model on every call: 0.7 s for RV64, against
about 30 ms to execute an ALU instruction. islapy keeps the model loaded and
runs the same loop in-process:

```python
import islapy

rv64 = islapy.riscv64()  # bundled Sail RISC-V model, loaded once (~0.8 s)
traces, errors = rv64.footprint(
    bytes.fromhex("13853500"),  # addi a0, a1, 3, little-endian as with `-x`
    reset={"PC": "0x0000000000001000"},
    simplify=True,
)
print(traces[0])  # (trace (read-reg |x11| nil v1) ... (write-reg |x10| nil ...))
```

`footprint` takes isla-footprint's flags as keywords with the same defaults
(`reset` is `-R`, `kill_at` is `-k`, `tree` is `-t`, and so on). It returns
the same trace text, and the error messages the CLI prints to stderr. The
trace syntax is Isla's (see `isla-lib/src/simplify.rs`, or the
[isla-lang](https://github.com/rems-project/isla-lang) grammar).

`islapy.parse` reads that text into nested tuples, with atoms kept as
written. It parses a 120 KB load trace in about 10 ms:

```python
[(head, *events)] = islapy.parse(traces[0])  # head == "trace"
[e for e in events if e[0] == "write-reg"]  # [("write-reg", "|x10|", "nil", "v376")]
```

What the events mean (z3 terms, state updates) is left to the consumer.

`execute_function` is `isla-execute-function`: it runs any Sail function and
returns each path's result with its trace. A result is an `islapy.Value`,
which can be passed back as an argument:

```python
misa = {"misa": "{ bits = 0x000000000034112f }"}
paths, _ = rv64.execute_function("ext_decode_compressed", ["0x0505"], reset=misa)
insn = paths[0][0]  # (|C_ADDI| ...)
results, _ = rv64.execute_function("execute", [insn], reset={"PC": "0x1000"})
# (|ExecuteAs| (|ITYPE| ...)): the RISC-V footprint function drops this result,
# so footprint alone shows c.addi (and illegal opcodes) as no-ops.
```

Other models load from files:

```python
arm = islapy.Arch.load("armv8p5.ir", "armv8p5.toml")
arm.registers()  # {"PSTATE": "ProcState", "_PC": "bits(64)", ...}
```

## Models

The RV32 and RV64 Sail RISC-V snapshots are bundled, xz-compressed (about
1.1 MB each). See `python/islapy/models/README.md` for provenance. A Sail
model must match the Isla revision; this one is pinned in `Cargo.toml`. For
AArch64, use `armv8p5.ir` from
[isla-snapshots](https://github.com/rems-project/isla-snapshots) at the commit
named there, with Isla's `configs/armv8p5.toml`. Its `[[toolchain]]` must name
tools that exist; copy the stub from `riscv64.toml`.

## z3

Isla calls z3 through its C API. The extension is linked without libz3 (see
`build.rs`). `import islapy` loads the libz3 that z3-solver ships, with
`RTLD_GLOBAL`. Isla and z3py share that one library, and any z3-solver version
with the same C API works.

## Install

```bash
pip install kdrag-isla
```

Wheels are built for Linux x86_64/aarch64 and macOS arm64, Python 3.12 and
later (abi3).
