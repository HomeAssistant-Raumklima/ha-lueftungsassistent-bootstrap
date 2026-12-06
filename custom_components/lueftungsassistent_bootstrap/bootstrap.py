"""Climate bootstrap adapter for the ventilation release contract."""
from pathlib import Path
from dataclasses import dataclass
import json
import stat

from .const import DOMAIN, PRODUCT_DOMAIN
from .installer_core import InstallError, _paths, _verify_hashes, activate_verified
from .release_contract import validate

_MARKER = f"{DOMAIN}_installed_product_this_process"


@dataclass(frozen=True)
class Review:
    prior_id: str | None
    prior_tag: str | None
    fingerprints: dict[str, str] | None


def review(config, *, existing_entry):
    _, active, _ = _paths(config)
    if not active.exists() and not active.is_symlink() and not existing_entry:
        return Review(None, None, None)
    if not existing_entry:
        raise InstallError("Vorhandene Dateien ohne Home-Assistant-Eintrag werden nicht ersetzt.")
    profiles = json.loads(Path(__file__).with_name("baselines.json").read_text())
    for name, profile in profiles.items():
        try:
            _verify_hashes(active, profile["files"])
        except InstallError:
            continue
        return Review(name, profile["tag"], profile["files"])
    raise InstallError("Vorhandene Integration ist kein geprüfter Ausgangsstand.")


def activate(config, baseline, version, channel, archive, manifest):
    tag = f"v{version}"
    files = validate(archive, manifest, tag=tag, selected_channel=channel)
    return activate_verified(config, files=files, tag=tag, previous_tag=baseline.prior_tag,
                             previous_hashes=baseline.fingerprints, allow_fresh=baseline.prior_tag is None)


def product_installed_this_process(hass, version=None):
    marked = hass.data.get(_MARKER)
    return marked is not None and (version is None or marked == version)


def mark_installed(hass, version):
    hass.data[_MARKER] = version


async def async_installed_product_version(hass):
    path = Path(hass.config.config_dir) / "custom_components" / PRODUCT_DOMAIN / "manifest.json"

    def read_version():
        try:
            if path.parent.is_symlink() or path.parent.parent.is_symlink():
                return None
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_size <= 32_768:
                value = json.loads(path.read_text()).get("version")
                return value if isinstance(value, str) else None
        except (ValueError, OSError, AttributeError):
            return None
        return None

    return await hass.async_add_executor_job(read_version)
