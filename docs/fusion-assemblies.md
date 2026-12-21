# Assemblies and linked components

Linked components from other designs export with their own features. Nested links
are included, and repeated placements share one component document. Each linked
design's timeline is read once, with features assigned to their owning components.

Only the host timeline is rolled back during extraction. External features are read
at the end of their own timeline; the exporter never changes an external marker.
When an external timeline is unavailable the export keeps its bodies. A message
names the component: open that design once and export again.

If any active feature cannot be read, the component uses its final shape instead
of a partial history. One component diagnostic identifies the stopping feature.
A component with no exportable BRep or mesh body stays empty, with that reason.

The fallback copies native component bodies with `TemporaryBRepManager.copy`
into an identity-placed temporary component in the host. It exports that
component with `ExportManager.createSTEPExportOptions` and `execute`. The temporary host
component is deleted in a `finally` block. No linked design is opened, edited,
saved, or rolled back. Linked timeline entries are only read for editable history.
The export runs inside `extract_preserving_design`, including temporary cleanup.

All BRep bodies of a distinct component share one STEP payload and sidecar.
Component identity includes the source document, so equal names in different
files do not collide. Mesh bodies retain their separate OBJ payloads. Hidden
bodies are included and hidden by the consumer. Native body coordinates are
copied without a placement matrix; only the exported occurrence tree applies
placements. Nested links therefore retain parent-local transforms without
applying their placement twice. Reflected occurrence matrices remain explicitly
refused; evaluated component mirrors with rigid placements remain supported.

Direct component STEP export is the alternative to the copy helper, provided
Fusion can exclude nested geometry. It is not used here because nested parts
must remain separate definitions.

API references (the documentation server returned HTTP 404 during this change;
external-component guarantees still require documentation verification):

- https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/TemporaryBRepManager_copy.htm
- https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/ExportManager_createSTEPExportOptions.htm

The implementation does not assume that direct export of an external component
is supported. It copies native bodies and exports only a host-owned component.
