"""Inspect and exchange Capture Once recipes offline, without an app, catalog or photo."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

if __name__ == '__main__' and not __package__:
    sys.path.append(str(Path(__file__).resolve().parent))

if __package__:
    from . import cube, look, originals, sdk
    from .receive import _move_new
else:
    import cube
    import look
    import originals
    from receive import _move_new
    import sdk


def cube_bytes(table):
    """Write normalized .cube text, preserving the exact CCL1 float32 table and domain."""
    def line(values):
        # Nine significant decimal digits round-trip a binary32, including signed zero.
        return (' '.join(format(v, '.9g') for v in values) + '\n').encode('ascii')

    checked = cube.restore(table.blob, table.id)
    out = io.BytesIO()
    out.write(f'LUT_3D_SIZE {checked.size}\n'.encode('ascii'))
    out.write(b'DOMAIN_MIN ' + line(checked.low))
    out.write(b'DOMAIN_MAX ' + line(checked.high))
    for r, g, b, alpha in cube.ROW.iter_unpack(memoryview(checked.blob)[cube.HEADER.size:]):
        if alpha != 1:
            raise ValueError('A .cube file cannot represent variable alpha')
        out.write(line((r, g, b)))
    data = out.getvalue()
    if cube.parse(data).blob != checked.blob:
        raise ValueError('Extracted table failed round-trip verification')
    return data


def _read(path, limit):
    with path.open('rb') as f:
        return f.read(limit + 1)


def _publish(path, data):
    # The destination gets its contents only after the entire payload has been written.
    # _move_new refuses existing files, including symbolic links.
    stage = NamedTemporaryFile(dir=path.parent, prefix='.capture-', delete=False)
    try:
        with stage:
            stage.write(data)
            stage.flush()
            os.fsync(stage.fileno())
        _move_new(stage.name, path)
    finally:
        Path(stage.name).unlink(missing_ok=True)


def _document(settings, table):
    document = look.encode(settings, table)
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode('utf-8')


def _matching_table(settings, supplied):
    if supplied is None or settings['look_id'] != supplied.id:
        raise ValueError('Supplied .cube does not match the recipe')
    return supplied


def _report(settings, embedded, supplied=None):
    key = settings['look_id'] or ''
    table = _matching_table(settings, supplied) if supplied is not None else embedded
    mode = 'embedded' if embedded else 'reference' if key.startswith('cube:') else 'none'
    summary = dict(table.summary(), low=list(table.low), high=list(table.high)) if table else None
    return dict(ok=True, id=look.identity(settings), recipe=settings, lut_mode=mode,
                needs_lut=mode == 'reference' and table is None, lut=summary)


def inspect(source, *, lut=None):
    """Validate recipe bytes and optionally verify a separate .cube supplied as bytes."""
    return _report(*look.parse(source), supplied=cube.parse(lut) if lut is not None else None)


def attach(source: bytes, lut: bytes) -> bytes:
    """Embed an exact .cube match in a reference-only recipe, without writing to disk."""
    settings, embedded = look.parse(source)
    if embedded is not None or not (settings['look_id'] or '').startswith('cube:'):
        raise ValueError('Expected a reference-only LUT recipe')
    return _document(settings, _matching_table(settings, cube.parse(lut)))


def _run(args):
    supplied = cube.parse(_read(args.lut, cube.MAX_BYTES)) if getattr(args, 'lut', None) else None
    if args.operation == 'originals':
        rows = originals.catalog()
        if args.name is None and args.output is None:
            return dict(ok=True, originals=rows)
        if args.name is None or args.output is None:
            raise ValueError('Specify both --name and --output to export an original')
        row = next((row for row in rows if row['name'] == args.name), None)
        if row is None:
            raise ValueError('Unknown original. Run recipes.py originals to list names.')
        settings = {k: row[k] for k in ('name', 'profile_id', 'look_id', 'params')}
        data = _document(settings, originals.table(row['look_id']))
    elif args.operation == 'create':
        if args.embed and not supplied:
            raise ValueError('--embed requires --lut')
        params = sdk.parse_preset(_read(args.preset, sdk.MAX_BYTES)) if args.preset else {}
        if 'rotation' in params:
            raise ValueError('Remove photo-specific rotation before turning a preset into a look')
        if args.lut_amount is not None:
            if not supplied:
                raise ValueError('--lut-amount requires --lut')
            params['lut_amount'] = args.lut_amount
        settings = dict(name=args.name, profile_id=args.profile, params=params,
                        look_id=supplied.id if supplied else args.film)
        data = _document(settings, supplied if args.embed else None)
    else:
        data = _read(args.recipe, look.MAX_SOURCE)
        settings, table = look.parse(data)
        if args.operation == 'inspect':
            return _report(settings, table, supplied)
        if args.operation == 'extract':
            if not table:
                raise ValueError('Recipe contains no embedded LUT')
            data = cube_bytes(table)
            result = _report(settings, table)
        elif args.operation == 'attach':
            data = _document(settings, _matching_table(settings, supplied))
        elif args.operation == 'detach':
            if not table:
                raise ValueError('Recipe contains no embedded LUT')
            data = _document(settings, None)
        else:
            raise ValueError('Unsupported operation')

    if args.operation != 'extract':
        result = inspect(data)
    _publish(args.output, data)
    result['output_sha256'] = hashlib.sha256(data).hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='operation', required=True)
    original = sub.add_parser('originals', help='list original looks or export one with its 3D table')
    original.add_argument('--name', help='exact name from the list of originals')
    original.add_argument('--output', type=Path, help='new local file, never overwritten')
    create = sub.add_parser('create', help='make a new recipe with optional numeric controls and a look')
    create.add_argument('output', type=Path)
    create.add_argument('--name', required=True)
    create.add_argument('--profile', default='neutral', choices=sorted(look.PROFILES))
    create.add_argument('--preset', type=Path, help='numeric Capture Core preset JSON, without rotation')
    source = create.add_mutually_exclusive_group()
    source.add_argument('--film', choices=sorted(look.LOOK_IDS))
    source.add_argument('--lut', type=Path, help='reference this local 3D .cube by content ID')
    create.add_argument('--lut-amount', type=float, help='table strength from 0 to 1 (default 1, requires --lut)')
    create.add_argument('--embed', action='store_true', help='include table data if you have permission to share it')
    for name, detail in (
        ('inspect', 'validate a recipe and print its settings without embedded table bytes'),
        ('attach', 'embed the exact .cube referenced by the recipe in a new copy'),
        ('detach', 'make a reference-only copy while keeping the look ID'),
        ('extract', 'save the full embedded 3D table without recipe adjustments or strength'),
    ):
        cmd = sub.add_parser(name, help=detail)
        cmd.add_argument('recipe', type=Path)
        if name != 'inspect':
            cmd.add_argument('output', type=Path, help='new local file, never overwritten')
        if name in ('inspect', 'attach'):
            cmd.add_argument('--lut', type=Path, required=name == 'attach', help='verify this .cube matches the look')
    args = parser.parse_args()
    try:
        print(json.dumps(_run(args), allow_nan=False, sort_keys=True))
    except (OSError, ValueError, RecursionError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
