//! Thin PyO3 bindings to isla-lib: load a Sail model once, then run the
//! `isla-footprint` loop per opcode.
//!
//! `footprint` follows `src/footprint.rs` in Isla (the binary, not isla-lib)
//! for its hex-opcode path: same flags, same defaults, same trace text. The
//! options for ELF input, partial opcodes, page tables and `--dependency` are
//! not bound.
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use crossbeam::queue::SegQueue;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use isla_lib::bitvector::{b129::B129, BV};
use isla_lib::config::ISAConfig;
use isla_lib::error::IslaError;
use isla_lib::executor::{self, LocalFrame, StopAction, StopConditions, TaskId, TaskState};
use isla_lib::init::{initialize_architecture, Initialized};
use isla_lib::ir::*;
use isla_lib::ir_lexer::new_ir_lexer;
use isla_lib::memory::Memory;
use isla_lib::primop_util::symbolic_from_typedefs;
use isla_lib::simplify::{self, EventTree, WriteOpts};
use isla_lib::smt::{self, Event, Solver};
use isla_lib::source_loc::SourceLoc;
use isla_lib::{ir_parser, value_parser, zencode};

/// The bitvector width isla-footprint uses.
type B = B129;

/// A parsed and initialized Sail model.
///
/// isla-lib's `Initialized<'ir>` borrows the IR text and definitions, so they
/// are leaked to get the `'static` lifetime a Python class needs. A model is
/// never freed: load each one once per process.
#[pyclass(frozen, module = "islapy")]
struct Arch {
    iarch: &'static Initialized<'static, B>,
}

fn leak<T>(x: T) -> &'static mut T {
    Box::leak(Box::new(x))
}

fn value_error(e: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(e.to_string())
}

/// `ty` in Sail syntax, for `Arch.registers`.
fn sail_type(ty: &Ty<Name>, symtab: &Symtab) -> String {
    let name = |n: &Name| zencode::decode(symtab.to_str(*n));
    match ty {
        Ty::I64 | Ty::I128 => "int".into(),
        Ty::AnyBits => "bits".into(),
        Ty::Bits(n) => format!("bits({})", n),
        Ty::Unit => "unit".into(),
        Ty::Bool => "bool".into(),
        Ty::Bit => "bit".into(),
        Ty::String => "string".into(),
        Ty::Real => "real".into(),
        Ty::Enum(n) | Ty::Struct(n) | Ty::Union(n) => name(n),
        Ty::Vector(t) => format!("vector({})", sail_type(t, symtab)),
        Ty::FixedVector(n, t) => format!("vector({}, {})", n, sail_type(t, symtab)),
        Ty::List(t) => format!("list({})", sail_type(t, symtab)),
        Ty::Ref(t) => format!("register({})", sail_type(t, symtab)),
        Ty::Float(fp) => format!("{:?}", fp),
        Ty::RoundingMode => "rounding_mode".into(),
    }
}

/// isla-footprint's `opcode_bytes`.
fn opcode_bytes(opcode: &[u8], little_endian: bool) -> PyResult<B> {
    match opcode.len() {
        0 => Err(value_error("empty opcode")),
        2 => {
            let b: [u8; 2] = opcode.try_into().unwrap();
            Ok(B::from_u16(if little_endian { u16::from_le_bytes(b) } else { u16::from_be_bytes(b) }))
        }
        4 => {
            let b: [u8; 4] = opcode.try_into().unwrap();
            Ok(B::from_u32(if little_endian { u32::from_le_bytes(b) } else { u32::from_be_bytes(b) }))
        }
        n if n > 8 => Err(value_error("opcodes longer than 8 bytes are not supported")),
        _ => Ok(B::from_bytes(opcode)),
    }
}

/// isla-footprint's `reset_from_string` (the `-R` option).
fn parse_reset(register: &str, value: &str, shared_state: &SharedState<'static, B>) -> PyResult<(Loc<Name>, Reset<B>)> {
    let arg = format!("{} = {}", register, value);
    let (loc, value) = value_parser::UAssignParser::new()
        .parse::<B, _, _>(&shared_state.symtab, &shared_state.type_info, new_ir_lexer(&arg))
        .map_err(|_| value_error(format!("could not parse register assignment: {}", arg)))?;
    let loc = shared_state
        .symtab
        .get_loc(&loc)
        .ok_or_else(|| value_error(format!("register {} does not exist in this architecture", register)))?;
    let reset: Reset<B> = Arc::new(move |_, typedefs, solver| match &value {
        URVal::Init(value) => Ok(value.clone()),
        URVal::Uninit(ty) => symbolic_from_typedefs(ty, typedefs, solver, SourceLoc::command_line()),
    });
    Ok((loc, reset))
}

#[pymethods]
impl Arch {
    /// Parse Sail IR text and an Isla TOML configuration, then initialize the model.
    #[staticmethod]
    fn parse(py: Python<'_>, ir: String, config: String) -> PyResult<Self> {
        py.detach(move || {
            let ir: &'static str = leak(ir).as_str();
            let mut symtab = Symtab::new();
            let defs = ir_parser::IrParser::new()
                .parse(&mut symtab, new_ir_lexer(ir))
                .map_err(|e| value_error(format!("IR parse error: {}", e)))?;
            let arch = leak(defs);
            let type_info = IRTypeInfo::new(arch);
            let isa_config = leak(ISAConfig::<B>::parse(&config, None, &symtab, &type_info).map_err(value_error)?);
            let iarch = initialize_architecture(arch, symtab, type_info, isa_config, AssertionMode::Optimistic, true);
            Ok(Arch { iarch: leak(iarch) })
        })
    }

    /// `Arch.parse` on the contents of an `.ir` file and a `.toml` file (`-A`, `-C`).
    #[staticmethod]
    fn load(py: Python<'_>, ir: PathBuf, config: PathBuf) -> PyResult<Self> {
        let ir = std::fs::read_to_string(&ir)?;
        let config = std::fs::read_to_string(&config)?;
        Arch::parse(py, ir, config)
    }

    /// Register names (z-decoded) and their Sail types.
    fn registers(&self) -> HashMap<String, String> {
        let st = &self.iarch.shared_state;
        st.registers.iter().map(|(n, ty)| (zencode::decode(st.symtab.to_str(*n)), sail_type(ty, &st.symtab))).collect()
    }

    /// `isla-footprint -x -i <opcode>`: the traces and the errors of every path.
    ///
    /// Each keyword is the isla-footprint flag of the same name, with its
    /// default. `reset` is `-R` (`{"PC": "0x1000"}`), `kill_at` is `-k`,
    /// `function` is `-f`. Errors are returned rather than raised, as with
    /// `-c`, and read like the CLI's stderr (`error: Execution stopped at trap`).
    /// Without `tree` there is one trace per path; with `tree`, one tree.
    #[pyo3(signature = (
        opcode, *, little_endian=true, reset=HashMap::new(), kill_at=Vec::new(), stop_at=Vec::new(),
        simplify=false, simplify_registers=false, hide=false, tree=false, executable=false,
        eval_carefully=false, zero_memory=false, function="isla_footprint", threads=1, timeout=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn footprint(
        &self,
        py: Python<'_>,
        opcode: &[u8],
        little_endian: bool,
        reset: HashMap<String, String>,
        kill_at: Vec<String>,
        stop_at: Vec<String>,
        simplify: bool,
        simplify_registers: bool,
        hide: bool,
        tree: bool,
        executable: bool,
        eval_carefully: bool,
        zero_memory: bool,
        function: &str,
        threads: usize,
        timeout: Option<u64>,
    ) -> PyResult<(Vec<String>, Vec<String>)> {
        let iarch = self.iarch;
        let shared_state = &iarch.shared_state;
        let opcode = opcode_bytes(opcode, little_endian)?;
        let mut resets = HashMap::new();
        let mut sorted: Vec<_> = reset.into_iter().collect();
        sorted.sort();
        for (register, value) in sorted {
            let (loc, reset) = parse_reset(&register, &value, shared_state)?;
            resets.insert(loc, reset);
        }
        let function_id = shared_state
            .symtab
            .get(&zencode::encode(function))
            .ok_or_else(|| value_error(format!("no function {} in this architecture", function)))?;
        let stop_conditions = StopConditions::parse(kill_at, shared_state, StopAction::Kill)
            .union(&StopConditions::parse(stop_at, shared_state, StopAction::Abstract));

        py.detach(move || {
            let mut memory = Memory::new();
            if zero_memory {
                memory.add_zero_region(0x0..0xffff_ffff_ffff_ffff);
            }
            // Record register assumptions from defaults; resets record theirs when they run.
            let initial_checkpoint = {
                let solver_ctx = smt::Context::new(smt::Config::new());
                let mut solver = Solver::<B>::new(&solver_ctx);
                let mut regs: Vec<_> = iarch.regs.iter().collect();
                regs.sort_by_key(|(name, _)| *name);
                for (name, reg) in regs {
                    if let Some(value) = reg.read_last_if_initialized() {
                        solver.add_event(Event::AssumeReg(*name, vec![], value.clone()))
                    }
                }
                smt::checkpoint(&mut solver)
            };
            let (args, ret_ty, instrs) = shared_state.functions.get(&function_id).unwrap();
            let task_state = TaskState::new().with_reset_registers(resets);
            let mut task = LocalFrame::new(function_id, args, ret_ty, Some(&[Val::Bits(opcode)]), instrs)
                .add_lets(&iarch.lets)
                .add_regs(&iarch.regs)
                .set_memory(memory)
                .task_with_checkpoint(TaskId::fresh(), &task_state, initial_checkpoint);
            task.set_stop_conditions(&stop_conditions);

            let queue = Arc::new(SegQueue::new());
            executor::start_multi(
                threads,
                timeout,
                vec![task],
                shared_state,
                queue.clone(),
                &executor::trace_collector,
            );

            let write_opts = WriteOpts { define_enum: !simplify, hide_uninteresting: hide, ..WriteOpts::default() };
            let mut traces = Vec::new();
            let mut errors = Vec::new();
            let mut evtree: Option<EventTree<B>> = None;
            while let Some(result) = queue.pop() {
                match result {
                    Ok((_, mut events)) if tree => {
                        let events: Vec<Event<B>> = events.drain(..).rev().collect();
                        match evtree {
                            Some(ref mut evtree) => evtree.add_events(&events),
                            None => evtree = Some(EventTree::from_events(&events)),
                        }
                    }
                    Ok((_, mut events)) => {
                        if simplify {
                            simplify::hide_initialization(&mut events);
                            if simplify_registers {
                                simplify::remove_extra_register_fields(&mut events);
                                simplify::remove_repeated_register_reads(&mut events);
                                simplify::remove_unused_register_assumptions(&mut events);
                            }
                            simplify::remove_unused(&mut events);
                            simplify::propagate_forwards_used_once(&mut events);
                            simplify::commute_extract(&mut events);
                            if eval_carefully {
                                simplify::eval_carefully(&mut events);
                            } else {
                                simplify::eval(&mut events);
                            }
                        }
                        let events: Vec<Event<B>> = events.drain(..).rev().collect();
                        let mut buf = Vec::new();
                        simplify::write_events_with_opts(&mut buf, &events, shared_state, &write_opts)?;
                        traces.push(String::from_utf8(buf).expect("Isla writes UTF-8"));
                    }
                    Err(err) => {
                        let msg = format!("{}", err);
                        let files = shared_state.symtab.files();
                        errors.push(err.source_loc().message::<PathBuf>(None, files, &msg, true, false));
                    }
                }
            }
            if let Some(mut evtree) = evtree {
                evtree.sort();
                evtree.renumber();
                if simplify {
                    simplify::hide_initialization_tree(&mut evtree);
                    if simplify_registers {
                        simplify::remove_extra_register_fields_tree(&mut evtree);
                        simplify::remove_repeated_register_reads_tree(&mut evtree);
                        simplify::remove_unused_register_assumptions_tree(&mut evtree);
                    }
                    simplify::remove_unused_tree(&mut evtree);
                    simplify::propagate_forwards_used_once_tree(&mut evtree);
                    simplify::commute_extract_tree(&mut evtree);
                    if eval_carefully {
                        simplify::eval_carefully_tree(&mut evtree);
                    } else {
                        simplify::eval_tree(&mut evtree);
                    }
                }
                if executable {
                    evtree.make_executable()
                }
                let mut buf = Vec::new();
                simplify::write_event_tree(&mut buf, &evtree, shared_state, &write_opts);
                buf.push(b'\n');
                traces.push(String::from_utf8(buf).expect("Isla writes UTF-8"));
            }
            Ok((traces, errors))
        })
    }
}

/// The z3 version Isla is running on (z3-solver's libz3).
#[pyfunction]
fn z3_version() -> String {
    smt::z3_version()
}

#[pymodule]
fn _islapy(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Arch>()?;
    m.add_function(wrap_pyfunction!(z3_version, m)?)?;
    m.add("ISLA_VERSION", isla_lib::ISLA_VERSION)?;
    Ok(())
}
