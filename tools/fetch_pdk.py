"""Provides the ASAP7 7 nm predictive cell library (BSD-3-Clause, see pdk/LICENSE.asap7) as one Liberty file.

    python tools/fetch_pdk.py [target]            # unpacks the copy in this repository
    python tools/fetch_pdk.py --rebuild [target]  # makes that copy again from the original five files

One file is easier to pass to every tool, and leaving out the largest complex gates cuts the load time to a third.
"""

from __future__ import annotations

import gzip
import hashlib
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

COMMIT = "6db6cc307fd04ad079d3a15853842e99ec4704bf"
BASE = (
    "https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/"
    f"{COMMIT}/flow/platforms/asap7/lib/NLDM/asap7sc7p5t_"
)
FILES = [
    "SIMPLE_RVT_TT_nldm_211120.lib.gz",
    "INVBUF_RVT_TT_nldm_220122.lib.gz",
    "SEQ_RVT_TT_nldm_220123.lib",
    "AO_RVT_TT_nldm_211120.lib.gz",
    "OA_RVT_TT_nldm_211120.lib.gz",
]
MAX_INPUTS = 4
PACKED = Path(__file__).resolve().parents[1] / "pdk" / "asap7_rvt_tt.lib.gz"


def statements(body: str) -> list[str]:
    """Splits the inside of a Liberty group into its direct attributes and groups."""
    out, depth, start, quoted = [], 0, 0, False
    for i, char in enumerate(body):
        if char == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                out.append(body[start : i + 1].strip())
                start = i + 1
        elif char == ";" and depth == 0:
            out.append(body[start : i + 1].strip())
            start = i + 1
    return [s for s in out if s and s != ";"]


def merge(texts: list[str]) -> str:
    head: list[str] = []
    groups: dict[str, str] = {}
    for n, text in enumerate(texts):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        body = text[text.index("{") + 1 : text.rindex("}")]
        for statement in statements(body):
            if "{" not in statement:
                if n == 0:
                    head.append(statement)
                continue
            key = re.sub(r"\s+", "", statement[: statement.index("{")])
            if key.startswith("cell("):
                inputs = len(re.findall(r"direction\s*:\s*\"?input", statement))
                if inputs > MAX_INPUTS and "ff (" not in statement and "ff(" not in statement:
                    continue
            groups.setdefault(key, statement)
    return "library (asap7_rvt_tt) {\n" + "\n".join([*head, *groups.values()]) + "\n}\n"


def download(url: str, attempts: int = 6) -> bytes:
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=120) as response:
                data: bytes = response.read()
                return data
        except (urllib.error.URLError, TimeoutError, ConnectionError):  # The file host refuses connections when it is busy.
            if attempt == attempts - 1:
                raise
            time.sleep(3 * 2**attempt)
    raise AssertionError("unreachable")


def main(target: Path) -> None:
    texts = []
    for name in FILES:
        data = download(BASE + name)
        texts.append((gzip.decompress(data) if name.endswith(".gz") else data).decode("utf-8", errors="replace"))
    merged = merge(texts)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(merged, encoding="utf-8", newline="\n")
    cells = len(re.findall(r"^\s*cell\s*\(", merged, re.M))
    print(f"{target}: {cells} cells, {len(merged) / 1e6:.1f} MB, sha256 {hashlib.sha256(merged.encode()).hexdigest()[:16]}")


if __name__ == "__main__":
    arguments = [a for a in sys.argv[1:] if a != "--rebuild"]
    output = Path(arguments[0] if arguments else "pdk/asap7_rvt_tt.lib")
    if "--rebuild" in sys.argv:
        main(output)
        PACKED.write_bytes(gzip.compress(output.read_bytes(), 9, mtime=0))
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(gzip.decompress(PACKED.read_bytes()))
        print(f"{output}: {output.stat().st_size / 1e6:.1f} MB")
