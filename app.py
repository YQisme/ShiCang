import datetime as dt
import ctypes
import json
import importlib.util
import logging
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit
import uuid
import webbrowser

from library import Library, normalize, wechat_deletion_target
from article_reader import WEBVIEW2_DOWNLOAD, reader_command, webview2_available
from wechat_ui import activate_weixin, capture_favorites, delete_wechat_favorites, current_wechat_account
from wechat_db import SYNC_GUIDE_FLAG, capture_database, database_account, database_candidates, cipher_candidates


ROOT = Path(__file__).resolve().parent
INK, GREEN, PAPER, MUTED, LINE = "#253B36", "#08765B", "#F5F7F6", "#61736E", "#DCE5E0"
SURFACE, MINT, DANGER = "#FFFFFF", "#DCEEE6", "#B64747"
SIDEBAR, SUBTLE = "#E7EFEB", "#F0F5F2"
FONT = "Microsoft YaHei UI"


def data_directory():
    if getattr(sys, "frozen", False):
        directory = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Shicang" / "data"
        directory.mkdir(parents=True, exist_ok=True)
        return directory
    return ROOT


def display_date(row):
    if not row["saved"]:
        return "未知日期"
    source_id = json.loads(row["raw"]).get("id", "")
    if isinstance(source_id, str) and source_id.startswith(("wechat-ui:", "manual:")):
        return row["saved"][:10]
    return row["saved"]


def collection_groups(row, mode):
    if mode == "按收藏日期":
        return (row["saved"][:7] if row["saved"] else None,)
    if mode == "按类型":
        return (row["kind"] or None,)
    if mode == "按标签":
        source = json.loads(row["raw"])
        imported = source.get("wechat_tags")
        if not isinstance(imported, list):
            imported = (row["wechat_tags"] or "").split(", ")
        custom = (row["tags"] or "").replace("，", ",").split(",")
        labels = dict.fromkeys(tag.strip() for tag in (*imported, *custom)
                              if isinstance(tag, str) and tag.strip())
        return tuple(labels) or (None,)
    return (None,)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("拾藏 · 微信收藏管理")
        icon_path = ROOT / "assets" / "logo.ico"
        if icon_path.is_file():
            self.iconbitmap(default=str(icon_path))
        self.ui_scale = max(1.0, float(self.tk.call("tk", "scaling")) / (96 / 72))
        width = min(self.pixels(1480), int(self.winfo_screenwidth() * .9))
        height = min(self.pixels(900), int(self.winfo_screenheight() * .86))
        self.geometry(f"{width}x{height}")
        self.minsize(min(self.pixels(1020), width), min(self.pixels(650), height))
        self.configure(bg=PAPER)
        self.library = Library(data_directory() / "favorites.sqlite3")
        self.current = None
        self.records = {}
        self.item_records = {}
        self.record_items = {}
        self.group_items = {}
        self.group_states = {}
        self.results = queue.Queue()
        self.database_path = None
        self.cipher_path = None
        self.search = tk.StringVar()
        self.kind = tk.StringVar(value="全部类型")
        self.read_status = tk.StringVar(value="全部阅读状态")
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        self.sort = tk.StringVar(value="从旧到新" if self.library.get_sort_preferences()["ascending"] else "从新到旧")
        self.group_by = tk.StringVar(value="全部")
        self.scope = tk.StringVar(value="全部收藏")
        self.auto_page = tk.BooleanVar(value=True)
        self.copy_links = tk.BooleanVar(value=True)
        self.wechat_deleted_only = tk.BooleanVar(value=False)
        self.tags = tk.StringVar()
        self.article_url = tk.StringVar()
        self.status = tk.StringVar(value="本地收藏库已就绪")
        self.setup_style()
        self.build()
        self.refresh()

    def pixels(self, value):
        return round(value * self.ui_scale)

    def setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), foreground=INK, background=PAPER,
                        bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.configure("TFrame", background=PAPER)
        style.configure("TLabel", background=PAPER)
        style.configure("Card.TFrame", background=SURFACE)
        style.configure("Card.TLabel", background=SURFACE)
        style.configure("Card.TCheckbutton", background=SURFACE)
        style.configure("Rail.TFrame", background=SIDEBAR)
        style.configure("Rail.TLabel", background=SIDEBAR)
        style.configure("Rail.TCheckbutton", background=SIDEBAR)
        style.configure("TButton", padding=(12, 7), background=SURFACE, borderwidth=1, width=0,
                        relief="flat")
        style.map("TButton", background=[("disabled", PAPER), ("pressed", "#CFE6DA"), ("active", MINT)],
                  foreground=[("disabled", "#99A6A1")], bordercolor=[("focus", GREEN)])
        style.configure("Accent.TButton", background=GREEN, foreground=SURFACE,
                        bordercolor=GREEN, font=(FONT, 10, "bold"))
        style.map("Accent.TButton", background=[("disabled", "#BACBC3"), ("active", "#0E6049")],
                  foreground=[("disabled", SURFACE), ("!disabled", SURFACE)])
        style.configure("Danger.TButton", foreground=DANGER)
        style.map("Danger.TButton", background=[("active", "#FAE8E6"), ("disabled", "#E8EDEA")],
                  foreground=[("disabled", "#879791"), ("!disabled", DANGER)])
        style.configure("TEntry", padding=(10, 8), fieldbackground=SURFACE, borderwidth=1)
        style.configure("Compact.TButton", padding=(8, 5))
        style.configure("Compact.Accent.TButton", padding=(8, 5))
        style.configure("TCombobox", padding=(7, 5), fieldbackground=SURFACE, arrowsize=13)
        style.map("TCombobox", fieldbackground=[("readonly", SURFACE)], selectbackground=[("readonly", SURFACE)],
                  selectforeground=[("readonly", INK)], bordercolor=[("focus", GREEN)])
        style.map("TEntry", bordercolor=[("focus", GREEN)], fieldbackground=[("readonly", "#F6F8F7")])
        style.configure("Scope.TRadiobutton", padding=(14, 11), background=SIDEBAR,
                        foreground=INK, font=(FONT, 11), anchor="w", borderwidth=0)
        style.layout("Scope.TRadiobutton", style.layout("TButton"))
        style.map("Scope.TRadiobutton", background=[("selected", GREEN), ("active", SURFACE)],
                  foreground=[("selected", SURFACE), ("active", INK)])
        style.configure("Treeview", rowheight=self.pixels(36), background=SURFACE, fieldbackground=SURFACE,
                        borderwidth=0, font=(FONT, 10))
        style.configure("Treeview.Heading", padding=(12, 11), background=SUBTLE, foreground=MUTED,
                        font=(FONT, 9, "bold"), relief="flat")
        style.map("Treeview", background=[("selected", MINT)], foreground=[("selected", INK)])
        style.configure("TScrollbar", background="#C6D6CE", troughcolor=SURFACE, borderwidth=0, arrowsize=10)
        style.configure("TPanedwindow", background=PAPER, sashwidth=8)

    def build(self):
        shell = ttk.Frame(self)
        shell.pack(fill="both", expand=True)
        rail = ttk.Frame(shell, style="Rail.TFrame", padding=(15, 21, 15, 16), width=self.pixels(184))
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        brand = ttk.Frame(rail, style="Rail.TFrame")
        brand.pack(fill="x", pady=(0, 32))
        logo_path = ROOT / "assets" / "logo-48.png"
        if logo_path.is_file():
            self.header_logo = tk.PhotoImage(file=str(logo_path))
            ttk.Label(brand, image=self.header_logo, style="Rail.TLabel").pack(side="left", padx=(0, 8))
        brand_text = ttk.Frame(brand, style="Rail.TFrame")
        brand_text.pack(side="left", fill="x", expand=True)
        ttk.Label(brand_text, text="拾藏", font=(FONT, 21, "bold"), style="Rail.TLabel").pack(anchor="w")
        ttk.Label(brand_text, text="微信收藏管理", foreground=MUTED, font=(FONT, 9),
                  style="Rail.TLabel").pack(anchor="w")
        ttk.Label(rail, text="收藏库", foreground=MUTED, font=(FONT, 9, "bold"),
                  style="Rail.TLabel").pack(anchor="w", padx=10, pady=(0, 8))
        for scope in ("全部收藏", "回收站"):
            ttk.Radiobutton(rail, text=scope, value=scope, variable=self.scope,
                            style="Scope.TRadiobutton").pack(fill="x", pady=(0, 5))
        self.scope.trace_add("write", lambda *_: self.refresh())
        sync_panel = ttk.Frame(rail, style="Rail.TFrame")
        sync_panel.pack(side="bottom", fill="x")
        ttk.Separator(sync_panel).pack(fill="x", pady=(0, 14))
        ttk.Label(sync_panel, text="前台同步选项", foreground=MUTED, font=(FONT, 9, "bold"),
                  style="Rail.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Checkbutton(sync_panel, text="自动翻页", variable=self.auto_page,
                        style="Rail.TCheckbutton").pack(anchor="w", pady=3)
        ttk.Checkbutton(sync_panel, text="获取文章链接", variable=self.copy_links,
                        style="Rail.TCheckbutton").pack(anchor="w", pady=(3, 10))
        self.sync_button = ttk.Button(sync_panel, text="微信窗口同步（前台）", style="Compact.TButton", command=self.sync)
        self.sync_button.pack(fill="x")

        main = ttk.Frame(shell, padding=(20, 18, 18, 12))
        main.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 14))
        heading = ttk.Frame(header)
        heading.pack(side="left", fill="x", expand=True)
        ttk.Label(heading, textvariable=self.scope, font=(FONT, 22, "bold")).pack(anchor="w")
        self.count = ttk.Label(heading, text="", foreground=MUTED, font=(FONT, 10))
        self.count.pack(anchor="w", pady=(2, 0))
        self.db_sync_button = ttk.Button(header, text="数据库同步（后台）", style="Accent.TButton", command=self.sync_database)
        self.db_sync_button.pack(side="right", anchor="n", pady=(3, 0))
        ttk.Button(header, text="手动添加", command=self.manual_add_dialog).pack(side="right", anchor="n", padx=(0, 8), pady=(3, 0))

        filters = ttk.Frame(main)
        filters.pack(fill="x", pady=(0, 12))
        ttk.Label(filters, text="搜索收藏", foreground=MUTED).grid(row=0, column=0, sticky="w", pady=(0, 5))
        ttk.Entry(filters, textvariable=self.search).grid(row=1, column=0, sticky="ew", padx=(0, 14))
        ttk.Label(filters, text="类型", foreground=MUTED).grid(row=0, column=1, sticky="w")
        self.kind_picker = ttk.Combobox(filters, textvariable=self.kind, state="readonly", width=10)
        self.kind_picker.grid(row=1, column=1, padx=(0, 10))
        ttk.Label(filters, text="开始日期", foreground=MUTED).grid(row=0, column=2, sticky="w")
        ttk.Entry(filters, textvariable=self.start, width=11).grid(row=1, column=2, padx=(0, 5))
        ttk.Label(filters, text="至").grid(row=1, column=3, padx=4)
        ttk.Label(filters, text="结束日期", foreground=MUTED).grid(row=0, column=4, sticky="w")
        ttk.Entry(filters, textvariable=self.end, width=11).grid(row=1, column=4, padx=(0, 10))
        ttk.Button(filters, text="筛选", style="Compact.TButton", command=self.refresh).grid(row=1, column=5)
        ttk.Button(filters, text="清除", style="Compact.TButton", command=self.clear).grid(row=1, column=6, padx=(6, 0))
        filters.columnconfigure(0, weight=1)
        ttk.Label(filters, text="日期格式 YYYY-MM-DD", foreground=MUTED).grid(
            row=2, column=2, columnspan=3, sticky="w", pady=(3, 0))
        self.search.trace_add("write", lambda *_: self.refresh())
        self.kind.trace_add("write", lambda *_: self.refresh())
        self.sort.trace_add("write", self.change_sort)
        self.bind("<Return>", lambda event: self.refresh() if event.widget.winfo_class() == "TEntry" else None)

        footer = tk.Frame(main, bg=PAPER)
        footer.pack(side="bottom", fill="x", pady=(9, 0))
        status_label = tk.Label(footer, textvariable=self.status, fg=MUTED, bg=PAPER, font=(FONT, 9), justify="left", anchor="w")
        status_label.pack(side="left", fill="x", expand=True, anchor="w")
        footer.bind("<Configure>", lambda event: status_label.configure(wraplength=max(160, event.width)))
        bar = ttk.Frame(main)
        bar.pack(fill="x", pady=(0, 9))
        ttk.Label(bar, text="分组", foreground=MUTED).pack(side="left", padx=(0, 5))
        ttk.Combobox(bar, textvariable=self.group_by, state="readonly", width=10,
                     values=("全部", "按收藏日期", "按类型", "按标签")).pack(side="left")
        self.expand_groups_button = ttk.Button(bar, text="展开全部", style="Compact.TButton",
                                               command=lambda: self.set_groups_open(True))
        self.expand_groups_button.pack(side="left", padx=(6, 3))
        self.collapse_groups_button = ttk.Button(bar, text="折叠全部", style="Compact.TButton",
                                                 command=lambda: self.set_groups_open(False))
        self.collapse_groups_button.pack(side="left")
        ttk.Combobox(bar, textvariable=self.sort, values=["从旧到新", "从新到旧"],
                     state="readonly", width=10).pack(side="right")
        ttk.Label(bar, text="时间顺序", foreground=MUTED).pack(side="right", padx=(0, 6))
        ttk.Combobox(bar, textvariable=self.read_status, values=["全部阅读状态", "已看", "待看"],
                     state="readonly", width=12).pack(side="right", padx=(0, 10))
        self.read_status.trace_add("write", lambda *_: self.refresh())
        self.group_by.trace_add("write", lambda *_: self.refresh())
        selection_bar = ttk.Frame(main)
        selection_bar.pack(fill="x", pady=(0, 8))
        self.select_all_button = ttk.Button(selection_bar, text="全选", style="Compact.TButton", command=self.toggle_select_all)
        self.select_all_button.pack(side="left")
        self.deleted_filter_button = ttk.Checkbutton(selection_bar, text="微信已删除", variable=self.wechat_deleted_only,
                                                     command=self.refresh)
        self.selection_count = ttk.Label(selection_bar, text="已选 0 条", foreground=MUTED)
        self.selection_count.pack(side="left", padx=(0, 8))
        self.delete_button = ttk.Button(selection_bar, text="删除所选", style="Danger.TButton", command=self.delete_selected)
        self.delete_button.pack(side="right", padx=(0, 6))
        self.sync_delete_button = ttk.Button(selection_bar, text="同步删除微信收藏", style="Danger.TButton", command=self.sync_delete)
        self.purge_button = ttk.Button(selection_bar, text="清除所选", style="Danger.TButton", command=self.purge_selected)

        panels = ttk.Panedwindow(main, orient="horizontal")
        panels.pack(fill="both", expand=True)
        left = ttk.Frame(panels, style="Card.TFrame", padding=(2, 0, 2, 2))
        detail_panel = ttk.Frame(panels, style="Card.TFrame")
        panels.add(left, weight=3)
        panels.add(detail_panel, weight=2)
        panels.bind("<Map>", lambda _: self.after_idle(
            lambda: panels.sashpos(0, int(panels.winfo_width() * .64))), add="+")
        self.table = ttk.Treeview(left, columns=("date", "title", "kind", "tags"), show="headings",
                                  displaycolumns=("title", "date", "kind", "tags"),
                                  selectmode="extended")
        for key, title, width in [("date", "收藏日期", 105), ("title", "收藏标题", 310),
                                  ("kind", "类型", 66), ("tags", "标签", 96)]:
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, width=self.pixels(width), minwidth=self.pixels(55), stretch=key in ("title", "tags"))
        self.table.heading("#0", text="分组 / 收藏标题", anchor="w")
        self.table.column("#0", width=self.pixels(310), minwidth=self.pixels(100), stretch=True)
        self.table.tag_configure("even", background=SURFACE)
        self.table.tag_configure("odd", background="#F8FAF9")
        self.table.tag_configure("group", background=SUBTLE, foreground=GREEN, font=(FONT, 10, "bold"))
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
        self.table.bind("<Double-Button-1>", self.open_selected_link)
        self.detail_canvas = tk.Canvas(detail_panel, background=SURFACE, highlightthickness=0, borderwidth=0)
        detail_scroll = ttk.Scrollbar(detail_panel, orient="vertical", command=self.detail_canvas.yview)
        self.detail_canvas.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side="right", fill="y")
        self.detail_canvas.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(self.detail_canvas, style="Card.TFrame", padding=(18, 16))
        self.detail_content = right
        self.detail_window = self.detail_canvas.create_window((0, 0), window=right, anchor="nw")
        self.detail_canvas.bind("<Configure>", self.resize_detail)
        self.detail_canvas.bind("<MouseWheel>", lambda event: self.detail_canvas.yview_scroll(-event.delta // 120, "units"))
        right.bind("<Configure>", lambda _: self.detail_canvas.configure(scrollregion=self.detail_canvas.bbox("all")))
        editor = ttk.Frame(right, style="Card.TFrame")
        editor.pack(side="bottom", fill="x")
        ttk.Label(right, text="收藏详情", foreground=MUTED, font=(FONT, 9), style="Card.TLabel").pack(anchor="w", pady=(0, 10))
        self.detail_title = ttk.Label(right, text="选择一条收藏", font=(FONT, 16, "bold"),
                                      wraplength=400, style="Card.TLabel")
        self.detail_title.pack(anchor="w", pady=(0, 5))
        right.bind("<Configure>", lambda event: self.detail_title.configure(wraplength=max(160, event.width - 36)), add="+")
        self.detail_meta = ttk.Label(right, foreground=MUTED, text="", style="Card.TLabel")
        self.detail_meta.pack(anchor="w", pady=(0, 12))
        ttk.Separator(right).pack(fill="x", pady=(0, 10))
        ttk.Label(right, text="原文链接", foreground=MUTED, style="Card.TLabel").pack(anchor="w")
        link_row = ttk.Frame(right, style="Card.TFrame")
        link_row.pack(fill="x", pady=(4, 7))
        ttk.Entry(link_row, textvariable=self.article_url, state="readonly", width=12).pack(side="left", fill="x", expand=True)
        self.copy_link = ttk.Button(link_row, text="复制", width=4, style="Compact.TButton", command=self.copy_article_link, state="disabled")
        self.copy_link.pack(side="left", padx=(4, 0))
        link_actions = ttk.Frame(right, style="Card.TFrame")
        link_actions.pack(fill="x", pady=(0, 10))
        self.link = ttk.Button(link_actions, text="内置打开", style="Compact.Accent.TButton", command=self.open_link, state="disabled")
        self.link.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.external_link = ttk.Button(link_actions, text="浏览器打开", style="Compact.TButton", command=self.open_external_link, state="disabled")
        self.external_link.pack(side="left", fill="x", expand=True)
        ttk.Label(right, text="收藏内容", foreground=MUTED, style="Card.TLabel").pack(anchor="w", pady=(0, 5))
        body_frame = ttk.Frame(right, style="Card.TFrame")
        body_frame.pack(fill="both", expand=True, pady=(0, 10))
        self.body = tk.Text(body_frame, height=5, wrap="word", bg=SUBTLE, fg=INK, relief="flat",
                            padx=12, pady=10, spacing1=4, spacing3=5, font=(FONT, 10), state="disabled")
        body_scroll = ttk.Scrollbar(body_frame, orient="vertical", command=self.body.yview)
        self.body.configure(yscrollcommand=body_scroll.set)
        body_scroll.pack(side="right", fill="y")
        self.body.pack(side="left", fill="both", expand=True)
        ttk.Separator(editor).pack(fill="x", pady=(0, 10))
        self.wechat_tags_label = ttk.Label(editor, text="", foreground=MUTED, style="Card.TLabel", wraplength=400)
        self.wechat_tags_label.pack(anchor="w", fill="x")
        right.bind("<Configure>", lambda event: self.wechat_tags_label.configure(wraplength=max(160, event.width - 32)), add="+")
        ttk.Label(editor, text="我的标签（逗号分隔）", foreground=MUTED, style="Card.TLabel").pack(anchor="w", pady=(8, 4))
        self.tag_entry = ttk.Entry(editor, textvariable=self.tags)
        self.tag_entry.pack(fill="x")
        ttk.Label(editor, text="我的备注", foreground=MUTED, style="Card.TLabel").pack(anchor="w", pady=(8, 4))
        self.note = tk.Text(editor, height=2, wrap="word", bg=SURFACE, fg=INK,
                            relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
                            padx=8, pady=5, font=(FONT, 10))
        self.note.pack(fill="x")
        self.save_button = ttk.Button(editor, text="保存标签与备注", style="Accent.TButton", command=self.save)
        self.save_button.pack(anchor="e", pady=(7, 0))

    def resize_detail(self, _=None):
        width = max(1, self.detail_canvas.winfo_width())
        height = max(self.detail_canvas.winfo_height(), self.detail_content.winfo_reqheight())
        self.detail_canvas.itemconfigure(self.detail_window, width=width, height=height)
        self.detail_canvas.configure(scrollregion=(0, 0, width, height))

    def change_sort(self, *_):
        preferences = self.library.get_sort_preferences()
        self.library.save_sort_preferences("date", self.sort.get() == "从旧到新", preferences["type_ascending"])
        self.refresh()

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
        deleted = self.scope.get() == "回收站"
        read_status = "" if deleted or self.read_status.get() == "全部阅读状态" else self.read_status.get()
        rows = self.library.query(self.search.get(), "" if self.kind.get() == "全部类型" else self.kind.get(),
                                  start, end, self.sort.get() == "从旧到新", deleted, self.wechat_deleted_only.get(), read_status)
        old_selection = self.selected_keys()
        old_focus = self.item_records.get(self.table.focus())
        self.records = {row["id"]: row for row in rows}
        for item, group in self.group_items.items():
            if self.table.get_children(item):
                self.group_states[group] = bool(self.table.item(item, "open"))
        self.table.delete(*self.table.get_children())
        self.item_records.clear()
        self.record_items.clear()
        self.group_items.clear()
        mode = self.group_by.get()
        grouped = mode != "全部"
        self.table.configure(show="tree headings" if grouped else "headings",
                             displaycolumns=("date", "kind", "tags") if grouped else ("title", "date", "kind", "tags"))
        groups = {}
        for row in rows:
            for label in collection_groups(row, mode):
                groups.setdefault(label, []).append(row)
        if mode == "按标签" and (self.search.get() or self.kind.get() != "全部类型" or start or end or read_status):
            # A temporary filter must not make existing label names disappear.
            for row in self.library.query(deleted=deleted, wechat_deleted_only=self.wechat_deleted_only.get()):
                for label in collection_groups(row, mode):
                    if label is not None:
                        groups.setdefault(label, [])
        labels = list(groups)
        if mode in ("按类型", "按标签"):
            labels.sort(key=lambda label: (label is None, (label or "").casefold()))
        for group_index, label in enumerate(labels):
            parent = ""
            members = groups[label]
            if grouped:
                group = (mode, label)
                parent = f"group:{group_index}"
                fallback = {"按收藏日期": "未知日期", "按类型": "其他", "按标签": "无标签"}[mode]
                initially_open = mode == "按标签" and label is not None and bool(members)
                self.table.insert("", "end", iid=parent, text=f"{label or fallback}（{len(members)}）",
                                  tags=("group",), open=self.group_states.get(group, initially_open))
                self.group_items[parent] = group
            for index, row in enumerate(members):
                self.insert_collection(parent, row, index, group_index if grouped else None)
        group_state = "normal" if self.group_items else "disabled"
        self.expand_groups_button.config(state=group_state)
        self.collapse_groups_button.config(state=group_state)
        self.count.config(text=f"{len(rows)} 条收藏")
        self.delete_button.config(text="恢复收藏" if deleted else "删除所选",
                                  style="TButton" if deleted else "Danger.TButton")
        if deleted:
            total = self.library.trash_count()
            self.count.config(text=f"{len(rows)} / {total} 条收藏")
            self.deleted_filter_button.pack(side="left", padx=8)
            self.sync_delete_button.pack(side="right", padx=(0, 8))
            self.purge_button.pack(side="right", padx=(8, 0))
        else:
            self.deleted_filter_button.pack_forget()
            self.sync_delete_button.pack_forget()
            self.purge_button.pack_forget()
        selected = [key for key in old_selection if key in self.records]
        if selected:
            self.table.selection_set([item for key in selected for item in self.record_items[key]])
            focused = old_focus if old_focus in selected else selected[0]
            item = self.record_items[focused][0]
            self.table.focus(item)
            self.table.see(item)
        self.select()

    def insert_collection(self, parent, row, index, group_index):
        key = row["id"]
        item = key if group_index is None else f"collection:{group_index}:{key}"
        tags = ", ".join(part for part in (row["wechat_tags"], row["tags"]) if part)
        if row["url"]:
            tags = f'{row["read_status"]}  {tags}'.rstrip()
        if row["wechat_deleted"]:
            tags = (tags + " " if tags else "") + "微信已删除"
        self.table.insert(parent, "end", iid=item, text=row["title"],
                          values=(row["saved"][:10] if row["saved"] else "未知日期", row["title"], row["kind"], tags),
                          tags=("odd" if index % 2 else "even",))
        self.item_records[item] = key
        self.record_items.setdefault(key, []).append(item)

    def selected_keys(self):
        return tuple(dict.fromkeys(self.item_records[item] for item in self.table.selection()
                                   if item in self.item_records))

    def set_groups_open(self, expanded):
        for item in self.group_items:
            self.table.item(item, open=expanded)

    def clear(self):
        self.wechat_deleted_only.set(False)
        self.read_status.set("全部阅读状态")
        self.start.set("")
        self.end.set("")
        self.kind.set("全部类型")
        self.search.set("")
        self.refresh()

    def select(self, _=None):
        selected = self.selected_keys()
        row_count = len(self.records)
        self.selection_count.config(text=f"已选 {len(selected)} 条")
        self.select_all_button.config(
            text="取消全选" if row_count and len(selected) == row_count else "全选",
            state="normal" if row_count else "disabled")
        deleted = self.scope.get() == "回收站"
        self.delete_button.config(state="normal" if selected else "disabled")
        self.purge_button.config(state="normal" if deleted and selected else "disabled")
        self.sync_delete_button.config(state="normal" if deleted and not self.sync_button.instate(["disabled"])
                                      and self.deletion_targets() else "disabled")
        previous = self.current
        focused = self.item_records.get(self.table.focus())
        self.current = focused if focused in selected else selected[0] if selected else None
        row = self.records.get(self.current)
        title = row["title"] if row else "选择一条收藏"
        self.detail_title.config(text=title)
        self.detail_meta.config(text=f'{display_date(row)}   {row["kind"]}' if row else "")
        self.body.config(state="normal")
        self.body.delete("1.0", "end")
        if row:
            self.body.insert("1.0", row["body"] or row["url"] or "此收藏暂无可预览正文。")
        elif not self.records:
            if deleted:
                self.body.insert("1.0", "回收站中没有匹配的收藏。")
            else:
                self.body.insert("1.0", "没有匹配的收藏。可以同步微信收藏或手动添加。")
        self.body.config(state="disabled")
        self.wechat_tags_label.config(text=f'微信标签：{row["wechat_tags"] or "无"}' if row else "")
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
        if previous != self.current:
            self.detail_canvas.yview_moveto(0)
        self.after_idle(self.resize_detail)

    def select_all(self, _=None):
        self.table.selection_set(tuple(self.item_records))
        self.select()
        return "break"

    def clear_selection(self, _=None):
        self.table.selection_remove(self.table.selection())
        self.select()
        return "break"

    def toggle_select_all(self):
        if len(self.selected_keys()) == len(self.records):
            self.clear_selection()
        else:
            self.select_all()

    def click_selection(self, event):
        if self.table.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        item = self.table.identify_row(event.y)
        if item in self.group_items:
            self.table.item(item, open=not self.table.item(item, "open"))
            return "break"

    def save(self):
        if self.current:
            self.library.edit(self.current, self.tags.get(), self.note.get("1.0", "end-1c"))
            self.refresh()
            self.status.set("已保存标签与备注")

    def open_selected_link(self, event):
        if self.table.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        key = self.item_records.get(self.table.identify_row(event.y))
        if key:
            self.open_link(key)
            return "break"

    def open_link(self, key=None):
        row = self.records.get(key or self.current)
        if row and row["url"].lower().startswith(("http://", "https://")):
            frozen = getattr(sys, "frozen", False)
            try:
                available = (frozen or importlib.util.find_spec("webview") is not None
                             or (ROOT / "build" / "reader-deps" / "webview").is_dir())
            except (ImportError, ModuleNotFoundError):
                available = False
            if not available:
                messagebox.showerror("内置阅读器不可用",
                                     "缺少 pywebview。安装项目依赖后可使用内置阅读器，"
                                     "或点击「浏览器」打开原文。", parent=self)
                return
            if not webview2_available():
                if messagebox.askyesno(
                        "缺少 WebView2",
                        "内置阅读器需要 Microsoft Edge WebView2 Runtime。是否打开微软官方下载页？",
                        parent=self):
                    webbrowser.open(WEBVIEW2_DOWNLOAD)
                return
            try:
                process = subprocess.Popen(reader_command(row["url"], data_directory() / "favorites.sqlite3", row["id"]),
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=ROOT)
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

    def delete_selected(self, _=None):
        keys = self.selected_keys()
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

    def purge_selected(self):
        if self.scope.get() != "回收站":
            return
        keys = self.selected_keys()
        if not keys:
            return
        if not messagebox.askyesno(
                "清除所选",
                f"确定永久删除选中的 {len(keys)} 条本地收藏？"
                "这些条目不能从回收站恢复；如果微信中仍存在，下次同步可以重新导入。",
                parent=self):
            return
        removed = self.library.purge_trash(keys)
        self.refresh()
        self.status.set(f"已清除 {removed} 条本地收藏")

    def deletion_targets(self):
        targets = {}
        for key in self.selected_keys():
            row = self.records.get(key)
            if row and (target := wechat_deletion_target(row)):
                targets[key] = target
        return targets

    def sync_delete(self):
        if self.scope.get() != "回收站" or self.sync_button.instate(["disabled"]):
            return
        targets = self.deletion_targets()
        if not targets:
            return
        database_accounts = sorted({row['account'] for row in targets.values() if row['id'].startswith('wechat-db:')})
        if len(database_accounts) > 1:
            self.status.set('请一次只选择同一个微信数据库账号的收藏。')
            return
        if not messagebox.askyesno(
                "同步删除微信收藏",
                "请先在电脑版微信中手动打开「收藏 → 全部收藏」。\n"
                "如果已经停留在收藏页面，无需重新点击。\n\n"
                f"确认后，拾藏将自动搜索标题并同步删除微信中的 {len(targets)} 条符合条件的原始收藏。\n"
                "此操作会永久删除微信收藏，请在同步期间保持微信收藏页面打开，避免操作鼠标和键盘。",
                parent=self):
            return
        try:
            current_account = current_wechat_account()
        except Exception as exc:
            self.status.set(str(exc))
            messagebox.showwarning("无法识别微信收藏页面", str(exc), parent=self)
            return
        confirmed_account = None
        if database_accounts:
            confirmed_account = current_account
            if not messagebox.askyesno(
                    "确认微信账号",
                    f"数据库来源：{database_accounts[0]}\n当前微信账号：{confirmed_account}\n"
                    f"请确认两者属于同一个账号，并永久删除 {len(targets)} 条符合条件的微信收藏。",
                    parent=self):
                return
        self.sync_button.config(state="disabled")
        self.db_sync_button.config(state="disabled")
        self.sync_delete_button.config(state="disabled")
        self.status.set("正在按标题搜索微信中的对应收藏…")
        activate_weixin()
        self.iconify()
        self.update_idletasks()

        def worker():
            try:
                deleted, reason = delete_wechat_favorites(
                    targets, lambda count: self.results.put(("delete_progress", count)),
                    confirmed_account=confirmed_account)
                self.results.put(("delete_result", (deleted, len(targets), reason)))
            except Exception as exc:
                self.results.put(("delete_result", ([], len(targets), str(exc))))

        self.after(350, lambda: threading.Thread(target=worker, daemon=True).start())
        self.after(200, self.poll)

    def ingest(self, rows):
        added, updated, total = self.library.ingest(rows)
        self.refresh()
        self.status.set(f"同步完成：读取 {total} 条，新增 {added} 条，更新 {updated} 条。")
        return added, updated, total

    def manual_add_dialog(self):
        window = tk.Toplevel(self)
        window.title("手动添加收藏")
        window.transient(self)
        window.grab_set()
        window.resizable(True, False)
        panel = ttk.Frame(window, padding=24)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        title = tk.StringVar()
        url = tk.StringVar()
        kind = tk.StringVar(value="链接")
        saved = tk.StringVar(value=dt.date.today().isoformat())
        for index, (label, variable) in enumerate((
                ("标题", title), ("原文链接", url), ("收藏类型", kind), ("收藏日期", saved))):
            ttk.Label(panel, text=label).grid(row=index, column=0, sticky="w", pady=6)
            if variable is kind:
                field = ttk.Combobox(panel, textvariable=variable, state="readonly",
                                     values=["链接", "文字", "笔记", "其他"])
            else:
                field = ttk.Entry(panel, textvariable=variable, width=44)
            field.grid(row=index, column=1, sticky="ew", padx=(12, 0), pady=6)
            if variable is title:
                field.focus_set()
        ttk.Label(panel, text="收藏内容").grid(row=4, column=0, sticky="nw", pady=6)
        body = tk.Text(panel, height=6, width=44, wrap="word", font=(FONT, 10), bg=SURFACE, fg=INK,
                       relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
                       padx=9, pady=8)
        body.grid(row=4, column=1, sticky="ew", padx=(12, 0), pady=6)
        ttk.Label(panel, text="至少填写标题、链接或收藏内容中的一项。", foreground=MUTED).grid(
            row=5, column=1, sticky="w", pady=4)
        actions = ttk.Frame(panel)
        actions.grid(row=6, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="取消", command=window.destroy).pack(side="left", padx=8)

        def save():
            try:
                self.add_manual_favorite(title.get(), url.get(), kind.get(), saved.get(),
                                         body.get("1.0", "end-1c"))
            except ValueError as exc:
                messagebox.showerror("添加收藏失败", str(exc), parent=window)
                return
            window.destroy()
        ttk.Button(actions, text="添加收藏", style="Accent.TButton", command=save).pack(side="left")

    def add_manual_favorite(self, title, url, kind, saved, body):
        title, url, body, saved = (value.strip() for value in (title, url, body, saved))
        if not (title or url or body):
            raise ValueError("请填写标题、链接或收藏内容。")
        if url:
            parsed = urlsplit(url)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                raise ValueError("请输入有效的 HTTP 或 HTTPS 链接。")
        try:
            valid_date = dt.date.fromisoformat(saved).isoformat() == saved
        except ValueError:
            valid_date = False
        if not valid_date:
            raise ValueError("日期格式应为 YYYY-MM-DD。")
        row = {"id": f"manual:{uuid.uuid4()}", "title": title, "url": url,
               "type": kind, "date": saved, "text": body}
        key = normalize(row)[0]
        self.library.ingest([row])
        self.scope.set("全部收藏")
        self.refresh()
        if key not in self.records:
            self.clear()
        if key in self.records:
            item = self.record_items[key][0]
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.see(item)
            self.select()
        self.status.set("已手动添加 1 条收藏")
        return key

    def sync(self):
        if self.sync_button.instate(["disabled"]):
            return
        auto_page = self.auto_page.get()
        copy_links = self.copy_links.get()
        known_urls = self.library.known_article_urls() if copy_links else {}
        self.sync_button.config(state="disabled")
        self.db_sync_button.config(state="disabled")
        self.sync_delete_button.config(state="disabled")
        self.status.set("正在读取微信收藏，请稍候…")
        if auto_page or copy_links:
            # The Weixin Qt viewport must be unobstructed for wheel navigation.
            activate_weixin()
            self.iconify()
            self.update_idletasks()
        def worker():
            try:
                rows, full = capture_favorites(
                    lambda count: self.results.put(("progress", count)),
                    automatic=auto_page, links=copy_links, known_urls=known_urls)
                link_total = sum(row.get("type") == "链接" for row in rows)
                link_count = sum(bool(row.get("url")) for row in rows)
                self.results.put((True, (rows, full, not auto_page,
                                         copy_links, link_count, link_total)))
            except Exception as exc:
                self.results.put((False, str(exc)))
        def launch():
            threading.Thread(target=worker, daemon=True).start()
        self.after(350, launch)
        self.after(200, self.poll)

    def confirm_database_sync(self):
        flag = data_directory() / SYNC_GUIDE_FLAG
        if flag.is_file():
            return True

        window = tk.Toplevel(self)
        window.title("数据库同步前的准备")
        window.transient(self)
        window.resizable(False, False)
        panel = ttk.Frame(window, padding=22)
        panel.pack()
        ttk.Label(panel, text="1. 请确保已安装 64 位 DB Browser for SQLite / SQLCipher（含 sqlcipher.dll）").pack(anchor="w")
        ttk.Label(panel, text="拾藏会自动查找常见安装位置。若未找到，请从安装目录选择 sqlcipher.dll。",
                  wraplength=self.pixels(440)).pack(anchor="w")
        ttk.Label(panel, text="尚未安装？请手动安装，并确认安装目录中有 sqlcipher.dll。").pack(anchor="w", pady=6)
        downloads = ttk.Frame(panel)
        downloads.pack(anchor="w")
        for label, url in (
            ("下载 1", "https://gh-proxy.com/https://github.com/YQisme/assets/releases/download/db-browser-v3.13.1/DB.Browser.for.SQLite-v3.13.1-win64.msi"),
            ("下载 2", "https://gh-proxy.com/https://github.com/YQisme/assets/releases/download/db-browser-v3.13.1/DB.Browser.for.SQLite-v3.13.1-win64.msi"),
            ("官方下载", "https://sqlitebrowser.org/dl/"),
        ):
            ttk.Button(downloads, text=label, command=lambda link=url: webbrowser.open(link)).pack(side="left", padx=4)
        ttk.Label(panel, text="2. 选择当前微信账号的收藏数据库", font=(FONT, 10, "bold")).pack(anchor="w", pady=(18, 6))
        ttk.Label(panel, text="xwechat_files/<账号>/db_storage/favorite/favorite.db").pack(anchor="w")
        ttk.Label(panel, text="使用多个账号时，请核对所选目录是否对应当前登录的账号。").pack(anchor="w", pady=6)
        hide = tk.BooleanVar(window)
        confirmed = False

        def proceed():
            nonlocal confirmed
            if hide.get():
                try:
                    flag.touch()
                except OSError as error:
                    messagebox.showerror("无法保存设置", str(error), parent=window)
                    return
            confirmed = True
            window.destroy()

        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(16, 0))
        ttk.Checkbutton(actions, text="下次不再提示", variable=hide).pack(side="left")
        ttk.Button(actions, text="继续", style="Accent.TButton", command=proceed).pack(side="right")
        ttk.Button(actions, text="取消", command=window.destroy).pack(side="right", padx=8)
        window.bind("<Escape>", lambda event: window.destroy())
        window.grab_set()
        self.wait_window(window)
        return confirmed

    def sync_database(self):
        if self.sync_button.instate(["disabled"]):
            return
        if not self.confirm_database_sync():
            return
        candidates = database_candidates() if not self.database_path else []
        initial = self.database_path or (candidates[0] if candidates else None)
        selected = filedialog.askopenfilename(parent=self, title="选择微信收藏数据库 favorite.db",
                                               initialdir=str(initial.parent) if initial else str(Path.home()),
                                               initialfile="favorite.db", filetypes=[("微信收藏数据库", "favorite.db")])
        if not selected:
            return
        self.database_path = Path(selected)
        if not self.cipher_path or not self.cipher_path.is_file():
            choices = cipher_candidates()
            if choices:
                self.cipher_path = choices[0]
            else:
                selected = filedialog.askopenfilename(parent=self, title="选择 DB Browser for SQLCipher 的 sqlcipher.dll",
                                                       filetypes=[("SQLCipher", "sqlcipher.dll")])
                if not selected:
                    self.status.set("数据库同步需要安装 DB Browser for SQLCipher 并选择 sqlcipher.dll。")
                    return
                self.cipher_path = Path(selected)
        self.sync_button.config(state="disabled")
        self.db_sync_button.config(state="disabled")
        self.sync_delete_button.config(state="disabled")
        self.status.set("正在后台验证微信数据库并读取收藏…")
        database, cipher = self.database_path, self.cipher_path

        def worker():
            try:
                records = capture_database(database, cipher, lambda count: self.results.put(("db_progress", count)))
                library = Library(data_directory() / "favorites.sqlite3")
                try:
                    totals = library.ingest_database(records, database_account(database))
                finally:
                    library.db.close()
                links = sum(bool(row.get("url")) for row in records)
                tagged = sum(bool(row.get("wechat_tags")) for row in records) if all("wechat_tags" in row for row in records) else None
                self.results.put(("db_result", (totals, links, tagged, None)))
            except Exception as exc:
                self.results.put(("db_result", (None, 0, None, str(exc))))

        threading.Thread(target=worker, daemon=True).start()
        self.after(200, self.poll)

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
        if success == "db_progress":
            self.status.set(f"正在后台读取微信数据库，已获取 {result} 条收藏…")
            self.after(0, self.poll)
            return
        if success == "db_result":
            totals, links, tagged, error = result
            self.sync_button.config(state="normal")
            self.db_sync_button.config(state="normal")
            self.sync_delete_button.config(state="normal" if self.scope.get() == "回收站"
                                          and self.deletion_targets() else "disabled")
            if error:
                self.status.set(f"数据库同步失败：{error}")
                return
            try:
                current = self.records.get(self.current)
                editing = current and (self.tags.get() != current["tags"] or
                                       self.note.get("1.0", "end-1c") != current["note"])
                added, updated, total, moved = totals
                if not editing:
                    self.refresh()
                self.status.set(f"数据库同步完成：读取 {total} 条，新增 {added} 条，更新 {updated} 条，移入回收站 {moved} 条，原文链接 {links} 条。")
                if tagged is None:
                    self.status.set(self.status.get() + " 当前标签表无法读取，保留已导入标签。")
                else:
                    self.status.set(self.status.get() + f" 含微信标签 {tagged} 条。")
                if editing:
                    self.status.set(self.status.get() + " 保存备注或重新筛选后刷新列表。")
            except Exception as exc:
                self.status.set(f"数据库同步保存失败：{exc}")
            return
        if success == "delete_progress":
            self.status.set(f"已确认删除微信收藏 {result} 条…")
            self.after(0, self.poll)
            return
        if success == "delete_result":
            deleted, total, reason = result
            self.library.mark_wechat_deleted(deleted)
            self.sync_button.config(state="normal")
            self.db_sync_button.config(state="normal")
            self.deiconify()
            self.lift()
            self.refresh()
            self.status.set(f"已确认同步删除 {len(deleted)}/{total} 条微信收藏。")
            if reason:
                messagebox.showwarning("同步删除结果", self.status.get() + "\n" + reason)
            return
        self.sync_button.config(state="normal")
        self.db_sync_button.config(state="normal")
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
            self.status.set("同步失败，请检查微信登录状态和收藏页面。")
            messagebox.showerror("同步失败", str(exc))


if __name__ == "__main__":
    if hasattr(ctypes, "windll"):
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Shicang.Favorites")
        except OSError:
            pass
    if sys.argv[1:2] == ["--article-reader"]:
        from article_reader import main as run_article_reader
        run_article_reader()
        sys.exit(0)
    if getattr(sys, "frozen", False):
        logging.basicConfig(filename=data_directory() / "shicang.log",
                            level=logging.INFO, encoding="utf-8")
    # Match UI Automation's physical screen coordinates, including high-DPI desktops.
    if hasattr(ctypes, "windll"):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            pass
    if "--legacy-ui" in sys.argv:
        App().mainloop()
    else:
        from web_app import launch
        try:
            launch(data_directory() / "favorites.sqlite3")
        except Exception as exc:
            logging.exception("Unable to start WebView interface")
            fallback = tk.Tk()
            fallback.withdraw()
            use_legacy = messagebox.askyesno("新版界面启动失败", f"{exc}\n\n是否打开兼容界面？", parent=fallback)
            fallback.destroy()
            if use_legacy:
                App().mainloop()
