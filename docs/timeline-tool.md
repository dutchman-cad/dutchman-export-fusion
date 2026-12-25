# Inspect timeline records offline

Requires Python 3.10 or later and only its standard library. From the repository root:

```
python tools/timeline summary part.full-record.json other.full-record.json
python tools/timeline compare part.full-record.json part.model.json
python tools/timeline step part.full-record.json 0
python tools/timeline diff old.full-record.json new.full-record.json --json
```

`--json` works before or after the command. Output goes to standard output; input
errors go to standard error and return exit code 2. Success returns 0, including
when a diff finds changes. Plain output uses indented property tables. Strings
are escaped so a recorded control character cannot issue terminal commands.
No application, network, geometry conversion, or design changes are involved.

Summary counts pool snapshots by type (not distinct live objects), states,
recorded timeline indices, and stored body revisions, and includes recorded costs
and refusals. Timeline indices are zero based. Step shows every recorded state
of the timeline object and all objects reachable through its references, including
collection properties, missing references, and original property error text.
Reference cycles stop at already visited objects. It does not borrow properties
from another marker position. Stored body STEP texts remain in the record and
are not expanded as timeline objects.

Compare accepts multiple RECORD REPORT pairs and groups all refused,
unsuppressed timeline entries by reason and feature type. REPORT is the exported
model JSON with its `timeline` array. Entries join by exact timeline object name;
multiple matches are ambiguous, missing matches are unmatched. Neither is guessed.
The anonymized steps-to-report file is unsuitable: its numbers are row numbers,
not timeline indices. Linked document timelines and converter-only warnings are
not currently joined; run compare on the corresponding per-document model and
record instead. A reason on an unsuppressed entry is the criterion for inclusion.

Completeness is deliberately conservative. `every_input: unknown` means a
complete reconstruction has not been proved. `missing` lists concrete evidence:
property errors with their original text, closed branches, back branches, and
references absent at the recorded marker. An error demonstrates that the recorded
read failed; it does not prove the application can never supply that input.
An empty missing list identifies a candidate for improving the reader, not proof
that all rebuilding inputs exist. Unrecorded method arguments and unsupported
feature requirements cannot be inferred from a property dump. The tool does not
mislabel those cases as “the application gives no data.” Establishing complete
inputs or permanent API limitations still requires a feature-specific reader
and a verified reconstruction.

Diff aligns zero-based timeline indices of two records of the same design and
compares their complete reachable recorded state. It includes old and new values
for added, removed, and changed steps. Object keys and marker changes count as
changes; hash changes alone do not. Inserting a timeline step can shift later
indices. The tool cannot verify design identity, so callers must supply the
correct pair. Unreferenced pool entries and body STEP text changes do not count
as timeline step changes.

Inputs are limited to 32 MiB each, 64 levels of JSON nesting, and 500,000 JSON
values. Duplicate JSON keys, nonfinite constants, unknown record versions, bad
state shapes, and missing pool hashes are refused. These are per-file limits;
use small batches for large collections. No input is executed or imported.

## To check in the application

No new API calls are proposed. Check joins against a real export, especially
repeated timeline names and linked documents. Verify feature-specific input
requirements and whether refused properties become readable at another marker
before claiming that rebuilding is possible or that the API supplies no data.
