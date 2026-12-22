"""Run in isolated mode against an unpacked runtime, outside the source tree."""
from pathlib import Path
import hashlib
import io
import tempfile
import zipfile
import sys
import json
import subprocess

sys.path.insert(0, str(Path.cwd()))
from capture_core import editorial, receive, reconcile, rgb16, pixels, registry, rules, sdk, transform, xmp

frame = dict(path='A.jpg', inode='7', birth=(10.0).hex(), size=128, mtime_ns=50, links=1)
assert reconcile.match([dict(frame, id=4, active=True)], [dict(frame, path='Trip/A.jpg')]) == dict(
    keep={}, move={4: 'Trip/A.jpg'}, restore={}, add=[], retire=[])
assert rgb16.recipe_bytes({'revision': 3}) == b'{"revision":3}'
icc = b'\0\0\0\x84' + bytes(12) + b'RGB ' + bytes(16) + b'acsp' + bytes(92)
raw = io.BytesIO()
with io.BufferedWriter(raw) as staged:
    raster = bytes(range(6))
    offset = rgb16.write_tiff(staged, 1, 1, icc, {}, [raster[:1], raster[1:]])
    assert raw.getvalue()[offset:] == raster
root = Path.cwd() / 'capture_core'
assert (root / '.agents/skills/capture-core/SKILL.md').is_file()
assert (root / 'ANALYSIS.md').is_file()
worker = json.loads(subprocess.check_output([root / 'bin/capture-pixels', '--self-test'],
                                            stdin=subprocess.DEVNULL, env={}, timeout=5))
assert worker['ok'] and worker['checks'] == ['measure', 'render']
red = bytes([255, 0, 0, 47]) * 256
measurement = json.loads(subprocess.check_output(
    [sys.executable, '-I', '-B', '-S', root / 'pixels.py', 'measure', '16', '16'], input=red, timeout=5))
assert measurement['at_max_pct'] == [100, 0, 0]


# Reproduce the agent's first-run commands with only the unpacked files.
def cli(*args):
    return subprocess.check_output([sys.executable, '-B', '-S', *args], cwd=root, timeout=5)


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'Proof.zip'
    doc = dict(format='photo-studio.portable-book', format_version=1, draft=False,
               book=dict(id=None), pages=[dict(template='blank')])
    files = {'book.pdf': b'%PDF-1.4 sample', 'book.json': json.dumps(doc).encode()}
    manifest = ''.join(f'{hashlib.sha256(data).hexdigest()}  {key}\n' for key, data in files.items()).encode()
    with zipfile.ZipFile(path, 'w') as archive:
        for key, data in files.items():
            archive.writestr(key, data)
        archive.writestr('manifest.sha256', manifest)
    report = json.loads(cli('portable.py', path, '--manifest-sha256', hashlib.sha256(manifest).hexdigest()))
    assert report['ok'] and report['pages'] == 1 and report['assets'] == 0 and not report['draft']
    target = path.with_name('received.zip')
    def fetch(offset, etag):
        assert (offset, etag) == (0, None)
        data = path.read_bytes()
        response = io.BytesIO(data)
        response.status = 200
        response.headers = {'Content-Length': str(len(data)), 'ETag': '"' + hashlib.sha256(data).hexdigest() + '"',
                            'X-Manifest-SHA256': report['manifest_sha256']}
        return response
    received = receive.receive_portable(target, report['manifest_sha256'], fetch)
    assert received['ok'] and received['resumed_from'] == 0 and target.read_bytes() == path.read_bytes()
# The default destination when launched from an installed runtime must be external.
# Use a disposable HOME even when running this smoke check separately.
with tempfile.TemporaryDirectory() as tmp:
    env = dict(HOME=tmp, PATH=str(Path(tmp) / 'empty'))
    args = [sys.executable, '-I', '-B', '-S', 'registry.py', '--install', 'silver-mono']
    installed = Path(subprocess.check_output(args, cwd=root, env=env, timeout=5, text=True).strip())
    assert Path(tmp).resolve() in installed.resolve().parents
    assert installed.read_bytes() == (root / 'examples/silver-mono.json').read_bytes()
    for dest in ([], ['--directory', '.'], ['--directory', 'examples/rules']):
        rejected = subprocess.run(args + dest, cwd=root, env=env, timeout=5, capture_output=True)
        assert rejected.returncode == 2 and b'Traceback' not in rejected.stderr
    assert not (root / 'silver-mono.json').exists()
metadata = json.loads(cli('distribution.py'))
assert len(metadata['core_sha256']) == 64 and len(metadata['worker_sha256']) == 64
# The installation check must work from outside the package, with toolchains
# absent and only the extracted modules and executable available.
probe = json.loads(subprocess.check_output(
    [sys.executable, '-I', '-B', '-S', root / 'distribution.py', '--self-test'], timeout=10))
assert probe.pop('self_test') == dict(ok=True, registry=len(registry.catalog()), rules='triage',
                                      preset='silver-mono', worker=['measure', 'render', 'cube'])
assert probe == metadata
assert not list(root.rglob('__pycache__'))
preset = 'examples/soft-light.json'
batch = json.loads(cli('sdk.py', preset, '--entries', '3', '2', '--aspect-ratio', '4:5'))
assert batch == sdk.preview_request((root / preset).read_bytes(), [3, 2], aspect_ratio='4:5')
assert batch['dry_run'] and batch['params']['geometry'] == 'cached'
assert sdk.centered_crop_for_aspect(2, '1:1') == dict(x=.25, y=0, w=.5, h=1)
rows = 'examples/rules/frames.json'
draft = json.loads(cli('editorial.py', '--rows', rows, '--collection', 'Demo', '--format', 'carousel',
                       '--min-rating', '3'))
assert [item['id'] for item in draft['groups'][0]['items']] == [3, 1, 5]
pack = 'examples/rules/triage.json'
triage = json.loads(cli('rules.py', pack, '--rows', rows))
assert [hit['id'] for hit in triage['hits']] == [3, 1, 5, 4]
assert triage == rules.preview((root / pack).read_bytes(), (root / rows).read_bytes())
assert draft == editorial.plan(json.loads((root / rows).read_bytes()), collection='Demo', format='carousel', min_rating=3)
coast = [dict(id=7, tags=['landscape'], color_mode='bw'), dict(id=8, tags=['landscape'], color_mode='color')]
brief = 'turn @"Coast" into zines. focus on black and white landscapes'
selection = editorial.plan(coast, **editorial.parse_brief(brief))
assert [item['id'] for item in selection['groups'][0]['items']] == [7]
# Follow a multi-issue zine from metadata to a batch preview in an unrelated
# working directory. The only import path here belongs to the extracted runtime.
with tempfile.TemporaryDirectory(prefix='Coast review ') as folder:
    workspace = Path(folder)
    env = dict(HOME=folder, PATH=str(workspace / 'empty'), PYTHONPATH=folder)
    for sibling in ('sdk', 'editorial', 'rules', 'cube', 'transform', 'look', 'recipes', 'originals'):
        (workspace / (sibling + '.py')).write_text('raise AssertionError("foreign module")')

    def run_core(script, *args, check=True):
        return subprocess.run([sys.executable, '-I', '-B', '-S', root / script, *args], cwd=folder,
                              env=env, capture_output=True, timeout=5, check=check)

    original = json.loads(run_core('recipes.py', 'originals').stdout)['originals'][0]
    output = workspace / 'Local original.capture.json'
    report = json.loads(run_core('recipes.py', 'originals', '--name', original['name'], '--output', output).stdout)
    assert report['id'] == original['id'] and report['lut_mode'] == 'embedded'
    assert json.loads(run_core('recipes.py', 'inspect', output).stdout)['recipe']['params'] == original['params']

    recipe = workspace / 'Night train.capture.json'
    extracted = workspace / 'Table.cube'
    lut = root / 'examples/swap-rb.cube'
    created = json.loads(run_core('recipes.py', 'create', recipe, '--name', 'Night train',
                                  '--preset', root / preset, '--lut', lut, '--embed').stdout)
    assert created['lut_mode'] == 'embedded' and not created['needs_lut']
    assert json.loads(run_core('recipes.py', 'inspect', recipe).stdout)['id'] == created['id']
    assert json.loads(run_core('recipes.py', 'extract', recipe, extracted).stdout)['lut'] == created['lut']
    assert pixels.apply_cube(1, 1, bytes([1, 2, 3, 4]), extracted.read_bytes()) == bytes([3, 2, 1, 4])
    assert json.loads(run_core('rules.py', root / pack, '--rows', root / rows).stdout) == triage
    assert json.loads(run_core('registry.py', '--evaluate', 'detail-first', 'mini-review').stdout)['pairs'] > 0
    program = root / 'examples/transforms/gentle.json'
    assert json.loads(run_core('transform.py', program, root / preset).stdout)['params']['exposure'] == .125

    source = [dict(id=i, rating=3, tags=['landscape'], color_mode='bw') for i in range(1, 10)]
    source.extend([dict(id=10, color_mode='color', tags=['landscape']),
                   dict(id=11, flag='reject', tags=['landscape'], color_mode='bw')])
    current = workspace / 'Coast.json'
    current.write_text(json.dumps(source))
    reviewed = workspace / 'Reviewed.json'
    reviewed.write_bytes(run_core('editorial.py', '--rows', current, brief).stdout)
    document = json.loads(reviewed.read_bytes())
    assert [len(g['items']) for g in document['groups']] == [8, 1]
    assert document['excluded'] == {'color': 1, 'rejected': 1}
    before = reviewed.read_bytes()
    style = root / 'examples/silver-mono.json'
    flags = [style, '--plan', reviewed, '--rows', current, '--group', '2', '--aspect-ratio', '4:5',
             '--border', 'gallery_mat', '3', '#FFffff']
    preview = json.loads(run_core('sdk.py', *flags).stdout)
    assert preview == sdk.plan_preview_request(style.read_bytes(), source, document, group=2, aspect_ratio='4:5',
                                               border=dict(style='gallery_mat', width_pct=3, color='#ffffff'))
    assert preview['entry_ids'] == [9] and preview['dry_run'] and preview['params']['geometry'] == 'cached'
    assert preview['params']['border']['color'] == '#ffffff'
    schedule = run_core('editorial.py', '--rows', current, '--resume', reviewed, '--schedule-csv').stdout
    assert len(schedule.splitlines()) == 10 and b'"zine","2","","1","9",""' in schedule
    source[0]['flag'] = 'reject'
    current.write_text(json.dumps(source))
    stale = run_core('sdk.py', *flags, check=False)
    assert stale.returncode == 2 and not stale.stdout and b'Traceback' not in stale.stderr
    assert reviewed.read_bytes() == before
    assert json.loads(cli('distribution.py')) == metadata

cli('cube.py', 'examples/swap-rb.cube')
cli('registry.py', '--evaluate', 'detail-first', 'mini-review')
cli('sdk.py', 'examples/soft-light.json')
assert pixels.BINARY == root / 'bin/capture-pixels'
assets = {row['id']: registry.read_item(row) for row in registry.catalog()}
assert registry.evaluate('detail-first', 'mini-review')['pairs'] > 0
assert rules.preview(assets['triage'], b'[{"id":1,"rating":5,"width":4000}]')['count'] == 1
assert transform.transform(assets['gentle'], assets['soft-light'])['params']['exposure'] == .125
assert xmp.decode(xmp.encode(rating=5)) == {'rating': 5}
frame = bytes([255, 0, 0, 47]) * 256
assert pixels.apply_cube(16, 16, frame, (root / 'examples/swap-rb.cube').read_bytes()) == bytes([0,0,255,47]) * 256
assert pixels.measure(16, 16, frame)['at_max_pct'] == [100, 0, 0]
mono = pixels.render(16, 16, frame, assets['silver-mono'])
assert mono[0::4] == mono[1::4] == mono[2::4] and mono[3::4] == frame[3::4]
assert editorial.plan([{'id': 1}], collection='Test', format='book')['eligible'] == 1
