"""Read the visible Windows Weixin Favorites list through UI Automation."""
import datetime as dt
import ctypes
import hashlib
import logging
import re
import time
import unicodedata

LOG = logging.getLogger("shicang.wechat")

PREFIXES = {
    "Links": "链接", "Link": "链接", "Notes": "笔记", "Note": "笔记",
    "Images": "图片", "Photos": "图片", "Photo": "图片", "Videos": "视频",
    "Video": "视频", "Files": "文件", "File": "文件", "Music": "音乐",
    "Voice": "语音", "Chats": "聊天记录", "Chat": "聊天记录",
    "Text": "文字", "Locations": "位置", "Location": "位置",
    "Mini Programs": "小程序", "Channels": "视频号",
    "链接": "链接", "笔记": "笔记", "图片": "图片", "视频": "视频",
    "文件": "文件", "音乐": "音乐", "语音": "语音", "聊天记录": "聊天记录",
    "文字": "文字", "位置": "位置", "小程序": "小程序", "视频号": "视频号",
}
DATE_AT_END = re.compile(
    r"(Today|Yesterday|今天|昨天|前天|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"星期[一二三四五六日天]|周[一二三四五六日天]|"
    r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|\d{1,2}[-/.月]\d{1,2}日?|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}(?:,\s*\d{4})?)\s*$",
    re.IGNORECASE)


def parse_date(label, today):
    if label.lower() in ("today", "今天"):
        return today
    if label.lower() in ("yesterday", "昨天"):
        return today - dt.timedelta(days=1)
    if label == "前天":
        return today - dt.timedelta(days=2)
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    if label.lower() in [day.lower() for day in weekdays]:
        weekday = [day.lower() for day in weekdays].index(label.lower())
        return today - dt.timedelta(days=(today.weekday() - weekday) % 7 or 7)
    if label.startswith(("星期", "周")):
        weekday = "一二三四五六日".index(label[-1].replace("天", "日"))
        return today - dt.timedelta(days=(today.weekday() - weekday) % 7 or 7)
    normalized = re.sub(r"[年/.月]", "-", label).rstrip("日")
    try:
        nums = [int(part) for part in normalized.split("-")]
        if len(nums) == 3:
            return dt.date(*nums)
        if len(nums) == 2:
            date = dt.date(today.year, *nums)
            return date.replace(year=today.year - 1) if date > today else date
    except ValueError:
        pass
    for fmt in ("%b %d, %Y", "%b %d"):
        try:
            parsed = dt.datetime.strptime(label, fmt).date()
            if fmt == "%b %d":
                parsed = parsed.replace(year=today.year)
                if parsed > today:
                    parsed = parsed.replace(year=today.year - 1)
            return parsed
        except ValueError:
            pass
    return None


def parse_item(raw, today=None, account=""):
    today = today or dt.date.today()
    raw = raw.strip()
    if not raw:
        return None
    body = raw
    date = ""
    match = DATE_AT_END.search(body)
    if match:
        parsed = parse_date(match.group(), today)
        if parsed:
            date = parsed.isoformat()
            body = body[:match.start()].rstrip()
    kind = "其他"
    for prefix in sorted(PREFIXES, key=len, reverse=True):
        if body.startswith(prefix):
            kind = PREFIXES[prefix]
            body = body[len(prefix):].lstrip()
            break
    if account and body.endswith(account):
        body = body[:-len(account)].rstrip()
    if not body:
        body = kind
    identity = hashlib.sha256((kind + "|" + body + "|" + date).encode()).hexdigest()
    return {
        "id": "wechat-ui:" + identity, "title": body.splitlines()[0][:100],
        "text": body, "type": kind, "date": date, "account": account,
    }


def activate_weixin():
    """Transfer foreground from the user's sync button to the Weixin window."""
    try:
        import win32gui
        import win32con
        import win32process
        import win32api
        for title in ("Weixin", "微信"):
            handle = win32gui.FindWindow(None, title)
            if not handle:
                continue
            pid = win32process.GetWindowThreadProcessId(handle)[1]
            process = win32api.OpenProcess(0x1000, False, pid)  # query executable name only
            try:
                buffer = ctypes.create_unicode_buffer(2048)
                length = ctypes.c_ulong(len(buffer))
                if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
                        int(process), 0, buffer, ctypes.byref(length)):
                    continue
                if buffer.value.rsplit("\\", 1)[-1].lower() not in ("weixin.exe", "wechat.exe"):
                    continue
            finally:
                process.Close()
            if win32gui.IsIconic(handle):
                win32gui.ShowWindow(handle, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(handle)
            return win32gui.GetForegroundWindow() == handle
    except Exception as exc:
        LOG.info("Could not activate Weixin: %s", type(exc).__name__)
    return False


def wheel_reader(favorites):
    """Use the foreground Weixin list to scroll Qt's virtualized rows."""
    try:
        import win32api
        import win32con
        import win32gui
        import win32process
        rect = favorites.CurrentBoundingRectangle
        point = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        process_id = favorites.CurrentProcessId
        # Use the target's actual top-level window, never the current focus alone.
        handles = []
        def collect(hwnd, _):
            if (win32gui.IsWindowVisible(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == process_id):
                handles.append(hwnd)
            return True
        win32gui.EnumWindows(collect, None)
        handles.sort(key=lambda hwnd: win32gui.GetWindowText(hwnd) not in ("Weixin", "微信", "WeChat"))
        for handle in handles:
            left, top, right, bottom = win32gui.GetWindowRect(handle)
            if left <= point[0] < right and top <= point[1] < bottom:
                try:
                    win32gui.SetForegroundWindow(handle)
                except Exception:
                    pass
                break
        else:
            return None
    except (ImportError, OSError) as exc:
        LOG.warning("Cannot initialize wheel: %s", type(exc).__name__)
        return None

    original = win32api.GetCursorPos()
    time.sleep(0.35)

    def wheel(amount):
        # A single real wheel detent is necessary: some Qt views discard
        # fractional detents and synthetic window messages entirely.
        if not win32gui.IsWindow(handle) or win32api.GetAsyncKeyState(win32con.VK_ESCAPE) & 0x8000:
            return False
        rect = favorites.CurrentBoundingRectangle
        point = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        foreground = win32gui.GetForegroundWindow()
        under_cursor = win32gui.WindowFromPoint(point)
        if (not foreground or not under_cursor
                or win32process.GetWindowThreadProcessId(foreground)[1] != process_id
                or win32process.GetWindowThreadProcessId(under_cursor)[1] != process_id):
            return False
        win32api.SetCursorPos(point)
        # Let Qt update the hovered viewport before sending wheel input.
        time.sleep(0.08)
        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, amount, 0)
        return True

    def restore_cursor():
        win32api.SetCursorPos(original)

    return wheel, restore_cursor


def keyboard_reader(favorites, automation, uia, item_condition):
    """Use keyboard navigation if the native favorites list ignores wheel input."""
    try:
        import win32api
        import win32con
        import win32gui
        import win32process
    except ImportError:
        return None

    process_id = favorites.CurrentProcessId

    def active():
        window = win32gui.GetForegroundWindow()
        if not window or win32process.GetWindowThreadProcessId(window)[1] != process_id:
            return False
        return not (win32api.GetAsyncKeyState(win32con.VK_ESCAPE) & 0x8000)

    def focused():
        if not active():
            return False
        element = automation.GetFocusedElement()
        walker = automation.ControlViewWalker
        while element:
            if automation.CompareElements(element, favorites):
                return True
            element = walker.GetParentElement(element)
        return False

    try:
        favorites.SetFocus()
        if not focused():
            items = favorites.FindAll(uia.TreeScope_Children, item_condition)
            if not items.Length:
                return None
            items.GetElement(0).SetFocus()
        if not focused():
            return None
    except Exception:
        return None

    def key(code):
        if not focused():
            return False
        win32api.keybd_event(code, 0, 0, 0)
        win32api.keybd_event(code, 0, win32con.KEYEVENTF_KEYUP, 0)
        return True

    return lambda: key(win32con.VK_HOME), lambda: key(win32con.VK_DOWN)


def rewind_to_top(visible_names, wheel, home=None, max_steps=3000):
    """Jump back to the newest favorites, with a fast wheel fallback."""
    if home and home():
        time.sleep(0.25)

    fast_delta = 12000  # 100 wheel detents instead of ten
    normal_delta = 1200
    stable = 0
    previous = visible_names()
    for _ in range(max_steps):
        # Verify a possible top boundary with ordinary wheel events in
        # case this Qt version ignores unusually large wheel deltas.
        amount = fast_delta if stable == 0 else normal_delta
        if not wheel(amount):
            return False
        time.sleep(0.22 if stable == 0 else 0.35)
        current = visible_names()
        if current == previous:
            stable += 1
            if stable >= 3:
                return True
        else:
            if stable and amount == normal_delta:
                fast_delta = normal_delta
            stable = 0
            previous = current
    return False


def wait_for_page(visible_names, previous):
    """Observe a scroll until its accessible rows settle, without a fixed long wait."""
    time.sleep(0.12)
    current = visible_names()
    for _ in range(5):
        time.sleep(0.08)
        updated = visible_names()
        if any(current) and current != previous and updated == current:
            return current
        current = updated
    return current


def advance_wheel_page(visible_names, wheel, previous, step, limit):
    """Advance with an overlapping viewport; reduce the step if it overshoots."""
    if not wheel(-120 * step):
        return previous, step, limit, "stopped"
    current = wait_for_page(visible_names, previous)
    if current == previous:
        return current, 1, limit, "stalled"

    old = set(filter(None, previous))
    shared = old.intersection(filter(None, current))
    if not shared:
        if step > 1 and wheel(120 * step):
            recovered = wait_for_page(visible_names, current)
            if recovered == previous:
                return recovered, 1, step - 1, "retry"
        return current, 1, 1, "gap"

    # Estimate the number of rows moved per detent, retaining at least
    # two overlapping rows wherever the viewport is large enough.
    moved_rows = max(1, len(old) - len(shared))
    next_step = max(1, min(limit, (len(old) - 2) * step // moved_rows))
    return current, next_step, limit, "ok"


def row_click_points(rect, view):
    """Return interior points on the currently visible part of a row."""
    left, top = max(rect.left, view.left), max(rect.top, view.top)
    right, bottom = min(rect.right, view.right), min(rect.bottom, view.bottom)
    if right - left < 12 or bottom - top < max(12, min(36, (rect.bottom - rect.top) // 3)):
        return []
    width, height = right - left, bottom - top
    return [
        (left + width // 3, top + height // 2),
        (left + width // 3, top + height // 4),
        (left + width // 2, top + height // 2),
        (left + width * 2 // 3, top + height // 2),
    ]


def matches_delete_prompt(prompt, expected_text):
    """Match Weixin's quoted confirmation title to the selected row."""
    match = re.fullmatch(
        r'\s*(?:Delete\s*|(?:确定|是否)?删除\s*)["“](.*?)["”]\s*[?？]\s*',
        prompt, re.IGNORECASE | re.DOTALL)
    if not match:
        return False

    def compact(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()

    excerpt = compact(match.group(1))
    expected = compact(expected_text)
    truncated = excerpt.endswith("...")
    if truncated:
        excerpt = excerpt[:-3].rstrip(".,，、")
    if not excerpt:
        return False
    return expected == excerpt or (
        len(excerpt) >= (8 if truncated else 4) and expected.startswith(excerpt))


def is_delete_warning(text):
    normalized = " ".join(text.casefold().split())
    return ("cannot be recovered after deletion" in normalized
            or "删除后无法恢复" in normalized
            or "删除后不可恢复" in normalized)


class ArticleLinks:
    """Copy real URLs through Weixin's Copy URL menu, keeping the clipboard."""

    def __init__(self, automation, root, favorites, uia):
        import win32api
        import win32clipboard
        import win32con
        import win32gui
        import win32process
        self.api = win32api
        self.clipboard = win32clipboard
        self.con = win32con
        self.gui = win32gui
        self.process = win32process
        self.automation = automation
        self.root = root
        self.favorites = favorites
        self.uia = uia
        self.pid = favorites.CurrentProcessId
        self.ole = ctypes.OleDLL("ole32.dll")
        self.ole.OleInitialize(None)
        self.original = ctypes.c_void_p()
        self.last_sequence = None
        try:
            self.ole.OleGetClipboard(ctypes.byref(self.original))
        except OSError:
            self.ole.OleUninitialize()
            raise
        name_condition = automation.CreateOrCondition(
            automation.CreatePropertyCondition(uia.UIA_NamePropertyId, "Copy URL"),
            automation.CreateOrCondition(
                automation.CreatePropertyCondition(uia.UIA_NamePropertyId, "复制链接"),
                automation.CreatePropertyCondition(uia.UIA_NamePropertyId, "复制网址")))
        self.condition = automation.CreateAndCondition(
            name_condition, automation.CreateAndCondition(
                automation.CreatePropertyCondition(uia.UIA_ProcessIdPropertyId, self.pid),
                automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId,
                                                   uia.UIA_MenuItemControlTypeId)))
        self.context_condition = automation.CreateAndCondition(
            automation.CreatePropertyCondition(uia.UIA_AutomationIdPropertyId, "XMenuItem"),
            automation.CreatePropertyCondition(uia.UIA_ProcessIdPropertyId, self.pid))
        self.menu_cache = automation.CreateCacheRequest()
        self.menu_cache.AddProperty(uia.UIA_BoundingRectanglePropertyId)
        self.menu_cache.AddProperty(uia.UIA_NamePropertyId)

    def _find_row(self, name):
        condition = self.automation.CreateAndCondition(
            self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, name),
            self.automation.CreatePropertyCondition(
                self.uia.UIA_ControlTypePropertyId, self.uia.UIA_ListItemControlTypeId))
        return self.favorites.FindFirst(self.uia.TreeScope_Children, condition)

    def _hit_row(self, point, expected):
        """Reject coordinates that resolve to another row or another control."""
        try:
            element = self.automation.ElementFromPoint(self.uia.tagPOINT(*point))
            walker = self.automation.ControlViewWalker
            for _ in range(12):
                if not element or element.CurrentProcessId != self.pid:
                    return False
                if self.automation.CompareElements(element, expected):
                    return True
                if element.CurrentControlType == self.uia.UIA_ListItemControlTypeId:
                    return element.CurrentName == expected.CurrentName
                if self.automation.CompareElements(element, self.favorites):
                    # Some Qt builds identify only the list, not its child row.
                    return None
                element = walker.GetParentElement(element)
        except Exception:
            return None
        return False

    def _foreground(self):
        handle = self.gui.GetForegroundWindow()
        return handle and self.process.GetWindowThreadProcessId(handle)[1] == self.pid

    def _click(self, point, right=False, expected=None, strict=False):
        handle = self.gui.WindowFromPoint(point)
        if not self._foreground() or not handle:
            LOG.warning("Copy URL click unavailable: foreground or window missing")
            return False
        if self.process.GetWindowThreadProcessId(handle)[1] != self.pid:
            LOG.warning("Copy URL click unavailable: target belongs to another window")
            return False
        self.api.SetCursorPos(point)
        time.sleep(0.06)
        if expected is not None:
            hit = self._hit_row(point, expected)
            if hit is False or (strict and hit is not True):
                return False
        self.api.mouse_event(self.con.MOUSEEVENTF_RIGHTDOWN if right else self.con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        self.api.mouse_event(self.con.MOUSEEVENTF_RIGHTUP if right else self.con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True

    def copy(self, name):
        if not self._foreground():
            LOG.warning("Copy URL unavailable: Weixin is not foreground")
            return None
        attempted = False
        for index in range(4):
            if not self._foreground():
                break
            # Copying a previous URL or a scroll may invalidate all old row
            # proxies. Resolve the article by its accessible name each time.
            try:
                item = self._find_row(name)
                if not item:
                    LOG.debug("Article row unavailable after refreshing the list")
                    break
                points = row_click_points(item.CurrentBoundingRectangle,
                                          self.favorites.CurrentBoundingRectangle)
                if not points:
                    LOG.debug("Article row clipped outside the visible area")
                    break
                point = points[index]
                hit = self._hit_row(point, item)
                LOG.debug("Article click candidate %s, hit result %s", point, hit)
                if hit is False:
                    continue
                attempted = True
                url = self._copy_at(point, item)
                if url:
                    return url
            except Exception as exc:
                LOG.debug("Retrying article position: %s", type(exc).__name__)
        if not attempted:
            LOG.debug("Article link deferred until its row is visible")
            return None
        try:
            url = self._copy_with_keyboard(name)
            if url:
                return url
        except Exception as exc:
            LOG.debug("Article keyboard context menu unavailable: %s", type(exc).__name__)
        LOG.warning("Copy URL not found for the verified article row")
        return ""

    def delete_favorite(self, name, visible_names, expected_url=""):
        """Delete only an exact visible row and an exact Delete menu command."""
        if not self._foreground() or visible_names().count(name) != 1:
            return False
        if expected_url and self.copy(name) != expected_url:
            LOG.warning("Delete skipped because the article URL could not be verified")
            return False
        original_window = self.gui.GetForegroundWindow()
        item = self._find_row(name)
        if not item:
            return False
        points = row_click_points(item.CurrentBoundingRectangle,
                                  self.favorites.CurrentBoundingRectangle)
        target = next((point for point in points if self._hit_row(point, item) is True), None)
        if target is None or visible_names().count(name) != 1:
            return False
        if not self._click(target, right=True, expected=item, strict=True):
            return False
        condition = self.automation.CreateAndCondition(
            self.automation.CreateOrCondition(
                self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, "Delete"),
                self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, "删除")),
            self.automation.CreateAndCondition(
                self.context_condition,
                self.automation.CreatePropertyCondition(
                    self.uia.UIA_ControlTypePropertyId, self.uia.UIA_MenuItemControlTypeId)))
        menu = None
        for _ in range(3):
            time.sleep(0.12)
            menu = self.root.FindFirstBuildCache(self.uia.TreeScope_Subtree, condition, self.menu_cache)
            if menu:
                break
        if not menu:
            self.api.keybd_event(self.con.VK_ESCAPE, 0, 0, 0)
            self.api.keybd_event(self.con.VK_ESCAPE, 0, self.con.KEYEVENTF_KEYUP, 0)
            return False
        box = menu.CachedBoundingRectangle
        if (box.right <= box.left or box.bottom <= box.top
                or not self._click(((box.left + box.right) // 2, (box.top + box.bottom) // 2))):
            return False
        expected = parse_item(name)
        if not expected:
            return False
        confirmation_clicked = False
        for _ in range(60):
            time.sleep(0.5)
            if not self._foreground():
                return False
            if not confirmation_clicked:
                try:
                    result = self.confirm_delete_dialog(expected["text"])
                except Exception as exc:
                    LOG.debug("Waiting for Weixin confirmation controls: %s", type(exc).__name__)
                    continue
                if result is False:
                    return False
                confirmation_clicked = result is True
            if (self.gui.GetForegroundWindow() == original_window
                    and not self.favorites.CurrentIsOffscreen and name not in visible_names()):
                time.sleep(0.25)
                return (self.gui.GetForegroundWindow() == original_window
                        and not self.favorites.CurrentIsOffscreen and name not in visible_names())
        return False

    def confirm_delete_dialog(self, expected_text):
        """Confirm only the native dialog belonging to the selected item."""
        if not self._foreground():
            return False
        process = self.automation.CreatePropertyCondition(self.uia.UIA_ProcessIdPropertyId, self.pid)
        button = self.automation.CreatePropertyCondition(
            self.uia.UIA_ControlTypePropertyId, self.uia.UIA_ButtonControlTypeId)

        def named_button(english, chinese):
            return self.automation.CreateAndCondition(
                self.automation.CreateAndCondition(process, button),
                self.automation.CreateOrCondition(
                    self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, english),
                    self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, chinese)))

        cancel = self.root.FindAll(self.uia.TreeScope_Subtree, named_button("Cancel", "取消"))
        delete_condition = named_button("Delete", "删除")
        text_condition = self.automation.CreateAndCondition(
            process, self.automation.CreatePropertyCondition(
                self.uia.UIA_ControlTypePropertyId, self.uia.UIA_TextControlTypeId))
        walker = self.automation.ControlViewWalker
        candidates = []
        for index in range(cancel.Length):
            group = walker.GetParentElement(cancel.GetElement(index))
            # The confirmed Weixin dialog has a button group nested inside
            # a group containing the quoted title and irreversible warning.
            for _ in range(5):
                if not group or group.CurrentProcessId != self.pid:
                    break
                texts = group.FindAllBuildCache(
                    self.uia.TreeScope_Subtree, text_condition, self.menu_cache)
                names = [texts.GetElement(i).CachedName or "" for i in range(texts.Length)]
                if any(is_delete_warning(text) for text in names):
                    buttons = group.FindAllBuildCache(
                        self.uia.TreeScope_Subtree, delete_condition, self.menu_cache)
                    if buttons.Length != 1 or not any(
                            matches_delete_prompt(text, expected_text) for text in names):
                        LOG.warning("Weixin deletion confirmation did not match the selected article")
                        return False
                    rect = buttons.GetElement(0).CachedBoundingRectangle
                    if rect.right <= rect.left or rect.bottom <= rect.top:
                        return False
                    candidates.append(((rect.left + rect.right) // 2,
                                       (rect.top + rect.bottom) // 2))
                    break
                if group.CurrentControlType == self.uia.UIA_WindowControlTypeId:
                    break
                group = walker.GetParentElement(group)
        if not candidates:
            return None
        unique = set(candidates)
        if len(unique) != 1:
            return False
        return self._click(candidates[0])

    def _copy_at(self, point, item):
        before = self.clipboard.GetClipboardSequenceNumber()
        if not self._click(point, right=True, expected=item):
            return ""
        return self._copy_open_menu(before)

    def _copy_with_keyboard(self, name):
        """Try the context-menu key on the exact focused article as a fallback."""
        if not self._foreground():
            return ""
        item = self._find_row(name)
        if not item:
            return ""
        item.SetFocus()
        focused = self.automation.GetFocusedElement()
        if not focused or not self.automation.CompareElements(focused, item):
            return ""
        before = self.clipboard.GetClipboardSequenceNumber()
        self.api.keybd_event(self.con.VK_SHIFT, 0, 0, 0)
        try:
            self.api.keybd_event(self.con.VK_F10, 0, 0, 0)
            self.api.keybd_event(self.con.VK_F10, 0, self.con.KEYEVENTF_KEYUP, 0)
        finally:
            self.api.keybd_event(self.con.VK_SHIFT, 0, self.con.KEYEVENTF_KEYUP, 0)
        return self._copy_open_menu(before)

    def _copy_open_menu(self, before):
        copied = False
        try:
            menu = None
            for _ in range(3):
                time.sleep(0.12)
                menu = self.root.FindFirstBuildCache(
                    self.uia.TreeScope_Subtree, self.condition, self.menu_cache)
                if menu:
                    break
            if not menu:
                LOG.debug("Copy URL menu not found at this position; trying another")
                return ""
            # A live Invoke or bounding-box request invalidates this temporary
            # Qt menu on Weixin 4.2. Read the cached location in the same UIA
            # request that identifies the exact Copy URL entry.
            box = menu.CachedBoundingRectangle
            if box.right <= box.left or box.bottom <= box.top:
                LOG.warning("Copy URL menu has no visible rectangle")
                return ""
            LOG.info("Copy URL item identified with cached rectangle")
            if not self._click(((box.left + box.right) // 2, (box.top + box.bottom) // 2)):
                return ""
            for _ in range(10):
                time.sleep(0.06)
                sequence = self.clipboard.GetClipboardSequenceNumber()
                if sequence == before:
                    continue
                self.last_sequence = sequence
                try:
                    self.clipboard.OpenClipboard()
                    try:
                        text = self.clipboard.GetClipboardData(self.con.CF_UNICODETEXT).strip()
                    finally:
                        self.clipboard.CloseClipboard()
                    if re.fullmatch(r"https?://[^\s]+", text, re.IGNORECASE):
                        self.last_sequence = self.clipboard.GetClipboardSequenceNumber()
                        LOG.info("Copied an article URL")
                        copied = True
                        return text
                    LOG.warning("Copied clipboard text is not an HTTP URL")
                    return ""
                except Exception:
                    continue
            LOG.warning("Copy URL did not change the clipboard")
            return ""
        finally:
            try:
                if (not copied and self._foreground()
                        and self.root.FindFirst(self.uia.TreeScope_Subtree, self.context_condition)):
                    self.api.keybd_event(self.con.VK_ESCAPE, 0, 0, 0)
                    self.api.keybd_event(self.con.VK_ESCAPE, 0, self.con.KEYEVENTF_KEYUP, 0)
            except Exception:
                pass

    def close(self):
        try:
            if self.last_sequence is not None and self.original:
                for _ in range(3):
                    if self.clipboard.GetClipboardSequenceNumber() != self.last_sequence:
                        break
                    try:
                        self.ole.OleSetClipboard(self.original)
                        break
                    except OSError as exc:
                        LOG.warning("Clipboard restoration was interrupted: %s", type(exc).__name__)
                        time.sleep(0.1)
        finally:
            if self.original:
                vtable = ctypes.cast(self.original, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
                release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
                release(self.original)
            self.ole.OleUninitialize()


def scan_deletions(targets, account, visible_names, actions, wheel, scroll, uia,
                   progress=None, max_pages=3000):
    """Match trash entries against the current account and delete verified rows."""
    if not account:
        raise ValueError("无法确认当前微信账号，已停止同步删除。")
    pending = {raw["id"]: (key, raw) for key, raw in targets.items()
               if raw.get("account") == account and raw.get("date")}
    if not pending:
        raise ValueError("没有与当前微信账号匹配且日期可确认的收藏。")
    deleted = []
    ambiguous = set()
    names = visible_names()
    step, limit, stable = 1, 3, 0
    for _ in range(max_pages):
        matches = []
        for name in names:
            row = parse_item(name, account=account)
            if row and row["id"] in pending:
                matches.append((name, row["id"]))
        for name, source_id in matches:
            if sum(candidate == source_id for _, candidate in matches) != 1:
                ambiguous.add(source_id)
                continue
            if source_id in ambiguous:
                continue
            key, raw = pending[source_id]
            try:
                confirmed = actions.delete_favorite(name, visible_names, raw.get("url", ""))
            except Exception:
                confirmed = False
            if not confirmed:
                return deleted, "有收藏无法确认删除，已停止，请检查微信窗口。"
            deleted.append(key)
            pending.pop(source_id)
            if progress:
                progress(len(deleted))
            if not pending:
                return deleted, "" if len(deleted) == len(targets) else "部分收藏与当前微信账号不匹配。"
            # Removing a row changes the viewport, so re-read before matching
            # another target instead of using stale row coordinates.
            try:
                names = visible_names()
            except Exception:
                return deleted, "微信收藏页面已不可读取，已停止。"
            break
        else:
            if pending.keys() <= ambiguous:
                break
            try:
                if wheel:
                    names, step, limit, outcome = advance_wheel_page(
                        visible_names, wheel, names, step, limit)
                    if outcome in ("stopped", "gap"):
                        break
                    stable = stable + 1 if outcome == "stalled" else 0
                    if stable >= 3:
                        break
                elif scroll and scroll.CurrentVerticallyScrollable:
                    if scroll.CurrentVerticalScrollPercent >= 99.99:
                        break
                    scroll.Scroll(uia.ScrollAmount_NoAmount, uia.ScrollAmount_SmallIncrement)
                    names = wait_for_page(visible_names, names)
                else:
                    break
            except Exception:
                return deleted, "微信收藏翻页失败，已停止。"
    return deleted, "部分收藏未找到或无法唯一匹配。"


def delete_wechat_favorites(targets, progress=None):
    return capture_favorites(progress, links=False, deletion_targets=targets)


def capture_favorites(progress=None, max_pages=3000, automatic=True, links=True,
                      known_urls=None, deletion_targets=None):
    """Read only the Favorites pane. Returns (records, full_list_reached)."""
    try:
        import comtypes
        import comtypes.client
        from comtypes.client import CreateObject, GetModule
    except ImportError as exc:
        raise ValueError("微信界面读取需要 comtypes，请运行 python -m pip install comtypes。") from exc
    comtypes.CoInitialize()
    restore_cursor = None
    article_links = None
    previous_dpi_context = None
    set_dpi_context = None
    try:
        # UIA returns physical coordinates. Keep the worker's Win32 mouse
        # hit-testing in that same coordinate space across scaled monitors.
        try:
            set_dpi_context = ctypes.windll.user32.SetThreadDpiAwarenessContext
            set_dpi_context.argtypes = [ctypes.c_void_p]
            set_dpi_context.restype = ctypes.c_void_p
            previous_dpi_context = set_dpi_context(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        # Generate COM wrappers in memory so Python's install directory need not be writable.
        comtypes.client.gen_dir = None
        GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as uia
        automation = CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        root = automation.GetRootElement()
        condition = automation.CreatePropertyCondition(
            uia.UIA_AutomationIdPropertyId, "fav_detail_list")
        favorites = root.FindFirst(uia.TreeScope_Subtree, condition)
        if not favorites:
            raise ValueError("请先在电脑微信中打开「收藏 → 全部收藏」，保持微信窗口打开，然后重新同步。")

        # Ascertain the account label if the navigation tree exposes it.
        account = ""
        main = root.FindFirst(uia.TreeScope_Subtree, automation.CreatePropertyCondition(
            uia.UIA_AutomationIdPropertyId, "MainView.main_tabbar"))
        if main:
            buttons = main.FindAll(uia.TreeScope_Children, automation.CreatePropertyCondition(
                uia.UIA_ControlTypePropertyId, uia.UIA_ButtonControlTypeId))
            if buttons.Length:
                account = buttons.GetElement(0).CurrentName or ""
        item_condition = automation.CreatePropertyCondition(
            uia.UIA_ControlTypePropertyId, uia.UIA_ListItemControlTypeId)
        try:
            pattern = favorites.GetCurrentPattern(uia.UIA_ScrollPatternId)
            scroll = pattern.QueryInterface(uia.IUIAutomationScrollPattern) if pattern else None
        except (comtypes.COMError, ValueError):
            scroll = None
        name_cache = automation.CreateCacheRequest()
        name_cache.AddProperty(uia.UIA_NamePropertyId)
        cached_names = True

        def visible_names():
            nonlocal cached_names
            if cached_names:
                try:
                    items = favorites.FindAllBuildCache(
                        uia.TreeScope_Children, item_condition, name_cache)
                    return [(items.GetElement(index).CachedName or "") for index in range(items.Length)]
                except (comtypes.COMError, ValueError):
                    cached_names = False
            items = favorites.FindAll(uia.TreeScope_Children, item_condition)
            return [(items.GetElement(index).CurrentName or "") for index in range(items.Length)]

        known_urls = known_urls or {}
        if links or deletion_targets:
            try:
                article_links = ArticleLinks(automation, root, favorites, uia)
            except (ImportError, OSError, comtypes.COMError) as exc:
                LOG.warning("Clipboard setup failed: %s", type(exc).__name__)

        failed_links = {}

        def collect(names, rows):
            for name in names:
                row = parse_item(name, account=account)
                if not row:
                    continue
                existing = rows.get(row["id"])
                if existing and (existing.get("url") or row["type"] != "链接"):
                    continue
                if row["type"] == "链接":
                    url = known_urls.get((account, row["id"]), "")
                    if not url and article_links and failed_links.get(row["id"], 0) < 2:
                        try:
                            url = article_links.copy(name)
                        except Exception as exc:
                            LOG.warning("Article extraction failed: %s", type(exc).__name__)
                        if url == "":
                            failed_links[row["id"]] = failed_links.get(row["id"], 0) + 1
                    if url:
                        row["url"] = url
                rows[row["id"]] = row

        if not automatic:
            if article_links:
                wheel_control = wheel_reader(favorites)
                if wheel_control:
                    _, restore_cursor = wheel_control
            rows = {}
            collect(visible_names(), rows)
            return list(rows.values()), False

        full = False
        wheel = None
        if scroll and scroll.CurrentVerticallyScrollable:
            try:
                scroll.SetScrollPercent(-1.0, 0.0)
                time.sleep(0.25)
            except (comtypes.COMError, ValueError):
                scroll = None
        else:
            scroll = None
        if not scroll:
            wheel_control = wheel_reader(favorites)
            if wheel_control:
                wheel, restore_cursor = wheel_control
        top_reached = bool(scroll)
        if wheel:
            # The initial rewind can skip rows; the subsequent downward
            # capture still advances with overlapping pages.
            keys = keyboard_reader(favorites, automation, uia, item_condition)
            home = keys[0] if keys else None
            top_reached = rewind_to_top(visible_names, wheel, home, max_pages)
        if deletion_targets is not None:
            if not article_links:
                raise ValueError("无法初始化微信收藏操作。")
            return scan_deletions(deletion_targets, account, visible_names, article_links,
                                  wheel, scroll, uia, progress, max_pages)
        rows = {}
        previous = None
        stable = 0
        moved = False
        step = 1
        step_limit = 3
        names = visible_names()
        for _ in range(max_pages):
            collect(names, rows)
            if progress:
                progress(len(rows))
            if wheel:
                names, step, step_limit, outcome = advance_wheel_page(
                    visible_names, wheel, names, step, step_limit)
                if outcome == "stopped":
                    break
                if outcome == "gap":
                    collect(names, rows)
                    break
                if outcome == "retry":
                    stable = 0
                    continue
                if outcome == "ok":
                    moved = True
                    stable = 0
                else:
                    stable += 1
                    if stable >= 3:
                        full = top_reached and moved
                        break
                continue
            if not scroll:
                break
            if not scroll.CurrentVerticallyScrollable or scroll.CurrentVerticalScrollPercent >= 99.99:
                full = True
                break
            marker = (tuple(names), scroll.CurrentVerticalScrollPercent)
            if marker == previous:
                break
            previous = marker
            scroll.Scroll(uia.ScrollAmount_NoAmount, uia.ScrollAmount_SmallIncrement)
            names = wait_for_page(visible_names, names)
        else:
            collect(names, rows)
        # Some versions of Qt expose list items but ignore wheel events.
        # Fall back to one-row keyboard navigation so overlapping rows are
        # read without skipping an entire screen.
        if not full and not scroll:
            keys = keyboard_reader(favorites, automation, uia, item_condition)
            if keys:
                home, down = keys
                if home():
                    time.sleep(0.5)
                    previous = None
                    stable = 0
                    moved = False
                    for _ in range(max_pages * 6):
                        names = visible_names()
                        collect(names, rows)
                        if progress:
                            progress(len(rows))
                        if previous is not None and names != previous:
                            moved = True
                        stable = stable + 1 if names == previous else 0
                        if stable >= max(8, len(names) + 3):
                            full = moved
                            break
                        previous = names
                        if not down():
                            break
                        time.sleep(0.18)
        if not rows:
            raise ValueError("当前收藏页面没有读取到条目。请确认微信收藏已经加载。")
        return list(rows.values()), full
    finally:
        try:
            if article_links:
                try:
                    article_links.close()
                except Exception as exc:
                    LOG.warning("Clipboard cleanup failed: %s; retaining captured favorites",
                                type(exc).__name__)
        finally:
            if restore_cursor:
                try:
                    restore_cursor()
                except Exception as exc:
                    LOG.warning("Cursor restoration failed: %s", type(exc).__name__)
            if previous_dpi_context and set_dpi_context:
                set_dpi_context(previous_dpi_context)
            comtypes.CoUninitialize()
