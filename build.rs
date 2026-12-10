//! isla-lib's z3-sys declares `#[link(name = "z3")]`. Satisfy it with an empty
//! stub so the extension records no libz3 dependency at all: the `Z3_*`
//! symbols stay undefined until `islapy/__init__.py` loads z3-solver's libz3
//! with `RTLD_GLOBAL`. That keeps one libz3 per process and does not tie the
//! wheel to a z3-solver version (z3-solver's libz3 has a versioned SONAME).
use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    match env::var("CARGO_CFG_TARGET_OS").unwrap().as_str() {
        "macos" => {
            // ld64 has no linker scripts: link an empty dylib, then drop it from
            // the load commands. pyo3 already links with `-undefined dynamic_lookup`.
            let empty = out.join("empty.c");
            fs::write(&empty, "").unwrap();
            let status = Command::new("cc")
                .args(["-dynamiclib", "-install_name", "@rpath/libz3.dylib", "-o"])
                .arg(out.join("libz3.dylib"))
                .arg(&empty)
                .status()
                .expect("could not run cc to build the libz3 stub");
            assert!(status.success(), "building the libz3 stub failed");
            println!("cargo:rustc-cdylib-link-arg=-Wl,-dead_strip_dylibs");
        }
        // GNU ld reads a file it cannot parse as an object as a linker script;
        // an empty one adds no inputs, so no DT_NEEDED entry.
        _ => fs::write(out.join("libz3.so"), "/* empty: see build.rs */\n").unwrap(),
    }
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rerun-if-changed=build.rs");
}
