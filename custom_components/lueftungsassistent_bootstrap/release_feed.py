"""Read-only, bounded access to the private distribution repository."""
from __future__ import annotations

from dataclasses import dataclass
import json
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout
from .release_contract import DOMAIN, InvalidRelease, MAX_MANIFEST, MAX_ZIP, _identity, sha256, validate

BASE = "https://api.github.com/repos/HomeAssistant-Raumklima/ha-lueftungsassistent-distribution"
BROWSER = "https://github.com/HomeAssistant-Raumklima/ha-lueftungsassistent-distribution/releases/tag"
_REDIRECTS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
META_LIMIT = 1024 * 1024
SUMS = "SHA256SUMS.txt"
MANIFEST = "release_manifest.json"


class FeedError(RuntimeError):
    """Report a safe error, never a request, header, URL or remote body."""


    def __init__(self, message, key="cannot_connect"):
        super().__init__(message)
        self.key = key


def key(version: str) -> tuple[int,int,int,bool,int]:
    _identity(version)
    core, sep, beta = version.partition("-beta.")
    a, b, c = map(int, core.split("."))
    return a, b, c, not sep, int(beta) if sep else 0


@dataclass(frozen=True)
class Release:
    version: str
    channel: str
    zip_id: int
    manifest_id: int
    sums_id: int

    @property
    def tag(self) -> str:
        return f"v{self.version}"


def record(d: object) -> Release | None:
    if not isinstance(d, dict) or d.get("draft") is not False:
        return None
    tag = d.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        return None
    version = tag[1:]
    try:
        name, channel = _identity(version)
    except InvalidRelease:
        return None
    if d.get("prerelease") is not (channel == "beta") or not isinstance(d.get("assets"), list):
        return None
    ids: dict[str, int] = {}
    limits = {name: MAX_ZIP, MANIFEST: MAX_MANIFEST, SUMS: 512}
    for asset in d["assets"]:
        if not isinstance(asset, dict):
            return None
        filename = asset.get("name")
        num, size = asset.get("id"), asset.get("size")
        if not isinstance(filename,str) or filename not in limits:
            continue
        if (
            filename in ids or type(num) is not int or not 0 < num <= 10**18
            or type(size) is not int or not 0 < size <= limits[filename]
            or asset.get("state") != "uploaded"
        ):
            return None
        ids[filename] = num
    if set(ids) != set(limits) or len(set(ids.values())) != 3:
        return None
    return Release(version, channel, ids[name], ids[MANIFEST], ids[SUMS])


def latest(rows: object, current: str, channel: str) -> Release | None:
    if not isinstance(rows, list) or channel not in ("stable", "beta"):
        raise FeedError("Ungültige GitHub-Antwort oder ungültiger Kanal.")
    selected = (record(row) for row in rows)
    usable = [r for r in selected if r and (channel=="beta" or r.channel=="stable") and key(r.version)>key(current)]
    return max(usable,key=lambda r:key(r.version),default=None)


class GitHubFeed:
    def __init__(self, session, credential: str):
        self._session = session
        self._credential = credential

    async def _read(self, res, bound: int) -> bytes:
        if res.status != 200:
            if res.status == 401:
                raise FeedError("GitHub-Token ungültig.", "invalid_auth")
            if res.status == 429 or (res.status == 403 and res.headers.get("X-RateLimit-Remaining") == "0"):
                raise FeedError("GitHub-Abruflimit erreicht.", "rate_limit")
            if res.status in (403, 404):
                raise FeedError("Kein Lesezugriff auf die private Distribution.", "no_repository_access")
            raise FeedError("GitHub-Download momentan nicht verfügbar.")
        if res.content_length is not None and res.content_length > bound:
            raise FeedError("GitHub-Datei überschreitet das Größenlimit.")
        data=bytearray()
        async for part in res.content.iter_chunked(64*1024):
            data.extend(part)
            if len(data)>bound:
                raise FeedError("GitHub-Datei überschreitet das Größenlimit.")
        return bytes(data)

    async def _request(self, path: str, bound: int, *, asset: bool = False) -> bytes:
        headers = {
            "Accept": "application/octet-stream" if asset else "application/vnd.github+json",
            "Authorization": "Bearer " + self._credential,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        timeout=ClientTimeout(total=30)
        try:
            async with self._session.get(BASE+path, headers=headers, allow_redirects=False,timeout=timeout) as res:
                if not asset or res.status != 302:
                    return await self._read(res,bound)
                redirect = res.headers.get("Location", "")
            url=urlsplit(redirect)
            if (
                url.scheme!="https" or url.hostname not in _REDIRECTS or url.port not in (443,None)
                or url.username is not None or url.password is not None or not url.path.startswith("/")
            ):
                raise FeedError("Unerwartete GitHub-Weiterleitung.")
            # No Authorization and no further redirects at the object store.
            async with self._session.get(redirect,headers={},allow_redirects=False,timeout=timeout) as res:
                return await self._read(res,bound)
        except (ClientError, TimeoutError, ValueError, OSError):
            raise FeedError("Der GitHub-Abruf ist fehlgeschlagen.") from None

    async def _metadata(self,path: str) -> object:
        try:
            return json.loads(await self._request(path,META_LIMIT))
        except (ValueError, RecursionError):
            raise FeedError("GitHub lieferte ungültige Release-Metadaten.") from None

    async def check_access(self):
        repo = await self._metadata("")
        if not isinstance(repo, dict) or repo.get("private") is not True or repo.get("full_name") != BASE.split("/repos/",1)[1]:
            raise FeedError("Privates Zielrepository konnte nicht bestätigt werden.", "no_repository_access")

    async def available(self,current: str, channel: str) -> Release | None:
        return latest(await self._metadata("/releases?per_page=30"),current,channel)

    async def exact(self,version: str) -> Release:
        _identity(version)
        found=record(await self._metadata(f"/releases/tags/v{version}"))
        if found is None or found.version!=version:
            raise FeedError("Das freigegebene Ausgangspaket ist nicht verfügbar.")
        return found

    async def package(self,release: Release) -> tuple[bytes,bytes]:
        raw=await self._request(f"/releases/assets/{release.manifest_id}",MAX_MANIFEST,asset=True)
        archive=await self._request(f"/releases/assets/{release.zip_id}",MAX_ZIP,asset=True)
        sums=await self._request(f"/releases/assets/{release.sums_id}",512,asset=True)
        filename,_=_identity(release.version)
        if sums!=f"{sha256(archive)}  {filename}\n".encode("ascii"):
            raise FeedError("Die getrennte ZIP-Prüfsumme stimmt nicht.", "checksum_mismatch")
        return archive,raw
