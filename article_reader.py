"""拾藏内置阅读器，使用 Windows WebView2 运行时。"""
import sys
import ctypes
from pathlib import Path
from urllib.parse import urlsplit
import webbrowser
import winreg

from window_geometry import remember_window


WEBVIEW2_DOWNLOAD = "https://developer.microsoft.com/microsoft-edge/webview2/#download-section"
WEBVIEW2_KEY = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_available():
    """Detect the installed Evergreen WebView2 runtime."""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, WEBVIEW2_KEY, 0, winreg.KEY_READ | view) as key:
                    version = winreg.QueryValueEx(key, "pv")[0]
                    if version and version != "0.0.0.0":
                        return True
            except OSError:
                continue
    return False


def article_url(value):
    url = value.strip()
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("https", "http") or not parsed.hostname:
        raise ValueError("文章地址无效")
    return url


def main(initial_url=None):
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Shicang.Reader")
    except OSError:
        pass
    # Developers may install the reader dependencies into the ignored
    # build directory. A bundled application already includes them.
    if not getattr(sys, "frozen", False):
        local_dependencies = Path(__file__).resolve().parent / "build" / "reader-deps"
        if local_dependencies.is_dir():
            sys.path.insert(0, str(local_dependencies))
    import webview
    from webview.menu import MenuAction
    import win32clipboard
    import win32con

    initial_url = article_url(initial_url or (
        sys.argv[1] if len(sys.argv) > 1 else sys.stdin.readline().strip()))
    if not webview2_available():
        raise RuntimeError("缺少 Microsoft Edge WebView2 Runtime")

    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    window = webview.create_window("拾藏 · 文章阅读", initial_url, width=1060, height=790,
                                   min_size=(680, 480), text_select=True, zoomable=True)
    remember_window(window, "reader")

    def current_url():
        try:
            return article_url(str(window.get_current_url() or initial_url))
        except ValueError:
            return initial_url

    def update_title():
        try:
            title = window.evaluate_js("document.title")
            window.title = f"拾藏 · {title}" if isinstance(title, str) and title.strip() else "拾藏 · 文章阅读"
        except Exception:
            pass

    def copy_address():
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(current_url(), win32con.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()

    menu = [
        MenuAction("后退", lambda: window.evaluate_js("history.back()")),
        MenuAction("前进", lambda: window.evaluate_js("history.forward()")),
        MenuAction("刷新", lambda: window.evaluate_js("location.reload()")),
        MenuAction("复制地址", copy_address),
        MenuAction("浏览器打开", lambda: webbrowser.open(current_url())),
    ]
    window.events.loaded += update_title
    icon = Path(__file__).resolve().parent / "assets" / "reader.ico"
    webview.start(gui="edgechromium", private_mode=True, menu=menu,
                  icon=str(icon) if icon.is_file() else None)


if __name__ == "__main__":
    main()
