"""The Blender extension package carries the application's canonical FBX writer."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_SCRIPT = ROOT / "blender_addon" / "package_extension.py"
SHARED_WRITER_FILES = (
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


def test_extension_staging_bundles_the_canonical_writer_and_bridge(tmp_path):
    assert PACKAGE_SCRIPT.is_file(), "the extension packager is missing"

    spec = importlib.util.spec_from_file_location("package_extension", PACKAGE_SCRIPT)
    assert spec is not None and spec.loader is not None
    package_extension = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package_extension)

    destination = tmp_path / "aimation_transpose"
    package_extension.stage_extension(ROOT, destination)

    assert (destination / "blender_manifest.toml").is_file()
    assert (destination / "returnbake.py").is_file()
    for relative in SHARED_WRITER_FILES:
        source = ROOT / relative
        bundled = destination / "_shared" / relative
        assert bundled.read_bytes() == source.read_bytes(), relative
    assert not list(destination.rglob("__pycache__"))


def test_staging_never_bundles_bytecode(tmp_path):
    """A stray ``__pycache__`` in the source tree must not reach the extension.

    Blender loads whatever Python it finds in the extension folder, so a stale
    ``.pyc`` beside a shared module could shadow the exact source the packager
    promises to bundle.
    """
    assert PACKAGE_SCRIPT.is_file(), "the extension packager is missing"
    spec = importlib.util.spec_from_file_location(
        "package_extension_bytecode", PACKAGE_SCRIPT
    )
    assert spec is not None and spec.loader is not None
    package_extension = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package_extension)

    project = tmp_path / "bytecode-project"
    addon = project / "blender_addon" / "aimation_transpose"
    addon.mkdir(parents=True)
    (addon / "blender_manifest.toml").write_text('id = "aimation_transpose"\n')
    (addon / "transpose.py").write_text("# addon module\n")
    cache = addon / "__pycache__"
    cache.mkdir()
    (cache / "transpose.cpython-314.pyc").write_bytes(b"stale")
    nested = addon / "nested" / "__pycache__"
    nested.mkdir(parents=True)
    (nested / "preview.cpython-314.pyc").write_bytes(b"stale")
    (addon / "nested" / "loose.pyc").write_bytes(b"stale")
    (addon / "stale.pyo").write_bytes(b"stale")
    (addon / "UPPER.PYC").write_bytes(b"stale")
    for relative in SHARED_WRITER_FILES:
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# staged fixture\n")

    destination = tmp_path / "bytecode-extension"
    package_extension.stage_extension(project, destination)

    staged_bytecode = [
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.suffix.lower() in {".pyc", ".pyo"} or "__pycache__" in path.parts
    ]
    assert staged_bytecode == []


def test_staging_failure_leaves_no_partial_extension(tmp_path):
    assert PACKAGE_SCRIPT.is_file(), "the extension packager is missing"
    spec = importlib.util.spec_from_file_location("package_extension_failure", PACKAGE_SCRIPT)
    assert spec is not None and spec.loader is not None
    package_extension = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package_extension)

    project = tmp_path / "incomplete-project"
    addon = project / "blender_addon" / "aimation_transpose"
    addon.mkdir(parents=True)
    (addon / "blender_manifest.toml").write_text('id = "aimation_transpose"\n')
    for relative in SHARED_WRITER_FILES[:-1]:
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# staged fixture\n")

    destination = tmp_path / "partial-extension"
    with pytest.raises(FileNotFoundError, match="shared application module"):
        package_extension.stage_extension(project, destination)
    assert not destination.exists()
    assert not list(tmp_path.glob("partial-extension.staging-*"))
