from collections.abc import Mapping, Sequence
from os import PathLike

ISLA_VERSION: str

class Arch:
    """A parsed and initialized Sail model. Never freed: load each one once."""

    @staticmethod
    def parse(ir: str, config: str) -> Arch:
        """Parse Sail IR text and an Isla TOML configuration, then initialize the model."""

    @staticmethod
    def load(ir: str | PathLike[str], config: str | PathLike[str]) -> Arch:
        """`Arch.parse` on the contents of an `.ir` file and a `.toml` file (`-A`, `-C`)."""

    def registers(self) -> dict[str, str]:
        """Register names (z-decoded) and their Sail types."""

    def footprint(
        self,
        opcode: bytes,
        *,
        little_endian: bool = True,
        reset: Mapping[str, str] = ...,
        kill_at: Sequence[str] = ...,
        stop_at: Sequence[str] = ...,
        simplify: bool = False,
        simplify_registers: bool = False,
        hide: bool = False,
        tree: bool = False,
        executable: bool = False,
        eval_carefully: bool = False,
        zero_memory: bool = False,
        function: str = "isla_footprint",
        threads: int = 1,
        timeout: int | None = None,
    ) -> tuple[list[str], list[str]]:
        """`isla-footprint -x -i <opcode>`: the traces and the errors of every path.

        Each keyword is the isla-footprint flag of the same name, with its
        default. `reset` is `-R` (`{"PC": "0x1000"}`), `kill_at` is `-k`,
        `function` is `-f`. Errors are returned rather than raised, as with
        `-c`, and read like the CLI's stderr (`error: Execution stopped at trap`).
        Without `tree` there is one trace per path; with `tree`, one tree.
        """

def z3_version() -> str:
    """The z3 version Isla is running on (z3-solver's libz3)."""
