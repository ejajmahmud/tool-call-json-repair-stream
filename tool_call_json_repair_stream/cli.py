"""CLI entrypoint for tool-call-json-repair-stream."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import JsonRepairError, StreamingJsonRepairer, repair_partial_json


def _demo_chunks() -> List[str]:
    return [
        "{'tool': 'search_logs', ",
        "'args': {'service': 'api-gw\\",
        "n', 'limit': 25, 'tags': ['prod', ",
        "'edge']}}",
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tool-call-json-repair-stream",
        description="Deterministically repair truncated or malformed streaming JSON tool-call arguments.",
    )
    parser.add_argument("--demo", action="store_true", help="Run incremental JSON stream repair demo")
    parser.add_argument("--input", type=str, help="Path to JSON file {raw_text} or {chunks: [...]}")
    args = parser.parse_args(argv)

    if args.demo:
        repairer = StreamingJsonRepairer()
        steps = [repairer.feed(c).to_dict() for c in _demo_chunks()]
        print(json.dumps({"demo": True, "steps": steps}, indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <file.json> or --demo")

    try:
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
        if "chunks" in data:
            repairer = StreamingJsonRepairer()
            res = {"steps": [repairer.feed(str(c)).to_dict() for c in data["chunks"]]}
        else:
            res = repair_partial_json(str(data["raw_text"])).to_dict()
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, JsonRepairError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
