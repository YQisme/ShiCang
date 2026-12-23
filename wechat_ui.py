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


def delete_prompt_title(prompt):
    match = re.search(
        r'(?:^|\n)\s*(?:(?:Are you sure you want to\s+|Confirm\s+)?Delete\s*|'
        r'(?:您确定要|你确定要|确定要|是否|确认|确定)?\s*删除\s*(?:收藏(?:内容|项)?\s*)?)'
        r'["“「『‘\'](.*?)["”」』’\']\s*(?:吗)?\s*(?:[?？。.!！]|$)',
        prompt, re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    return match.group(1)


def matches_delete_prompt(prompt, expected_text):
    """Match Weixin's quoted confirmation title to the selected row."""
    title = delete_prompt_title(prompt)
    if title is None:
        return False

    def compact(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()

    excerpt = compact(title)
    expected = compact(expected_text)
    truncated = excerpt.endswith("...")
    if truncated:
        excerpt = excerpt[:-3].rstrip(".,，、")
    if not excerpt:
        return False
    return expected == excerpt or (
        truncated and len(excerpt) >= 8 and expected.startswith(excerpt))


def is_delete_warning(text):
    normalized = " ".join(text.casefold().split())
    return ("cannot be recovered after deletion" in normalized
            or "cannot be undone" in normalized
            or "cannot be restored after deletion" in normalized
            or "删除后无法恢复" in normalized
            or "删除后不可恢复" in normalized
            or "删除后不能恢复" in normalized
            or "删除后将无法恢复" in normalized)


def matches_generic_delete_prompt(text):
    normalized = " ".join(text.casefold().split())
    english_types = [name.casefold() for name in PREFIXES if name.isascii()]
    english_types.extend(('favorites', 'favourites', 'favorite item', 'favourite item', 'favorite', 'favourite', 'item', 'media', 'chat history'))
    english = '|'.join(re.escape(name) for name in sorted(english_types, key=len, reverse=True))
    chinese_types = [name for name in PREFIXES if not name.isascii()]
    chinese_types.extend(('收藏内容', '收藏项', '收藏', '媒体', '聊天记录'))
    chinese = '|'.join(re.escape(name) for name in sorted(chinese_types, key=len, reverse=True))
    return bool(re.fullmatch(rf'(?:are you sure you want to )?delete(?: (?:this|the) (?:{english}))?[?!.]?', normalized)
                or re.fullmatch(rf'(?:确定|确认|是否)?(?:要)?删除(?:(?:这条|该|此|此条|这个)?(?:{chinese}))?(?:吗)?[？?。]?', normalized))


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

    def _hit_row(self, point, expected, strict=False):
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
                    if element.CurrentName != expected.CurrentName:
                        return False
                    if not strict:
                        return True
                    # Qt may return a different proxy for the same virtual row.
                    # Require the hit row to belong to the active result list.
                    parent = walker.GetParentElement(element)
                    for _ in range(8):
                        if not parent or parent.CurrentProcessId != self.pid:
                            break
                        if self.automation.CompareElements(parent, self.favorites):
                            return True
                        if parent.CurrentControlType == self.uia.UIA_ListControlTypeId:
                            break
                        parent = walker.GetParentElement(parent)
                    return False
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

    def search_favorites(self, title):
        """Enter a title in the Favorites search and wait for a settled result list."""
        if not self._foreground():
            raise ValueError("微信收藏窗口不在前台。")

        def controls(control_type, predicate, container):
            condition = self.automation.CreateAndCondition(
                self.automation.CreatePropertyCondition(self.uia.UIA_ControlTypePropertyId, control_type),
                self.automation.CreatePropertyCondition(self.uia.UIA_ProcessIdPropertyId, self.pid))
            found = container.FindAll(self.uia.TreeScope_Subtree, condition)
            elements = []
            for index in range(found.Length):
                element = found.GetElement(index)
                rect = element.CurrentBoundingRectangle
                if (not element.CurrentIsOffscreen and element.CurrentIsEnabled
                        and rect.right > rect.left and rect.bottom > rect.top and predicate(element)
                        and not any(self.automation.CompareElements(element, other) for other in elements)):
                    elements.append(element)
            return elements

        def search_control(element):
            label = " ".join((element.CurrentName or "", element.CurrentAutomationId or "",
                              element.CurrentHelpText or "")).casefold()
            return "search" in label or "搜索" in label or "搜寻" in label

        # Locate the search box from the Favorites category list. Searching the
        # entire foreground HWND can include chat searches or miss the Qt pane.
        categories = controls(self.uia.UIA_ListControlTypeId,
                              lambda element: element.CurrentAutomationId == "fav_category_list", self.root)
        if len(categories) != 1:
            raise ValueError("无法唯一识别微信收藏分类区域，请打开全部收藏。")
        walker = self.automation.ControlViewWalker
        ancestors = []
        container = walker.GetParentElement(categories[0])
        while container and container.CurrentProcessId == self.pid:
            ancestors.append(container)
            if container.CurrentControlType == self.uia.UIA_WindowControlTypeId:
                break
            container = walker.GetParentElement(container)
        if not ancestors:
            raise ValueError("无法定位微信收藏搜索区域。")
        window = ancestors[-1]

        def search_controls(control_type):
            for container in ancestors:
                matches = controls(control_type, search_control, container)
                if matches:
                    return matches
            return []

        def search_edits():
            return search_controls(self.uia.UIA_EditControlTypeId)

        edits = search_edits()
        if not edits:
            buttons = search_controls(self.uia.UIA_ButtonControlTypeId)
            if len(buttons) == 1:
                buttons[0].GetCurrentPattern(self.uia.UIA_InvokePatternId).QueryInterface(
                    self.uia.IUIAutomationInvokePattern).Invoke()
                for _ in range(10):
                    time.sleep(0.15)
                    edits = search_edits()
                    if edits:
                        break
        if len(edits) != 1:
            raise ValueError("无法唯一识别微信收藏搜索框。")
        edit = edits[0]
        value = edit.GetCurrentPattern(self.uia.UIA_ValuePatternId).QueryInterface(
            self.uia.IUIAutomationValuePattern)
        if value.CurrentIsReadOnly:
            raise ValueError("微信收藏搜索框无法输入。")

        def result_lists():
            lists = controls(self.uia.UIA_ListControlTypeId, lambda element:
                             element.CurrentAutomationId == "fav_detail_list" or search_control(element), window)
            detail_lists = [element for element in lists if element.CurrentAutomationId == "fav_detail_list"]
            return detail_lists or lists

        def no_results():
            texts = controls(self.uia.UIA_TextControlTypeId, lambda element: True, window)
            labels = [(element.CurrentName or "").strip() for element in texts]
            heading = any(label.rstrip('"”') in (f'Search results for "{title}', f'“{title}”的搜索结果',
                                                    f'搜索“{title}”的结果') for label in labels)
            empty = any(label.casefold() in ("no results found", "no results", "未找到相关结果", "无搜索结果", "没有搜索结果")
                        for label in labels)
            return heading and empty

        def names(element):
            condition = self.automation.CreatePropertyCondition(
                self.uia.UIA_ControlTypePropertyId, self.uia.UIA_ListItemControlTypeId)
            rows = element.FindAll(self.uia.TreeScope_Children, condition)
            return tuple(rows.GetElement(i).CurrentName or "" for i in range(rows.Length))

        before = result_lists()
        previous = names(before[0]) if len(before) == 1 else None
        edit.SetFocus()
        value.SetValue(title)
        stable = 0
        last = None
        last_empty = False
        for attempt in range(50):
            time.sleep(0.12)
            if not self._foreground() or value.CurrentValue != title:
                raise ValueError("无法确认微信收藏搜索内容。")
            if attempt == 12 and last is None:
                focused = self.automation.GetFocusedElement()
                if focused and self.automation.CompareElements(focused, edit):
                    self.api.keybd_event(self.con.VK_RETURN, 0, 0, 0)
                    self.api.keybd_event(self.con.VK_RETURN, 0, self.con.KEYEVENTF_KEYUP, 0)
            lists = result_lists()
            if len(lists) != 1:
                empty = not lists and no_results()
                stable = stable + 1 if empty and last_empty else 0
                last_empty = empty
                if empty and stable >= 7:
                    return None
                last = None
                continue
            if last_empty:
                stable = 0
                last_empty = False
            result = lists[0]
            current = names(result)
            # Weixin names fav_detail_list after the active search query.
            # This confirms the result pane even when repeating the same query.
            named_for_query = (result.CurrentAutomationId == "fav_detail_list"
                               and (result.CurrentName or "").strip() == title)
            if current == previous and not (named_for_query or search_control(result)):
                continue
            stable = stable + 1 if current == last else 0
            last = current
            if stable >= (2 if named_for_query else 7):
                self.favorites = result
                return result
        raise ValueError("无法确认微信收藏搜索结果已加载。")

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
        actual = self.api.GetCursorPos()
        if actual != point or not self._foreground():
            LOG.warning("Weixin click cancelled: cursor or foreground changed")
            return False
        handle = self.gui.WindowFromPoint(actual)
        if not handle or self.process.GetWindowThreadProcessId(handle)[1] != self.pid:
            return False
        if expected is not None:
            hit = self._hit_row(actual, expected, strict=strict)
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

    def _focus_delete_row(self, name):
        """Select and focus the search result using UIA before opening its menu."""
        item = self._find_row(name)
        if not item:
            return False
        try:
            selection = item.GetCurrentPattern(self.uia.UIA_SelectionItemPatternId)
            if selection:
                selection = selection.QueryInterface(self.uia.IUIAutomationSelectionItemPattern)
                selection.Select()
                if not selection.CurrentIsSelected:
                    return False
        except Exception as exc:
            LOG.debug("Weixin row selection pattern unavailable: %s", type(exc).__name__)
        try:
            item = self._find_row(name)
            if not item:
                return False
            item.SetFocus()
            focused = self.automation.GetFocusedElement()
            return bool(focused and self.automation.CompareElements(focused, item))
        except Exception as exc:
            LOG.debug("Weixin row focus unavailable: %s", type(exc).__name__)
            return False

    def _keyboard_context_menu(self):
        self.api.keybd_event(self.con.VK_SHIFT, 0, 0, 0)
        try:
            self.api.keybd_event(self.con.VK_F10, 0, 0, 0)
            self.api.keybd_event(self.con.VK_F10, 0, self.con.KEYEVENTF_KEYUP, 0)
        finally:
            self.api.keybd_event(self.con.VK_SHIFT, 0, self.con.KEYEVENTF_KEYUP, 0)

    def _find_delete_menu(self, condition):
        deadline = time.monotonic() + 0.6
        while True:
            menus = self.root.FindAllBuildCache(self.uia.TreeScope_Subtree, condition, self.menu_cache)
            if menus.Length == 1:
                return menus.GetElement(0)
            if menus.Length > 1:
                raise ValueError("无法唯一确认微信删除菜单。")
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)

    def delete_favorite(self, name, visible_names, title, account, require_confirmation=False):
        """Delete a uniquely matching visible title using the exact Delete menu command."""
        if not self._foreground() or matching_titles(visible_names(), title, account) != [name]:
            return False
        parsed = parse_item(name, account=account)
        requires_title_confirmation = require_confirmation or parsed["title"].strip() != title
        original_window = self.gui.GetForegroundWindow()
        condition = self.automation.CreateAndCondition(
            self.automation.CreateOrCondition(
                self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, "Delete"),
                self.automation.CreatePropertyCondition(self.uia.UIA_NamePropertyId, "删除")),
            self.automation.CreateAndCondition(
                self.context_condition,
                self.automation.CreatePropertyCondition(
                    self.uia.UIA_ControlTypePropertyId, self.uia.UIA_MenuItemControlTypeId)))
        if self.root.FindFirst(self.uia.TreeScope_Subtree, self.context_condition):
            LOG.warning("Delete skipped: a Weixin context menu was already open")
            return False
        menu = None
        if self._focus_delete_row(name):
            if not self._foreground() or matching_titles(visible_names(), title, account) != [name]:
                return False
            item = self._find_row(name)
            focused = self.automation.GetFocusedElement()
            if item and focused and self.automation.CompareElements(focused, item):
                self._keyboard_context_menu()
                menu = self._find_delete_menu(condition)
        if not menu and self._foreground():
            # A focus/selection change may scroll Qt's virtual list. Resolve
            # the row again and only accept a hit on that exact UIA element.
            if self.root.FindFirst(self.uia.TreeScope_Subtree, self.context_condition):
                LOG.warning("Delete skipped: keyboard context menu did not expose Delete")
                self.api.keybd_event(self.con.VK_ESCAPE, 0, 0, 0)
                self.api.keybd_event(self.con.VK_ESCAPE, 0, self.con.KEYEVENTF_KEYUP, 0)
                return False
            item = self._find_row(name)
            if not item or matching_titles(visible_names(), title, account) != [name]:
                return False
            points = row_click_points(item.CurrentBoundingRectangle,
                                      self.favorites.CurrentBoundingRectangle)
            try:
                point, available = item.GetClickablePoint()
                if available:
                    points.insert(0, (point.x, point.y))
            except Exception:
                pass
            for point in points:
                if self._click(point, right=True, expected=item, strict=True):
                    menu = self._find_delete_menu(condition)
                    break
        if not menu:
            LOG.warning("Delete skipped: could not open the context menu on the matched search result")
            if self._foreground():
                self.api.keybd_event(self.con.VK_ESCAPE, 0, 0, 0)
                self.api.keybd_event(self.con.VK_ESCAPE, 0, self.con.KEYEVENTF_KEYUP, 0)
            return False
        box = menu.CachedBoundingRectangle
        if (box.right <= box.left or box.bottom <= box.top
                or not self._click(((box.left + box.right) // 2, (box.top + box.bottom) // 2))):
            return False
        confirmation_clicked = False
        confirmation_attempts = 0
        next_confirmation = 0.0
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if not self._foreground():
                return False
            if confirmation_attempts < 3 and time.monotonic() >= next_confirmation:
                try:
                    result = self.confirm_delete_dialog(title)
                except Exception as exc:
                    LOG.debug("Waiting for Weixin confirmation controls: %s", type(exc).__name__)
                    time.sleep(0.12)
                    continue
                if result is False:
                    return False
                if result is True:
                    confirmation_clicked = True
                    confirmation_attempts += 1
                    next_confirmation = time.monotonic() + 1.0
            if (self.gui.GetForegroundWindow() == original_window
                    and not self.favorites.CurrentIsOffscreen and name not in visible_names()):
                if requires_title_confirmation and not confirmation_clicked:
                    LOG.warning("Delete result did not expose a title confirmation for a combined search card")
                    return False
                time.sleep(0.12)
                return (self.gui.GetForegroundWindow() == original_window
                        and not self.favorites.CurrentIsOffscreen and name not in visible_names())
            time.sleep(0.12)
        LOG.warning("Weixin deletion did not complete after %d confirmation attempts", confirmation_attempts)
        return False

    def find_delete_confirmation(self, expected_text):
        """Locate a unique, visible deletion button without invoking it."""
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
        delete_condition = self.automation.CreateOrCondition(named_button("Delete", "删除"),
                                                             named_button("Confirm Delete", "确认删除"))
        ok_condition = self.automation.CreateOrCondition(named_button("OK", "确定"),
                                                         named_button("Confirm", "确认"))
        text_condition = self.automation.CreateAndCondition(
            process, self.automation.CreatePropertyCondition(
                self.uia.UIA_ControlTypePropertyId, self.uia.UIA_TextControlTypeId))
        walker = self.automation.ControlViewWalker
        candidates = []

        def visible(element):
            try:
                rect = element.CurrentBoundingRectangle
                return (not element.CurrentIsOffscreen and element.CurrentIsEnabled
                        and rect.right > rect.left and rect.bottom > rect.top)
            except Exception:
                return False

        def visible_buttons(group, condition):
            items = group.FindAll(self.uia.TreeScope_Subtree, condition)
            return [item for item in (items.GetElement(i) for i in range(items.Length)) if visible(item)]

        for index in range(cancel.Length):
            cancel_button = cancel.GetElement(index)
            if not visible(cancel_button):
                continue
            group = walker.GetParentElement(cancel_button)
            # The confirmed Weixin dialog has a button group nested inside
            # a group containing the quoted title and irreversible warning.
            for _ in range(10):
                if not group or group.CurrentProcessId != self.pid:
                    break
                texts = group.FindAll(self.uia.TreeScope_Subtree, text_condition)
                names = [group.CurrentName or ""]
                for text_index in range(texts.Length):
                    text = texts.GetElement(text_index)
                    if not text.CurrentIsOffscreen:
                        names.append(text.CurrentName or "")
                warning = any(is_delete_warning(text) for text in names)
                title_match = any(matches_delete_prompt(text, expected_text) for text in names)
                title_mismatch = any(delete_prompt_title(text) is not None for text in names) and not title_match
                generic = warning and any(matches_generic_delete_prompt(text) for text in names)
                buttons = visible_buttons(group, delete_condition)
                if not buttons and title_match:
                    buttons = visible_buttons(group, ok_condition)
                if len(buttons) == 1 and len(visible_buttons(group, named_button("Cancel", "取消"))) == 1:
                    if title_mismatch:
                        LOG.warning("Weixin deletion confirmation did not match the selected title")
                        return False
                    if title_match or generic:
                        candidates.append(buttons[0])
                        break
                if group.CurrentControlType == self.uia.UIA_WindowControlTypeId:
                    break
                group = walker.GetParentElement(group)
        if not candidates:
            return None
        chosen = candidates[0]
        if any(not self.automation.CompareElements(chosen, candidate) for candidate in candidates[1:]):
            return False
        if not self._foreground() or not visible(chosen):
            return False
        return chosen

    def confirm_delete_dialog(self, expected_text):
        """Confirm only the native dialog belonging to the selected item."""
        chosen = self.find_delete_confirmation(expected_text)
        if chosen is None or chosen is False:
            return chosen
        # Qt can advertise InvokePattern while leaving the confirmation open.
        # Click the verified native button first and never rely solely on
        # Invoke returning successfully as proof that anything was deleted.
        rect = chosen.CurrentBoundingRectangle
        points = [((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)]
        try:
            point, available = chosen.GetClickablePoint()
            if available and (point.x, point.y) not in points:
                points.insert(0, (point.x, point.y))
        except Exception:
            pass
        for point in points:
            if self._click(point, expected=chosen, strict=True):
                LOG.info("Weixin delete confirmation physically clicked")
                return True
        if not self._foreground():
            return False
        try:
            pattern = chosen.GetCurrentPattern(self.uia.UIA_InvokePatternId)
            if pattern:
                pattern.QueryInterface(self.uia.IUIAutomationInvokePattern).Invoke()
                LOG.info("Weixin delete confirmation invoked")
                return True
        except Exception:
            LOG.info("Weixin delete confirmation Invoke unavailable")
        LOG.warning("Weixin delete confirmation could not be activated")
        return None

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
        self._keyboard_context_menu()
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


def matching_titles(names, title, account):
    matches = []
    for name in names:
        row = parse_item(name, account=account)
        # Search cards expose the title immediately followed by the summary,
        # source and date, often without a separator or accessible title child.
        # The complete query must be at the start of the parsed card text;
        # the deletion dialog independently verifies the title before confirming.
        if row and row["text"].lstrip().startswith(title):
            matches.append(name)
    return matches


def favorite_search_query(title):
    """Use a literal title segment when Weixin cannot search across a pipe."""
    segments = [part.strip() for part in re.split(r"[|｜]", title)]
    return max(segments, key=len) or title


def scan_deletions(key, title, account, visible_names, actions, wheel, scroll, uia,
                   max_pages=3000):
    """Find a unique visible exact title within the search results."""
    names = visible_names()
    step, limit, stable = 1, 3, 0
    for _ in range(max_pages):
        matches = matching_titles(names, title, account)
        if len(matches) > 1:
            break
        if matches:
            try:
                confirmed = actions.delete_favorite(matches[0], visible_names, title, account)
            except Exception:
                confirmed = False
            if not confirmed:
                return [], "有收藏无法确认删除，已停止，请检查微信窗口。"
            return [key], ""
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
            return [], "微信收藏翻页失败，已停止。"
    return [], "部分收藏未找到或无法唯一匹配。"


def search_deletions(targets, account, actions, visible_names, uia, progress=None, max_pages=3000,
                     confirmed_account=None):
    if not account:
        raise ValueError("无法确认当前微信账号，已停止同步删除。")
    database_accounts = {row.get('account') for row in targets.values()
                         if str(row.get('id', '')).startswith('wechat-db:')}
    if database_accounts:
        if len(database_accounts) != 1 or None in database_accounts or '' in database_accounts:
            raise ValueError('请一次只选择同一个微信数据库账号的收藏。')
        if not confirmed_account or confirmed_account != account:
            raise ValueError('当前微信账号与删除前确认的账号不一致，请重新确认。')
    groups = {}
    for key, raw in targets.items():
        title = (raw.get("title") or "").strip()
        source_id = raw.get("id", "")
        manual = isinstance(source_id, str) and source_id.startswith("manual:")
        database_source = isinstance(source_id, str) and source_id.startswith('wechat-db:')
        window_source = isinstance(source_id, str) and source_id.startswith('wechat-ui:')
        if title and (manual or (window_source and raw.get("account") == account) or database_source):
            groups.setdefault(title, []).append(key)
    if not groups:
        raise ValueError("没有与当前微信账号匹配且标题可确认的收藏。")

    deleted = []
    for title, keys in groups.items():
        if len(keys) != 1:
            continue
        restore_cursor = None
        try:
            # A pipe in the full title can cause Weixin search to miss the item.
            # Only the search query is shortened; matching and confirmation
            # still use the complete original title, including the separator.
            results = actions.search_favorites(favorite_search_query(title))
            if results is None:
                continue
            names = visible_names(results)
            if not names:
                continue
            scroll = None
            wheel = None
            if not matching_titles(names, title, account):
                try:
                    pattern = results.GetCurrentPattern(uia.UIA_ScrollPatternId)
                    if pattern:
                        scroll = pattern.QueryInterface(uia.IUIAutomationScrollPattern)
                except Exception:
                    pass
                if not scroll:
                    control = wheel_reader(results)
                    if control:
                        wheel, restore_cursor = control
            confirmed, reason = scan_deletions(
                keys[0], title, account, lambda: visible_names(results), actions, wheel, scroll, uia,
                max_pages)
            deleted.extend(confirmed)
            if confirmed and progress:
                progress(len(deleted))
            if reason and reason != "部分收藏未找到或无法唯一匹配。":
                return deleted, reason
        except Exception as exc:
            return deleted, f"搜索或读取微信收藏失败：{exc}"
        finally:
            if restore_cursor:
                try:
                    restore_cursor()
                except Exception as exc:
                    LOG.warning("Cursor restoration failed: %s", type(exc).__name__)
    return deleted, "" if len(deleted) == len(targets) else "部分收藏未找到或无法唯一匹配，或账号、标题不符合要求。"


def delete_wechat_favorites(targets, progress=None, confirmed_account=None):
    return capture_favorites(progress, links=False, deletion_targets=targets,
                             confirmed_account=confirmed_account)


def current_wechat_account():
    account = capture_favorites(automatic=False, links=False, account_only=True)
    if not account:
        raise ValueError('无法读取当前微信账号，请打开微信收藏页面后重试。')
    return account


def capture_favorites(progress=None, max_pages=3000, automatic=True, links=True,
                      known_urls=None, deletion_targets=None, confirmed_account=None, account_only=False):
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
        if not favorites and (account_only or deletion_targets is not None):
            # An empty Favorites search hides the detail list completely.
            # The category sidebar still identifies the active Favorites pane;
            # search_favorites will acquire the actual detail list before use.
            favorites = root.FindFirst(uia.TreeScope_Subtree, automation.CreatePropertyCondition(
                uia.UIA_AutomationIdPropertyId, "fav_category_list"))
        if not favorites:
            raise ValueError("请先在电脑微信中打开「收藏 → 全部收藏」，保持微信窗口打开，然后重新同步。")

        # Ascertain the account label if the navigation tree exposes it.
        account = ""
        main = root.FindFirst(uia.TreeScope_Subtree, automation.CreateAndCondition(
            automation.CreatePropertyCondition(uia.UIA_AutomationIdPropertyId, "MainView.main_tabbar"),
            automation.CreatePropertyCondition(uia.UIA_ProcessIdPropertyId, favorites.CurrentProcessId)))
        if main:
            buttons = main.FindAll(uia.TreeScope_Children, automation.CreatePropertyCondition(
                uia.UIA_ControlTypePropertyId, uia.UIA_ButtonControlTypeId))
            if buttons.Length:
                account = buttons.GetElement(0).CurrentName or ""
        if account_only:
            return account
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

        def visible_names(list_element=None):
            nonlocal cached_names
            list_element = list_element if list_element is not None else favorites
            if cached_names:
                try:
                    items = list_element.FindAllBuildCache(
                        uia.TreeScope_Children, item_condition, name_cache)
                    return [(items.GetElement(index).CachedName or "") for index in range(items.Length)]
                except (comtypes.COMError, ValueError):
                    cached_names = False
            items = list_element.FindAll(uia.TreeScope_Children, item_condition)
            return [(items.GetElement(index).CurrentName or "") for index in range(items.Length)]

        known_urls = known_urls or {}
        if links or deletion_targets:
            try:
                article_links = ArticleLinks(automation, root, favorites, uia)
            except (ImportError, OSError, comtypes.COMError) as exc:
                LOG.warning("Clipboard setup failed: %s", type(exc).__name__)

        if deletion_targets is not None:
            if not article_links:
                raise ValueError("无法初始化微信收藏操作。")
            return search_deletions(deletion_targets, account, article_links, visible_names,
                                    uia, progress, max_pages, confirmed_account)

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
