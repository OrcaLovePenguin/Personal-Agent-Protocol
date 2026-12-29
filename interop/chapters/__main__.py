"""Run the PAP chapter exchanges and print their structured evidence."""

import argparse
from importlib import import_module
import json

from .wire import trace_collector


CHAPTER_GROUPS = ("work_report", "streams", "desktop", "sync_cases", "voice_call")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups", nargs="*", metavar="GROUP",
                        help="chapter groups to run (default: all)")
    parser.add_argument("--trace", action="store_true", help="include both endpoints’ exact PAP frames")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without Python optimization so fixture assertions are active")
    unknown = set(args.groups) - set(CHAPTER_GROUPS)
    if unknown:
        parser.error(f"unknown chapter group: {', '.join(sorted(unknown))}")
    groups = args.groups or CHAPTER_GROUPS
    output = {"protocol": "v0.1.0", "groups": {}}
    for group in groups:
        traces = [] if args.trace else None
        token = trace_collector.set(traces)
        try:
            result = import_module(f".{group}", __package__).run()
        finally:
            trace_collector.reset(token)
        output["groups"][group] = result
        if traces is not None:
            output.setdefault("exchanges", {})[group] = traces
    print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
