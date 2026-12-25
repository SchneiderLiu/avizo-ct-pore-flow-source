"""Batch entry point. Paths in a manifest are relative to its own directory."""

import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SCRIPTS = Path(__file__).resolve().parent / "avizo-ct-pore-flow" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import itertools

from local import local_cut
from pore import am, analyze
from projects import generate


def store(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def discover(root):
    """Read all reconstruction folders. A mismatched metadata file cannot calibrate a scan."""
    folders = sorted(
        d for d in root.iterdir() if d.is_dir() and d.name.lower().endswith("_recon")
    )
    found = []
    for d in folders:
        info = d / "Reconstruct.txt"
        values = {}
        if info.exists():
            values = dict(
                re.findall(
                    r"^(\w+)\s*=\s*([\d.eE+-]+)",
                    info.read_text(encoding="gbk", errors="replace"),
                    re.MULTILINE,
                )
            )
        for raw in sorted(d.iterdir()):
            if not raw.is_file() or raw.suffix.lower() != ".raw":
                continue
            match = re.search(
                r"ushort-(\d+)x(\d+)x(\d+)\.raw$", raw.name, re.IGNORECASE
            )
            xyz = list(map(int, match.groups())) if match else None
            mm = None
            if (
                xyz
                and list(map(str, xyz)) == [values.get("Voxel" + k) for k in "XYZ"]
                and "VoxelDis" in values
            ):
                mm = float(values["VoxelDis"])
            found.append(
                {"raw": str(raw.resolve()), "xyz": xyz, "mm": mm, "roi": None, "air": 0}
            )
    if not found:
        raise ValueError("No RAW files under *_Recon")
    return found


def validate(item, parent):
    raw = (parent / item["raw"]).resolve()
    for field, n in [("xyz", 3), ("roi", 5)]:
        a = item.get(field)
        if not isinstance(a, list) or len(a) != n or not all(type(t) is int for t in a):
            raise ValueError(f"{raw.name}: fill {field} with {n} integers")
    x, y, z = item["xyz"]
    cx, cy, r, start, stop = item["roi"]
    if (
        not item.get("mm")
        or not math.isfinite(float(item["mm"]))
        or float(item["mm"]) <= 0
    ):
        raise ValueError(f"{raw.name}: confirm voxel pitch in mm")
    if min(x, y, z) < 1 or raw.stat().st_size != 2 * x * y * z:
        raise ValueError(f"{raw.name}: byte count mismatch")
    if not (
        16 <= r <= min(cx, x - 1 - cx, cy, y - 1 - cy, 23000)
        and 0 <= start < stop - 1 < z
    ):
        raise ValueError(f"{raw.name}: invalid cylinder")
    slabs = item.get(
        "slabs", math.ceil((2 * r + 1) ** 2 * (stop - start) / 1_000_000_000)
    )
    if type(slabs) is not int or not 1 <= slabs <= (stop - start) // 2:
        raise ValueError("Invalid slab count")
    preview = raw.with_name(f"FdkRecon-ImageXY_{z // 2}.png")
    corr = None
    if preview.exists():
        ct = np.memmap(raw, dtype="<u2", mode="r", shape=(z, y, x))
        with Image.open(preview) as im:
            ref = np.asarray(im.convert("L"))
        if ref.shape != (y, x):
            raise ValueError("Preview dimensions mismatch")
        corr = float(np.corrcoef(ct[z // 2].ravel(), ref.ravel())[0, 1])
        if not corr > 0.99:
            raise ValueError(
                f"{raw.name}: check orientation or byte order ({corr:.4f})"
            )
    return dict(
        **{
            **item,
            "raw": str(raw),
            "mm": float(item["mm"]),
            "slabs": slabs,
            "preview_correlation": corr,
        }
    )


def split_am(out, job):
    """Slabs are for Avizo verification only. Connectivity always uses the whole ROI."""
    cx, cy, r, z0, z1 = job["roi"]
    shape = (z1 - z0, 2 * r + 1, 2 * r + 1)
    bounds = np.linspace(0, shape[0], job["slabs"] + 1, dtype=int)
    for k, (lo, hi) in enumerate(itertools.pairwise(bounds), 1):
        dest = out / f"S{k}"
        dest.mkdir()
        for name, label, dt in [
            ("Pore", "Pore", "u1"),
            ("ROI", "Interior", "u1"),
            ("CT", None, "<u2"),
        ]:
            path = out / (name + ".am")
            volume = np.memmap(
                path,
                dtype=dt,
                offset=path.stat().st_size - math.prod(shape) * np.dtype(dt).itemsize,
                mode="r",
                shape=shape,
            )
            with am(
                dest / path.name,
                (hi - lo, *shape[1:]),
                job["mm"],
                (cx - r, cy - r, z0 + lo),
                label,
            ) as f:
                for t in range(lo, hi, 16):
                    f.write(volume[t : min(hi, t + 16)])
        shutil.copy2(SCRIPTS / "Analyze.hx", dest)


def run(manifest, out, stream=False, local=False):
    jobs = [
        validate(item, manifest.parent)
        for item in json.loads(manifest.read_text(encoding="utf-8-sig"))
    ]
    if not jobs:
        raise ValueError("Empty manifest")
    if len({os.path.normcase(job["raw"]) for job in jobs}) != len(jobs):
        raise ValueError("Duplicate input")
    out.mkdir(parents=True, exist_ok=False)
    for n, job in enumerate(jobs, 1):
        job["id"] = f"job{n:03d}"
    store(out / "manifest.json", jobs)
    generate(out, [j["id"] for j in jobs])
    for job in jobs:
        dst = out / job["id"]
        print(job["id"], Path(job["raw"]).name, flush=True)
        args = argparse.Namespace(
            raw=Path(job["raw"]),
            out=dst,
            mm=job["mm"],
            xyz=job["xyz"],
            roi=job["roi"],
            levels=job.get("levels", [0.5, 0.4, 0.6, 0.7]),
            air=float(job.get("air", 0)),
            stream=stream,
            repair_center=job.get("repair_center", False),
        )
        row = analyze(args)
        if job["slabs"] > 1:
            split_am(dst, job)
        else:
            shutil.copy2(SCRIPTS / "Analyze.hx", dst)
        if local and not row["paths"]:
            status = local_cut(dst)
            print("Local cut:", status)
            if status == "created":
                shutil.copy2(SCRIPTS / "LocalFlow.hx", dst)
        (dst / "ready").write_text("done", encoding="ascii")
    export(out, out / "summary.csv")


def export(root, dest):
    """Report resolved face connectivity only, never promote local k to bulk permeability."""
    items = json.loads((root / "manifest.json").read_text(encoding="utf-8-sig"))
    rows = []
    for item in items:
        key = item["id"]
        if not re.fullmatch("job[0-9]+", key):
            raise ValueError("Invalid job ID")
        sub = root / key
        if not (sub / "ready").is_file():
            raise ValueError(f"{key}: incomplete job")
        with (sub / "summary.csv").open(encoding="utf-8-sig", newline="") as f:
            row = next(csv.DictReader(f))
        raw = Path(item["raw"])
        label = f"{raw.parent.name}/{raw.name}"
        if label.lstrip().startswith(("=", "+", "-", "@")):
            label = "'" + label
        pct = 100 * int(row["pore"]) / int(row["ROI"])
        if int(row["neighbors"]) != 6 or not math.isclose(pct, float(row["percent"])):
            raise ValueError("Inconsistent primary result")
        paths = int(row["paths"])
        state = (
            f"Z向贯通（{paths}个贯通域，未求整样渗透率）"
            if paths
            else "分析区Z向未见贯通（不代表实测渗透率为零）"
        )
        rows.append([label, f"{pct:.6f}%", state])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["文件名", "孔隙率", "渗流情况"])
        w.writerows(rows)
    print(dest)


def demo(base, stream=False):
    base.mkdir(parents=True, exist_ok=False)
    jobs = []
    for name in ("through", "closed"):
        f = base / (name + "_Recon") / "FdkRecon-ushort-65x65x40.raw"
        f.parent.mkdir()
        a = np.full((40, 65, 65), 48000, dtype="<u2")
        a[slice(None) if name == "through" else slice(8, 32), 30:35, 42:47] = 0
        a.tofile(f)
        jobs.append(
            {
                "raw": f.relative_to(base).as_posix(),
                "xyz": [65, 65, 40],
                "mm": 0.04,
                "roi": [32, 32, 28, 0, 40],
            }
        )
    store(base / "demo.json", jobs)
    run(base / "demo.json", base / "results", stream, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fields, helptext in [
        ("demo", ["out"], "Create two synthetic scans and run analysis"),
        ("scan", ["root", "manifest"], "Index RAWs in *_Recon folders"),
        ("run", ["manifest", "out"], "Analyze a reviewed manifest"),
        ("export", ["root", "csv"], "Rebuild the three-column CSV in a new file"),
    ]:
        cmd = sub.add_parser(name, help=helptext)
        for field in fields:
            cmd.add_argument(field, type=Path)
        if name in ("demo", "run"):
            cmd.add_argument(
                "--stream",
                action="store_true",
                help="Use the separately compiled C++ engine",
            )
        if name == "run":
            cmd.add_argument(
                "--local",
                action="store_true",
                help="Prepare an optional cut through a pore for XLab",
            )
    p = parser.parse_args()
    try:
        if p.command == "demo":
            demo(p.out, p.stream)
        elif p.command == "scan":
            store(p.manifest, discover(p.root))
        elif p.command == "run":
            run(p.manifest, p.out, p.stream, p.local)
        else:
            export(p.root, p.csv)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
