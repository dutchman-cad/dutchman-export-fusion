# Split-face translation

SplitFaceFeature now has a dedicated extractor that refuses with the splitting
tool's Fusion object type, rather than the generic timeline refusal. Missing
splittingTool and objectType values have explicit refusals. Synthetic tests cover
sketch, construction-plane, face, body, curve, and unavailable tools.

The shared emitter already contains solid.split_face with plane or sketch input.
No SolidCraft executable was available on PATH, so the released 0.61 command list
and its projection and extension semantics remain unverified. Exact extraction
remains unsupported until those semantics and pre-split face identity can be
verified together. No shared emitter change was made; no Inventor port is needed.

Unverified Fusion API members: SplitFaceFeature.splittingTool and the returned
tool's objectType. Both are read defensively with named refusals when absent.
Live Fusion validation remains outstanding.
