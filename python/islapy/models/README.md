# Bundled models

| file | source | sha256 of the decompressed `.ir` |
|---|---|---|
| `rv64d.ir.xz` | `rv64d.ir` from [isla-snapshots](https://github.com/rems-project/isla-snapshots) at `d8b31014643035a3b11071e56ef30001de3f52ab` | `de8bee837b6a3b8810938d18f99091a9042e8e909d05b7bdf0cc0a1362b484cb` |
| `rv32d.ir.xz` | `rv32d.ir`, same commit | `a10cf5f05cc563e1f45f4048a9ea0451ef0c1843ad7621bcad11084c9f17ccd6` |

Both IR files are compiled from the
[Sail RISC-V model](https://github.com/riscv/sail-riscv) (isla-snapshots
names a branch, `bacam/sail-riscv` `202606-isla`). They are under the BSD
two-clause licence in `LICENSE-sail-riscv`. They were compressed with `xz -9e`.

The IR format follows Sail and Isla, so the snapshot commit is pinned together
with the `isla-lib` revision in `Cargo.toml`. Change both at once and rerun the
tests.

`riscv64.toml` and `riscv32.toml` are Isla's `configs/riscv{64,32}.toml`,
adjusted for this snapshot. Their `[[toolchain]]` entry is a stub, because the
bindings never assemble anything. `riscv64.toml` drops the
`__isla_always_aligned` default, because this snapshot has no such register
and Isla only warned about it.
