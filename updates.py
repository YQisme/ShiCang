"""GitHub release checks for packaged Windows builds."""
import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

try:
    from shicang_build_version import VERSION
except ImportError:
    VERSION = "1.1.1"
REPOSITORY = "YQisme/ShiCang"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
INSTALLER = "Shicang-Setup.exe"


def version_number(tag):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(map(int, match.groups())) if match else ()


def latest_release():
    with urlopen(f"{RELEASES}/latest", timeout=12) as response:
        match = re.fullmatch(re.escape(RELEASES) + r"/tag/(v?\d+\.\d+\.\d+)", response.geturl())
    if not match:
        raise ValueError("无法识别最新正式版地址")
    tag = match.group(1)
    return tag if version_number(tag) > version_number(VERSION) else None


def download(tag, folder):
    for name in (f"Shicang-Setup-{tag.lstrip('v')}.exe", INSTALLER):
        url = f"{RELEASES}/download/{tag}/{name}"
        try:
            with urlopen(url + ".sha256", timeout=12) as response:
                digest = response.read(1024).decode("ascii").strip().lower()
            break
        except HTTPError as error:
            if error.code != 404:
                raise
    else:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("安装包校验值无效")
    for prefix in ("", "https://gh-proxy.com/", "https://ghproxy.net/"):
        try:
            return download_verified(prefix + url, folder, digest)
        except OSError:
            if prefix == "https://ghproxy.net/":
                raise
            logging.warning("Installer download failed", exc_info=True)


def download_verified(url, folder, digest):
    checksum = hashlib.sha256()
    with urlopen(url, timeout=30) as response, tempfile.NamedTemporaryFile(
            dir=folder, suffix=".part", delete=False) as output:
        part = Path(output.name)
        try:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                checksum.update(chunk)
            if checksum.hexdigest() != digest:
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
            tag = latest_release()
            if not tag:
                self.message = "已是最新版本"
                return
            if not self.installed:
                self.message = f"新版 {tag} 可下载"
                return
            if self.disabled.exists():
                return
            self.message = f"正在下载 {tag}…"
            self.folder.mkdir(exist_ok=True)
            self.pending = download(tag, self.folder)
            if not self.pending:
                self.message = f"{tag} 缺少校验文件，点击手动下载"
                return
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
