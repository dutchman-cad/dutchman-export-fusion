# Fusion pattern spacing and base body names

Fusion PatternDistanceType uses Extent = 0 and Spacing = 1. Rectangular
patterns preserve this distinction for both directions, including signed
spacing. Straight path patterns use the same enum; their finite path check
uses the full span between the first and last copies.

Confusing spacing with extent leaves the number of holes and removed volume
unchanged but moves their centres. Synthetic tests cover both modes and
negative directions without storing builder inputs.

Base flanges read the single result body's name after rolling the timeline
past the feature, alongside the sheet rule. The emitter already passes this
name to SolidCraft's base flange command, so subsequent cuts can address it.
Missing, unnamed, or multiple result bodies produce a named "not supported
yet" refusal for base flange body identity.

The corrected private diagnostic scripts evaluate with SolidCraft 0.60.1.
Both pattern cases match the recorded Fusion volume, area, and centre of mass.
The base flange case evaluates through its previously failing cut. Private
inputs and measurement values are excluded from regression tests.
