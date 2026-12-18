"""Tool Call JSON Repair Stream: repairs truncated/malformed streaming JSON tool arguments."""
from .core import (
    JsonRepairError,
    RepairResult,
    StreamingJsonRepairer,
    repair_partial_json,
)

__version__ = "0.1.0"
__all__ = [
    "JsonRepairError",
    "RepairResult",
    "StreamingJsonRepairer",
    "repair_partial_json",
]
