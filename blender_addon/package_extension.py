"""Stage the Blender extension with the application's canonical FBX modules.

Usage from the repository root::

    .venv/Scripts/python.exe blender_addon/package_extension.py --destination <empty-dir>
    blender --command extension build --source-dir <empty-dir> --output-dir <dist>

The add-on does not carry a second FBX writer. Staging copies the exact pure
Python package files used by the desktop application into the extension bundle.
"""

import argparse
import shutil
import tempfile
from pathlib import Path

_ADDON_SOURCE = Path("blender_addon/aimation_transpose")
_SHARED_FILES = (
    "aimation_actor/__init__.py",
    "aimation_actor/core/__init__.py",
    "aimation_actor/core/models.py",
    "aimation_actor/ports/__init__.py",
    "aimation_actor/ports/io_port.py",
    "aimation_actor/adapters/__init__.py",
    "aimation_actor/adapters/io/__init__.py",
    "aimation_actor/adapters/io/fbx_adapter.py",
    "aimation_actor/adapters/io/fbx/__init__.py",
    "aimation_actor/adapters/io/fbx/binary.py",
    "aimation_actor/adapters/io/fbx/document.py",
    "aimation_actor/adapters/io/fbx/transform.py",
    "aimation_actor/adapters/io/fbx/blender_import.py",
)


def _ignore_bytecode(directory: str, names: list[str]) -> set[str]:
    # Case-insensitive: a ``.PYC`` is bytecode on every filesystem Windows and
    # Blender run on, and the suffix test must not depend on how it was spelled.
    return {
        name
        for name in names
        if name == "__pycache__" or name.lower().endswith((".pyc", ".pyo"))
    }


def stage_extension(project_root: str | Path, destination: str | Path) -> Path:
    """Create an installable extension tree with an exact copy of the app writer."""
    root = Path(project_root).resolve()
    source = root / _ADDON_SOURCE
    target = Path(destination).resolve()
    if not (source / "blender_manifest.toml").is_file():
        raise FileNotFoundError(f"Blender extension source is missing: {source}")
    if target == source or source in target.parents:
        raise ValueError("the extension destination must not be inside its source")
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"extension destination must be empty: {target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_root = Path(
        tempfile.mkdtemp(prefix=f"{target.name}.staging-", dir=target.parent)
    )
    staged = temporary_root / "extension"
    try:
        shutil.copytree(source, staged, ignore=_ignore_bytecode)
        shared_root = staged / "_shared"
        for relative in _SHARED_FILES:
            source_file = root / relative
            if not source_file.is_file():
                raise FileNotFoundError(
                    f"shared application module is missing: {source_file}"
                )
            bundled_file = shared_root / relative
            bundled_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, bundled_file)
        if target.exists():
            target.rmdir()
        staged.replace(target)
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="AImation Actor repository root (defaults to this script's repository)",
    )
    parser.add_argument(
        "--destination",
        type=Path,
        required=True,
        help="new or empty directory to stage as the Blender extension root",
    )
    args = parser.parse_args(argv)
    try:
        staged = stage_extension(args.source_root, args.destination)
    except (FileExistsError, FileNotFoundError, ValueError) as error:
        parser.error(str(error))
    print(f"Staged AImation Transpose extension at {staged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
