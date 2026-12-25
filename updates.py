"""GitHub release checks for packaged Windows builds."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from urllib.request import Request, urlopen

VERSION = "1.1.0"
REPOSITORY = "YQisme/ShiCang"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
INSTALLER = "Shicang-Setup.exe"


def version_number(tag):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(map(int, match.groups())) if match else ()


def latest_release():
    request = Request(API, headers={"User-Agent": f"Shicang/{VERSION}", "Accept": "application/vnd.github+json"})
    with urlopen(request, timeout=12) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if release.get("draft") or release.get("prerelease") or version_number(tag) <= version_number(VERSION):
        return None
    return release


def download(release, folder):
    asset = next(item for item in release["assets"] if item["name"] == INSTALLER)
    url = f"{RELEASES}/download/{release['tag_name']}/{INSTALLER}"
    digest = asset.get("digest") or ""
    if asset["browser_download_url"] != url or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("安装包地址或校验值无效")
    checksum = hashlib.sha256()
    with urlopen(url, timeout=30) as response, tempfile.NamedTemporaryFile(
            dir=folder, suffix=".part", delete=False) as output:
        part = Path(output.name)
        try:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                checksum.update(chunk)
            if output.tell() != asset["size"] or "sha256:" + checksum.hexdigest() != digest:
                raise ValueError("安装包校验失败")
        except Exception:
            output.close()
            part.unlink(missing_ok=True)
            raise
    target = folder / INSTALLER
    part.replace(target)
    return target


class Updates:
    def __init__(self, data_dir):
        self.folder = data_dir / "updates"
        self.disabled = self.folder / "disabled"
        self.installed = (Path(sys.executable).parent / "Uninstall.exe").is_file()
        self.message = ""
        self.pending = None
        self.checking = False
        self.lock = threading.Lock()

    def status(self):
        return dict(version=VERSION, installed=self.installed, enabled=not self.disabled.exists(),
                    message=self.message, checking=self.checking)

    def set_enabled(self, enabled):
        self.folder.mkdir(exist_ok=True)
        if enabled:
            self.disabled.unlink(missing_ok=True)
            self.check()
        else:
            self.disabled.touch()
            self.message = ""

    def check(self):
        with self.lock:
            if self.checking or self.disabled.exists():
                return
            self.checking = True
        threading.Thread(target=self._check, daemon=True).start()

    def _check(self):
        try:
            self.pending = None
            self.message = "正在检查更新…"
            release = latest_release()
            if not release:
                self.message = "已是最新版本"
                return
            tag = release["tag_name"]
            if not self.installed:
                self.message = f"新版 {tag} 可下载"
                return
            if self.disabled.exists():
                return
            self.message = f"正在下载 {tag}…"
            self.folder.mkdir(exist_ok=True)
            self.pending = download(release, self.folder)
            self.message = f"{tag} 将在退出时安装"
        except Exception:
            logging.exception("Update check failed")
            self.message = "更新失败，点击重试"
        finally:
            self.checking = False

    def install_on_exit(self):
        if not self.pending or self.disabled.exists():
            return
        try:
            # NSIS requires the final /D argument to be unquoted, even with spaces.
            command = subprocess.list2cmdline([str(self.pending), "/S", "/UPDATE", f"/PID={os.getpid()}"])
            subprocess.Popen(command + " /D=" + str(Path(sys.executable).parent))
        except OSError:
            logging.exception("Failed to launch installer")
