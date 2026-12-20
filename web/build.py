"""Build the standalone Gomoku PWA (preview dist/web at /gomoku/)."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tarfile
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
DIST = ROOT / "dist" / "web"
SITE = DIST / "gomoku"
DOWNLOADS = ROOT / "dist" / "web-cache"

PYODIDE = "0.29.5"
CORE = f"pyodide-core-{PYODIDE}.tar.bz2"
CORE_SHA256 = "ab08aafc11a3c9a0fe73825eb2cec78bda9464348dd17414e7ec0132ef3451e8"
LICENSE_SHA256 = "1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5"
CPYTHON = "3.13.2"  # From the pinned Pyodide release's Makefile.envs.
CPYTHON_LICENSE_SHA256 = (
    "78b12c3a81360b357002334f0e70ea0e92eebf7a9b358805c03c48484945f3bb"
)
CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full"
LOCKFILE = "pyodide-lock.json"
RUNTIME = ("pyodide.mjs", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip")
GAME = (
    "__init__.py",
    "board.py",
    "score.py",
    "search.py",
    "model.py",
    "web_game.py",
    "policy15.npz",
)
ICONS = (
    "apple-touch-icon.png",
    "icon-192.png",
    "icon-512.png",
    "icon-maskable-512.png",
)


def download(url: str, name: str, sha256: str, *, offline: bool) -> bytes:
    target = DOWNLOADS / name
    data: bytes
    if target.is_file():
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() == sha256:
            return data
    if offline:
        relative = target.relative_to(ROOT)
        raise ValueError(f"Missing or corrupt {relative}; build online.")

    print(f"Downloading {name} …", flush=True)
    with urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"Unexpected SHA-256 for {url}")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=DOWNLOADS) as tmp:
        staged = Path(tmp) / name
        staged.write_bytes(data)
        staged.replace(target)
    return data


def bundle_runtime(out: Path, *, offline: bool) -> str:
    release = "https://github.com/pyodide/pyodide"
    core = download(
        f"{release}/releases/download/{PYODIDE}/{CORE}",
        CORE,
        CORE_SHA256,
        offline=offline,
    )
    out.mkdir()
    with tarfile.open(fileobj=BytesIO(core), mode="r:bz2") as archive:
        for name in (*RUNTIME, LOCKFILE):
            # Only read the exact regular files we intend to ship.
            member = archive.getmember(f"pyodide/{name}")
            if not member.isfile():
                raise ValueError(f"Invalid Pyodide archive member: {member.name}")
            source = archive.extractfile(member)
            assert source is not None
            with source, (out / name).open("wb") as dest:
                shutil.copyfileobj(source, dest)

    # loadPackage('numpy') uses the WASM wheel in Pyodide's lock, not uv.lock's
    # native desktop builds. Retain the original lock and its wheel checksum.
    numpy = json.loads((out / LOCKFILE).read_bytes())["packages"]["numpy"]
    wheel = numpy["file_name"]
    if Path(wheel).name != wheel or not wheel.endswith(".whl") or numpy["depends"]:
        raise ValueError("Unexpected NumPy wheel or dependencies in the Pyodide lock")
    (out / wheel).write_bytes(
        download(f"{CDN}/{wheel}", wheel, numpy["sha256"], offline=offline)
    )
    license_text = download(
        f"https://raw.githubusercontent.com/pyodide/pyodide/{PYODIDE}/LICENSE",
        f"pyodide-{PYODIDE}-LICENSE.txt",
        LICENSE_SHA256,
        offline=offline,
    )
    notice = f"Pyodide {PYODIDE} source: {release}/tree/{PYODIDE}\n\n"
    (out / "PYODIDE-LICENSE.txt").write_bytes(notice.encode() + license_text)
    cpython_license = download(
        f"https://raw.githubusercontent.com/python/cpython/v{CPYTHON}/LICENSE",
        f"cpython-{CPYTHON}-LICENSE.txt",
        CPYTHON_LICENSE_SHA256,
        offline=offline,
    )
    (out / "CPYTHON-LICENSE.txt").write_bytes(cpython_license)
    return f"Pyodide {PYODIDE}, NumPy {numpy['version']}"


def bundle_game(out: Path) -> None:
    with ZipFile(out, "w") as archive:
        for name in GAME:
            path = f"gomoku/{name}"
            # ZipInfo provides a fixed timestamp, independent of the checkout.
            archive.writestr(ZipInfo(path), (ROOT / path).read_bytes(), ZIP_DEFLATED)


def build_service_worker(out: Path) -> str:
    assets: dict[str, str] = {}
    for file in sorted(out.rglob("*")):
        if file.is_file() and file != out / "sw.js":
            digest = hashlib.sha256(file.read_bytes()).digest()
            assets[f"./{file.relative_to(out).as_posix()}"] = (
                f"sha256-{b64encode(digest).decode('ascii')}"
            )
    template = (WEB / "sw.js.in").read_text(encoding="utf-8")
    manifest = json.dumps(assets, indent=2)
    version = hashlib.sha256((manifest + template).encode()).hexdigest()[:20]
    (out / "sw.js").write_text(
        template.replace("@VERSION@", version).replace("@ASSETS@", manifest),
        encoding="utf-8",
        newline="\n",
    )
    return version


def build(*, offline: bool) -> None:
    # Include only site resources, never the builder, test fixtures or scratch files.
    sources = sorted(
        p
        for p in WEB.iterdir()
        if p.is_file()
        and p.suffix in {".html", ".css", ".js", ".mjs"}
        and not p.name.startswith(".")
        and p.name != "sw.js"
    )
    for required in ("index.html", "worker.js"):
        if WEB / required not in sources:
            raise FileNotFoundError(f"Missing browser source: web/{required}")

    DIST.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=DIST) as tmp:
        site = Path(tmp) / SITE.name
        (site / "icons").mkdir(parents=True)
        for source in (*sources, WEB / "manifest.webmanifest"):
            shutil.copyfile(source, site / source.name)
        for name in ICONS:
            shutil.copyfile(WEB / "icons" / name, site / "icons" / name)
        bundle_game(site / "game.zip")
        runtime = bundle_runtime(site / "runtime", offline=offline)
        version = build_service_worker(site)
        byte_size = sum(p.stat().st_size for p in site.rglob("*") if p.is_file())
        if SITE.exists():
            shutil.rmtree(SITE)
        site.replace(SITE)
    print(f"Built {SITE.relative_to(ROOT)}/ ({byte_size / 2**20:.1f} MiB)")
    print(f"{runtime}; offline cache version {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline", action="store_true", help="use verified local downloads only"
    )
    args = parser.parse_args()
    try:
        build(offline=args.offline)
    except (OSError, ValueError, tarfile.TarError) as error:
        parser.exit(1, f"web build: {error}\n")


if __name__ == "__main__":
    main()
