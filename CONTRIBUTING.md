# Contributing

Contributions are welcome, including from people who write other Fusion exporters: the neutral
model is meant to be shared, so if you have a better reader for some feature, or want to emit to a
different target, open an issue first and we will work out how it fits.

## Setup

- Rust (see `rust-version` in `Cargo.toml`) for the program and `solidcraft-emit`.
- Python 3.10+ and `pytest` for the add-in tests (`python -m pytest tests/py`).
- Optional: `solidcraft-cli` from a SolidCraft release, and `SOLIDCRAFT_CLI` pointing at it.

SolidCraft's command ids and parameters come from `solidcraft-cli commands --id <id>` and
`solidcraft-cli skill solidcraft-modeling reference.md`. Use those, not guesses.

## Adding a feature kind

Say you add `chamfer`. Do these four things in one pull request.

1. **Extract** (`addin/extract/features.py`): read the Fusion feature into a plain dict with
   `kind`, `id`, `name`, `suppressed`, and its own fields. Convert to millimeters and degrees. Raise
   `Unsupported("one sentence")` for variants you do not handle. Register it in `_FEATURES` in
   `addin/extract/model.py`. Keep the geometry math in `geometry.py` as plain functions and add a
   pytest case in `tests/py`, using the stand-in objects in `tests/py/fakes.py`.
2. **Schema** (`model-schema/model.schema.json`): add the kind to the `kind` enum and add its
   definition. Keep it CAD-neutral: another application's exporter must be able to write it.
3. **Emit** (`crates/solidcraft-emit/src/lib.rs`): turn the item into SolidCraft commands.
4. **Model test**: add `tests/models/<name>.json` with mass properties you computed by hand, and
   `tests/golden/<name>.solidcraft.json`, the script it must emit. Build the golden with
   `solidcraft-cli eval` and check its volume, area, and center of mass against your numbers. Add the
   name to `tests/py` only if it needs more than the schema check, and to the `golden.rs` and
   `cli.rs` lists.

Also add a line to the "What is covered today" list in the README and to `CHANGELOG.md`.

## Before you push

```
cargo fmt --all
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
python -m pytest tests/py
```

CI runs the same on Linux, Windows, and macOS, and builds the goldens with the latest SolidCraft
release.

## Style

US English. Plain words in commit messages and issues. Keep changes small and say what you tested.

## Release packaging

Run `python scripts/test-package.py` for an offline archive and release-notes check.
To package an existing build without network access, run:

```
python scripts/package.py --binary target/release/dutchman-export-fusion --version 0.1.0 --os linux --output .lane/packages
```

Use `windows` (and the `.exe` binary) or `macos` for the other archives.
Before pushing a `v*` tag, add `release-notes/<tag>.md` or a matching version section
in CHANGELOG.md. Missing notes stop the release. A manual Release workflow run uses
an existing tag and uploads artifacts for review without publishing a release.

### Rebuild check

Every release needs this step. Before pushing the tag, rebuild real exports in SolidCraft with the
program you are about to release:

```
python3 scripts/check-rebuild.py target/release/dutchman-export-fusion /path/to/solidcraft-cli tests/release /path/to/exports --json .lane/rebuild.json
```

Give it `*.model.json` files, or folders that hold them. Always include `tests/release`: it holds
real exports that every change must still rebuild (see below). CI builds that folder too. It emits and
builds each design and each part of an assembly, and compares volume, area, and center of mass with
Fusion's numbers. Timeline steps that shape a body are counted as rebuilt, named (left out with a
reason), or lost. It prints one line for each design or part that isn't fully rebuilt, with
SolidCraft's reason, and then a total.

Don't release while it exits with 1: a step is lost, a design differs, stops, or runs out of time, or
nothing was compared. "Not compared" means the model has no numbers to compare with; it is never a
pass, so export that design again. Two designs are checked at a time; change that with `--jobs`, and
the time limit of each design or part with `--timeout`.

### The release set

`tests/release` holds small real Fusion exports. Between them they cover each kind of step, and
each way a body gets its place, that we have a real export of. CI builds every one in SolidCraft and
compares it with Fusion's volume, area, and center of mass. `steps.json` says how many steps of each
file SolidCraft must build itself. Sketches, planes, and stored geometry don't count, so a step that
turns into stored geometry fails the test. `NOT-YET.md` lists exports that don't rebuild yet, with
the reason.

To add a file:

1. Draw a small design of your own in a new Fusion document, don't save it under a name, and export
   it. Everything in the file becomes public. Read all its names and notes.
2. Copy the model to `tests/release/<what-it-covers>.model.json`, and add its number of steps to
   `steps.json`.
3. Run `python3 scripts/check-release-set.py`. It stops at a path, an e-mail address, an id, a key
   it doesn't know, or a wrong number of steps, and it keeps the whole set under 3 MB. Look at the
   values of a new key before you add the key to the script.

If a file no longer rebuilds, fix the fault. Don't change its numbers to match.
