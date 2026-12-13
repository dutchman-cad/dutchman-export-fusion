# Internal export names

STEP insertion components now use `__base_<a>_<b>`. Split replay uses
`__split_<a>_<b>` as temporary body names before assigning the model’s result
names. Previously these prefixes were `__fusion_base_` and `__fusion_split_`.
The indices and final user body names retain their existing meaning.

Input names are opaque strings. The model reader, emitter body lookup, and
validation path do not recognize or reject either prefix. Existing model names
must retain their exact spelling, including references and STEP solid names;
there is no prefix rewrite on input. The exporter does not import `.sc` files;
validation passes scripts to SolidCraft unchanged.

The compatibility regression in `crates/solidcraft-emit/tests/golden.rs` reads
models with each spelling, including STEP payload names and split result names
subsequently addressed by a remove operation.

The deliberately updated goldens are `base_step`, `inventor_derived_snapshot`,
and `split_names` in `tests/golden`. Only the internal name strings change;
command order, parameters other than those names, and geometry stay the same.

A read-only search of `/var/home/ray/Documents/GitHub/dutchman` for
`__fusion_base` and `__fusion_split` found no file:line hits (including hidden
files other than Git metadata). No converter changes were made.

See `lanejob/README.md` for the validation handoff.
