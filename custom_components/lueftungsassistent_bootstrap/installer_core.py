"""Private lab draft: stage, adopt, and roll back one HA integration directory.

No Home Assistant configuration, entity, service or recorder access. A process
interruption does not clear a stale lock: stop and inspect before continuing.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .release_contract import DOMAIN, MAX_FILE, ROOT, sha256, validate

_NAMESPACE = f".{DOMAIN}-transactions"


class InstallError(RuntimeError):
    """The installation is not in the expected controlled state."""


class RestoreNeeded(InstallError):
    """The original backup was preserved but automatic restoration failed."""


@dataclass(frozen=True)
class Receipt:
    transaction: str
    old_tag: str | None
    new_tag: str


def _directory(path: Path) -> None:
    try:
        regular_dir = stat.S_ISDIR(path.lstat().st_mode)
    except FileNotFoundError:
        regular_dir = False
    if not regular_dir:
        raise InstallError(f"Kein reguläres Verzeichnis: {path.name}")


def _paths(config: Path) -> tuple[Path, Path, Path]:
    root = Path(config).absolute()
    if root != root.resolve():
        raise InstallError("Die Konfigurationswurzel darf kein Symlink sein.")
    _directory(root)
    components = root / "custom_components"
    _directory(components)
    return components, components / DOMAIN, components / _NAMESPACE


@contextmanager
def _lock(components: Path):
    lock = components / f".{DOMAIN}-update.lock"
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError as err:
        raise InstallError("Eine andere oder unterbrochene Installation ist noch offen.") from err
    try:
        yield
    except RestoreNeeded:
        # Keep the new lock intentionally as a recovery marker. Never remove
        # a pre-existing lock automatically or overwrite preserved files.
        raise
    except BaseException:
        lock.rmdir()
        raise
    else:
        lock.rmdir()


def _verify_tree(base: Path, expected: dict[str, bytes]) -> None:
    _verify_hashes(base,{key: sha256(data) for key,data in expected.items()})


def _verify_hashes(base: Path, expected: dict[str, str]) -> None:
    """Check all names first; do not read unrecognized files."""
    _directory(base)
    want = {key.removeprefix(ROOT): digest for key,digest in expected.items()}
    want_dirs = {str(parent) for rel in want for parent in Path(rel).parents if str(parent) != "."}
    seen: set[str] = set()
    for current, dirs, names in os.walk(base, followlinks=False):
        root = Path(current)
        for directory in dirs[:]:
            obj = root / directory
            _directory(obj)
            if directory == "__pycache__":
                dirs.remove(directory)
            elif obj.relative_to(base).as_posix() not in want_dirs:
                raise InstallError("Zusätzliches Verzeichnis im Integrationsordner.")
        for name in names:
            obj = root / name
            rel = obj.relative_to(base).as_posix()
            attr = obj.lstat()
            if rel not in want or not stat.S_ISREG(attr.st_mode) or attr.st_size > MAX_FILE:
                raise InstallError("Unbekannte oder nicht reguläre Datei im Integrationsordner.")
            seen.add(rel)
    if seen != set(want):
        raise InstallError("Integrationsdateien fehlen.")
    for name in sorted(want):
        with (base / name).open("rb") as file:
            if sha256(file.read(MAX_FILE + 1)) != want[name]:
                raise InstallError("Installierte Dateien weichen vom freigegebenen Ausgangsstand ab.")


def _write_stage(stage: Path, files: dict[str, bytes]) -> None:
    stage.mkdir(mode=0o755)
    for name, data in sorted(files.items()):
        destination = stage / name.removeprefix(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
    _verify_tree(stage, files)


def _rename(old: Path, new: Path) -> None:
    if new.exists() or new.is_symlink():
        raise InstallError("Das Transaktionsziel ist bereits belegt.")
    old.rename(new)


def _version_key(tag: str) -> tuple[int, int, int, bool, int]:
    core, sep, beta = tag[1:].partition("-beta.")
    a, b, c = map(int, core.split("."))
    return a, b, c, not sep, int(beta) if sep else 0


def install(
    config: Path, *, archive: bytes, metadata: bytes, tag: str, channel: str,
    previous_archive: bytes | None = None, previous_metadata: bytes | None = None,
    previous_tag: str | None = None, allow_fresh: bool = False,
) -> Receipt:
    """Promote a validated candidate, preserving the existing tree for rollback."""
    files = validate(archive, metadata, tag=tag, selected_channel=channel)
    previous = None
    if previous_archive is not None and previous_metadata is not None and previous_tag is not None:
        previous = validate(previous_archive, previous_metadata, tag=previous_tag, selected_channel="beta")
        if _version_key(tag) <= _version_key(previous_tag):
            raise InstallError("Für Upgrades muss die neue Version neuer sein.")
    elif any(x is not None for x in (previous_archive, previous_metadata, previous_tag)):
        raise InstallError("Der freigegebene Ausgangsstand ist unvollständig.")
    hashes = {name:sha256(data) for name,data in previous.items()} if previous is not None else None
    return activate_verified(config, files=files, tag=tag, previous_tag=previous_tag,
                             previous_hashes=hashes, allow_fresh=allow_fresh)


def activate_verified(
    config: Path, *, files: dict[str, bytes], tag: str, previous_tag: str | None,
    previous_hashes: dict[str, str] | None, allow_fresh: bool = False,
) -> Receipt:
    """Internal entry point; callers must supply already validated files and trusted fingerprints."""
    if (previous_tag is None) != (previous_hashes is None):
        raise InstallError("Freigegebener Ausgangsstand fehlt.")
    if previous_tag and _version_key(tag) <= _version_key(previous_tag):
        raise InstallError("Für Upgrades muss die neue Version neuer sein.")
    components, active, transactions = _paths(config)
    with _lock(components):
        if active.exists() or active.is_symlink():
            if previous_hashes is None:
                raise InstallError("Vorhandene Installation nur mit geprüftem Ausgangspaket übernehmen.")
            _verify_hashes(active, previous_hashes)
        elif previous_hashes is not None or not allow_fresh:
            raise InstallError("Neuinstallation muss ausdrücklich gewählt werden.")
        transactions.mkdir(mode=0o700, exist_ok=True)
        _directory(transactions)
        tx = uuid4().hex
        folder = transactions / tx
        folder.mkdir(mode=0o700)
        stage, backup = folder / "candidate", folder / "previous"
        _write_stage(stage, files)
        try:
            if previous_hashes is not None:
                _rename(active, backup)
            _rename(stage, active)
        except BaseException as original:
            if previous_hashes is not None and backup.exists():
                if active.exists() or active.is_symlink():
                    raise RestoreNeeded("Wechsel möglicherweise erfolgt; Sicherung und Sperre blieben erhalten.") from original
                try:
                    _rename(backup, active)
                except BaseException as err:
                    raise RestoreNeeded("Automatisches Wiederherstellen fehlgeschlagen; Sicherung blieb erhalten.") from err
            raise
        return Receipt(tx, previous_tag, tag)


def rollback(
    config: Path, receipt: Receipt, *, active_archive: bytes, active_metadata: bytes,
    restore_archive: bytes, restore_metadata: bytes,
) -> None:
    """Reinstate previously verified files. Keep the superseded tree too."""
    if not re.fullmatch(r"[a-f0-9]{32}", receipt.transaction) or not receipt.old_tag:
        raise InstallError("Kein vorhandener freigegebener Vorgänger zum Wiederherstellen.")
    active_files = validate(active_archive, active_metadata, tag=receipt.new_tag, selected_channel="beta")
    restore_files = validate(restore_archive, restore_metadata, tag=receipt.old_tag, selected_channel="beta")
    components, active, transactions = _paths(config)
    with _lock(components):
        _directory(transactions)
        folder = transactions / receipt.transaction
        _directory(folder)
        backup, replaced = folder / "previous", folder / "replaced"
        _verify_tree(active, active_files)
        _verify_tree(backup, restore_files)
        try:
            _rename(active, replaced)
            _rename(backup, active)
        except BaseException as original:
            if replaced.exists():
                if active.exists() or active.is_symlink():
                    raise RestoreNeeded("Rückweg möglicherweise erfolgt; beide Fassungen sind vorhanden.") from original
                try:
                    _rename(replaced, active)
                except BaseException as err:
                    raise RestoreNeeded("Wiederherstellen fehlgeschlagen; beide Fassungen sind im Transaktionsordner.") from err
            raise
