"""Convert every case in cases.py with the real command line and score the results.

    python bench/score.py [NAME_PATTERN ...]

Exits non-zero if a supported case fails, or if there are fewer of them than bench/baseline.json says.
"""

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatch
from pathlib import Path

import numpy as np
import trimesh

HERE = Path(__file__).parent
OUT = HERE / "out"
TIMEOUT = 300  # seconds for one conversion
WORKERS = 4  # each conversion loads numpy and a CAD kernel; more at once can run out of memory
# Messages about our own code or its libraries tell a user nothing about their file.
INTERNAL = "No module named|out of bounds|has no attribute|NoneType|not subscriptable"


def read_glb(path):
    """World-space meshes by node name, as a viewer would see them."""
    scene = trimesh.load_scene(path)
    meshes = {}
    for node in scene.graph.nodes_geometry:
        matrix, geometry = scene.graph[node]
        mesh = scene.geometry[geometry].copy()
        mesh.apply_transform(matrix)
        mesh.merge_vertices(merge_tex=True, merge_norm=True)
        meshes[node] = mesh
    return meshes


def judge(expect, code, stderr, meshes):
    """Compare one conversion with what is expected of it. Return a list of problems.

    size is (plan x, plan y, height) and volume a total, in metres. GLB is Y-up. error is a regular
    expression for the printed message, and means that the conversion must fail. says is one for a note
    or warning that must come with the model. area is the total surface, which shows overlapping faces.
    """
    last = (stderr.strip().splitlines() or ["no message"])[-1]
    if "Traceback" in stderr:
        return [f"crashed: {last}"]
    if "error" in expect:
        if code == 0:
            return ["converted without an error"]
        found = re.search(rf"^error: .*{expect['error']}", stderr, re.MULTILINE)
        return [] if found and not re.search(INTERNAL, last) else [f"unclear error: {last}"]
    if code != 0:
        return [last]

    problems = []
    if "size" in expect:
        bounds = np.array([m.bounds for m in meshes.values()])
        x, up, y = np.ptp([bounds[:, 0].min(axis=0), bounds[:, 1].max(axis=0)], axis=0)
        if not np.allclose((x, y, up), expect["size"], rtol=0, atol=expect.get("tolerance", 1e-3)):
            wanted = " x ".join(f"{v:.4g}" for v in expect["size"])
            problems.append(f"size {x:.4g} x {y:.4g} x {up:.4g}, not {wanted}")
    if "parts" in expect and len(meshes) != expect["parts"]:
        problems.append(f"{len(meshes)} parts, not {expect['parts']}")
    if "names" in expect and set(meshes) != expect["names"]:
        problems.append(f"named {sorted(meshes)}, not {sorted(expect['names'])}")
    if "volume" in expect:  # implies closed surfaces that face outwards
        leaky = [name for name, mesh in meshes.items() if not mesh.is_watertight]
        volume = 0 if leaky else sum(mesh.volume for mesh in meshes.values())
        if leaky:
            problems.append(f"not watertight: {', '.join(leaky)}")
        elif not np.isclose(volume, expect["volume"], rtol=0.01):
            problems.append(f"volume {volume:.4g}, not {expect['volume']:.4g}")
    if "area" in expect:
        area = sum(mesh.area for mesh in meshes.values())
        if not np.isclose(area, expect["area"], rtol=0.01):
            problems.append(f"surface {area:.4g} m2, not {expect['area']:.4g}")
    if "says" in expect and not re.search(expect["says"], stderr):
        problems.append(f"no message like {expect['says']!r}")
    for height, area in expect.get("sections", {}).items():
        cuts = [
            m.section(plane_origin=[0, height, 0], plane_normal=[0, 1, 0]) for m in meshes.values()
        ]
        found = sum(cut.to_2D()[0].area for cut in cuts if cut)
        if not np.isclose(found, area, rtol=0.01):
            problems.append(f"{found:.4g} m2 of wall at {height} m up, not {area:.4g}")
    return problems


def convert(source, out, args=()):
    """Run the command line on one file. Return (exit code, stderr, meshes)."""
    command = [sys.executable, "-m", "blueprint2glb.cli", "convert", str(source), *args]
    try:
        run = subprocess.run(
            [*command, "-o", str(out)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 1, f"no result after {TIMEOUT} seconds", {}
    if run.returncode:
        return run.returncode, run.stderr or f"exit code {run.returncode}", {}
    (glb,) = out.glob("*.glb")
    return 0, run.stderr, read_glb(glb)


def attempt(case):
    folder = OUT / case.name
    folder.mkdir()
    source = case.make(folder)
    try:
        result = convert(source, folder / "converted", case.args)
    except (OSError, ValueError, LookupError, TypeError) as error:
        return [f"unreadable result: {error!r}"]
    return judge(case.expect, *result)


def verdict(supported, passed, wanted):
    """Why the run as a whole fails, or None."""
    if passed < supported:
        return f"{supported - passed} supported cases fail"
    if supported < wanted:
        return f"only {supported} supported cases; baseline.json has {wanted}"
    return None


def main(patterns):
    from cases import CASES

    sys.stdout.reconfigure(errors="backslashreplace")  # names in a Windows console
    cases = [c for c in CASES if not patterns or any(fnmatch(c.name, p) for p in patterns)]
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(zip(cases, pool.map(attempt, cases), strict=True))

    total, passed = Counter(), Counter()
    for case, problems in results:
        total[case.status] += 1
        passed[case.status] += not problems
        mark = "pass" if not problems else "FAIL" if case.status == "supported" else "todo"
        print(f"{mark}  {case.status:9}  {case.name:27}  {'; '.join(problems)}".rstrip())
    score = round(100 * passed.total() / max(total.total(), 1), 1)
    print(
        f"\nscore {score}: supported {passed['supported']}/{total['supported']}, "
        f"backlog {passed['backlog']}/{total['backlog']}"
    )
    rows = [{"case": c.name, "status": c.status, "problems": p} for c, p in results]
    text = json.dumps({"score": score, "cases": rows}, indent=2, ensure_ascii=False)
    (OUT / "results.json").write_text(text, encoding="utf-8")

    wanted = 0 if patterns else json.loads((HERE / "baseline.json").read_text())["supported"]
    failure = verdict(total["supported"], passed["supported"], wanted)
    if failure:
        print(f"failed: {failure}")
    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
