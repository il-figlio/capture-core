"""Offline editorial planner. Inputs are logged facts, never paths to images."""
import argparse
import csv
import io
import sys
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

SIZES = {'zine': 8, 'carousel': 10, 'reel': 12, 'publication': 16, 'book': 24, 'blog': 6}
BRIEF = re.compile(
    r'turn\s+@(?:"([^"]+)"|(.+?))\s+into\s+(?:(?:a|an)\s+)?(?:series\s+of\s+)?'
    r'(zine|carousel|reel|publication|book|(?:photo\s+)?blog)(?:[’\x27]?s)?'
    r'(?:[.,]?\s+focus\s+on\s+(?:the\s+)?(.+?))?[.!]?', re.I)
MONO = {'bw', 'b&w', 'black and white', 'black-and-white', 'monochrome'}


def normalize(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError('Expected a nonempty name or tag of at most 256 characters')
    return unicodedata.normalize('NFC', value.strip()).casefold()


def parse_brief(text):
    match = BRIEF.fullmatch(text.strip()) if isinstance(text, str) and len(text) <= 1024 else None
    if not match:
        raise ValueError('Try “turn @"Coast" into zines. focus on black and white landscapes”')
    quoted, plain, kind, focus = match.groups()
    name = (quoted or plain).strip()
    normalize(name)
    if '"' in name:
        raise ValueError('Quote the whole collection name after @')
    options = {'collection': name, 'format': kind.lower().split()[-1]}
    if focus:
        rest = normalize(focus)
        for prefix in sorted(MONO, key=len, reverse=True):
            if rest == prefix or rest.startswith(prefix + ' '):
                options['bw'] = True
                rest = rest[len(prefix):].strip()
                break
        if rest in ('landscapes', 'landscape'):
            options['tag'] = 'landscape'
        elif rest in ('horizontal', 'vertical', 'square'):
            options['orientation'] = rest
        elif rest.startswith('#'):
            options['tag'] = normalize(rest[1:])
        elif rest:
            raise ValueError('Unknown focus. Use landscapes, horizontal, vertical, square or #tag')
    return options


def _settings(*, collection, format, tag, bw, orientation, min_rating, order, size):
    normalize(collection)
    if not isinstance(format, str) or format not in SIZES:
        raise ValueError('Unknown publication format')
    if size is None:
        size = SIZES[format]
    if type(size) is not int or not 1 <= size <= 100 or (format == 'zine' and size != 8):
        raise ValueError('Group size must be 1–100 and zines require 8 pages')
    if type(min_rating) is not int or not 0 <= min_rating <= 5 or type(bw) is not bool:
        raise ValueError('Expected rating 0–5 and a boolean bw')
    if order not in ('rating', 'chronological') or orientation not in (None, 'horizontal', 'vertical', 'square'):
        raise ValueError('Invalid order or orientation')
    tag = normalize(tag) if tag is not None else None
    return size, tag


def _capture_day(value):
    # Only share the calendar day as logged, without inferring a time zone.
    if not isinstance(value, str) or not re.match(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[Tt ]|$)', value):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def plan(rows, *, collection, format, tag=None, bw=False, orientation=None, min_rating=0,
         order='rating', size=None, ids=None):
    """Build a versioned shortlist with an optional ordered subset of eligible IDs."""
    size, tag = _settings(collection=collection, format=format, tag=tag, bw=bw,
                          orientation=orientation, min_rating=min_rating, order=order, size=size)
    accepted = {'landscape', 'landscapes', 'genre:landscape'} if tag == 'landscape' else {tag}
    excluded = Counter()
    seen, matches = set(), {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get('id')) is not int or not 0 < row['id'] < 2**53:
            raise ValueError('Each row must have a positive safe integer id')
        key = row['id']
        if key in seen:
            raise ValueError('Duplicate metadata ID')
        seen.add(key)
        rating, flag = row.get('rating', 0), row.get('flag', 'none')
        tags, color = row.get('tags', []), row.get('color_mode')
        if (type(rating) is not int or not 0 <= rating <= 5 or flag not in ('pick', 'none', 'reject')
                or not isinstance(tags, list) or color not in ('bw', 'color', None)):
            raise ValueError('Invalid rating, flag, tags or color mode')
        tags = {normalize(t) for t in tags}
        mono = bool(tags & MONO) or color == 'bw'
        w, h = row.get('width'), row.get('height')
        aspect = None
        if type(w) is int and type(h) is int and min(w, h) > 0:
            aspect = 'horizontal' if w > h else 'vertical' if h > w else 'square'
        if flag == 'reject':
            excluded['rejected'] += 1
        elif rating < min_rating:
            excluded['low_rating'] += 1
        elif tag and not tags & accepted:
            excluded['tag_mismatch' if tags else 'missing_tags'] += 1
        elif bw and not mono:
            excluded['color' if color else 'unknown_color'] += 1
        elif orientation and aspect != orientation:
            excluded['orientation_mismatch' if aspect else 'unknown_orientation'] += 1
        else:
            # Only disclose the requested tag and day. Never pass through arbitrary metadata.
            day = _capture_day(row.get('taken_at'))
            matches[key] = dict(id=key, rating=rating, pick=flag == 'pick', day=day,
                                color_mode='bw' if mono else color, orientation=aspect,
                                matched_tag=min(tags & accepted, default=None))
    if ids is not None:
        if (not isinstance(ids, list) or any(type(i) is not int or i not in matches for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('Supply a JSON list of distinct eligible IDs')
        items = [matches[i] for i in ids]
        excluded['omitted'] = len(matches) - len(items)
    else:
        def rank(item):
            date = (item['day'] or '9999-99-99', item['id'])
            return date if order == 'chronological' else (-item['rating'], -item['pick'], *date)
        items = sorted(matches.values(), key=rank)
    groups = [dict(number=i // size + 1, items=items[i:i+size]) for i in range(0, len(items), size)]
    return dict(kind='capture-plan', version=1, collection=collection, format=format, size=size,
                criteria=dict(tag=tag, bw=bw, orientation=orientation, min_rating=min_rating, order=order),
                source_count=len(seen), eligible=len(matches), selected=len(items),
                excluded=dict(excluded), groups=groups)


MAX_RESUME_BYTES = 32 * 1024 * 1024
CRITERIA = ('tag', 'bw', 'orientation', 'min_rating', 'order')


def _text(value, name, limit):
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise ValueError(f'Expected {name} text up to {limit} characters')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError(f'Invalid Unicode in {name}') from None
    return value


def _draft_parts(draft):
    """Read v1 selection criteria, ordered IDs, notes and optional opaque host bindings."""
    if (not isinstance(draft, dict) or draft.get('kind') != 'capture-plan'
            or type(draft.get('version')) is not int or draft['version'] != 1):
        raise ValueError('Expected a capture-plan v1 document')
    criteria = draft.get('criteria')
    groups = draft.get('groups')
    size = draft.get('size')
    if (not isinstance(criteria, dict) or not all(key in criteria for key in CRITERIA)
            or type(size) is not int or not isinstance(groups, list)):
        raise ValueError('Expected plan criteria, size and groups')
    options = {key: criteria[key] for key in CRITERIA}
    options.update(collection=_text(draft.get('collection'), 'collection', 256),
                   format=draft.get('format'), size=size)
    if options['tag'] is not None:
        _text(options['tag'], 'tag', 256)
    _settings(**options)

    # A bound plan requires a collection ID and a reference for every item.
    # References are opaque. Only the host can verify them against its catalog.
    collection_id = draft.get('collection_id')
    if 'collection_id' in draft and (type(collection_id) is not int or not 0 < collection_id < 2**53):
        raise ValueError('Expected a positive safe integer collection_id')
    references = {}
    ids, seen, captions, releases = [], set(), {}, {}
    for number, group in enumerate(groups, 1):
        if (not isinstance(group, dict) or type(group.get('number')) is not int or group['number'] != number
                or not isinstance(group.get('items'), list) or not 1 <= len(group['items']) <= size
                or (number < len(groups) and len(group['items']) != size)):
            raise ValueError('Expected consecutive groups with only the last group allowed short')
        release = group.get('release', '')
        if release != '':
            if not isinstance(release, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', release):
                raise ValueError('Expected a YYYY-MM-DD release date')
            try:
                date.fromisoformat(release)
            except ValueError:
                raise ValueError('Invalid release date') from None
            releases[number] = release
        for item in group['items']:
            if (not isinstance(item, dict) or type(item.get('id')) is not int
                    or not 0 < item['id'] < 2**53 or item['id'] in seen):
                raise ValueError('Expected distinct positive safe integer IDs in draft')
            key = item['id']
            ids.append(key)
            seen.add(key)
            if collection_id is not None:
                reference = item.get('reference')
                if not isinstance(reference, str) or not re.fullmatch(r'[0-9a-f]{64}', reference):
                    raise ValueError('Expected a 64-character lowercase hex reference for every item')
                references[key] = reference
            elif 'reference' in item:
                raise ValueError('Item references require a collection_id')
            if 'caption' in item:
                captions[key] = _text(item['caption'], 'caption', 2000)
    if type(draft.get('selected')) is not int or draft['selected'] != len(ids):
        raise ValueError('Selected count does not match draft items')
    return dict(options, ids=ids), captions, releases, references


def resume_options(draft):
    """Return whitelisted plan() arguments. The caller must recheck membership against fresh rows."""
    return _draft_parts(draft)[0]


def restore_notes(refreshed, draft):
    """Attach captions by ID and dates by group number to a revalidated, possibly reordered subset."""
    original, captions, releases, saved_refs = _draft_parts(draft)
    current, _, _, current_refs = _draft_parts(refreshed)
    if not set(current['ids']).issubset(original['ids']):
        raise ValueError('Refreshed IDs must be a subset of the saved draft')
    if 'collection_id' in draft and 'collection_id' in refreshed:
        if draft['collection_id'] != refreshed['collection_id']:
            raise ValueError('Refreshed collection_id differs from the saved draft')
        if any(saved_refs[key] != value for key, value in current_refs.items()):
            raise ValueError('A photo changed since the draft was saved (reference mismatch)')
    groups = []
    for group in refreshed['groups']:
        items = []
        for item in group['items']:
            updated = dict(item)
            if item['id'] in saved_refs:
                updated['reference'] = saved_refs[item['id']]
            if item['id'] in captions:
                updated['caption'] = captions[item['id']]
            items.append(updated)
        updated_group = dict(group, items=items)
        if group['number'] in releases:
            updated_group['release'] = releases[group['number']]
        groups.append(updated_group)
    result = dict(refreshed, groups=groups)
    if 'collection_id' in draft:
        result['collection_id'] = draft['collection_id']
    return result


def resume(rows, draft):
    """Refresh every fact from the supplied collection, rejecting the draft if any saved selection is no longer eligible."""
    return restore_notes(plan(rows, **resume_options(draft)), draft)


def schedule_csv(plan):
    """Format a reviewed plan using the Capture Once schedule columns and CRLF separators."""
    _draft_parts(plan)
    out = io.StringIO(newline='')
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator='\r\n')
    writer.writerow(('format', 'group', 'release_date', 'position', 'entry_id', 'caption'))
    for group in plan['groups']:
        for position, item in enumerate(group['items'], 1):
            caption = item.get('caption', '')
            if re.match(r'^[\s\ufeff]*[=+@-]', caption):
                caption = "'" + caption
            writer.writerow((plan['format'], group['number'], group.get('release', ''),
                             position, item['id'], caption))
    return out.getvalue()[:-2]


def _decode(data, label):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(f'Duplicate field in {label}')
        return obj

    def invalid_number(_):
        raise ValueError(f'Invalid number in {label}')

    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_number)
    except RecursionError:
        raise ValueError(f'{label} nesting too deep') from None


def _load_array(path, label):
    items = _decode(path.read_bytes(), label)
    if not isinstance(items, list):
        raise ValueError(f'Expected a JSON array of {label}')
    return items


def _load_draft(path):
    with path.open('rb') as stream:
        data = stream.read(MAX_RESUME_BYTES + 1)
    if len(data) > MAX_RESUME_BYTES:
        raise ValueError('Draft exceeds 32 MiB')
    draft = _decode(data, 'draft')
    resume_options(draft)
    return draft


def arguments(parser):
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('brief', nargs='?')
    group.add_argument('--collection')
    group.add_argument('--resume', type=Path, help='Revalidate a saved capture-plan v1 against current metadata')
    parser.add_argument('--schedule-csv', action='store_true', help='Write a schedule CSV to stdout instead of JSON')
    parser.add_argument('--format', choices=SIZES)
    parser.add_argument('--tag')
    parser.add_argument('--bw', action='store_true')
    parser.add_argument('--orientation', choices=['horizontal', 'vertical', 'square'])
    parser.add_argument('--min-rating', type=int)
    parser.add_argument('--order', choices=['rating', 'chronological'])
    parser.add_argument('--size', type=int)
    parser.add_argument('--ids', type=Path, help='JSON array of eligible IDs in desired order')


def options(args):
    if getattr(args, 'resume', None) is not None:
        if args.bw or any(value is not None for value in (
                args.brief, args.collection, args.format, args.tag, args.orientation,
                args.min_rating, args.order, args.size, args.ids)):
            raise ValueError('Cannot override a saved plan with filters, ordering, group size or IDs')
        return {'resume': _load_draft(args.resume)}
    if args.brief is not None:
        if args.format or args.tag is not None or args.bw or args.orientation:
            raise ValueError('Use --collection for structured filters instead of a brief')
        result = parse_brief(args.brief)
    else:
        result = dict(collection=args.collection, format=args.format, tag=args.tag,
                      bw=args.bw, orientation=args.orientation)
    if args.ids:
        result['ids'] = _load_array(args.ids, 'eligible IDs')
    return dict(result, size=args.size, min_rating=args.min_rating if args.min_rating is not None else 0,
                order=args.order if args.order is not None else 'rating')


def main():
    parser = argparse.ArgumentParser(description='Plan one collection from a JSON array of logged metadata.')
    parser.add_argument('--rows', type=Path, required=True)
    arguments(parser)
    args = parser.parse_args()
    try:
        opts = options(args)
        rows = _load_array(args.rows, 'metadata rows')
        result = resume(rows, opts['resume']) if 'resume' in opts else plan(rows, **opts)
        if args.schedule_csv:
            sys.stdout.write(schedule_csv(result))
        else:
            print(json.dumps(result, indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
