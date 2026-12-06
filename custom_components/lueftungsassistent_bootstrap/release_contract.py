"""Standard-library release contract. Validation does not write to the HA installation."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import stat
import zipfile
import zlib

DOMAIN = "lueftungsassistent"
ROOT = f"custom_components/{DOMAIN}/"
MAX_ZIP = 16 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_FILE = 2 * 1024 * 1024
MAX_ENTRIES = 256
MAX_MANIFEST = 256 * 1024
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-beta\.[1-9][0-9]*)?")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MEMBER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*")
_ALLOWED = frozenset({".py", ".json", ".yaml", ".yml", ".js", ".css", ".svg", ".png", ".woff2"})
_REQUIRED = (ROOT + "__init__.py", ROOT + "manifest.json")
_KEYS = {"schema", "product", "version", "channel", "archive", "sha256", "size", "files"}


class InvalidRelease(ValueError):
    """The candidate is not a trusted package for this product and channel."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(raw: bytes) -> dict:
    def unique(pairs: list) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidRelease("Doppelter JSON-Schlüssel.")
            result[key] = value
        return result

    if not raw or len(raw) > MAX_MANIFEST:
        raise InvalidRelease("Unzulässige Manifestgröße.")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as err:
        raise InvalidRelease("Manifest ist kein gültiges UTF-8-JSON.") from err
    if not isinstance(obj, dict):
        raise InvalidRelease("Manifest muss ein JSON-Objekt sein.")
    return obj


def _identity(version: object) -> tuple[str, str]:
    if not isinstance(version, str) or len(version) > 40 or not _VERSION.fullmatch(version):
        raise InvalidRelease("Unbekanntes Versionsformat.")
    return f"{DOMAIN}-{version}.zip", ("beta" if "-beta." in version else "stable")


def _member_name(name: str) -> str:
    parts = name.split("/")
    if (
        len(name) > 200
        or not name.startswith(ROOT)
        or any(not _MEMBER.fullmatch(p) for p in parts)
        or "." + parts[-1].rsplit(".", 1)[-1] not in _ALLOWED
        or any(re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", p.split(".")[0]) for p in parts)
    ):
        raise InvalidRelease("Unzulässiger Archivpfad.")
    return name


def verified_files(archive: bytes) -> dict[str, bytes]:
    """Read the whole bounded package into memory, never extract using ZIP paths."""
    if not 0 < len(archive) <= MAX_ZIP:
        raise InvalidRelease("Archivgröße außerhalb der erlaubten Grenzen.")
    files: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            infos = package.infolist()
            if not 0 < len(infos) <= MAX_ENTRIES:
                raise InvalidRelease("Unzulässige Anzahl Archiveinträge.")
            for entry in infos:
                name = _member_name(entry.orig_filename)
                key = name.casefold()
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (
                    key in seen
                    or entry.is_dir()
                    or mode not in (0, stat.S_IFREG)
                    or entry.flag_bits & 1
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or not 0 <= entry.file_size <= MAX_FILE
                ):
                    raise InvalidRelease("Unzulässiger Archiveintrag oder Dateityp.")
                seen.add(key)
                total += entry.file_size
                if total > MAX_TOTAL:
                    raise InvalidRelease("Entpackte Paketgröße überschreitet das Limit.")
                with package.open(entry) as member:
                    data = member.read(MAX_FILE + 1)
                if len(data) != entry.file_size:
                    raise InvalidRelease("Entpackte Dateigröße stimmt nicht.")
                files[name] = data
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as err:
        raise InvalidRelease("Archiv kann nicht sicher gelesen werden.") from err
    for key in seen:
        if any("/".join(key.split("/")[:i]) in seen for i in range(1, len(key.split("/")))):
            raise InvalidRelease("Datei und Verzeichnis kollidieren.")
    if not all(name in files for name in _REQUIRED):
        raise InvalidRelease("Integrationsdateien fehlen.")
    return files


def build_manifest(archive: bytes) -> dict:
    """Only for the trusted, local release builder. Never synthesize a remote manifest."""
    files = verified_files(archive)
    internal = _json(files[ROOT + "manifest.json"])
    if internal.get("domain") != DOMAIN:
        raise InvalidRelease("Archiv gehört zu einer anderen Integration.")
    version = internal.get("version")
    filename, channel = _identity(version)
    return {
        "schema": 1,
        "product": DOMAIN,
        "version": version,
        "channel": channel,
        "archive": filename,
        "sha256": sha256(archive),
        "size": len(archive),
        "files": {name: sha256(data) for name, data in sorted(files.items())},
    }


def validate(archive: bytes, metadata: bytes, *, tag: str, selected_channel: str) -> dict[str, bytes]:
    """Validate metadata independently received from the authorized release source."""
    manifest = _json(metadata)
    if set(manifest) != _KEYS or type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise InvalidRelease("Unbekanntes Release-Manifest.")
    filename, channel = _identity(manifest["version"])
    if (
        manifest["product"] != DOMAIN
        or tag != f"v{manifest['version']}"
        or manifest["archive"] != filename
        or manifest["channel"] != channel
        or selected_channel not in ("stable", "beta")
        or (channel == "beta" and selected_channel != "beta")
    ):
        raise InvalidRelease("Produkt, Version oder Update-Kanal passen nicht.")
    digest = manifest["sha256"]
    if (
        not isinstance(digest, str)
        or not _DIGEST.fullmatch(digest)
        or type(manifest["size"]) is not int
        or not 0 < manifest["size"] == len(archive) <= MAX_ZIP
        or not hmac.compare_digest(digest, sha256(archive))
    ):
        raise InvalidRelease("ZIP-Größe oder SHA-256 stimmt nicht.")
    files = verified_files(archive)
    expected = manifest["files"]
    if (
        not isinstance(expected, dict)
        or set(expected) != set(files)
        or any(not isinstance(value, str) or not _DIGEST.fullmatch(value) for value in expected.values())
        or any(not hmac.compare_digest(expected[name], sha256(data)) for name, data in files.items())
    ):
        raise InvalidRelease("Dateiliste oder Dateiprüfsummen stimmen nicht.")
    integration = _json(files[ROOT + "manifest.json"])
    if integration.get("domain") != DOMAIN or integration.get("version") != manifest["version"]:
        raise InvalidRelease("Integrationskennung oder interne Version stimmt nicht.")
    return files
