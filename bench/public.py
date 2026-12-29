"""Convert real files that others published, and check their size. Needs a network connection.

    python bench/public.py

The files are kept in bench/.cache, never in the repository. A download is only opened if its
SHA-256 is the one recorded here, so a file that changes at its source is reported, not used.
"""

import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from score import convert, judge

CACHE = Path(__file__).parent / ".cache"
LARGEST = 100_000_000  # bytes, for a download or a file in a zip
INCH = 0.0254

# name: (address, SHA-256)
FILES = {
    "nist-pmi.zip": (
        "https://www.nist.gov/document/nist-pmi-step-files",
        "8fa78429e6d8d9b0d7681d223b6aa9ec98c3772185c55b1a0e3679b21c181911",
    ),
    "floorplan.dxf": (
        (
            "https://raw.githubusercontent.com/jscad/sample-files/"
            "a7daf5a68f2d4d9439b1259d5d34d27a510ba2ae/dxf/dxf-parser/floorplan.dxf"
        ),
        "6d761ecb1ab59664425eb1dcc6837a12611536c8e03e3f7855951a76786d159c",
    ),
}

# (file, member of the zip, options, expected result)
CHECKS = [
    # The corner points listed in the STEP text span 800 x 450 x 150 mm.
    (
        "nist-pmi.zip",
        "NIST-PMI-STEP-Files/AP203 geometry only/nist_ctc_01_asme1_rd.stp",
        [],
        {"size": (0.8, 0.45, 0.15), "parts": 1},
    ),
    # The same part in the newer format, with annotations.
    (
        "nist-pmi.zip",
        "NIST-PMI-STEP-Files/nist_ctc_01_asme1_ap242-e1.stp",
        [],
        {"size": (0.8, 0.45, 0.15), "parts": 1},
    ),
    # The plan's own dimensions: 58 ft wide plus 100 in for the deck, and 47 ft deep. Its header
    # says mm, but it is in inches.
    (
        "floorplan.dxf",
        None,
        ["--units", "in", "--walls", "--layers", "*A-WALL"],
        {"size": ((58 * 12 + 100) * INCH, 47 * 12 * INCH, 2.4)},
    ),
]


def fetch(name):
    """Return the path of a cached or downloaded file whose hash is right."""
    address, wanted = FILES[name]
    path = CACHE / name
    if not path.is_file():
        request = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0 (bench)"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            data = reply.read(LARGEST + 1)
        if hashlib.sha256(data).hexdigest() != wanted:
            raise ValueError(f"{address} is not the file it was: its SHA-256 differs")
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != wanted:
        raise ValueError(f"{path} is damaged; delete it to download it again")
    return path


def unpack(archive, member, folder):
    """Copy one member out, under a name of our own: never extract to paths a zip chooses."""
    with zipfile.ZipFile(archive) as package:
        if package.getinfo(member).file_size > LARGEST:
            raise ValueError(f"{member} is too large")
        target = folder / f"member{Path(member).suffix}"
        with package.open(member) as source, target.open("wb") as copy:
            shutil.copyfileobj(source, copy)
    return target


def main():
    failed = 0
    for name, member, options, expect in CHECKS:
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            try:
                path = fetch(name)
                source = unpack(path, member, folder) if member else path
                problems = judge(expect, *convert(source, folder / "converted", options))
            except (OSError, ValueError, KeyError) as error:
                problems = [str(error)]
        failed += bool(problems)
        label = Path(member or name).name
        print(f"{'FAIL' if problems else 'pass'}  {label:32}  {'; '.join(problems)}".rstrip())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
