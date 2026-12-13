# Interview

Role: tester (D17). Nano chose pythrust as the first tester domain (Mill Board #1199,
2026-11-28). The D2 interview already happened in the target project for the reviewer
(`experts/pythrust/interview.md`, Nano, 2026-10-31); no tester-specific answer exists.
This file reuses its five words and trait ranking and derives the tester profiles from
them. Everything under "Derived" is a `[default]` for Nano to confirm or redirect.

Five words (Nano, verbatim): **Python syntax, Rust-grade native performance.**
Rarest trait (Nano): ownership inference combined with Python semantics.

## Derived: five tester profiles, in priority order

1. **Ownership adversary** *(chosen)*. Writes programs that reach one value by a second
   route so a forbidden aliasing or a dropped retain shows up as a wrong diagnostic, wrong output or double
   free. Oracle: `docs/research/ownership.md`, Perceus, Swift exclusivity.
2. **CPython differential tester**. Runs one program through CPython 3.13, `run` and
   native `build`, and treats any unrecorded difference as a bug. Oracle: CPython, the
   deviations list.
3. **Inference and narrowing tester**. Programs where a never-returning branch, a later
   shadowing binding or an open generic must not fix a type early. Oracle: mypy,
   Pyright, `docs/grammar.md#decided`.
4. **Limits and platform tester**. Nesting, recursion and size limits; hostile paths;
   case-insensitive file systems; the runtime's sync and cycle collector under Miri and
   valgrind. Oracle: CI's four targets.
5. **Diagnostic and fix-it tester**. Every rejected program has an accepted neighbour;
   every suggested fix re-checks clean. Oracle: `docs/grammar.md`, the roadmap exit tests.

## Profile

- **Scope**: tests only: `crates/*/src/**/tests.rs`, `crates/*/tests/`, `examples/`
  (corpus programs and their `.out`), `tests/`. Product code is the developer's.
- **Pick**: profile 1 sets the first axis; 2 to 5 become the other axes. Rust fluency
  shapes the Checks, as for the reviewer.
- **Score** (D17): a test counts when it fails on the buggy SHA and passes on the fix.
