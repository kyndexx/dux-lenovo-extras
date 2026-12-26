"""Build or check the system Dux plugin package on a workstation."""

import argparse
import ast
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import tarfile


ROOT = Path(__file__).resolve().parents[1]
NAME = "tb522fu-dux-lenovo-extras"
VERSION = "0.2.2.r7a976af-1"
BUILD_EPOCH = 1798270251  # Reference package builddate, in seconds since the Unix epoch.
PLUGINS = {
    "lenovoExtras": ("LenovoExtrasDaemon.qml", "LenovoExtrasSettings.qml", "LenovoExtrasWidget.qml"),
    "lenovoKbdLight": ("LenovoKbdLightWidget.qml",),
    "lenovoRingLight": ("LenovoRingLightWidget.qml",),
}


def text_bytes(path):
    # A Git for Windows checkout may use CRLF even when the blobs use LF.
    return path.read_bytes().replace(b"\r\n", b"\n")


def payload():
    files = {}
    for plugin, widgets in PLUGINS.items():
        source = ROOT if plugin == "lenovoExtras" else ROOT / "companions" / plugin
        dest = f"etc/xdg/quickshell/dms-plugins/{plugin}"
        for filename in ("plugin.json", *widgets):
            files[f"{dest}/{filename}"] = (0o644, text_bytes(source / filename))
        if json.loads(files[f"{dest}/plugin.json"][1])["id"] != plugin:
            raise ValueError(f"Unexpected plugin ID for {plugin}")

    helper = text_bytes(ROOT / "lenovo-extras-ctl")
    ast.parse(helper, filename="lenovo-extras-ctl")
    files["usr/local/bin/lenovo-extras-ctl"] = (0o755, helper)
    rules = text_bytes(ROOT / "70-lenovo-extras.rules")
    # Pin the reviewed permissions independently of future upstream rule changes.
    if hashlib.sha256(rules).hexdigest() != "7e38304d7af1cb6f92c52a7e6fd937eb93a141c6535b1d6d941d20159de72ce3":
        raise ValueError("Review the udev permissions before updating the rule digest")
    files["etc/udev/rules.d/70-lenovo-extras.rules"] = (0o644, rules)
    return files


def entries(epoch):
    files = payload()
    size = sum(len(data) for _, data in files.values())
    info = f"""pkgname = {NAME}
pkgbase = {NAME}
pkgver = {VERSION}
pkgdesc = Y900 Lenovo Dux controls for the system plugin path
url = https://github.com/KIDult2226/y900-porting
builddate = {epoch}
packager = TB522FU Local Build
size = {size}
arch = any
license = custom
depend = python
depend = systemd
depend = y900-porting-services
provides = dux-lenovo-extras=0.2.2
conflict = dux-lenovo-extras
"""
    for filename in list(files):
        for parent in PurePosixPath(filename).parents:
            if parent != PurePosixPath("."):
                files[str(parent)] = (0o755, None)
    members = [(".PKGINFO", (0o644, info.encode())), *sorted(files.items())]
    mtree = ["#mtree"]
    for name, (mode, data) in members:
        line = f"./{name} time={epoch}.0 mode={mode:o} uid=0 gid=0"
        if data is None:
            line += " type=dir"
        else:
            line += f" type=file size={len(data)} sha256digest={hashlib.sha256(data).hexdigest()}"
        mtree.append(line)
    manifest = gzip.compress(("\n".join(mtree) + "\n").encode(), mtime=0)
    members.insert(1, (".MTREE", (0o644, manifest)))
    return members


def build(path, epoch):
    members = entries(epoch)
    with path.open("xb") as out, gzip.GzipFile(
        filename=path.name, mode="wb", fileobj=out, mtime=epoch, compresslevel=6
    ) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as archive:
            for name, (mode, data) in members:
                member = tarfile.TarInfo(name)
                member.mtime = epoch
                member.mode = mode
                member.uname = member.gname = "root"
                if data is None:
                    member.type = tarfile.DIRTYPE
                    archive.addfile(member)
                else:
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))


def verify(path):
    with tarfile.open(path, "r:gz") as archive:
        expected = dict(entries(archive.getmember(".PKGINFO").mtime))
        for member in archive:
            if member.name not in expected:
                raise ValueError(f"Unexpected or duplicate entry {member.name}")
            mode, data = expected.pop(member.name)
            if member.uid or member.gid or member.mode != mode:
                raise ValueError(f"Wrong ownership or permissions for {member.name}")
            if data is None:
                if not member.isdir():
                    raise ValueError(f"Expected directory {member.name}")
                continue
            if not member.isfile():
                raise ValueError(f"Expected regular file {member.name}")
            actual = archive.extractfile(member).read()
            if member.name == ".MTREE":
                actual, data = gzip.decompress(actual), gzip.decompress(data)
            if actual != data:
                raise ValueError(f"Content mismatch for {member.name}")
        if expected:
            raise ValueError(f"Missing entries {sorted(expected)}")
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, metavar="PACKAGE")
    parser.add_argument("--out", type=Path, default=Path.cwd(), help="Existing output directory")
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
    else:
        target = args.out / f"{NAME}-{VERSION}-any.pkg.tar.gz"
        build(target, int(os.environ.get("SOURCE_DATE_EPOCH", BUILD_EPOCH)))
        verify(target)
