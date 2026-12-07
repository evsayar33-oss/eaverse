"""Bounded, lossless PAPER snapshot transport, also used by the read-only audit."""

import gzip
import hashlib
import io
import json
import re

ASSET = re.compile(r"paper-panel-([0-9]{12})-([0-9]{4})-([0-9a-f]{64})\.json(?:\.gz)?")
MAX_BYTES = 16 * 1024 * 1024  # remote transfer limit, unchanged
MAX_DECODED_BYTES = 64 * 1024 * 1024  # bound the full projection before encoding and after decoding


def panel_assets(release):
    return sorted(
        (item for item in release["assets"]
         if item.get("state", "uploaded") == "uploaded" and ASSET.fullmatch(item["name"])),
        key=lambda item: item["name"], reverse=True,
    )


def encode_snapshot(payload):
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_DECODED_BYTES:
        raise ValueError("PAPER panel decoded data exceeds its size limit")
    if len(raw) <= MAX_BYTES:
        return raw, ".json"
    packed = gzip.compress(raw, compresslevel=6, mtime=0)
    if len(packed) > MAX_BYTES:
        raise ValueError("PAPER panel transfer exceeds its size limit")
    return packed, ".json.gz"


def decode_snapshot(name, content):
    match = ASSET.fullmatch(name)
    if match is None or len(content) > MAX_BYTES or hashlib.sha256(content).hexdigest() != match.group(3):
        raise ValueError("PAPER panel checksum or transfer size is invalid")
    if name.endswith(".gz"):
        with gzip.GzipFile(fileobj=io.BytesIO(content), mode="rb") as uncompressed:
            content = uncompressed.read(MAX_DECODED_BYTES + 1)
    if len(content) > MAX_DECODED_BYTES:
        raise ValueError("PAPER panel decoded data exceeds its size limit")
    payload = json.loads(content)
    if not isinstance(payload, dict) or payload.get("schema") != 1 or not isinstance(payload.get("entries"), list):
        raise ValueError("PAPER panel schema is invalid")
    return payload
