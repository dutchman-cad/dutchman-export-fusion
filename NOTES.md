# Contour flange mapping

Standalone contour flanges map to the existing sheet_contour model. Distance is
full width, including symmetric widths. Thickness, bend radius, and K-factor
come from the active rule after the feature. Only side-one thickness and Tear
relief are supported. Edge-attached contours receive a named refusal.

Fusion API names remain unverified: ContourFlangeFeature.definition and
FlangeFeature contour definitions, isEdgeAttached, path (PathEntity.entity),
extentType (0 distance), extentDirection (0 one side, 1 other side, 2 symmetric),
orientation (0 side one), and distance. Missing fields are refused defensively.
Synthetic tests establish the adapter contract; live Fusion verification remains
required. Only connected ordered open sketch lines are accepted; other curves,
closed paths, reversed segments, overrides, and other reliefs are refused.

The shared emitter is unchanged, so no Inventor mirror update is required.
No new golden was introduced; existing contour goldens remain unchanged.
