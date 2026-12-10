# Working on islapy

PyO3 bindings to isla-lib (pinned by git rev in `Cargo.toml`). Import name
`islapy`, PyPI name `kdrag-isla`. Same shape as cbmcpy / `kdrag-cbmc`.

## Principles

- Thin. `Arch.footprint` is `isla-footprint` minus the process: the same flags
  under the same names and defaults, and the same trace text out. Add a flag
  by porting the lines from Isla's `src/footprint.rs` / `src/opts.rs`, not by
  inventing an option.
- Traces are returned as Isla's text. `Event`, `smtlib::Exp` and `Val` do not
  derive serde, so structured objects would mean hand-written mirror types.
  `islapy.parse` (`sexp.py`) reads the syntax into nested tuples. Their
  meaning (z3 terms, state) belongs to the consumer (knuckledragger), not here.
- Isla's location comments (`; file 1:2 - 3:4`) can sit before closing
  parens on the same line, so a comment ends at `)` as well as at a newline.
- Derive rather than write by hand: register names and types come from the
  model (`Arch.registers`).
- No z3 code here. Isla uses z3 internally, and consumers build their own z3py
  terms from the text.

## Reading the bindings

`src/lib.rs` is about 400 lines:

- `Arch` holds a leaked `&'static Initialized`. isla-lib's `Initialized<'ir>`
  borrows the IR text and definitions, and a pyclass cannot have a lifetime,
  so a model is never freed. `islapy.riscv64()` and `riscv32()` are
  `functools.cache`d for that reason.
- `Arch.parse` is `opts::parse_with_arch` plus `initialize_architecture`, minus
  the options that rewrite the IR (`-L`, `--abstract`, `--probe`, ...).
- `Arch.footprint` follows `isla_main` in `src/footprint.rs` on its `-x` path,
  with `-R` resets passed per task (`TaskState::with_reset_registers`). Errors
  are formatted as the CLI prints them, without colour.
- `Arch.execute_function` follows `src/execute-function.rs`: arguments go
  into the frame's variables, `executor::reset_registers` runs, and
  `trace_value_collector` keeps each path's return value. `Value` wraps a
  `Val` with the model, so results print and can be passed back.
- Both release the GIL; Isla's executor threads (`threads=`) run meanwhile.

## z3

`build.rs` satisfies z3-sys's `#[link(name = "z3")]` with an empty stub: a
linker script on Linux, and an empty dylib dropped by `-dead_strip_dylibs` on
macOS. The extension therefore has no libz3 `NEEDED` entry, and its `Z3_*`
symbols are undefined. `islapy/__init__.py` imports z3, finds the libz3 that
z3py loaded in `z3/lib`, and promotes it to `RTLD_GLOBAL` before importing the
extension. The result is one libz3 per process, and no pin on the z3-solver
version (its SONAME is `libz3.so.<major>.<minor>`). The same wheel passes the
tests with z3-solver 5.5 and 4.16. Never call `smt::finalize_solver`
(`Z3_finalize_memory`), because z3py shares the library.

## Build and test

Cap memory, as with every Isla or z3 run.

```bash
# fast loop: compile only
systemd-run --user --scope -q -p MemoryMax=8G cargo build --release
# the real install path, as CI does it (add --reinstall-package kdrag-isla after Rust edits)
uv sync --no-editable && uv run --no-sync pytest -q
cargo fmt --check && cargo clippy --release -- -D warnings
uvx ruff check && uvx ruff format --check && uvx ty check --python .venv
```

`tests/test_islapy.py::test_matches_cli` compares against `isla-footprint`
when it is on PATH. It must be a build of the same Isla rev.
`test_stub_matches_extension` checks the hand-written `_islapy.pyi` against
the runtime signatures. Update the stub with every signature change.

## Gotchas

- **Snapshot and Isla rev are pinned together.** The IR format follows
  Sail/Isla. Bump `rev` in `Cargo.toml` and the snapshot in
  `python/islapy/models/` together, then rerun the tests.
- **Isla requires a `[[toolchain]]`** whose tools are on PATH, even though
  nothing is assembled. The bundled configs use `true`. A user-supplied config
  needs the same stub.
- **HashMap order.** Isla prints struct fields (e.g. `pma_regions`) and
  per-task resets in HashMap order. That order differs between CLI runs too,
  so compare traces modulo it.
- **The RISC-V footprint function ignores `execute`'s result.** `ExecuteAs`
  (every compressed instruction) and `Illegal_Instruction` come back as
  traces with no effects. Decode with `execute_function` to tell them apart.
  Functions run directly skip `init_model`, so pass its `misa` in `reset`.
- **PMP entries are zeroed in the bundled configs.** Without defaults the 64
  `pmpcfg_n` entries are symbolic, and every memory trace declares 512 free
  bytes.
- isla-lib prints `No primop ...` to stderr while initializing RISC-V models.
  It is harmless, and the CLI prints it too.
- Loads and stores take about 2 s each in rv64d: Isla explores PMA, MMIO,
  misaligned and trap paths. `kill_at=["trap", "mmio_read", "mmio_write"]` is
  isla-lean's cut.
- `ISLA_VERSION` is isla-lib's `git describe`, which falls back to `v0.2.0`
  in a cargo git checkout. The rev in `Cargo.toml` is the real version.
