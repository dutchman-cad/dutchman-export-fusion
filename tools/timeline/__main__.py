"""Inspect full timeline records without loading the modeling application."""
import argparse
import collections
import json
import sys
from pathlib import Path

MAX_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 500000


class InputError(ValueError):
    pass


def load(path):
    with open(path, 'rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InputError('file exceeds 32 MiB limit')
    # Check nesting before the JSON decoder allocates nested containers.
    depth, quoted, escaped = 0, False, False
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            if depth > MAX_DEPTH:
                raise InputError('JSON exceeds nesting limit (64)')
        elif byte in (93, 125):
            depth -= 1
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise InputError('duplicate JSON key: ' + key[:80])
            result[key] = value
        return result
    def constant(value):
        raise InputError('nonfinite JSON number: ' + value)
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    pending, count = [value], 0
    while pending:
        item = pending.pop()
        count += 1
        if count > MAX_NODES:
            raise InputError('JSON exceeds value limit (500000)')
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    if not isinstance(value, dict):
        raise InputError('expected a JSON object')
    return value


def record(path):
    data = load(path)
    if type(data.get('format')) is not int or data['format'] != 1:
        raise InputError('expected full record format 1')
    pool, states = data.get('pool'), data.get('states')
    if not isinstance(pool, dict) or not all(isinstance(v, dict) for v in pool.values()):
        raise InputError('pool must map hashes to property objects')
    if not isinstance(states, list) or not states:
        raise InputError('states must be a nonempty list')
    markers = set()
    for state in states:
        if not isinstance(state, dict) or type(state.get('marker')) is not int or state['marker'] < 0:
            raise InputError('each state needs a nonnegative integer marker')
        if state['marker'] in markers:
            raise InputError('duplicate state marker')
        markers.add(state['marker'])
        objects = state.get('objects')
        if not isinstance(objects, dict) or any(not isinstance(h, str) or h not in pool for h in objects.values()):
            raise InputError('state objects must reference existing pool hashes')
    if not isinstance(data.get('steps', {}), dict):
        raise InputError('steps must be an object')
    return data


def snapshots(data):
    result = collections.defaultdict(list)
    for state in sorted(data['states'], key=lambda s: s['marker']):
        for key, hashed in state['objects'].items():
            facts = data['pool'][hashed]
            if str(facts.get('objectType', '')).endswith('::TimelineObject'):
                index = facts.get('index')
                if type(index) is int and index >= 0:
                    result[index].append({'marker': state['marker'], 'key': key, 'facts': facts})
    return dict(sorted(result.items()))


def detail(data, index):
    shots = snapshots(data).get(index)
    if not shots:
        raise InputError('timeline index not recorded: ' + str(index))
    # Retain every state, including changes in the feature and its picks.
    states = []
    for shot in shots:
        state = next(s for s in data['states'] if s['marker'] == shot['marker'])
        pending, seen, objects, missing = [shot['key']], set(), {}, []
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            hashed = state['objects'].get(key)
            if hashed is None:
                missing.append(key)
                continue
            facts = data['pool'][hashed]
            objects[key] = facts
            values = list(facts.values())
            while values:
                value = values.pop()
                if isinstance(value, list):
                    if len(value) == 2 and value[0] == 'ref' and isinstance(value[1], str):
                        pending.append(value[1])
                    elif len(value) == 3 and value[0] == 'list':
                        if isinstance(value[1], list):
                            values.extend(value[1])
                        own = value[2]
                        if isinstance(own, str) and own in data['pool']:
                            values.extend(data['pool'][own].values())
                            objects['collection:' + own] = data['pool'][own]
                        elif own is not None:
                            missing.append('collection:' + str(own))
                    else:
                        values.extend(value)
                elif isinstance(value, dict):
                    values.extend(value.values())
        states.append({'marker': shot['marker'], 'objects': objects, 'missing_references': sorted(missing)})
    return {'index': index, 'states': states}


def summary(path):
    data = record(path)
    kinds = collections.Counter(str(f.get('objectType', '?')).rsplit('::', 1)[-1] for f in data['pool'].values())
    return {'file': str(path), 'states': len(data['states']), 'pool_entries': len(data['pool']),
            'timeline_indices': list(snapshots(data)), 'body_revisions': len(data.get('steps', {})),
            'pool_types': dict(sorted(kinds.items())), 'refused': data.get('refused', {}), 'cost': data.get('cost', {})}


def compare(paths):
    if len(paths) % 2:
        raise InputError('compare needs RECORD REPORT pairs')
    groups = {}
    for path, report_path in zip(paths[::2], paths[1::2]):
        data, report = record(path), load(report_path)
        entries = report.get('timeline')
        if not isinstance(entries, list):
            raise InputError('report must be an exported model with a timeline array; anonymized step reports cannot be joined')
        shots = snapshots(data)
        for entry in entries:
            if not isinstance(entry, dict):
                raise InputError('timeline entries must be objects')
            if not entry.get('reason') or entry.get('suppressed'):
                continue
            matches = [i for i, ss in shots.items() if any(s['facts'].get('name') == entry.get('name') for s in ss) and entry.get('name') is not None]
            kind, reason = str(entry.get('fusion_type', entry.get('kind', '?'))), str(entry['reason'])
            group = groups.setdefault((reason, kind), {'reason': reason, 'type': kind, 'steps': []})
            evidence = detail(data, matches[0]) if len(matches) == 1 else None
            gaps = []
            if evidence:
                for state in evidence['states']:
                    gaps.extend('missing reference: ' + k for k in state['missing_references'])
                    for key, facts in state['objects'].items():
                        pending = [(key + '.' + k, v) for k, v in facts.items()]
                        while pending:
                            p, v = pending.pop()
                            if isinstance(v, list):
                                if len(v) == 2 and v[0] in ('error', 'back', 'closed'):
                                    gaps.append(p + ': ' + json.dumps(v, ensure_ascii=True))
                                else:
                                    pending.extend((p + '[' + str(i) + ']', x) for i, x in enumerate(v))
            group['steps'].append({'file': path, 'index': matches[0] if len(matches) == 1 else None,
                                   'join': 'matched' if len(matches) == 1 else 'ambiguous' if matches else 'unmatched',
                                   'every_input': 'unknown', 'assessment': 'record has gaps' if gaps else 'rebuild requirements not established',
                                   'missing': sorted(set(gaps))})
    return [dict(group, count=len(group['steps'])) for _, group in sorted(groups.items())]


def render(value, indent=0):
    """Render nested facts as indented property tables; escape terminal controls."""
    prefix = ' ' * indent
    if isinstance(value, dict):
        print(prefix + 'FIELD | VALUE')
        print(prefix + '------|------')
        for key, item in value.items():
            label = json.dumps(str(key), ensure_ascii=True)
            if isinstance(item, (dict, list)) and item:
                print(prefix + label + ' |')
                render(item, indent + 2)
            else:
                print(prefix + label + ' | ' + json.dumps(item, ensure_ascii=True))
    elif isinstance(value, list):
        for at, item in enumerate(value):
            print(prefix + '[' + str(at) + ']')
            render(item, indent + 2)
    else:
        print(prefix + json.dumps(value, ensure_ascii=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='emit JSON (also accepted after the command)')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('summary', 'compare', 'step', 'diff'):
        p = sub.add_parser(name)
        p.add_argument('--json', action='store_true', default=argparse.SUPPRESS)
        p.add_argument('files', nargs='+')
    args = parser.parse_args(argv)
    try:
        paths = args.files
        if args.command == 'summary':
            result = [summary(p) for p in paths]
        elif args.command == 'compare':
            result = compare(paths)
        elif args.command == 'step':
            if len(paths) != 2:
                raise InputError('step needs FILE INDEX')
            result = detail(record(paths[0]), int(paths[1]))
        else:
            if len(paths) != 2:
                raise InputError('diff needs OLD NEW')
            old, new = (record(p) for p in paths)
            a, b = snapshots(old), snapshots(new)
            result = []
            for i in sorted(a.keys() | b.keys()):
                before = detail(old, i) if i in a else None
                after = detail(new, i) if i in b else None
                if before != after:
                    result.append({'index': i, 'change': 'added' if before is None else 'removed' if after is None else 'changed', 'old': before, 'new': after})
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
        else:
            render(result)
        return 0
    except (OSError, ValueError, TypeError, RecursionError, OverflowError) as exc:
        print('timeline: ' + str(exc).replace('\n', ' ')[:400], file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
