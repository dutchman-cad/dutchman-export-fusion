from extract.runner import export_summary


def test_summary_lists_every_component_item_and_reason():
    model = {'warnings': [], 'assembly': {'documents': {
        'a': {'source': {'document': 'Component A'}, 'warnings': [
            'Feature A: selection unreadable; kept as stored geometry',
            'Feature B: rollback failed; left native']},
        'b': {'source': {'document': 'Component B'}, 'warnings': [
            'Feature C: unknown type; kept as stored geometry']},
    }, 'refusals': []}}
    text = export_summary(model)
    assert '2 components exported, 1 items skipped, 2 kept as stored geometry, 0 Info notices' in text
    for part in model['assembly']['documents'].values():
        assert part['source']['document'] in text
        for note in part['warnings']:
            assert note in text
    assert 'Review and send report' in text


def test_missing_root_aborts_with_action():
    import pytest
    from types import SimpleNamespace
    from extract.model import extract_design
    with pytest.raises(ValueError, match='No root component.*export again'):
        extract_design(None, SimpleNamespace(rootComponent=None))


def test_several_unreadable_features_across_components():
    import copy
    import fakes
    from test_assembly import assembly_design, occurrence
    from extract.model import extract_design
    design, leaf = assembly_design()
    second = copy.copy(leaf)
    second.name, second.entityToken = 'Component B', 'second'
    design.allComponents.append(second)
    design.rootComponent.occurrences.append(occurrence('Component B:1', second))
    entries = list(design.timeline.entries) if hasattr(design.timeline, 'entries') else [
        design.timeline.item(i) for i in range(design.timeline.count)]
    # Use independent unsupported features in both parts.
    from types import SimpleNamespace as NS
    for component in (leaf, second):
        entries.append(NS(name='Unreadable feature', isGroup=False, isSuppressed=False,
                          rollTo=lambda before: True,
                          entity=NS(objectType='UnknownFeature', parentComponent=component)))
    from extract.assembly import ComponentTimeline
    design.timeline = ComponentTimeline(design.timeline, entries)
    design.timeline.markerPosition = len(entries)
    model = extract_design(fakes.fake_app(), design)
    summary = export_summary(model)
    assert 'Component B' in summary
    assert 'Unreadable feature' in summary
    for part in model['assembly']['documents'].values():
        assert any('Unreadable feature' in note for note in part['warnings'])


def test_summary_counts_items_once_and_separates_info():
    text = export_summary({'warnings': ['Item: first; skipped', 'Item: second; skipped',
                                      'Info: metadata omitted']})
    assert '1 items skipped, 0 kept as stored geometry, 1 Info notices' in text


def test_summary_counts_a_part_that_the_comparison_replaced():
    # The notes of a real export: the add-in names the corner, then the comparison keeps the part's finished shape.
    from extract.features import flat_corner_note
    corner = flat_corner_note('Chamfer2')
    replaced = ("Blocks: kept as stored shape: its steps give another shape: body Body2 area is 5026.70 mm2, not 5024.95 "
                "(0.035% off). Its sketches (2) are still in the timeline, before the stored shape")
    text = export_summary({'source': {'document': 'Blocks'}, 'warnings': [corner, replaced]})
    assert '0 items skipped, 1 kept as stored geometry, 1 Info notices' in text
    assert corner in text and replaced in text
    text = export_summary({'warnings': [corner]})
    assert '0 items skipped, 0 kept as stored geometry, 1 Info notices' in text


def test_summary_counts_a_part_that_goes_on_after_a_refused_step():
    # The converter's note when a part begins behind the step that SolidCraft refused (versions.rs).
    note = "Block: SolidCraft refused Offset1: the face can't be moved; that step is part of the stored geometry"
    text = export_summary({'source': {'document': 'Block'}, 'warnings': [note]})
    assert '0 items skipped, 1 kept as stored geometry, 0 Info notices' in text
    assert note in text


def test_summary_counts_reworded_refusals_like_saved_reports():
    endings = ("; its placement is left out", "; the mesh body is left out",
               "; the body is left out", "; its measurements are left out")
    for ending in ("; left native", *endings):
        text = export_summary({"warnings": ["Info: Item: could not be exported" + ending]})
        assert "1 items skipped, 0 kept as stored geometry, 0 Info notices" in text


def test_steps_are_counted_as_editable_fixed_or_lost():
    from extract import step_counts
    row = lambda at, kind="extrude", **more: {"id": f"t{at}", "name": f"Step{at}", "kind": kind, **more}
    piece = row(4, "base_step", id="t4_piece", fixed=True, fixed_change={"id": "t4", "name": "Step4", "with": ["t3"]})
    part = {"source": {"document": "Lid"}, "step_numbers": [2, 3, 4, 5, 6], "timeline": [
        row(1, "sketch"), row(2), piece, row(4, "combine", id="t4_cut", fixed=True), row(5, id="t5_s1"), row(5, id="t5_s2")]}
    stored = {"source": {"document": "Clip"}, "step_numbers": [1, 2], "timeline": [row(1), row(2)]}
    plain = {"source": {"document": "Bar"}, "step_numbers": [1], "timeline": [row(1)]}
    model = {"assembly": {"documents": {"c1": part, "c2": stored, "c3": plain, "c4": {"timeline": []}}},
             "check": {"finished_parts": ["c2"]}}
    # Two steps in one fixed change are two fixed steps, and a step in two rows is one step.
    assert step_counts.counts(model) == [("Lid", 2, 2, 1), ("Clip", 0, 0, 2), ("Bar", 1, 0, 0)]
    assert step_counts.lines(model) == ["Steps: 3 editable, 2 fixed, 3 lost", step_counts.NOTE]
    assert step_counts.table(model)[1:] == ["  Lid: 2, 2, 1", "  Clip: 0, 0, 2", "  every step editable: 1 other part"]
    assert step_counts.lines({"timeline": []}) == [] == step_counts.table({"timeline": []})
    assert step_counts.fixed_names(model) == {"Step4"}
