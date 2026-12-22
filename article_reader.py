"""拾藏内置阅读器，使用 Windows WebView2 运行时。"""
import sys
import ctypes
import argparse
import sqlite3
import threading
from pathlib import Path
from urllib.parse import urlsplit
import webbrowser
import winreg

from window_geometry import remember_window
from library import Library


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


def reader_command(url, database, key, ready_file=None):
    command = [sys.executable, '--article-reader'] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).resolve())]
    command.append(url)
    if key:
        command.extend(['--database', str(Path(database).resolve()), '--item-id', key])
    if ready_file is not None:
        command.extend(['--ready-file', str(ready_file)])
    return command


def show_page_loading(window):
    """Display an animated native loading card until the first article loads."""
    from System import Action
    from System.Drawing import Color, Font, Rectangle
    from System.Windows.Forms import Label, Panel, ProgressBar, ProgressBarStyle, Timer
    from System.Drawing import ContentAlignment

    form = window.native
    panel = Panel()
    panel.BackColor = Color.White
    label = Label()
    label.Text = "正在加载文章…"
    label.ForeColor = Color.FromArgb(33, 60, 53)
    font = Font("Microsoft YaHei UI", 11)
    label.Font = font
    label.TextAlign = ContentAlignment.MiddleCenter
    bar = ProgressBar()
    bar.Style = ProgressBarStyle.Marquee
    bar.MarqueeAnimationSpeed = 25
    panel.Controls.Add(label)
    panel.Controls.Add(bar)
    timer = Timer()
    timer.Interval = 30000

    def layout(*_):
        if panel.IsDisposed:
            return
        area = form.webview.Bounds
        scale = form.DeviceDpi / 96
        width, height = round(230 * scale), round(90 * scale)
        panel.Bounds = Rectangle(area.Left + (area.Width - width) // 2,
                                 area.Top + (area.Height - height) // 2, width, height)
        label.Bounds = Rectangle(0, round(12 * scale), width, round(35 * scale))
        bar.Bounds = Rectangle(round(25 * scale), round(57 * scale), width - round(50 * scale), round(8 * scale))
        panel.BringToFront()

    def hide(*_):
        if panel.IsDisposed or form.IsDisposed:
            return
        if form.InvokeRequired:
            try:
                form.BeginInvoke(Action(hide))
            except Exception:
                pass
            return
        panel.Dispose()

    def dispose_resources(*_):
        timer.Stop()
        timer.Dispose()
        font.Dispose()

    form.Controls.Add(panel)
    panel.Disposed += dispose_resources
    form.ClientSizeChanged += layout
    form.Shown += layout
    timer.Tick += hide
    window.events.loaded += hide
    layout()
    timer.Start()
    if window.events.loaded.is_set():
        hide()


def scroll_to_page_edge(window, bottom=False):
    """Jump within the document or the main scrollable article container."""
    window.evaluate_js("""(() => {
        const root = document.scrollingElement || document.documentElement;
        let target = root;
        if (root.scrollHeight <= root.clientHeight + 1) {
            let largest = 0;
            for (const element of document.querySelectorAll('body *')) {
                if (element.scrollHeight <= element.clientHeight + 1 || !/^(auto|scroll)$/.test(getComputedStyle(element).overflowY)) continue;
                const rect = element.getBoundingClientRect();
                const area = Math.max(0, Math.min(rect.right, innerWidth) - Math.max(rect.left, 0)) *
                             Math.max(0, Math.min(rect.bottom, innerHeight) - Math.max(rect.top, 0));
                if (area > largest) { largest = area; target = element; }
            }
        }
        const behavior = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
        target.scrollTo({top: %s, behavior});
    })()""" % ("target.scrollHeight" if bottom else "0"))


def enable_text_context_menu(window):
    """Allow the native WebView2 context menu, including Copy for selected text."""
    webview = window.native.webview

    def initialized(_, args):
        if args.IsSuccess:
            webview.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True

    webview.CoreWebView2InitializationCompleted += initialized
    if webview.CoreWebView2 is not None:
        webview.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True


def floating_reading_controls(window, get_status, mark):
    """Add native controls over the WebView, outside the article's webpage."""
    from System import Action
    from System.Drawing import Bitmap, Color, Font, FontStyle, Graphics, Pen, Rectangle, Region, Size
    from System.Drawing.Drawing2D import GraphicsPath, LineCap, LineJoin, SmoothingMode
    from System.Windows.Forms import Button, CheckBox, FlatStyle, Panel, TextRenderer, Timer, ToolTip

    form = window.native
    panel = Panel()
    panel.AccessibleName = "阅读工具"
    panel.BackColor = Color.FromArgb(255, 255, 255)
    choices = {}
    navigation = []
    tips = ToolTip()
    font = Font("Microsoft YaHei UI", 10, FontStyle.Bold)
    green = Color.FromArgb(8, 124, 97)
    pale = Color.FromArgb(235, 244, 239)
    ink = Color.FromArgb(33, 60, 53)
    outline = Color.FromArgb(219, 231, 225)
    tile = Color.FromArgb(245, 248, 246)
    hover = Color.FromArgb(225, 240, 232)
    hover_targets = {}
    hover_timer = Timer()
    hover_timer.Interval = 16
    icon_size = 0

    def rounded_path(width, height, radius):
        path = GraphicsPath()
        diameter = min(2 * radius, width, height)
        for x, y, angle in ((0, 0, 180), (width - diameter, 0, 270),
                            (width - diameter, height - diameter, 0), (0, height - diameter, 90)):
            path.AddArc(x, y, diameter, diameter, angle, 90)
        path.CloseFigure()
        return path

    def round_control(control, radius):
        path = rounded_path(control.Width, control.Height, radius)
        try:
            previous = control.Region
            control.Region = Region(path)
            if previous is not None:
                previous.Dispose()
        finally:
            path.Dispose()

    def paint_border(_, args):
        scale = form.DeviceDpi / 96
        path = rounded_path(panel.Width - 1, panel.Height - 1, max(1, round(12 * scale)))
        pen = Pen(outline)
        try:
            args.Graphics.SmoothingMode = SmoothingMode.AntiAlias
            args.Graphics.DrawPath(pen, path)
        finally:
            pen.Dispose()
            path.Dispose()

    def draw_edge_icon(bottom, size):
        bitmap = Bitmap(size, size)
        graphics = Graphics.FromImage(bitmap)
        pen = Pen(green, 2.0)
        try:
            graphics.SmoothingMode = SmoothingMode.AntiAlias
            graphics.ScaleTransform(size / 24, size / 24)
            pen.StartCap = LineCap.Round
            pen.EndCap = LineCap.Round
            pen.LineJoin = LineJoin.Round
            bar_y, tip_y, tail_y, wing_y = (20, 16, 4, 11) if bottom else (4, 8, 20, 13)
            graphics.DrawLine(pen, 5, bar_y, 19, bar_y)
            graphics.DrawLine(pen, 12, tail_y, 12, tip_y)
            graphics.DrawLine(pen, 7, wing_y, 12, tip_y)
            graphics.DrawLine(pen, 17, wing_y, 12, tip_y)
        finally:
            pen.Dispose()
            graphics.Dispose()
        return bitmap

    def animate_hover(*_):
        moving = False
        for button, target in hover_targets.items():
            current = button.BackColor
            channels = [(getattr(current, name), getattr(target, name)) for name in ("R", "G", "B")]
            if all(abs(value - end) <= 2 for value, end in channels):
                color = target
            else:
                moving = True
                color = Color.FromArgb(*(round(value + (end - value) * .35) for value, end in channels))
            button.BackColor = color
            button.FlatAppearance.MouseOverBackColor = color
        if not moving:
            hover_timer.Stop()

    def set_hover(button, active):
        hover_targets[button] = hover if active else tile
        hover_timer.Start()

    hover_timer.Tick += animate_hover
    panel.Paint += paint_border

    def refresh():
        if form.IsDisposed or not form.IsHandleCreated:
            return
        if form.InvokeRequired:
            try:
                form.BeginInvoke(Action(refresh))
            except Exception:
                pass  # The reader may have closed while saving the status.
            return
        for status, checkbox in choices.items():
            active = get_status() == status
            checkbox.Checked = active
            checkbox.BackColor = pale if active else Color.White
            checkbox.ForeColor = green if active else ink
            checkbox.FlatAppearance.BorderColor = green if active else pale
            checkbox.FlatAppearance.MouseOverBackColor = pale

    for bottom, description in ((False, "返回顶部"), (True, "跳转底部")):
        button = Button()
        button.AccessibleName = description
        button.FlatStyle = FlatStyle.Flat
        button.UseVisualStyleBackColor = False
        button.ForeColor = green
        button.BackColor = tile
        button.FlatAppearance.BorderSize = 0
        button.FlatAppearance.MouseOverBackColor = tile
        button.FlatAppearance.MouseDownBackColor = hover
        button.MouseEnter += lambda _, __, button=button: set_hover(button, True)
        button.MouseLeave += lambda _, __, button=button: set_hover(button, False)
        hover_targets[button] = tile
        button.Click += lambda _, __, bottom=bottom: threading.Thread(
            target=scroll_to_page_edge, args=(window, bottom), daemon=True).start()
        tips.SetToolTip(button, description)
        panel.Controls.Add(button)
        navigation.append(button)

    for status in (("已看", "待看") if get_status() else ()):
        checkbox = CheckBox()
        checkbox.Text = status
        checkbox.AccessibleName = status
        checkbox.AutoCheck = False  # The saved state controls both check marks.
        checkbox.FlatStyle = FlatStyle.Flat
        checkbox.UseVisualStyleBackColor = False
        checkbox.Font = font
        checkbox.Click += lambda _, __, status=status: threading.Thread(target=mark, args=(status,), daemon=True).start()
        tips.SetToolTip(checkbox, f"勾选后将当前收藏标记为{status}")
        panel.Controls.Add(checkbox)
        choices[status] = checkbox

    def layout(*_):
        nonlocal icon_size
        area = form.webview.Bounds
        if area.Width <= 0 or area.Height <= 0:
            return
        scale = form.DeviceDpi / 96
        min_width, padding, min_height, gap = (max(1, round(value * scale)) for value in (100, 6, 35, 4))
        choice_width, height = min_width, min_height
        if choices:
            preferred = [checkbox.GetPreferredSize(Size.Empty) for checkbox in choices.values()]
            text_width = max(TextRenderer.MeasureText(checkbox.Text, checkbox.Font).Width for checkbox in choices.values())
            # Allow room for the check glyph, native text padding, and the full label.
            choice_width = max(min_width, max(size.Width for size in preferred) + round(12 * scale),
                               text_width + round(36 * scale))
            height = max(min_height, max(size.Height for size in preferred) + round(8 * scale))
        width = choice_width + 2 * padding + 2
        nav_height = max(1, round(40 * scale))
        total_height = nav_height + len(choices) * (height + gap) + 2 * padding + 2
        x = max(area.Left, area.Right - width - round(14 * scale))
        y = area.Top + max(0, (area.Height - total_height) // 2)
        panel.Bounds = Rectangle(x, y, width, total_height)
        left_width = (choice_width - gap) // 2
        navigation[0].Bounds = Rectangle(padding, padding, left_width, nav_height)
        navigation[1].Bounds = Rectangle(padding + left_width + gap, padding, choice_width - left_width - gap, nav_height)
        radius = max(1, round(8 * scale))
        round_control(panel, max(1, round(12 * scale)))
        for button in navigation:
            round_control(button, radius)
        new_icon_size = max(1, round(26 * scale))
        if new_icon_size != icon_size:
            for index, button in enumerate(navigation):
                old_image = button.Image
                button.Image = draw_edge_icon(index == 1, new_icon_size)
                if old_image is not None:
                    old_image.Dispose()
            icon_size = new_icon_size
        for index, checkbox in enumerate(choices.values()):
            checkbox.Bounds = Rectangle(padding, padding + nav_height + gap + index * (height + gap), choice_width, height)
            round_control(checkbox, radius)
        panel.BringToFront()

    form.Controls.Add(panel)

    def dispose_resources(*_):
        tips.Dispose()
        font.Dispose()
        hover_timer.Stop()
        hover_timer.Dispose()
        for button in navigation:
            if button.Image is not None:
                button.Image.Dispose()

    panel.Disposed += dispose_resources
    form.ClientSizeChanged += layout
    form.DpiChanged += layout
    form.webview.SizeChanged += layout
    form.Shown += layout
    refresh()
    layout()
    return refresh


def main(initial_url=None, database=None, item_id=None, ready_file=None):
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

    if initial_url is None:
        parser = argparse.ArgumentParser()
        parser.add_argument('url', nargs='?')
        parser.add_argument('--database', type=Path)
        parser.add_argument('--item-id')
        parser.add_argument('--ready-file', type=Path)
        args = parser.parse_args(sys.argv[2:] if sys.argv[1:2] == ['--article-reader'] else sys.argv[1:])
        initial_url, database, item_id = args.url or sys.stdin.readline().strip(), args.database, args.item_id
        ready_file = args.ready_file
    initial_url = article_url(initial_url)
    if not webview2_available():
        raise RuntimeError("缺少 Microsoft Edge WebView2 Runtime")

    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    page_title = "文章阅读"
    read_status = None
    if database and item_id and Path(database).is_file():
        library = Library(database)
        try:
            read_status = library.get_read_status(item_id)
        finally:
            library.db.close()
    initial_title = f"拾藏 · {page_title} [{read_status}]" if read_status else f"拾藏 · {page_title}"
    window = webview.create_window(initial_title, initial_url, width=1060, height=790,
                                   min_size=(680, 480), text_select=True, zoomable=True)
    remember_window(window, "reader")
    refresh_reading_controls = None
    reading_lock = threading.Lock()

    def display_title():
        suffix = f" [{read_status}]" if read_status else ""
        window.title = f"拾藏 · {page_title}{suffix}"

    def mark_reading(status):
        nonlocal read_status
        with reading_lock:
            try:
                if not Path(database).is_file():
                    raise ValueError("收藏库不存在。")
                library = Library(database)
                try:
                    library.set_read_status(item_id, status)
                    read_status = status
                finally:
                    library.db.close()
                if refresh_reading_controls:
                    refresh_reading_controls()
                display_title()
            except (OSError, ValueError, sqlite3.Error) as exc:
                window.title = f"拾藏 · 标记失败：{exc}"

    def attach_reading_controls():
        nonlocal refresh_reading_controls
        refresh_reading_controls = floating_reading_controls(window, lambda: read_status, mark_reading)

    def current_url():
        try:
            return article_url(str(window.get_current_url() or initial_url))
        except ValueError:
            return initial_url

    def update_title():
        nonlocal page_title
        try:
            title = window.evaluate_js("document.title")
            page_title = title if isinstance(title, str) and title.strip() else "文章阅读"
            display_title()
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
    window.events.before_show += attach_reading_controls
    window.events.before_show += lambda: enable_text_context_menu(window)
    window.events.before_show += lambda: show_page_loading(window)
    if ready_file is not None:
        def notify_shown():
            try:
                Path(ready_file).touch()
            except OSError:
                pass  # The parent may have stopped waiting.

        window.events.shown += notify_shown
    window.events.loaded += update_title
    icon = Path(__file__).resolve().parent / "assets" / "reader.ico"
    webview.start(gui="edgechromium", private_mode=True, menu=menu,
                  icon=str(icon) if icon.is_file() else None)


if __name__ == "__main__":
    main()
