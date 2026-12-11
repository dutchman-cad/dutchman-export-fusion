G2 fillet investigation

- Checked the installed solidcraft-cli 0.61.0 with `--version` and
  `commands --id solid.fillet`. Its FilletTypeParam supports curvature (alias g2)
  only between planar faces along straight edges; radius is an equivalent circular
  setback. The separate corner=g2 option fills a setback corner patch.
- Retained a precise named G2 refusal because Fusion section/radius equivalence
  has not been established. Moved edge-set continuity checks ahead of variable
  radius and setback extraction so these paths also report the G2 limitation.
- Synthetic constant-radius and variable-radius cases cover both detection paths.
- Unverified in live Fusion: feature.isG2 and edge-set.continuity, including enum
  values. Existing defensive getattr reads are retained; no new Fusion API
  members are introduced. Missing indicators retain existing legacy behavior.
- Exact Fusion curvature section construction, radius semantics, and agreement
  with SolidCraft remain unverified. No claim of shape equivalence is made.
- No shared emitter changes; no Inventor emitter synchronization is required.
- Validation: Python suite passed (240 tests and 28 subtests); Oxford comma
  check passed; git diff --check passed. The Python suite ran directly and took
  46.48 seconds; this exceeded the lane's few-second threshold for direct tests.
  Future suite runs must use buildq. Live Fusion validation remains outstanding.
