#!/usr/bin/env python3
"""Refresh a provider's compact release index from its pinned public native API.

Full parameter contracts are generated during installation/attachment, not checked
into the repository. Run once per provider when changing its pinned revision.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from cira.capability_catalog import generate, index_row, release_catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--provider', choices=('ct', 'usct', 'fttt', 'eit'), default='ct')
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--check', action='store_true', help='Fail if the committed index differs')
    args = parser.parse_args()
    source = args.source.resolve()
    catalog = release_catalog()
    pinned = catalog['libraries'][args.provider]['revision']
    if (source / '.git').exists():
        actual = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
        if subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain'], text=True).strip():
            raise ValueError('Release index generation requires a clean source checkout')
    else:
        actual = (source / 'UPSTREAM_VERSION').read_text().strip()
    if actual != pinned:
        raise ValueError('Index source must match the pinned provider revision: ' + pinned)
    snapshot = generate({'library_id': args.provider, 'source_path': str(source),
                         'python_executable': args.python, 'source_revision': actual,
                         'upstream_revision': actual})
    from cira.backends.imaging import provider_id
    rows = [row for row in catalog['algorithms'] if provider_id(row['library_id']) != args.provider]
    rows += [index_row(row) for row in snapshot['algorithms']]
    rows.sort(key=lambda row: (row['library_id'], row['algorithm_id'], row['variant']))
    value = {'revision': 'providers-v1:' + ':'.join(
        provider + '-' + recipe['revision'][:7] for provider, recipe in sorted(catalog['libraries'].items())),
        'algorithms': rows}
    path = Path(__file__).resolve().parents[1] / 'src/cira/resources/algorithm-index.json'
    output = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    if args.check:
        if path.read_text(encoding='utf-8') != output:
            raise SystemExit('Release index is out of date; regenerate with the pinned source')
        print('Release index matches the pinned provider')
    else:
        temporary = path.with_suffix('.tmp')
        temporary.write_text(output, encoding='utf-8')
        temporary.replace(path)
        print(f'Updated {len(snapshot["algorithms"])} index rows for {args.provider}')


if __name__ == '__main__':
    main()
