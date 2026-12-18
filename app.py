import datetime as dt
import ctypes
import json
import importlib.util
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from library import Library, extract_rows, find_wechat_cli, read_wechat
from wechat_ui import activate_weixin, capture_favorites


ROOT = Path(__file__).resolve().parent
INK, GREEN, PAPER, MUTED, LINE = "#24372e", "#176b51", "#f3f5f1", "#68756c", "#d9e1d9"


def display_date(row):
    if not row["saved"]:
        return "未知日期"
    source_id = json.loads(row["raw"]).get("id", "")
    if isinstance(source_id, str) and source_id.startswith("wechat-ui:"):
        return row["saved"][:10]
    return row["saved"]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("拾藏 · 微信收藏管理")
        width = min(1480, int(self.winfo_screenwidth() * .9))
        height = min(900, int(self.winfo_screenheight() * .86))
        self.geometry(f"{width}x{height}")
        self.minsize(960, 600)
        self.configure(bg=PAPER)
        self.library = Library(ROOT / "favorites.sqlite3")
        self.current = None
        self.records = {}
        self.results = queue.Queue()
        self.settings_file = ROOT / "connection.json"
        self.connection = {}
        if self.settings_file.exists():
            try:
                self.connection = json.loads(self.settings_file.read_text(encoding="utf-8"))
                if not isinstance(self.connection, dict):
                    self.connection = {}
            except (OSError, ValueError):
                pass
        self.search = tk.StringVar()
        self.kind = tk.StringVar(value="全部类型")
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        self.sort = tk.StringVar(value="从旧到新")
        self.scope = tk.StringVar(value="全部收藏")
        self.auto_page = tk.BooleanVar(value=True)
        self.copy_links = tk.BooleanVar(value=True)
        self.click_multi = tk.BooleanVar(value=False)
        self.tags = tk.StringVar()
        self.article_url = tk.StringVar()
        self.status = tk.StringVar(value="本地收藏库已就绪")
        self.setup_style()
        self.build()
        self.refresh()

    def setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10), foreground=INK)
        style.configure("TFrame", background=PAPER)
        style.configure("TLabel", background=PAPER)
        style.configure("TButton", padding=(12, 7), background="#e4eae4", borderwidth=0)
        style.configure("Accent.TButton", background=GREEN, foreground="white")
        style.map("Accent.TButton", background=[("active", "#11523e"), ("disabled", "#9caea5")])
        style.configure("Treeview", rowheight=42, background="white", fieldbackground="white",
                        borderwidth=0, font=("Microsoft YaHei UI", 10))
        style.configure("Treeview.Heading", padding=10, background="#e5ebe5", foreground=INK)
        style.map("Treeview", background=[("selected", "#d4e9df")], foreground=[("selected", INK)])

    def build(self):
        header = tk.Frame(self, bg=INK, padx=24, pady=18)
        header.pack(fill="x")
        tk.Label(header, text="拾 藏", font=("Microsoft YaHei UI", 22, "bold"),
                 fg="white", bg=INK).pack(side="left")
        tk.Label(header, text="微信收藏管理", fg="#b5c9bd", bg=INK,
                 font=("Microsoft YaHei UI", 11)).pack(side="left", padx=18)
        self.sync_button = ttk.Button(header, text="同步微信收藏", style="Accent.TButton", command=self.sync)
        self.sync_button.pack(side="right")
        ttk.Button(header, text="连接设置", command=self.connection_settings).pack(side="right", padx=(6, 0))
        ttk.Button(header, text="导入 JSON", command=self.import_json).pack(side="right", padx=10)

        filters = ttk.Frame(self, padding=(24, 20, 24, 12))
        filters.pack(fill="x")
        ttk.Label(filters, text="搜索").grid(row=0, column=0, sticky="w")
        ttk.Entry(filters, textvariable=self.search).grid(row=1, column=0, sticky="ew", padx=(0, 14))
        ttk.Label(filters, text="类型").grid(row=0, column=1, sticky="w")
        self.kind_picker = ttk.Combobox(filters, textvariable=self.kind, state="readonly", width=12)
        self.kind_picker.grid(row=1, column=1, padx=(0, 14))
        ttk.Label(filters, text="开始日期").grid(row=0, column=2, sticky="w")
        ttk.Entry(filters, textvariable=self.start, width=13).grid(row=1, column=2, padx=(0, 5))
        ttk.Label(filters, text="至").grid(row=1, column=3, padx=4)
        ttk.Label(filters, text="结束日期").grid(row=0, column=4, sticky="w")
        ttk.Entry(filters, textvariable=self.end, width=13).grid(row=1, column=4, padx=(0, 14))
        ttk.Label(filters, text="时间顺序").grid(row=0, column=5, sticky="w")
        ttk.Combobox(filters, textvariable=self.sort, values=["从旧到新", "从新到旧"],
                     state="readonly", width=12).grid(row=1, column=5, padx=(0, 12))
        ttk.Button(filters, text="筛选", command=self.refresh).grid(row=1, column=6)
        ttk.Button(filters, text="清除", command=self.clear).grid(row=1, column=7, padx=(8, 0))
        filters.columnconfigure(0, weight=1)
        ttk.Label(filters, text="日期格式 YYYY-MM-DD；只填开始日期可查看该日及之后的收藏",
                  foreground=MUTED).grid(row=2, column=2, columnspan=6, sticky="w", pady=(6, 0))
        self.search.trace_add("write", lambda *_: self.refresh())
        self.kind.trace_add("write", lambda *_: self.refresh())
        self.sort.trace_add("write", lambda *_: self.refresh())
        self.bind("<Return>", lambda event: self.refresh() if event.widget.winfo_class() == "TEntry" else None)

        ttk.Label(self, textvariable=self.status, foreground=MUTED, padding=(24, 7)).pack(
            side="bottom", fill="x")
        work = ttk.Frame(self, padding=(24, 0, 24, 6))
        work.pack(fill="both", expand=True)
        bar = ttk.Frame(work)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Combobox(bar, values=["全部收藏", "已归档", "回收站"], state="readonly",
                     textvariable=self.scope, width=12).pack(side="left")
        self.scope.trace_add("write", lambda *_: self.refresh())
        self.count = ttk.Label(bar, text="", foreground=MUTED)
        self.count.pack(side="left", padx=12)
        ttk.Checkbutton(bar, text="自动翻页", variable=self.auto_page).pack(side="left", padx=8)
        ttk.Checkbutton(bar, text="获取文章链接", variable=self.copy_links).pack(side="left", padx=8)
        self.archive_button = ttk.Button(bar, text="归档所选", command=self.archive)
        self.archive_button.pack(side="right")
        self.delete_button = ttk.Button(bar, text="删除所选", command=self.delete_selected)
        self.delete_button.pack(side="right", padx=(0, 8))
        self.empty_trash_button = ttk.Button(bar, text="清空回收站", command=self.empty_trash)

        panels = ttk.Panedwindow(work, orient="horizontal")
        panels.pack(fill="both", expand=True)
        left = ttk.Frame(panels)
        right = ttk.Frame(panels, padding=(18, 0, 0, 0))
        panels.add(left, weight=3)
        panels.add(right, weight=2)
        panels.bind("<Map>", lambda _: self.after_idle(
            lambda: panels.sashpos(0, int(panels.winfo_width() * .57))), add="+")
        selection_bar = ttk.Frame(left)
        selection_bar.pack(fill="x", pady=(0, 6))
        self.select_all_button = ttk.Button(selection_bar, text="全选", command=self.toggle_select_all)
        self.select_all_button.pack(side="left")
        ttk.Checkbutton(selection_bar, text="单击多选", variable=self.click_multi).pack(
            side="left", padx=8)
        self.selection_count = ttk.Label(selection_bar, text="已选 0 条", foreground=MUTED)
        self.selection_count.pack(side="left", padx=8)
        self.table = ttk.Treeview(left, columns=("date", "title", "kind", "tags"), show="headings",
                                  selectmode="extended")
        for key, title, width in [("date", "收藏时间", 145), ("title", "内容", 245),
                                  ("kind", "类型", 78), ("tags", "标签", 100)]:
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=55, stretch=key in ("title", "tags"))
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.table.yview)
        horizontal = ttk.Scrollbar(left, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        horizontal.pack(side="bottom", fill="x")
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.select)
        self.table.bind("<Delete>", self.delete_selected)
        self.table.bind("<Control-a>", self.select_all)
        self.table.bind("<Control-A>", self.select_all)
        self.table.bind("<Escape>", self.clear_selection)
        self.table.bind("<Button-1>", self.click_selection)
        self.detail_title = ttk.Label(right, text="选择一条收藏", font=("Microsoft YaHei UI", 13, "bold"),
                                      wraplength=430)
        self.detail_title.pack(anchor="w", pady=(4, 7))
        self.detail_meta = ttk.Label(right, foreground=MUTED, text="")
        self.detail_meta.pack(anchor="w")
        ttk.Label(right, text="原文链接").pack(anchor="w")
        link_row = ttk.Frame(right)
        link_row.pack(fill="x", pady=(2, 4))
        ttk.Entry(link_row, textvariable=self.article_url, state="readonly").pack(side="left", fill="x", expand=True)
        self.copy_link = ttk.Button(link_row, text="复制", command=self.copy_article_link, state="disabled")
        self.copy_link.pack(side="left", padx=(6, 0))
        self.link = ttk.Button(link_row, text="内置打开", command=self.open_link, state="disabled")
        self.link.pack(side="left", padx=(6, 0))
        self.external_link = ttk.Button(link_row, text="浏览器", command=self.open_external_link, state="disabled")
        self.external_link.pack(side="left", padx=(6, 0))
        self.body = tk.Text(right, height=3, wrap="word", bg="white", fg=INK, relief="flat",
                            padx=12, pady=8, font=("Microsoft YaHei UI", 11), state="disabled")
        self.body.pack(fill="both", expand=True, pady=6)
        ttk.Label(right, text="我的标签（逗号分隔）").pack(anchor="w", pady=(8, 4))
        self.tag_entry = ttk.Entry(right, textvariable=self.tags)
        self.tag_entry.pack(fill="x")
        ttk.Label(right, text="我的备注").pack(anchor="w", pady=(8, 4))
        self.note = tk.Text(right, height=2, wrap="word", bg="white", fg=INK,
                            relief="flat", padx=8, pady=8, font=("Microsoft YaHei UI", 10))
        self.note.pack(fill="x")
        self.save_button = ttk.Button(right, text="保存标签与备注", style="Accent.TButton", command=self.save)
        self.save_button.pack(anchor="e", pady=6)

    def refresh(self):
        try:
            start, end = (v.get().strip() for v in (self.start, self.end))
            for date in (start, end):
                if date and dt.date.fromisoformat(date).isoformat() != date:
                    raise ValueError()
            if start and end and start > end:
                raise ValueError()
        except ValueError:
            self.status.set("请输入有效的日期范围，格式 YYYY-MM-DD。")
            return
        self.kind_picker["values"] = ["全部类型"] + self.library.kinds()
        archived = self.scope.get() == "已归档"
        deleted = self.scope.get() == "回收站"
        rows = self.library.query(self.search.get(), "" if self.kind.get() == "全部类型" else self.kind.get(),
                                  start, end, self.sort.get() == "从旧到新", archived, deleted)
        self.records = {row["id"]: row for row in rows}
        old_selection = self.table.selection()
        old_focus = self.table.focus()
        self.table.delete(*self.table.get_children())
        for row in rows:
            self.table.insert("", "end", iid=row["id"], values=(display_date(row), row["title"],
                                                                row["kind"], row["tags"]))
        self.count.config(text=f"{len(rows)} 条收藏")
        self.archive_button.config(text="恢复所选" if archived else "归档所选")
        self.delete_button.config(text="恢复删除" if deleted else "删除所选")
        if deleted:
            total = self.library.trash_count()
            self.count.config(text=f"{len(rows)} / {total} 条收藏")
            self.archive_button.pack_forget()
            self.empty_trash_button.pack(side="right", padx=(0, 8))
            self.empty_trash_button.config(state="normal" if total else "disabled")
        else:
            self.empty_trash_button.pack_forget()
            self.archive_button.pack(side="right")
        selected = [key for key in old_selection if key in self.records]
        if selected:
            self.table.selection_set(selected)
            focused = old_focus if old_focus in selected else selected[0]
            self.table.focus(focused)
            self.table.see(focused)
        self.select()

    def clear(self):
        self.start.set("")
        self.end.set("")
        self.kind.set("全部类型")
        self.search.set("")
        self.refresh()

    def select(self, _=None):
        selected = self.table.selection()
        row_count = len(self.table.get_children())
        self.selection_count.config(text=f"已选 {len(selected)} 条")
        self.select_all_button.config(
            text="取消全选" if row_count and len(selected) == row_count else "全选",
            state="normal" if row_count else "disabled")
        deleted = self.scope.get() == "回收站"
        self.archive_button.config(state="normal" if selected and not deleted else "disabled")
        self.delete_button.config(state="normal" if selected else "disabled")
        focused = self.table.focus()
        self.current = focused if focused in selected else selected[0] if selected else None
        row = self.records.get(self.current)
        title = row["title"] if row else "选择一条收藏"
        self.detail_title.config(text=title[:48] + "…" if len(title) > 48 else title)
        self.detail_meta.config(text=f'{display_date(row)}   {row["kind"]}' if row else "")
        self.body.config(state="normal")
        self.body.delete("1.0", "end")
        if row:
            self.body.insert("1.0", row["body"] or row["url"] or "此收藏暂无可预览正文。")
        elif not self.records:
            if deleted:
                self.body.insert("1.0", "回收站中没有匹配的收藏。")
            else:
                self.body.insert("1.0", "没有匹配的收藏。首次使用请同步微信收藏或导入 JSON。")
        self.body.config(state="disabled")
        self.tags.set(row["tags"] if row else "")
        self.note.delete("1.0", "end")
        if row:
            self.note.insert("1.0", row["note"])
        self.save_button.config(state="normal" if row else "disabled")
        url = row["url"] if row else ""
        self.article_url.set(url)
        link_state = "normal" if url.lower().startswith(("https://", "http://")) else "disabled"
        self.link.config(state=link_state)
        self.external_link.config(state=link_state)
        self.copy_link.config(state=link_state)

    def select_all(self, _=None):
        self.table.selection_set(self.table.get_children())
        self.select()
        return "break"

    def clear_selection(self, _=None):
        self.table.selection_remove(self.table.selection())
        self.select()
        return "break"

    def toggle_select_all(self):
        if len(self.table.selection()) == len(self.table.get_children()):
            self.clear_selection()
        else:
            self.select_all()

    def click_selection(self, event):
        # Preserve the native Ctrl/Shift range-selection behavior.
        if not self.click_multi.get() or event.state & 0x0005:
            return
        if self.table.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        key = self.table.identify_row(event.y)
        if key:
            self.table.focus_set()
            self.table.focus(key)
            self.table.selection_toggle(key)
            self.select()
            return "break"

    def save(self):
        if self.current:
            self.library.edit(self.current, self.tags.get(), self.note.get("1.0", "end-1c"))
            self.refresh()
            self.status.set("已保存标签与备注")

    def open_link(self):
        row = self.records.get(self.current)
        if row and row["url"].lower().startswith(("http://", "https://")):
            try:
                available = importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
            except (ImportError, ModuleNotFoundError):
                available = False
            if not available:
                messagebox.showerror("内置阅读器不可用",
                                     "缺少 PySide6 WebEngine。可安装 PySide6 后使用内置阅读器，"
                                     "或点击「浏览器」打开原文。", parent=self)
                return
            try:
                process = subprocess.Popen(
                    [sys.executable, str(ROOT / "article_reader.py")],
                    stdin=subprocess.PIPE, text=True, encoding="utf-8",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    cwd=ROOT)
                with process.stdin:
                    process.stdin.write(row["url"] + "\n")
                self.status.set("正在打开内置文章阅读器…")
                self.after(1800, lambda: self.reader_started(process))
            except (OSError, ValueError) as exc:
                messagebox.showerror("打开文章失败", str(exc), parent=self)

    def reader_started(self, process):
        exit_code = process.poll()
        if exit_code is None or exit_code == 0:
            self.status.set("已打开内置文章阅读器")
        else:
            self.status.set("内置文章阅读器启动失败")
            messagebox.showerror("打开文章失败",
                                 "内置文章阅读器无法启动，请使用「浏览器」打开原文。",
                                 parent=self)

    def open_external_link(self):
        row = self.records.get(self.current)
        if row and row["url"].lower().startswith(("http://", "https://")):
            webbrowser.open(row["url"])

    def copy_article_link(self):
        url = self.article_url.get()
        if url.lower().startswith(("http://", "https://")):
            self.clipboard_clear()
            self.clipboard_append(url)
            self.status.set("已复制原文链接")

    def archive(self):
        keys = self.table.selection()
        if keys and self.scope.get() != "回收站":
            self.library.archive(keys, self.scope.get() != "已归档")
            self.refresh()
            self.status.set(f"已更新 {len(keys)} 条本地收藏的归档状态")

    def delete_selected(self, _=None):
        keys = self.table.selection()
        if not keys:
            return
        restoring = self.scope.get() == "回收站"
        if not restoring and not messagebox.askyesno(
                "删除收藏", f"将选中的 {len(keys)} 条本地收藏移入回收站？",
                parent=self):
            return "break"
        self.library.set_deleted(keys, not restoring)
        self.refresh()
        self.status.set(f"已恢复 {len(keys)} 条收藏" if restoring
                        else f"已将 {len(keys)} 条收藏移入回收站")
        return "break"

    def empty_trash(self):
        if self.scope.get() != "回收站":
            return
        total = self.library.trash_count()
        if not total:
            return
        if not messagebox.askyesno(
                "清空回收站",
                f"永久删除回收站中的全部 {total} 条收藏？此操作无法恢复，"
                "当前搜索和筛选不会限制删除范围。微信中仍存在的收藏可在下次同步时重新导入。",
                parent=self):
            return
        removed = self.library.empty_trash()
        self.refresh()
        self.status.set(f"已清空回收站，永久删除 {removed} 条本地收藏")

    def ingest(self, rows):
        added, updated, total = self.library.ingest(rows)
        self.refresh()
        self.status.set(f"同步完成：读取 {total} 条，新增 {added} 条，更新 {updated} 条。")
        return added, updated, total

    def import_json(self):
        file = filedialog.askopenfilename(filetypes=[("JSON 文件", "*.json")])
        if not file:
            return
        try:
            self.ingest(extract_rows(json.loads(Path(file).read_text(encoding="utf-8-sig"))))
        except (OSError, ValueError) as exc:
            messagebox.showerror("导入失败", str(exc))

    def sync(self):
        export_file = self.connection.get("export")
        executable = self.connection.get("cli")
        ui_mode = not export_file and not executable
        auto_page = self.auto_page.get()
        copy_links = self.copy_links.get()
        known_urls = self.library.known_article_urls() if copy_links and ui_mode else {}
        self.sync_button.config(state="disabled")
        self.status.set("正在读取收藏导出文件…" if export_file else "正在读取微信收藏，请稍候…")
        if ui_mode and (auto_page or copy_links):
            # The Weixin Qt viewport must be unobstructed for wheel navigation.
            activate_weixin()
            self.iconify()
            self.update_idletasks()
        def worker():
            try:
                if ui_mode:
                    rows, full = capture_favorites(
                        lambda count: self.results.put(("progress", count)),
                        automatic=auto_page, links=copy_links, known_urls=known_urls)
                else:
                    rows = (extract_rows(json.loads(Path(export_file).read_text(encoding="utf-8-sig")))
                            if export_file else read_wechat(executable))
                    full = True
                link_total = sum(row.get("type") == "链接" for row in rows) if ui_mode else 0
                link_count = sum(bool(row.get("url")) for row in rows) if ui_mode else 0
                self.results.put((True, (rows, full, ui_mode and not auto_page,
                                         copy_links and ui_mode, link_count, link_total)))
            except Exception as exc:
                self.results.put((False, str(exc)))
        def launch():
            threading.Thread(target=worker, daemon=True).start()
        self.after(350 if ui_mode else 0, launch)
        self.after(200, self.poll)

    def connection_settings(self):
        window = tk.Toplevel(self)
        window.title("收藏连接设置")
        window.transient(self)
        window.configure(bg=PAPER)
        window.grab_set()
        panel = ttk.Frame(window, padding=24)
        panel.pack(fill="both", expand=True)
        title = "选择收藏同步来源"
        ttk.Label(panel, text=title, font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
        ttk.Label(panel, text="默认直接读取微信收藏页面。也可选用本地读取组件或收藏导出的 JSON 文件。",
                  wraplength=440, foreground=MUTED).pack(anchor="w", pady=(8, 16))
        source = tk.StringVar(value="export" if self.connection.get("export") else
                              "cli" if self.connection.get("cli") else "ui")
        cli = tk.StringVar(value=self.connection.get("cli") or find_wechat_cli() or "")
        export = tk.StringVar(value=self.connection.get("export", ""))
        ttk.Radiobutton(panel, text="直接读取微信收藏页面（推荐）", variable=source,
                        value="ui").pack(anchor="w", pady=(4, 10))
        for key, label, variable, types in (
            ("cli", "Windows 组件（wechat-cli.exe）", cli, [("可执行文件", "*.exe")]),
            ("export", "收藏导出文件（更新文件后可重新同步）", export, [("JSON 文件", "*.json")]),
        ):
            ttk.Radiobutton(panel, text=label, variable=source, value=key).pack(anchor="w", pady=(6, 4))
            row = ttk.Frame(panel)
            row.pack(fill="x", pady=(0, 10))
            ttk.Entry(row, textvariable=variable, width=44).pack(side="left", fill="x", expand=True)
            def choose(v=variable, filetypes=types, mode=key):
                path = filedialog.askopenfilename(parent=window, filetypes=filetypes)
                if path:
                    v.set(path)
                    source.set(mode)
            ttk.Button(row, text="浏览", command=choose).pack(side="right", padx=(8, 0))
        ttk.Button(panel, text="打开 Moect 收藏导出工具的发布页",
                   command=lambda: webbrowser.open("https://github.com/mofan6/Moect/releases")).pack(anchor="w", pady=2)
        ttk.Button(panel, text="查看 wechat-cli 发布页",
                   command=lambda: webbrowser.open("https://github.com/r266-tech/wechat-cli-releases/releases")).pack(anchor="w", pady=2)
        def save():
            mode = source.get()
            if mode == "ui":
                self.connection = {}
            else:
                path = (cli if mode == "cli" else export).get().strip()
                if not path or not Path(path).is_file():
                    messagebox.showerror("连接设置", "请选择有效的本地文件。", parent=window)
                    return
                self.connection = {mode: path}
            self.settings_file.write_text(json.dumps(self.connection, ensure_ascii=False), encoding="utf-8")
            window.destroy()
            self.sync()
        ttk.Button(panel, text="保存并同步", style="Accent.TButton", command=save).pack(anchor="e", pady=(16, 0))

    def poll(self):
        try:
            success, result = self.results.get_nowait()
        except queue.Empty:
            self.after(200, self.poll)
            return
        if success == "progress":
            self.status.set(f"正在读取微信收藏，已获取 {result} 条…")
            self.after(0, self.poll)
            return
        self.sync_button.config(state="normal")
        self.deiconify()
        self.lift()
        try:
            if not success:
                raise ValueError(result)
            rows, full, current_only, want_links, link_count, link_total = result
            self.ingest(rows)
            if current_only:
                self.status.set(f"已读取当前页面的 {len(rows)} 条收藏。")
            elif not full:
                self.status.set(f"已保存本次读取的 {len(rows)} 条收藏，尚未确认到达列表末尾。可重新同步继续读取。")
                messagebox.showinfo("已保存部分收藏", self.status.get())
            if want_links and link_total:
                self.status.set(self.status.get() + f" 本次有链接的文章：{link_count}/{link_total}。")
                if link_count == 0:
                    messagebox.showwarning("未获取到链接",
                        "本次已读取收藏内容，但未能获取任何文章的原始地址。请确认微信收藏页面保持打开，且同步过程中没有切换窗口。")
        except Exception as exc:
            self.status.set("同步失败，请检查微信登录状态及同步组件。")
            messagebox.showerror("同步失败", str(exc))


if __name__ == "__main__":
    # Match UI Automation's physical screen coordinates, including high-DPI desktops.
    if hasattr(ctypes, "windll"):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            pass
    App().mainloop()
