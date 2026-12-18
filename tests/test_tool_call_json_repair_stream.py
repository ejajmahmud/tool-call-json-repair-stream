"""Unit tests for tool-call-json-repair-stream."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tool_call_json_repair_stream import (
    JsonRepairError,
    StreamingJsonRepairer,
    repair_partial_json,
)
from tool_call_json_repair_stream.cli import main as cli_main


class TestToolCallJsonRepairStream(unittest.TestCase):
    def test_repairs_unclosed_string_escape_and_containers(self) -> None:
        res = repair_partial_json('{"cmd": "echo hi\\')
        self.assertFalse(res.is_complete)
        self.assertEqual(res.parsed, {"cmd": "echo hi"})
        self.assertIn("DROP_DANGLING_ESCAPE", res.repairs_applied)
        self.assertIn("CLOSE_STRING", res.repairs_applied)

    def test_repairs_single_quotes_and_trailing_commas(self) -> None:
        res = repair_partial_json("{'a': [1, 2,], 'b': 'ok',}")
        self.assertEqual(res.parsed, {"a": [1, 2], "b": "ok"})
        self.assertIn("NORMALIZE_SINGLE_QUOTES", res.repairs_applied)
        self.assertIn("STRIP_TRAILING_COMMAS", res.repairs_applied)

    def test_repairs_dangling_key_and_partial_boolean(self) -> None:
        res_key = repair_partial_json('{"path": "a.py", "dry_run"')
        self.assertEqual(res_key.parsed, {"path": "a.py", "dry_run": None})
        res_bool = repair_partial_json('{"ok": tr')
        self.assertEqual(res_bool.parsed, {"ok": True})

    def test_streaming_repairer_transitions_to_complete(self) -> None:
        sr = StreamingJsonRepairer()
        s1 = sr.feed('{"items": [1, ')
        self.assertEqual(s1.completion_state, "repaired_partial")
        self.assertEqual(s1.parsed, {"items": [1]})
        s2 = sr.feed("2]}")
        self.assertTrue(s2.is_complete)
        self.assertEqual(s2.completion_state, "complete")
        self.assertEqual(s2.parsed, {"items": [1, 2]})

    def test_empty_input_and_invalid_type(self) -> None:
        empty = repair_partial_json("   ")
        self.assertEqual(empty.completion_state, "empty")
        self.assertEqual(empty.parsed, {})
        with self.assertRaises(JsonRepairError):
            repair_partial_json(123)  # type: ignore[arg-type]

    def test_cli_demo_and_input_file(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["demo"])
        self.assertEqual(len(parsed["steps"]), 4)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "frag.json"
            p.write_text(json.dumps({"raw_text": '{"k": [1, 2'}), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(out.getvalue())["parsed"], {"k": [1, 2]})
