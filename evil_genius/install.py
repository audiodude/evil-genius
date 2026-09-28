"""Read-only discovery by default only with --inspect; explicit manual install gate."""

import argparse
import json
import plistlib
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .contracts import SUPPORTED_LIVE


class InstallError(RuntimeError):
    pass


def inspect_installation(preferences=None, applications=None):
    preferences = (
        Path(preferences) if preferences else Path.home() / "Library" / "Preferences" / "Ableton"
    )
    applications = Path(applications) if applications else Path("/Applications")
    bundles = []
    for bundle in sorted(applications.glob("Ableton Live*.app")):
        try:
            with (bundle / "Contents" / "Info.plist").open("rb") as stream:
                info = plistlib.load(stream)
            full = info.get("CFBundleShortVersionString", "unknown")
            bundles.append(
                {
                    "bundle": str(bundle),
                    "version": full,
                    "supported": full.split(" ", 1)[0] == SUPPORTED_LIVE and "Suite" in bundle.name,
                }
            )
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    configs = []
    for config in preferences.glob("Live */Library.cfg"):
        match = re.fullmatch(r"Live (\d+)\.(\d+)(?:\.(\d+))?", config.parent.name)
        if not match:
            continue  # Never select a beta's saved library implicitly.
        version = tuple(int(part or 0) for part in match.groups())
        if version > tuple(map(int, SUPPORTED_LIVE.split("."))):
            continue
        configs.append((version, config))
    if not configs:
        raise InstallError(
            "No supported stable Live Library.cfg found; launch Suite and save its library configuration first"
        )
    _, config = max(configs, key=lambda item: item[0])
    try:
        root = ET.parse(config).getroot()
        project = root.find("./ContentLibrary/UserLibrary/LibraryProject")
        if project is None:
            raise InstallError("Saved Live library configuration has no User Library project")
        parent = project.find("ProjectPath")
        name = project.find("ProjectName")
        if parent is None or name is None or not parent.get("Value") or not name.get("Value"):
            raise InstallError("User Library path is unavailable in saved configuration")
        name_value = name.get("Value")
        if Path(name_value).name != name_value or name_value in (".", ".."):
            raise InstallError("Invalid User Library project name")
        library = Path(parent.get("Value")).expanduser() / name_value
        if not library.is_absolute() or not library.is_dir():
            raise InstallError("Configured User Library does not exist: " + str(library))
    except (OSError, ET.ParseError) as error:
        raise InstallError("Cannot read saved User Library configuration") from error
    destination = library / "Remote Scripts" / "EvilGenius"
    return {
        "applications": bundles,
        "configuration": str(config),
        "user_library": str(library),
        "destination": str(destination),
        "already_installed": destination.exists(),
        "supported_bundle_found": any(bundle["supported"] for bundle in bundles),
        "library_evidence": "Latest saved stable configuration, not a running-instance handshake",
    }


def install(report, saved_work=False, source_root=None):
    if not saved_work:
        raise InstallError("Installation requires explicit confirmation that work is saved")
    if not report["supported_bundle_found"]:
        raise InstallError(
            "Exact supported Suite " + SUPPORTED_LIVE + " application was not discovered"
        )
    source_root = Path(source_root) if source_root else Path(__file__).resolve().parent.parent
    source = source_root / "remote_script" / "evil_genius"
    canonical = source_root / "evil_genius"
    required = [source / "__init__.py", source / "surface.py"]
    shared = [
        canonical / name
        for name in ("contracts.py", "semantics.py", "live_adapter.py", "bridge.py")
    ]
    if not all(path.is_file() for path in required + shared):
        raise InstallError("Distribution is missing canonical Remote Script sources")
    destination = Path(report["destination"])
    if destination.exists() or destination.is_symlink():
        raise InstallError(
            "EvilGenius destination already exists; preserve it and remove or relocate it manually before reinstalling"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".EvilGenius-", dir=destination.parent))
    try:
        for path in required:
            shutil.copy2(path, staging / path.name)
        private = staging / "_engine"
        private.mkdir()
        (private / "__init__.py").write_text(
            '"""Private canonical engine package, copied by evil-genius-install."""\n'
        )
        for path in shared:
            shutil.copy2(path, private / path.name)
        staging.rename(destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Install EvilGenius into Live's configured User Library"
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Read-only discovery; never creates directories or copies files",
    )
    parser.add_argument(
        "--saved-work",
        action="store_true",
        help="Explicitly confirm that all current Live work has been saved",
    )
    args = parser.parse_args(argv)
    try:
        report = inspect_installation()
        if args.inspect:
            print(json.dumps(report, indent=2))
            return 0
        confirmed = args.saved_work
        if not confirmed and sys.stdin.isatty():
            confirmed = (
                input(
                    "Save all Live work. Type 'saved' to install into the discovered User Library: "
                ).strip()
                == "saved"
            )
        destination = install(report, saved_work=confirmed)
        print("Installed " + str(destination))
        print(
            "Manually launch/restart Suite "
            + SUPPORTED_LIVE
            + ", open Link, Tempo & MIDI settings, and select EvilGenius in an unused Control Surface slot. Preserve existing assignments. No MIDI hardware is required."
        )
        print(
            "Open a disposable set. The bridge remains mutation-gated until explicit current-session confirmation. Run python -m evil_genius.bridge for the read-only production probe."
        )
        return 0
    except InstallError as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
