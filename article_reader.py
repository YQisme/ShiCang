"""拾藏内置文章阅读窗口。"""
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView


def article_url(value):
    url = QUrl(value.strip())
    if not url.isValid() or url.scheme().lower() not in ("https", "http") or not url.host():
        raise ValueError("文章地址无效")
    return url


class ArticlePage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        # Keep the reader on web content without handing arbitrary local
        # file paths or custom application protocols to the operating system.
        return url.scheme().lower() in ("https", "http") or url.toString() == "about:blank"


class ArticleReader(QMainWindow):
    def __init__(self, url):
        super().__init__()
        self.setWindowTitle("拾藏 · 文章阅读")
        self.resize(1060, 790)
        self.setMinimumSize(680, 480)
        self.original_url = article_url(url)

        surface = QWidget()
        surface.setObjectName("reader")
        layout = QVBoxLayout(surface)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(surface)

        bar = QWidget()
        bar.setObjectName("toolbar")
        actions = QHBoxLayout(bar)
        actions.setContentsMargins(14, 10, 14, 10)
        actions.setSpacing(8)
        self.back = QPushButton("后退")
        self.forward = QPushButton("前进")
        self.reload = QPushButton("刷新")
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.address.setPlaceholderText("原文地址")
        self.copy = QPushButton("复制地址")
        self.external = QPushButton("浏览器打开")
        for button in (self.back, self.forward, self.reload):
            actions.addWidget(button)
        actions.addWidget(self.address, 1)
        actions.addWidget(self.copy)
        actions.addWidget(self.external)
        layout.addWidget(bar)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.web = QWebEngineView()
        # A private browser profile keeps browsing state local to this
        # reader session and independent of the desktop browser.
        self.profile = QWebEngineProfile(self)
        self.page = ArticlePage(self.profile, self.web)
        self.web.setPage(self.page)
        layout.addWidget(self.web, 1)

        self.message = QLabel("正在载入文章")
        self.statusBar().addWidget(self.message, 1)
        self.back.clicked.connect(self.web.back)
        self.forward.clicked.connect(self.web.forward)
        self.reload.clicked.connect(self.web.reload)
        self.copy.clicked.connect(self.copy_address)
        self.external.clicked.connect(self.open_external)
        self.web.urlChanged.connect(self.update_address)
        self.web.titleChanged.connect(self.update_title)
        self.web.loadStarted.connect(self.loading)
        self.web.loadProgress.connect(self.progress.setValue)
        self.web.loadFinished.connect(self.loaded)
        self.page.newWindowRequested.connect(self.open_in_reader)

        self.setStyleSheet("""
            QWidget#reader { background: #f3f5f1; }
            QWidget#toolbar { background: #24372e; }
            QPushButton { background: #e4eae4; color: #24372e;
                border: 0; padding: 7px 10px; border-radius: 3px; }
            QPushButton:hover { background: #d4e9df; }
            QPushButton:disabled { color: #78867e; background: #d5ddd5; }
            QLineEdit { background: #ffffff; color: #24372e;
                padding: 7px 10px; border: 1px solid #d9e1d9; border-radius: 3px; }
            QProgressBar { border: 0; background: #d9e1d9; }
            QProgressBar::chunk { background: #176b51; }
            QStatusBar { background: #f3f5f1; color: #68756c; }
        """)
        self.update_address(self.original_url)
        self.web.setUrl(self.original_url)

    def update_address(self, url):
        if url.scheme().lower() in ("http", "https"):
            self.address.setText(url.toString())
        self.back.setEnabled(self.web.history().canGoBack())
        self.forward.setEnabled(self.web.history().canGoForward())

    def update_title(self, title):
        self.setWindowTitle(f"拾藏 · {title}" if title.strip() else "拾藏 · 文章阅读")

    def loading(self):
        self.progress.setValue(0)
        self.progress.show()
        self.message.setText("正在载入文章…")

    def loaded(self, success):
        self.progress.hide()
        self.update_address(self.web.url())
        self.message.setText("文章已载入" if success else
                             "文章加载失败，可刷新或使用系统浏览器打开。")

    def current_url(self):
        return article_url(self.address.text())

    def copy_address(self):
        QApplication.clipboard().setText(self.current_url().toString())
        self.message.setText("已复制文章地址")

    def open_external(self):
        QDesktopServices.openUrl(self.current_url())

    def open_in_reader(self, request):
        try:
            url = article_url(request.requestedUrl().toString())
        except ValueError:
            return
        self.web.setUrl(url)


def main():
    # The manager passes the saved article address over stdin to the reader.
    # A command line URL also works for standalone use.
    url = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.readline().strip()
    application = QApplication([sys.argv[0]])
    application.setApplicationName("拾藏文章阅读")
    window = ArticleReader(url)
    window.show()
    sys.exit(application.exec())


if __name__ == "__main__":
    main()
