import ast
import inspect
import os
import pathlib
import shutil
import subprocess
import sys

import islapy
import pytest
import z3

PC = "0x0000000000001000"
ADDI = bytes.fromhex("13853500")  # addi a0, a1, 3
BEQ = bytes.fromhex("6304b500")  # beq a0, a1, 8
JAL = bytes.fromhex("6f008000")  # jal x0, 8
LD = bytes.fromhex("03b58500")  # ld a0, 8(a1)
C_ADDI = bytes.fromhex("0505")  # c.addi a0, 1
KILLS = ["trap", "mmio_read", "mmio_write"]


@pytest.fixture(scope="module")
def rv64():
    return islapy.riscv64()


def test_addi(rv64):
    traces, errors = rv64.footprint(ADDI, simplify=True)
    assert errors == []
    [trace] = traces
    assert trace.startswith("(trace")
    assert "(read-reg |x11|" in trace
    assert "(write-reg |x10|" in trace


def test_branch_has_two_paths(rv64):
    traces, errors = rv64.footprint(BEQ, simplify=True)
    assert errors == []
    assert len(traces) == 2


def test_tree_is_one_trace(rv64):
    traces, _ = rv64.footprint(BEQ, simplify=True, tree=True, executable=True)
    assert len(traces) == 1


def test_reset_pc(rv64):
    [trace], _ = rv64.footprint(JAL, reset={"PC": PC}, simplify=True)
    assert "#x0000000000001008" in trace


def test_two_byte_opcode(rv64):
    traces, errors = rv64.footprint(C_ADDI, simplify=True)
    assert errors == [] and len(traces) == 1


def test_errors_are_returned(rv64):
    """isla-lean's flags on a load: trap and MMIO paths stop, misaligned ones fail."""
    traces, errors = rv64.footprint(
        LD,
        reset={"PC": PC},
        kill_at=KILLS,
        simplify=True,
        tree=True,
        executable=True,
        timeout=60,
    )
    assert len(traces) == 1
    first_lines = {e.splitlines()[0] for e in errors}  # then a backtrace, as on the CLI
    assert "error: Execution stopped at trap" in first_lines
    assert "error: Symbolic (bit)vector length in zeros" in first_lines


def test_bad_arguments(rv64):
    with pytest.raises(ValueError, match="register nope does not exist"):
        rv64.footprint(ADDI, reset={"nope": "0x1"})
    with pytest.raises(ValueError, match="no function nope"):
        rv64.footprint(ADDI, function="nope")
    with pytest.raises(ValueError, match="empty opcode"):
        rv64.footprint(b"")
    with pytest.raises(ValueError, match="longer than 8 bytes"):
        rv64.footprint(bytes(9))


def test_registers(rv64):
    registers = rv64.registers()
    assert registers["PC"] == "bits(64)"
    assert registers["x10"] == "bits(64)"
    assert registers["mstatus"] == "Mstatus"


def test_rv32():
    rv32 = islapy.riscv32()
    assert rv32.registers()["x10"] == "bits(32)"
    [trace], errors = rv32.footprint(ADDI, reset={"PC": "0x00001000"}, simplify=True)
    assert errors == [] and "(write-reg |x10|" in trace


def test_load_from_files(tmp_path):
    import lzma

    models = pathlib.Path(islapy.__file__).parent / "models"
    ir = tmp_path / "rv32d.ir"
    ir.write_bytes(lzma.decompress((models / "rv32d.ir.xz").read_bytes()))
    arch = islapy.Arch.load(ir, models / "riscv32.toml")
    assert arch.registers()["PC"] == "bits(32)"
    with pytest.raises(OSError):
        islapy.Arch.load(tmp_path / "missing.ir", models / "riscv32.toml")
    with pytest.raises(ValueError, match="IR parse error"):
        islapy.Arch.parse("not sail ir", "")


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="reads /proc/self/maps"
)
def test_one_libz3_shared_with_z3py(rv64):
    rv64.footprint(ADDI)
    maps = pathlib.Path("/proc/self/maps").read_text().splitlines()
    inodes = {line.split()[4] for line in maps if "libz3" in line}
    assert len(inodes) == 1
    assert islapy.z3_version() == z3.get_full_version()
    x = z3.BitVec("x", 64)
    assert z3.Solver().check(x + 1 == 0) == z3.sat


def _normalize(text: str) -> list[str]:
    # Isla prints struct fields and per-task resets in HashMap order, which
    # differs between runs of the CLI itself.
    return sorted(line for line in text.splitlines() if "(_ struct" not in line)


@pytest.mark.skipif(
    shutil.which("isla-footprint") is None, reason="needs isla-footprint"
)
@pytest.mark.parametrize("opcode", [ADDI, BEQ, JAL])
def test_matches_cli(rv64, tmp_path, opcode):
    import lzma

    models = pathlib.Path(islapy.__file__).parent / "models"
    ir = tmp_path / "rv64d.ir"
    ir.write_bytes(lzma.decompress((models / "rv64d.ir.xz").read_bytes()))
    cli = subprocess.run(
        ["isla-footprint", "-A", ir, "-C", models / "riscv64.toml", "-i", opcode.hex(), "-x", "-s", "-t",
         "--executable", "-T", "1", "-R", f"PC={PC}", *(a for k in KILLS for a in ("-k", k))],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    traces, _ = rv64.footprint(
        opcode,
        reset={"PC": PC},
        kill_at=KILLS,
        simplify=True,
        tree=True,
        executable=True,
    )
    assert _normalize("".join(traces)) == _normalize(cli.stdout)


def test_stub_matches_extension():
    """The hand-written stub and the extension agree on every parameter name and default."""
    stub = pathlib.Path(islapy.__file__).with_name("_islapy.pyi")
    tree = ast.parse(stub.read_text())
    [cls] = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Arch"]
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    for name, method in methods.items():
        stub_args = method.args
        stub_names = [
            a.arg for a in stub_args.posonlyargs + stub_args.args + stub_args.kwonlyargs
        ]
        stub_names = [n for n in stub_names if n != "self"]
        runtime = inspect.signature(getattr(islapy.Arch, name)).parameters
        assert stub_names == [n for n in runtime if n != "self"], name
        stub_defaults = dict(
            zip(
                [a.arg for a in stub_args.kwonlyargs],
                stub_args.kw_defaults,
                strict=True,
            )
        )
        for param, default in stub_defaults.items():
            if default is not None and not (
                isinstance(default, ast.Constant) and default.value is Ellipsis
            ):
                assert ast.literal_eval(default) == runtime[param].default, (
                    name,
                    param,
                )


def test_py_typed():
    assert os.path.exists(pathlib.Path(islapy.__file__).parent / "py.typed")


def test_docstring_example():
    import doctest

    assert doctest.testmod(islapy).failed == 0
    assert doctest.testmod(islapy.sexp).failed == 0


def _tokens(form):
    if isinstance(form, str):
        yield form
    else:
        yield "("
        for x in form:
            yield from _tokens(x)
        yield ")"


@pytest.mark.parametrize(
    "opcode, kwargs",
    [
        (ADDI, {"simplify": True}),
        (ADDI, {}),  # unsimplified: define-enum, structs, strings
        (BEQ, {"simplify": True, "tree": True, "executable": True}),
        (LD, {"reset": {"PC": PC}, "kill_at": KILLS, "tree": True, "simplify": True}),
    ],
)
def test_parse_traces(rv64, opcode, kwargs):
    import re

    traces, _ = rv64.footprint(opcode, **kwargs)
    for text in traces:
        forms = islapy.parse(text)
        assert len(forms) == 1 and forms[0][0] == "trace"
        code = re.sub(r";[^\n)]*", "", text)  # location comments
        raw = re.findall(r'"[^"]*"|\|[^|]*\||[()]|[^\s()";|]+', code)
        assert list(_tokens(forms[0])) == raw


def test_parse_atoms_and_errors():
    assert islapy.parse('|a b| "x;y" #b01 ; comment\n()') == (
        "|a b|",
        '"x;y"',
        "#b01",
        (),
    )
    with pytest.raises(ValueError, match="unbalanced"):
        islapy.parse("(a")
    with pytest.raises(ValueError, match="unbalanced"):
        islapy.parse("a)")
    with pytest.raises(ValueError, match="unexpected"):
        islapy.parse('"open')


MISA = {"misa": "{ bits = 0x000000000034112f }"}


def test_execute_function_decodes_and_executes(rv64):
    """isla-execute-function: decode returns a Value that execute takes back."""
    paths, errors = rv64.execute_function("ext_decode", ["0x00358513"], reset=MISA)
    assert errors == []
    kinds = {str(v).split()[0] for v, _ in paths} - {"(_"}  # some paths are poison
    assert kinds == {"(|ITYPE|"}
    insn = next(v for v, _ in paths if str(v).startswith("(|ITYPE|"))
    assert isinstance(insn, islapy.Value) and repr(insn).startswith("Value((|ITYPE|")
    results, _ = rv64.execute_function(
        "execute", [insn], reset={"PC": PC}, kill_at=KILLS, simplify=True
    )
    assert {str(v) for v, _ in results} == {"(|Retire_Success| (_ unit))"}
    assert all("(write-reg |x10|" in trace for _, trace in results)


def test_execute_function_shows_what_footprint_hides(rv64):
    """execute returns ExecuteAs for c.addi; isla_footprint drops it, so c.addi looks like a no-op."""
    [(insn, _)], _ = rv64.execute_function(
        "ext_decode_compressed", ["0x0505"], reset=MISA
    )
    assert str(insn).startswith("(|C_ADDI|")
    results, _ = rv64.execute_function("execute", [insn], reset={"PC": PC})
    assert all(str(v).startswith("(|ExecuteAs| (|ITYPE|") for v, _ in results)
    [trace], _ = rv64.footprint(C_ADDI, simplify=True)
    assert "write-reg |x10|" not in trace


def test_execute_function_bad_arguments(rv64):
    with pytest.raises(ValueError, match="takes 1 arguments, not 2"):
        rv64.execute_function("ext_decode", ["0x0", "0x0"])
    with pytest.raises(ValueError, match="bad argument"):
        rv64.execute_function("ext_decode", ["0x00"])  # 8 bits, not 32
    with pytest.raises(ValueError, match="no function nope"):
        rv64.execute_function("nope", [])


def test_pmp_entries_are_configured(rv64):
    """The bundled config zeroes the PMP entries, so memory traces carry no free bytes."""
    traces, _ = rv64.footprint(LD, reset={"PC": PC}, kill_at=KILLS, simplify=True)
    for trace in traces:
        declared = [e for e in islapy.parse(trace)[0] if e[0] == "declare-const"]
        assert len(declared) == 2  # the base register and the loaded value
