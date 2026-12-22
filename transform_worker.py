"""Private worker for the bounded, validated messages emitted by transform.py."""
import json
import sys


def main():
    params, steps, limits = json.load(sys.stdin)
    for op, name, value in steps:
        if op == 'set':
            params[name] = value
        elif name not in params:
            continue
        elif op == 'scale':
            params[name] *= value
        elif op == 'add':
            params[name] += value
        else:
            raise SystemExit(1)
        low, high = limits[name]
        if not low <= params[name] <= high:
            raise SystemExit(1)
    json.dump(dict(version=1, kind='preset', params=params), sys.stdout, allow_nan=False)


if __name__ == '__main__':
    main()
