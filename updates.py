"""Public GitHub release checks. Only a pinned publisher can sign an update."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from atlas import ASSETS, VERSION

REPOSITORY = "interman6113/promilia-compass"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
EXE = "PromiliaCompass.exe"
SIGNATURE = EXE + ".sig"
MAX_BYTES = 256 * 1024 * 1024
MAX_JSON = 512 * 1024
TRUSTED = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
           "objects.githubusercontent.com", "github-releases.githubusercontent.com"}
PUBLIC_KEY = VerifyKey(bytes.fromhex((ASSETS / "release-key.txt").read_text("ascii").strip()))


class UpdateError(Exception):
    """A safe message to show in the control panel."""


class Cancelled(UpdateError):
    pass


def version_tuple(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", text):
        raise UpdateError("版本格式不正確")
    result = tuple(int(i) for i in text.split("."))
    if max(result) > 65535:
        raise UpdateError("版本超出範圍")
    return result


def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    digest: str

    def __post_init__(self):
        version_tuple(self.version)
        if type(self.size) is not int or not 0 < self.size <= MAX_BYTES:
            raise UpdateError("更新檔大小不正確")
        if not isinstance(self.digest,str) or not re.fullmatch("[0-9a-f]{64}",self.digest):
            raise UpdateError("缺少有效的 SHA-256")

    @property
    def url(self):
        return f"{RELEASES}/download/v{self.version}/{EXE}"

    def message(self):
        # Bind the project, channel, version and exact executable into the signature.
        return f"{REPOSITORY}\nstable\nv{self.version}\n{EXE}\n{self.size}\nsha256:{self.digest}\n".encode("ascii")

    def verify(self, signature):
        try:
            PUBLIC_KEY.verify(self.message(), signature)
        except (ValueError, TypeError, BadSignatureError) as err:
            raise UpdateError("更新簽章無效，已停止安裝") from err

    def verify_file(self, path):
        if path.is_symlink() or path.stat().st_size != self.size or sha256(path) != self.digest:
            raise UpdateError("檔案驗證失敗，請重新下載")


def parse_latest(item, current=VERSION):
    if not isinstance(item,dict):
        raise UpdateError("無法讀取版本資訊")
    if item.get("draft") is not False or item.get("prerelease") is not False:
        return None
    tag = item.get("tag_name")
    if not isinstance(tag,str) or not tag.startswith("v"):
        raise UpdateError("找不到正式版標籤")
    if version_tuple(tag[1:]) <= version_tuple(current):
        return None
    assets = item.get("assets")
    if not isinstance(assets,list):
        raise UpdateError("此版本沒有更新檔")
    selected = {}
    for name in (EXE,SIGNATURE):
        matches = [x for x in assets if isinstance(x,dict) and x.get("name")==name]
        if len(matches)!=1 or matches[0].get("state")!="uploaded":
            raise UpdateError("此版本尚未備妥完整的更新檔")
        if matches[0].get("browser_download_url") != f"{RELEASES}/download/{tag}/{name}":
            raise UpdateError("更新檔來源不符")
        selected[name] = matches[0]
    meta = selected[EXE]
    digest = meta.get("digest")
    if not isinstance(digest,str) or not digest.startswith("sha256:") or selected[SIGNATURE].get("size")!=64:
        raise UpdateError("缺少有效的更新驗證資訊")
    return Release(tag[1:],meta.get("size"),digest[7:])


def require_https(url):
    dest=urlsplit(url)
    if dest.scheme!="https" or dest.netloc.lower() not in TRUSTED:
        raise UpdateError("已拒絕非 GitHub 的下載位置")


class GitHubRedirect(HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_https(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url,timeout):
    require_https(url)
    req=Request(url,headers={"User-Agent": f"PromiliaCompass/{VERSION}",
                             "Accept":"application/vnd.github+json" if url==LATEST else "application/octet-stream"})
    return build_opener(GitHubRedirect()).open(req,timeout=timeout)


def check(current=VERSION):
    try:
        with fetch(LATEST,6) as src:
            data=src.read(MAX_JSON+1)
    except HTTPError as e:
        if e.code==404:
            raise UpdateError("GitHub 目前沒有可用的正式版") from e
        if e.code in (403,429):
            raise UpdateError("GitHub 暫時限制查詢，請稍後再試") from e
        raise
    if len(data)>MAX_JSON:
        raise UpdateError("版本資訊過大")
    release=parse_latest(json.loads(data),current)
    if not release:
        return None
    with fetch(release.url+".sig",8) as src:
        signature=src.read(65)
    release.verify(signature)
    return release,signature


def download(release,signature,path,cancel,notify):
    """Stream to a new file in a unique staging directory, never over the running app."""
    release.verify(signature)
    if version_tuple(release.version)<=version_tuple(VERSION):
        raise UpdateError("此版本已安裝")
    started=time.monotonic()
    digest=hashlib.sha256()
    received=0
    last=-1
    with path.open("xb") as output, fetch(release.url,20) as data:
        if data.status!=200:
            raise UpdateError("GitHub 下載未完成")
        length=data.headers.get("Content-Length")
        if length is not None and int(length)!=release.size:
            raise UpdateError("更新檔大小不符")
        while True:
            if cancel.is_set():
                raise Cancelled("已取消下載")
            if time.monotonic()-started>900:
                raise UpdateError("下載逾時，請稍後重試")
            block=data.read(256*1024)
            if not block:
                break
            received+=len(block)
            if received>release.size:
                raise UpdateError("更新檔超過宣告大小")
            output.write(block)
            digest.update(block)
            percent=received*100//release.size
            if last!=percent:
                notify(percent)
                last=percent
    if received!=release.size or digest.hexdigest()!=release.digest:
        raise UpdateError("檔案驗證失敗，請重新下載")
