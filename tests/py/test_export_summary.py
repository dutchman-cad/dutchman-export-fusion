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
