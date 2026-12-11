"""
safejson.py – Safe JSON wrapper
Wraps stdlib `json` with sensible defaults:
  - ensure_ascii=False  (preserves Unicode characters)
  - Tolerates common encoding issues on loads/load
All public functions mirror the stdlib json API exactly so this module
can be used as a drop-in replacement: `import safejson as json`
"""
import json as _json

# Re-export the exception so callers can catch safejson.JSONDecodeError
JSONDecodeError = _json.JSONDecodeError


def loads(s, **kwargs):
    """Load JSON from a string, tolerating bytes input."""
    if isinstance(s, (bytes, bytearray)):
        s = s.decode("utf-8", errors="replace")
    return _json.loads(s, **kwargs)


def load(fp, **kwargs):
    """Load JSON from a file-like object."""
    return _json.load(fp, **kwargs)


def dumps(obj, ensure_ascii=False, **kwargs):
    """Serialize obj to a JSON-formatted string (Unicode preserved by default)."""
    return _json.dumps(obj, ensure_ascii=ensure_ascii, **kwargs)


def dump(obj, fp, ensure_ascii=False, **kwargs):
    """Serialize obj as a JSON-formatted stream to fp (Unicode preserved by default)."""
    return _json.dump(obj, fp, ensure_ascii=ensure_ascii, **kwargs)
