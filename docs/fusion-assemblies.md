# Assemblies and linked components

Linked components from other designs export with their own features. Nested links
are included, and repeated placements share one component document. Each linked
design's timeline is read once, with features assigned to their owning components.

Only the host timeline is rolled back during extraction. External features are read
at the end of their own timeline; the exporter never changes an external marker.
When an external timeline is unavailable the export keeps its bodies. A message
names the component: open that design once and export again.
